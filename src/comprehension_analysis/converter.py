"""Convert SWE-chat Claude Code sessions to intermediate files, and optionally to Docent.

Run it with `uv run convert-sessions SESSION_ID ...`, `--ids-file FILE`, or `--all`: every
session in the release whose transcript is a Claude Code log (spec §3 goes by format, not by
SWE-chat's agent label), in session ID order; `--limit N` stops after N conversions. For each
session it downloads the raw transcript from the pinned release (cached under
`$CA_DATA_DIR/swe-chat/`), writes one row per message to
`$CA_DATA_DIR/intermediate/messages/<session_id>.parquet` and one row of session fields to
`$CA_DATA_DIR/intermediate/sessions/<session_id>.parquet` (see docs/intermediate-format.md),
and with `--docent` uploads one agent run per session to a Docent collection, in batches: a
new collection unless `--collection` names one.

A full `--all` run (no `--limit`) also writes `$CA_DATA_DIR/intermediate/manifest.parquet`:
one row per session in the release, with its agent label, transcript format, and whether it
converted or why not. `uv run reconcile-converter` reads it.

It refuses to write inside a git working tree, and prints counts only.
"""

from __future__ import annotations

import argparse
import io
import json
import sys
from collections import Counter
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from huggingface_hub import hf_hub_download

from comprehension_analysis.claude_code import (
    CLAUDE_CODE_FORMAT,
    ROW_COLUMNS,
    read_records,
    session_rows,
    transcript_format,
)
from comprehension_analysis.config import (
    Settings,
    add_release_option,
    settings_for,
)
from comprehension_analysis.session_fields import SESSION_COLUMNS, commit_links, session_fields
from comprehension_analysis.swe_chat import fetch_sessions_parquet

SESSION_LOGS_FILE = "session_logs.parquet"
CHECKPOINTS_FILE = "checkpoints.parquet"
# The manifest's failure for a session SWE-chat lists without a transcript (a gap in the
# release, not a conversion failure).
NO_TRANSCRIPT = "no transcript in the release"


# Fixed column types, so every session's file has the same schema whatever its nulls.
_DTYPES = {
    "position": "int64",
    "is_human_turn": "bool",
    "is_human_action": "bool",
    "is_interrupt": "bool",
    "is_synthetic": "bool",
    "is_error": "boolean",
    "is_permission_rejection": "bool",
    "tool_interrupted": "boolean",
    **{
        column: "string"
        for column in (
            "transcript",
            "role",
            "kind",
            "model",
            "attributed_model",
            "api_message_id",
            "text",
            "reasoning",
            "tool_calls",
            "tool_use_id",
            "tool_name",
            "permission_mode",
            "parent_tool_use_id",
            "agent_id",
        )
    },
}


def convert_transcript(path: Path) -> tuple[pd.DataFrame, dict[str, int]]:
    """A transcript file's rows as a DataFrame, plus counts of the records left out and of
    data quirks, damaged lines included."""
    damaged: Counter = Counter()
    rows, skipped = session_rows(read_records(path, damaged))
    skipped.update(damaged)
    frame = pd.DataFrame(rows, columns=ROW_COLUMNS)
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True, format="ISO8601")
    frame["tool_calls"] = frame["tool_calls"].map(
        lambda calls: json.dumps(calls) if isinstance(calls, list) else None
    )
    return frame.astype(_DTYPES), dict(skipped)


def session_table(fields: dict) -> pa.Table:
    """One session's fields as a one-row table with fixed column types. List columns are lists
    of strings even when empty, so every session's file has the same schema."""
    frame = pd.DataFrame([fields], columns=SESSION_COLUMNS).astype(
        {
            "first_agent_action": "Int64",
            "first_agent_message": "Int64",
            "permission_mode_mix": "string",
            "rendered_chars": "Int64",
            "rendered_tokens": "Int64",
        }
    )
    schema = pa.Schema.from_pandas(frame, preserve_index=False)
    for name in _LIST_COLUMNS:
        schema = schema.set(schema.get_field_index(name), pa.field(name, pa.list_(pa.string())))
    return pa.Table.from_pandas(frame, schema=schema, preserve_index=False)


_LIST_COLUMNS = ("models", "checkpoints", "commit_shas")


def load_commit_links(settings: Settings) -> dict[str, tuple[list[str], list[str]]]:
    columns = ["checkpoint_pk", "session_pks", "commit_shas"]
    return commit_links(pd.read_parquet(_download(settings, CHECKPOINTS_FILE), columns=columns))


