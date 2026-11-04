"""Check that SQLite works on the disk the label database lives on (#74).

The hosted tool runs this before serving, on a scratch database beside the real one, and
`uv run rater-tool-check-storage DIR` runs it alone:

- the database opens in WAL mode;
- while one process holds the write lock, another process can't write (SQLite's locks are
  file locks, so this is the disk's locking at work, not SQLite's bookkeeping inside one
  process);
- several processes, each a rater, claim sessions from one queue and label each as they go,
  all at once: afterwards every session has exactly two raters, never a third, and every
  claim and label a process made is in the database.

A network mount where locking or WAL is unreliable fails it, and the tool refuses to start.
This module imports only the label store, so the writer processes start quickly.
"""

from __future__ import annotations

import argparse
import multiprocessing
import sqlite3
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

from comprehension_analysis.rater_tool.labels import LabelStore

RATERS = 4
SESSIONS = 12
LABELS_PER_CLAIM = 5
PLACES = 2  # raters per session, as the rating queue gives them
WAIT = 60  # seconds to wait for the writer processes


def check_storage(directory: Path, raters: int = RATERS, sessions: int = SESSIONS) -> list[str]:
    """What fails on `directory`; empty when SQLite works there."""
    with tempfile.TemporaryDirectory(dir=directory, prefix=".storage-check-") as scratch:
        path = Path(scratch) / "check.sqlite"
        LabelStore(path)
        db = sqlite3.connect(path)
        mode = db.execute("PRAGMA journal_mode").fetchone()[0]
        db.close()
        if mode != "wal":
            return [f"SQLite can't use WAL mode there (it uses {mode})"]
        problems = []
        if not _locks_out_another_process(path):
            problems.append("another process could write while one held the write lock")
        problems += _concurrent_writers(path, raters, [f"s{i}" for i in range(sessions)])
        return problems


def _locks_out_another_process(path: Path) -> bool:
    ctx = multiprocessing.get_context("spawn")
    holder = sqlite3.connect(path, isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    try:
        result = ctx.Queue()
        other = ctx.Process(target=_try_write, args=(str(path), result))
        other.start()
        locked = result.get(timeout=WAIT)
        other.join(WAIT)
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    return locked


def _try_write(path: str, result) -> None:
    db = sqlite3.connect(path, timeout=0.2, isolation_level=None)
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute("ROLLBACK")
        result.put(False)
    except sqlite3.OperationalError as error:
        result.put("locked" in str(error))
    finally:
        db.close()


def _concurrent_writers(path: Path, raters: int, session_ids: list[str]) -> list[str]:
    ctx = multiprocessing.get_context("spawn")
    start, results = ctx.Event(), ctx.Queue()
    names = [f"rater{i}" for i in range(raters)]
    processes = [
        ctx.Process(target=_rater, args=(str(path), name, session_ids, start, results))
        for name in names
    ]
    for process in processes:
        process.start()
    # Start them together once all are ready, so their writes overlap.
    for _ in processes:
        results.get(timeout=WAIT)
    start.set()
    reports = [results.get(timeout=WAIT) for _ in processes]
    for process in processes:
        process.join(WAIT)
    problems = [f"a writer failed: {report}" for report in reports if isinstance(report, str)]
    return problems or verify(LabelStore(path), session_ids, reports)


def verify(store: LabelStore, session_ids: list[str], reports: list[tuple[str, list[str]]]):
    """What the database lost or got wrong, given what each rater process says it did."""
    problems = []
    for session_id in session_ids:
        given = [claim.rater for claim in store.claims(session_id=session_id)]
        if len(given) > PLACES:
            problems.append(f"a session got {len(given)} raters")
        elif len(given) < PLACES:
            problems.append(f"a session got {len(given)} raters, not {PLACES}")
    for rater, claimed in reports:
        mine = {claim.session_id for claim in store.claims(rater=rater)}
        if mine != set(claimed):
            problems.append(f"{rater}'s claims weren't all kept")
        for session_id in claimed:
            if len(store.labels(session_id, rater)) != LABELS_PER_CLAIM:
                problems.append(f"{rater}'s labels on a session weren't all kept")
    db = sqlite3.connect(store.path)
    integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
    db.close()
    if integrity != "ok":
        problems.append(f"the database is damaged: {integrity}")
    return problems


def _rater(path: str, rater: str, session_ids: list[str], start, results) -> None:
    """One rater taking sessions until none is left, labeling each as it's claimed."""
    try:
        store = LabelStore(Path(path))
        results.put("ready")
        start.wait(WAIT)
        claimed = []
        while session_id := store.claim_first(
            session_ids, rater, limit=PLACES, window=timedelta(days=7), available=lambda _: True
        ):
            claimed.append(session_id)
            for position in range(LABELS_PER_CLAIM):
                store.set_label(session_id, rater, 1, "delivery", f"main:{position}", True)
        results.put((rater, claimed))
    except Exception as error:
        results.put(f"{type(error).__name__}: {error}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Check that SQLite's WAL mode and locking work in a folder (the label "
        "database's disk), with several writer processes at once."
    )
    parser.add_argument("directory", type=Path)
    parser.add_argument("--raters", type=int, default=RATERS * 2)
    parser.add_argument("--sessions", type=int, default=SESSIONS * 10)
    args = parser.parse_args()
    if not args.directory.is_dir():
        raise SystemExit(f"{args.directory} isn't a folder")
    problems = check_storage(args.directory, args.raters, args.sessions)
    if problems:
        print("SQLite isn't safe there:\n- " + "\n- ".join(problems))
        sys.exit(1)
    print(
        f"SQLite works in {args.directory}: WAL mode, locking across processes, and "
        f"{args.raters} raters claiming {args.sessions} sessions at once lost nothing and "
        "gave no session a third rater."
    )


if __name__ == "__main__":
    main()
