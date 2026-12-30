"""Collect the sessions Entire.io saved in public GitHub repos that SWE-chat doesn't have (#31).

    uv run --group collect collect-sessions --repos FILE

`FILE` names a repo a line, as owner/name or its address. It is not a crawler: it reads the
repos it is given. For each it asks which checkpoints there are, pulls all of them with the
judge pages' own puller (`judge_ui/github.py`), keeps the fullest copy of each session, and
redacts it (`redact.py`) before anything is written. Claude Code sessions are converted too, in
the same format as a SWE-chat release's.

Everything goes under `$CA_DATA_DIR/collected/`, outside git:

- `logs/<session>.jsonl`: the redacted logs. The unredacted ones are never written.
- `intermediate/`: the converted Claude Code sessions (docs/intermediate-format.md).
- `manifest.csv`: a row a session: its repo, checkpoint, ref and commit, which pin it, the
  hash of the log before redaction, the repo's license, and what was redacted.

Only repos whose license lets their content be passed on are collected. `--any-license` takes
the others too, marked `may_pass_on: False`: their sessions are for our own analysis, not for a
public release, a shared collection or anyone else's (docs/ai-rnd-corpus.md).

It prints counts only.

    uv run --group collect download-sessions --list FILE

gets just the sessions a list names (`ai-rnd-corpus` writes one), from the repos they are in, to
the same place and redacted the same way. That is how someone else gets the corpus's sessions:
we pass on where they are, not the sessions. One whose log is no longer what it was when it was
listed is left out and counted.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from collections.abc import Callable, Collection, Iterable
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from comprehension_analysis.claude_code import CLAUDE_CODE_FORMAT, transcript_format
from comprehension_analysis.config import SWE_CHAT_REVISION, load_settings
from comprehension_analysis.converter import (
    _inside_git_work_tree,
    _tokenizer,
    _write_parquet,
    convert_transcript,
    rendered_size,
    session_table,
)
from comprehension_analysis.judge_ui.github import (
    MOST_CHECKPOINTS,
    GitHub,
    GitHubError,
    Repo,
    Session,
)
from comprehension_analysis.judge_ui.own import own_ids
from comprehension_analysis.redact import RedactionError, Redactor
from comprehension_analysis.session_fields import session_fields
from comprehension_analysis.swe_chat import fetch_sessions_parquet

FOLDER = "collected"
MANIFEST_COLUMNS = [
    "session_id",
    "repo",
    "agent",
    "license",
    "may_pass_on",
    "checkpoint",
    "place",
    "ref",
    "commit",
    "content_hash",
    "raw_sha256",
    "raw_bytes",
    "collected_at",
    "redactions",
    "transcript_format",
    "converted",
    "in_population",
    "failure",
]
NOT_REDACTED = "not redacted, so not kept"
FULL = "left for another pull"  # how the puller says it stopped at its limits


def pull_all(
    github: GitHub, repo: Repo, scratch: Path, ids: list[str] | None = None
) -> tuple[list[Session], list[str]]:
    """Every session of `repo`, or of its checkpoints `ids`, the fullest copy of each, and what
    was left out. Pulls are kept within the puller's limits: a batch that doesn't fit is pulled
    a checkpoint at a time."""
    ids = github.checkpoint_ids(repo, scratch) if ids is None else ids
    batches = [ids[at : at + MOST_CHECKPOINTS] for at in range(0, len(ids), MOST_CHECKPOINTS)]
    best: dict[str, Session] = {}
    notes: list[str] = []
    while batches:
        batch = batches.pop(0)
        pulled = github.pull(repo, scratch, batch)
        if len(batch) > 1 and any(FULL in note for note in pulled.notes):
            batches = [[one] for one in batch] + batches
            continue
        for session in pulled.sessions:
            name = session_name(repo.name, session)
            if name not in best or len(session.data) > len(best[name].data):
                best[name] = session
        notes += [note for note in pulled.notes if "left out: another checkpoint" not in note]
    return list(best.values()), notes


def session_name(repo: str, session: Session) -> str:
    """The session's ID as Entire gives it, where it can name a file; else one made of where
    the session is, so that nothing a repo wrote chooses a path here."""
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{7,127}", session.session_id):
        return session.session_id
    where = f"{repo}/{session.checkpoint}/{session.place}/{session.session_id}"
    return f"github-{hashlib.sha256(where.encode()).hexdigest()[:24]}"


def bare(session_id: str) -> str:
    """Without the day SWE-chat puts in front of some IDs."""
    return re.sub(r"^\d{4}-\d{2}-\d{2}-", "", session_id)


def collect(
    repos: Iterable[str],
    out: Path,
    github: GitHub,
    redactor: Redactor,
    *,
    known: Collection[str] = (),
    any_license: bool = False,
    encoding: object = None,
    say: Callable[[str], None] = print,
) -> pd.DataFrame:
    """Collect `repos` into `out` and return the manifest. `known`: the session IDs SWE-chat
    has, which are left out. Repos are told of by their place in the list."""
    known = {bare(one) for one in known}
    path = out / "manifest.csv"
    rows = _read_manifest(out)  # a repo collected again replaces its sessions; the others stay
    for place, name in enumerate(repos, 1):
        try:
            repo = github.look(name)
        except GitHubError as error:
            say(f"Repo {place}: {error}.")
            continue
        if repo.public is not True:
            say(f"Repo {place}: left out, GitHub didn't say that it is public.")
            continue
        if not repo.passes_on and not any_license:
            say(f"Repo {place}: left out, no license that lets its content be passed on.")
            continue
        try:
            sessions, notes = pull_all(github, repo, out / "scratch")
        except GitHubError as error:
            say(f"Repo {place}: {error}.")
            continue
        # A log can carry a session SWE-chat has under another ID, or under none in Entire's
        # metadata: one that was resumed. Asked of the log as it is, before redaction.
        new = [
            s
            for s in sessions
            if known.isdisjoint({bare(s.session_id), *own_ids(s.data, most=len(s.data))})
        ]
        done = Counter()
        for session in new:
            row = _keep(repo, session, out, redactor, encoding)
            _record(rows, row)
            done["converted" if row["converted"] else "kept"] += not row["failure"]
            done["failed"] += bool(row["failure"])
            _write_manifest(rows, path)
        say(
            f"Repo {place}: {len(new)} sessions, {done['converted']} converted, "
            f"{done['failed']} failed; {len(sessions) - len(new)} already in SWE-chat, "
            f"{len(notes)} notes from the pull."
        )
    return _write_manifest(rows, path)


def download(
    listed: pd.DataFrame,
    out: Path,
    github: GitHub,
    redactor: Redactor,
    *,
    encoding: object = None,
    say: Callable[[str], None] = print,
) -> pd.DataFrame:
    """Get the sessions of `listed` (repo, checkpoint, place, session_id, raw_sha256) from
    GitHub into `out`, and return the manifest. A session is taken only if its log still has the
    hash it was listed with."""
    path = out / "manifest.csv"
    rows = _read_manifest(out)
    for place, (name, wanted) in enumerate(listed.groupby("repo", sort=False), 1):
        try:
            repo = github.look(name)
            if repo.public is not True:
                raise GitHubError("left out, GitHub didn't say that it is public")
            same = _as_listed(github, repo, out / "scratch", wanted)
        except GitHubError as error:
            say(f"Repo {place}: {error}.")
            continue
        failed = 0
        for session in same:
            row = _keep(repo, session, out, redactor, encoding)
            _record(rows, row)
            failed += bool(row["failure"])
            _write_manifest(rows, path)
        said = f"Repo {place}: {len(same) - failed} of {len(wanted)} sessions downloaded"
        if len(same) < len(wanted):
            said += f"; {len(wanted) - len(same)} no longer there as it was when listed"
        if failed:
            said += f"; {failed} failed"
        say(f"{said}.")
    return _write_manifest(rows, path)


def _as_listed(github: GitHub, repo: Repo, scratch: Path, wanted: pd.DataFrame) -> list[Session]:
    """The sessions of `repo` whose logs still have a hash `wanted` lists. A session that went
    on is in several checkpoints, and a pull of them keeps its fullest copy. Where that isn't
    the copy listed, the checkpoint the list names for it is pulled by itself."""
    checkpoints = wanted["checkpoint"].astype(str)
    hashes = set(wanted["raw_sha256"])
    sessions, _ = pull_all(github, repo, scratch, list(dict.fromkeys(checkpoints)))
    same = [session for session in sessions if _hash(session) in hashes]
    found = {_hash(session) for session in same}
    for checkpoint in dict.fromkeys(checkpoints[~wanted["raw_sha256"].isin(found)]):
        alone, _ = pull_all(github, repo, scratch, [checkpoint])
        missing = hashes - found
        more = [session for session in alone if _hash(session) in missing]
        same += more
        found |= {_hash(session) for session in more}
    return same


def _hash(session: Session) -> str:
    """The hash a session's log is listed with: of the log as GitHub has it, before redaction."""
    return hashlib.sha256(session.data).hexdigest()