def release_sessions(settings: Settings) -> pd.DataFrame:
    """Every session in the release: its ID, SWE-chat agent label and transcript path."""
    logs = pd.read_parquet(
        _download(settings, SESSION_LOGS_FILE), columns=["session_id", "transcript_path"]
    )
    labels = pd.read_parquet(fetch_sessions_parquet(settings), columns=["session_id", "agent"])
    sessions = logs.merge(labels, on="session_id", how="outer")
    return sessions.rename(columns={"agent": "agent_label"}).sort_values("session_id")


def rendered_size(run, encoding) -> tuple[int, int | None]:
    """The run's length as Docent renders it for a judge (metadata hidden): characters, and
    tokens when `encoding` (a tiktoken encoding) is available."""
    from docent.data_models.agent_run import AgentRunView

    text = AgentRunView.from_agent_run(run).to_text()
    tokens = len(encoding.encode(text, disallowed_special=())) if encoding else None
    return len(text), tokens


def _tokenizer():
    """o200k_base, the tokenizer of recent OpenAI models; None if it can't be loaded (it is
    downloaded once and cached)."""
    try:
        import tiktoken

        return tiktoken.get_encoding("o200k_base")
    except Exception:
        return None


def _download(settings: Settings, filename: str) -> Path:
    local = settings.swe_chat_dir / filename
    if local.exists():
        return local
    return Path(
        hf_hub_download(
            repo_id=settings.swe_chat_repo_id,
            filename=filename,
            repo_type="dataset",
            revision=settings.swe_chat_revision,
            local_dir=settings.swe_chat_dir,
            token=settings.hf_token,
        )
    )


def _inside_git_work_tree(path: Path) -> bool:
    return any((parent / ".git").exists() for parent in (path, *path.parents))


def _write_parquet(*outputs: tuple[pd.DataFrame | pa.Table, Path]) -> None:
    """Write each frame or table to its path, all or none: every file is written to a temporary
    path before any destination is replaced, so a failure leaves the old files as they were."""
    staged: list[tuple[Path, Path]] = []
    try:
        for data, path in outputs:
            path.parent.mkdir(parents=True, exist_ok=True)
            staged.append((path.with_suffix(".tmp"), path))
            if isinstance(data, pa.Table):
                pq.write_table(data, staged[-1][0])
            else:
                data.to_parquet(staged[-1][0], index=False)
    except BaseException:
        for tmp, _ in staged:
            tmp.unlink(missing_ok=True)
        raise
    for tmp, path in staged:
        tmp.replace(path)


