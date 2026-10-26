"""Convert SWE-chat Claude Code sessions to intermediate files, and optionally to Docent.

Run it with `uv run convert-sessions SESSION_ID ...`, `--ids-file FILE`, or `--all` (every
session SWE-chat labels Claude Code, in session ID order; `--limit` takes the first N). For
each session it downloads the raw transcript from the pinned release (cached under
`$CA_DATA_DIR/swe-chat/`), writes one row per message to
`$CA_DATA_DIR/intermediate/messages/<session_id>.parquet` and one row of session fields to
`$CA_DATA_DIR/intermediate/sessions/<session_id>.parquet` (see docs/intermediate-format.md),
and with `--docent` uploads one agent run per session to a Docent collection: a new scratch
collection unless `--collection` names one.

It refuses to write inside a git working tree, and prints counts only.
"""

from __future__ import annotations

import argparse
import io
import json
import sys
from pathlib import Path

import pandas as pd
from huggingface_hub import hf_hub_download

from comprehension_analysis.claude_code import ROW_COLUMNS, read_records, session_rows
from comprehension_analysis.config import Settings, load_settings
from comprehension_analysis.session_fields import SESSION_COLUMNS, commit_links, session_fields
from comprehension_analysis.swe_chat import labelled_claude_code_sessions

SESSION_LOGS_FILE = "session_logs.parquet"
CHECKPOINTS_FILE = "checkpoints.parquet"


# Fixed column types, so every session's file has the same schema whatever its nulls.
_DTYPES = {
    "position": "int64",
    "is_human_turn": "bool",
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
    """A transcript file's rows as a DataFrame, plus counts of the records left out."""
    rows, skipped = session_rows(read_records(path))
    frame = pd.DataFrame(rows, columns=ROW_COLUMNS)
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True, format="ISO8601")
    frame["tool_calls"] = frame["tool_calls"].map(
        lambda calls: json.dumps(calls) if isinstance(calls, list) else None
    )
    return frame.astype(_DTYPES), dict(skipped)


def session_frame(fields: dict) -> pd.DataFrame:
    """One session's fields as a one-row DataFrame with fixed column types."""
    frame = pd.DataFrame([fields], columns=SESSION_COLUMNS)
    return frame.astype({"first_agent_action": "Int64", "permission_mode_mix": "string"})


def load_commit_links(settings: Settings) -> dict[str, tuple[list[str], list[str]]]:
    columns = ["checkpoint_pk", "session_pks", "commit_shas"]
    return commit_links(pd.read_parquet(_download(settings, CHECKPOINTS_FILE), columns=columns))


def transcript_paths(settings: Settings, session_ids: list[str]) -> dict[str, str]:
    """Each session's transcript path in the release, from session_logs.parquet."""
    logs = pd.read_parquet(
        _download(settings, SESSION_LOGS_FILE), columns=["session_id", "transcript_path"]
    )
    paths = logs.set_index("session_id")["transcript_path"]
    return {sid: paths[sid] for sid in session_ids if sid in paths.index and paths[sid]}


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


def _write_parquet(frame: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    frame.to_parquet(tmp, index=False)
    tmp.replace(path)


def _upload(settings: Settings, runs: list, collection_id: str | None) -> str:
    from docent import Docent  # imported here because the SDK is slow to import

    client = Docent(api_key=settings.docent_api_key, log_stream=io.StringIO())
    if collection_id is None:
        collection_id = client.create_collection(
            name="Converter scratch",
            description="Throwaway runs from the Claude Code converter (#65). Safe to delete.",
        )
    client.add_agent_runs(collection_id, runs)
    return f"{client.frontend_url}/dashboard/{collection_id}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("session_ids", nargs="*", help="SWE-chat session IDs to convert")
    parser.add_argument("--ids-file", type=Path, help="a file with one session ID per line")
    parser.add_argument(
        "--all", action="store_true", help="every session SWE-chat labels Claude Code"
    )
    parser.add_argument("--limit", type=int, help="convert at most this many sessions")
    parser.add_argument("--docent", action="store_true", help="also upload to Docent")
    parser.add_argument("--collection", help="Docent collection ID (default: a new one)")
    args = parser.parse_args()

    settings = load_settings()
    session_ids = list(args.session_ids)
    if args.ids_file:
        session_ids += [s.strip() for s in args.ids_file.read_text().splitlines() if s.strip()]
    if args.all:
        session_ids += labelled_claude_code_sessions(settings)
    session_ids = list(dict.fromkeys(session_ids))[: args.limit]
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

    paths = transcript_paths(settings, session_ids)
    links = load_commit_links(settings)
    runs, failed = [], 0
    messages = human_turns = subagents = qualifying = 0
    for done, session_id in enumerate(session_ids, 1):
        try:
            frame, skipped = convert_transcript(_download(settings, paths[session_id]))
            fields = session_fields(session_id, frame, skipped, links)
            _write_parquet(frame, out_dir / f"{session_id}.parquet")
            _write_parquet(session_frame(fields), sessions_dir / f"{session_id}.parquet")
        except Exception as exc:
            failed += 1
            print(f"  session {done}: failed ({type(exc).__name__})", file=sys.stderr)
            continue
        messages += len(frame)
        human_turns += fields["human_turns"]
        subagents += fields["subagent_runs"]
        qualifying += fields["qualifies"]
        if args.docent:
            from comprehension_analysis.docent_runs import agent_run

            runs.append(agent_run(session_id, frame, settings.swe_chat_revision, fields))

    converted = len(session_ids) - failed
    print(
        f"Converted {converted} of {len(session_ids)} sessions ({qualifying:,} qualify): "
        f"{messages:,} messages, {human_turns:,} human turns, {subagents:,} subagent "
        f"transcripts. Files in {settings.intermediate_dir}"
    )
    if runs:
        url = _upload(settings, runs, args.collection)
        print(f"Uploaded {len(runs)} agent runs to Docent: {url}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