def _keep(repo: Repo, session: Session, out: Path, redactor: Redactor, encoding: object) -> dict:
    """Redact one session, write it, and convert it if it is a Claude Code log."""
    name = session_name(repo.name, session)
    row = {
        "session_id": name,
        "repo": repo.name,
        "agent": session.agent,
        "license": repo.license,
        "may_pass_on": repo.passes_on,
        "checkpoint": session.checkpoint,
        "place": session.place,
        "ref": session.ref,
        "commit": session.commit,
        "content_hash": session.content_hash,
        "raw_sha256": _hash(session),
        "raw_bytes": len(session.data),
        "collected_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "redactions": "{}",
        "transcript_format": "",
        "converted": False,
        "in_population": False,
        "failure": "",
    }
    log = out / "logs" / f"{name}.jsonl"
    try:
        data, found = redactor.log(session.data)
        row["redactions"] = json.dumps({k: n for k, n in sorted(found.items()) if n})
        log.parent.mkdir(parents=True, exist_ok=True)
        for stale in (out / "intermediate").glob(f"*/{name}.parquet"):
            stale.unlink()  # made from the log this one replaces
        log.write_bytes(data)
        row["transcript_format"] = transcript_format(log)
        if row["transcript_format"] != CLAUDE_CODE_FORMAT:
            return row
        from comprehension_analysis.docent_runs import agent_run

        frame, skipped = convert_transcript(log)
        run = agent_run(name, frame, FOLDER)
        fields = session_fields(name, frame, skipped, None, rendered_size(run, encoding))
        _write_parquet(
            (frame, out / "intermediate" / "messages" / f"{name}.parquet"),
            (session_table(fields), out / "intermediate" / "sessions" / f"{name}.parquet"),
        )
        row["converted"], row["in_population"] = True, bool(fields["in_population"])
    except RedactionError as error:
        row["failure"] = f"{NOT_REDACTED}: {error}"
    except Exception as error:  # the log is kept, redacted; the row says it didn't convert
        row["failure"] = type(error).__name__
    return row