class _Uploader:
    """Uploads agent runs to one Docent collection in batches, creating it on first use."""

    def __init__(self, settings: Settings, collection_id: str | None, name: str, batch: int):
        self.settings, self.collection_id, self.name, self.batch = (
            settings,
            collection_id,
            name,
            batch,
        )
        self.pending: list = []
        self.uploaded = 0
        self.client = None

    def add(self, run) -> None:
        self.pending.append(run)
        if len(self.pending) >= self.batch:
            self.flush()

    def flush(self) -> None:
        if not self.pending:
            return
        if self.client is None:
            from docent import Docent  # imported here because the SDK is slow to import

            self.client = Docent(api_key=self.settings.docent_api_key, log_stream=io.StringIO())
        if self.collection_id is None:
            self.collection_id = self.client.create_collection(
                name=self.name,
                description="Runs from the Claude Code converter (comprehension-analysis).",
            )
        self.client.add_agent_runs(self.collection_id, self.pending)
        self.uploaded += len(self.pending)
        self.pending = []

    @property
    def url(self) -> str:
        return f"{self.client.frontend_url}/dashboard/{self.collection_id}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("session_ids", nargs="*", help="SWE-chat session IDs to convert")
    parser.add_argument("--ids-file", type=Path, help="a file with one session ID per line")
    parser.add_argument(
        "--all", action="store_true", help="every session whose transcript is a Claude Code log"
    )
    parser.add_argument("--limit", type=int, help="stop after converting this many sessions")
    parser.add_argument("--docent", action="store_true", help="also upload to Docent")
    parser.add_argument("--collection", help="Docent collection ID (default: a new one)")
    parser.add_argument("--batch", type=int, default=100, help="runs per Docent upload")
    add_release_option(parser)
    args = parser.parse_args()

    settings = settings_for(args.release)
    release = release_sessions(settings).set_index("session_id")
    session_ids = list(args.session_ids)
    if args.ids_file:
        session_ids += [s.strip() for s in args.ids_file.read_text().splitlines() if s.strip()]
    if args.all:
        session_ids += list(release.index)
    session_ids = list(dict.fromkeys(session_ids))
    if not session_ids:
        parser.error("name at least one session, or pass --ids-file or --all")

    out_dir = settings.intermediate_dir / "messages"
    sessions_dir = settings.intermediate_dir / "sessions"
    if _inside_git_work_tree(out_dir.resolve()):
        raise SystemExit(
            f"Refusing to write into {out_dir}: it is inside a git working tree. "
            "Set CA_DATA_DIR to a folder outside every repository."
        )
    if args.docent and not settings.docent_api_key:
        raise SystemExit("--docent needs DOCENT_API_KEY in your .env")

    from comprehension_analysis.docent_runs import add_session_metadata, agent_run

    links = load_commit_links(settings)
    encoding = _tokenizer()
    name = "Claude Code sessions (converter)" if args.all else "Converter scratch"
    uploader = _Uploader(settings, args.collection, name, args.batch) if args.docent else None
    manifest: list[dict] = []
    converted = failed = missing = messages = human_turns = subagents = population = 0
    for done, session_id in enumerate(session_ids, 1):
        if args.limit and converted >= args.limit:
            break
        if done % 250 == 0:
            print(f"  {done:,} of {len(session_ids):,} sessions checked", flush=True)
        known = session_id in release.index
        entry = {
            "session_id": session_id,
            "agent_label": release.at[session_id, "agent_label"] if known else None,
            "transcript_format": None,
            "converted": False,
            "failure": None,
        }
        manifest.append(entry)
        transcript = release.at[session_id, "transcript_path"] if known else None
        if known and not (isinstance(transcript, str) and transcript):
            entry["failure"] = NO_TRANSCRIPT
            missing += 1
            continue
        try:
            if not known:
                raise LookupError("not in the release")
            path = _download(settings, transcript)
            entry["transcript_format"] = transcript_format(path)
            if entry["transcript_format"] != CLAUDE_CODE_FORMAT:
                continue
            frame, skipped = convert_transcript(path)
            run = agent_run(session_id, frame, settings.swe_chat_revision)
            fields = session_fields(session_id, frame, skipped, links, rendered_size(run, encoding))
            add_session_metadata(run, fields)
            _write_parquet(
                (frame, out_dir / f"{session_id}.parquet"),
                (session_table(fields), sessions_dir / f"{session_id}.parquet"),
            )
        except Exception as exc:
            failed += 1
            entry["failure"] = f"{type(exc).__name__}: {str(exc)[:200]}"
            continue
        entry["converted"] = True
        converted += 1
        messages += len(frame)
        human_turns += fields["human_turns"]
        subagents += fields["subagent_runs"]
        population += fields["in_population"]
        if uploader:
            uploader.add(run)

    if args.all and not args.limit:
        _write_parquet((pd.DataFrame(manifest), settings.intermediate_dir / "manifest.parquet"))
    skipped_format = sum(
        1 for e in manifest if e["transcript_format"] not in (None, CLAUDE_CODE_FORMAT)
    )
    print(
        f"Converted {converted:,} sessions ({population:,} in the study population): "
        f"{messages:,} messages, "
        f"{human_turns:,} human turns, {subagents:,} subagent transcripts. "
        f"Files in {settings.intermediate_dir}"
    )
    if skipped_format:
        print(f"Skipped {skipped_format:,} sessions whose transcript is not a Claude Code log")
    if missing:
        print(f"Skipped {missing:,} sessions with no transcript in the release")
    if encoding is None:
        print("Tokenizer unavailable: rendered size recorded in characters only")
    if failed and args.all and not args.limit:
        print(
            f"{failed:,} sessions failed; their IDs and reasons are in manifest.parquet",
            file=sys.stderr,
        )
    elif failed:
        # No session IDs on the console (counts only): each failure by its place in the list.
        print(f"{failed:,} sessions failed:", file=sys.stderr)
        for place, e in enumerate(manifest, 1):
            if e["failure"] and e["failure"] != NO_TRANSCRIPT:
                reason = e["failure"].split(":")[0]
                print(f"  session {place:,} of {len(session_ids):,}: {reason}", file=sys.stderr)
    if uploader:
        uploader.flush()
        if uploader.uploaded:
            print(f"Uploaded {uploader.uploaded:,} agent runs to Docent: {uploader.url}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