def _record(rows: dict[str, dict], row: dict) -> None:
    """Put a session's row in the manifest. One that couldn't be redacted wrote no file, so if
    an earlier copy is here, its row stays with it."""
    name = row["session_id"]
    if row["failure"].startswith(NOT_REDACTED) and name in rows:
        return
    rows[name] = row


def _read_manifest(out: Path) -> dict[str, dict]:
    """The rows of what is in `out` already, by session."""
    if _inside_git_work_tree(out.resolve()):
        raise SystemExit(f"Refusing to write into {out}: it is inside a git working tree.")
    path = out / "manifest.csv"
    if not path.exists():
        return {}
    kept = pd.read_csv(path, keep_default_na=False)
    return {row["session_id"]: row for row in kept.to_dict("records")}


def _write_manifest(rows: dict[str, dict], path: Path) -> pd.DataFrame:
    path.parent.mkdir(parents=True, exist_ok=True)
    frame = pd.DataFrame(rows.values(), columns=MANIFEST_COLUMNS)
    partial = path.with_suffix(".tmp")
    frame.to_csv(partial, index=False)
    partial.replace(path)
    return frame


def _redactor() -> Redactor:
    """The tools redaction needs. Made before anything is fetched: without one, a command stops."""
    from comprehension_analysis.redact import presidio_names, trufflehog_secrets

    try:
        secrets = trufflehog_secrets()  # first: it is quick to check, and Presidio slow to load
        return Redactor(presidio_names(), secrets)
    except RedactionError as error:
        raise SystemExit(str(error)) from error


def main_download() -> None:
    parser = argparse.ArgumentParser(description="Download the sessions a list names from GitHub")
    parser.add_argument("--list", type=Path, required=True, help="a CSV `ai-rnd-corpus` wrote")
    args = parser.parse_args()
    redactor = _redactor()
    out = load_settings().data_dir / FOLDER
    listed = pd.read_csv(args.list, dtype=str, keep_default_na=False)
    manifest = download(listed, out, GitHub(), redactor, encoding=_tokenizer())
    here = manifest[manifest["session_id"].isin(listed["session_id"])]
    kept = int((~here["may_pass_on"].astype(str).eq("True")).sum())
    print(
        f"{len(here):,} of the {len(listed):,} listed sessions are in {out}. {kept:,} are from "
        "repos with no license to pass them on: keep those to yourself."
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repos", type=Path, required=True, help="a repo a line")
    parser.add_argument(
        "--any-license",
        action="store_true",
        help="also collect repos whose license doesn't let their content be passed on, or that"
        " have none: their sessions are marked, and stay on this machine",
    )
    args = parser.parse_args()
    redactor = _redactor()
    settings = load_settings()
    october = settings.at_release(SWE_CHAT_REVISION)
    known = pd.read_parquet(fetch_sessions_parquet(october), columns=["session_id"])["session_id"]
    repos = [line.split("\t")[0].strip() for line in args.repos.read_text().splitlines()]
    out = settings.data_dir / FOLDER
    manifest = collect(
        [repo for repo in repos if repo],
        out,
        GitHub(),
        redactor,
        known=set(known),
        any_license=args.any_license,
        encoding=_tokenizer(),
    )
    print(
        f"{len(manifest):,} sessions collected in {out}: {int(manifest['converted'].sum()):,} "
        f"converted, {int(manifest['may_pass_on'].sum()):,} from repos whose license lets them "
        "be passed on."
    )


if __name__ == "__main__":
    main()
