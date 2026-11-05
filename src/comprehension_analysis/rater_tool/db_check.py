"""Check the label database under concurrent raters (#74, #107): `uv run rater-tool-check-db
DB`, where DB is `dsql://ENDPOINT?user=admin` for the hosted database (run it with AWS
credentials that may connect as admin), a `postgresql://` URL, or a SQLite file.

It works on sessions of its own (named `db-check-…`) and deletes them at the end, so it can run
against the real database before labeling starts. In order:

- **Upserts.** Whether `INSERT … ON CONFLICT … DO UPDATE` works there (the store doesn't need
  it: it updates, then inserts when no row was updated).
- **The race.** One session has one rater; two more raters claim its last place at the same
  moment, both counting its raters before either writes. Without the session guard, DSQL lets
  both commit, and the session has 3 raters. With it, one commit fails, that claim runs again,
  counts 2 and takes nothing. (SQLite never runs the two at once, so it skips this part.)
- **Concurrent raters.** Separate processes, each a rater, claim sessions from one queue and
  label each as they go, all at once: every session must end with exactly two raters, and
  every claim and label a process made must be there.
"""

from __future__ import annotations

import argparse
import multiprocessing
import sys
import threading
import uuid
from datetime import timedelta

from comprehension_analysis.rater_tool.database import SQLiteEngine
from comprehension_analysis.rater_tool.labels import TABLES, LabelStore

RATERS = 4
SESSIONS = 12
LABELS_PER_CLAIM = 5
PLACES = 2  # raters per session, as the rating queue gives them
WINDOW = timedelta(days=7)
WAIT = 120  # seconds to wait for the other threads or processes
PREFIX = "db-check-"


def check(spec: str, raters: int = RATERS, sessions: int = SESSIONS) -> list[str]:
    """Run every check on the database at `spec`; returns what failed, after cleaning up."""
    run = PREFIX + uuid.uuid4().hex[:8]
    store = LabelStore(spec)
    try:
        report(f"Upserts (ON CONFLICT ... DO UPDATE): {probe_upsert(store, run)}")
        problems = []
        if isinstance(store.engine, SQLiteEngine):
            report("The race: skipped on SQLite, which runs one writing transaction at a time.")
        else:
            unguarded = race(spec, run + "-unguarded", guard=False)
            guarded = race(spec, run + "-guarded", guard=True)
            report(
                f"The race without the guard: {unguarded[0]} raters on the session "
                f"({unguarded[1]} retried)."
            )
            report(
                f"The race with the guard: {guarded[0]} raters on the session "
                f"({guarded[1]} retried)."
            )
            if guarded[0] != PLACES:
                problems.append(f"with the guard, the raced session got {guarded[0]} raters")
        session_ids = [f"{run}-s{i}" for i in range(sessions)]
        problems += concurrent_raters(spec, raters, session_ids)
        report(
            f"{raters} raters claiming {sessions} sessions at once: "
            + ("; ".join(problems) if problems else "nothing lost, no third rater.")
        )
        return problems
    finally:
        clean_up(store, run)


def report(line: str) -> None:
    print(line, flush=True)


def probe_upsert(store: LabelStore, run: str) -> str:
    key = run + "-upsert"
    statement = (
        "INSERT INTO session_guard (session_id, version) VALUES (?, 1) "
        "ON CONFLICT (session_id) DO UPDATE SET version = session_guard.version + 1"
    )
    try:
        for _ in range(2):
            store._run(lambda tx: tx.execute(statement, (key,)), write=True)
        row = store._run(
            lambda tx: tx.one("SELECT version FROM session_guard WHERE session_id = ?", (key,))
        )
    except Exception as error:
        return f"not supported ({type(error).__name__}: {str(error).strip()[:120]})"
    return "works" if row and row[0] == 2 else f"ran, but left version {row and row[0]}, not 2"


def race(spec: str, session_id: str, *, guard: bool) -> tuple[int, int]:
    """Two raters claim a session's last place at once (see the module docstring). Returns
    the session's raters afterward and how many claims were retried."""
    store = LabelStore(spec, guard=guard)
    store.claim_first([session_id], "first", limit=PLACES, window=WINDOW, available=_any)
    both_counted = threading.Barrier(2, timeout=WAIT)
    paused = threading.local()

    def pause() -> None:  # the first try only: a retry goes straight on
        if not getattr(paused, "done", False):
            paused.done = True
            both_counted.wait()

    store._after_count = pause
    failures: list[BaseException] = []

    def claim(rater: str) -> None:
        try:
            store.claim_first([session_id], rater, limit=PLACES, window=WINDOW, available=_any)
        except BaseException as error:
            failures.append(error)

    threads = [threading.Thread(target=claim, args=(r,)) for r in ("second", "third")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(WAIT)
    if failures:
        raise failures[0]
    return len(store.claims(session_id=session_id)), store.retries


def concurrent_raters(spec: str, raters: int, session_ids: list[str]) -> list[str]:
    ctx = multiprocessing.get_context("spawn")
    start, results = ctx.Event(), ctx.Queue()
    names = [f"rater{i}" for i in range(raters)]
    processes = [
        ctx.Process(target=_rater, args=(spec, name, session_ids, start, results)) for name in names
    ]
    for process in processes:
        process.start()
    # Start them together once all are ready, so their writes overlap.
    for _ in processes:
        ready = results.get(timeout=WAIT)
        if ready != "ready":
            start.set()
            return [f"a writer failed to start: {ready}"]
    start.set()
    reports = [results.get(timeout=WAIT) for _ in processes]
    for process in processes:
        process.join(WAIT)
    problems = [f"a writer failed: {report}" for report in reports if isinstance(report, str)]
    return problems or verify(LabelStore(spec), session_ids, reports)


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
        mine = {claim.session_id for claim in store.claims(rater=rater)} & set(session_ids)
        if mine != set(claimed):
            problems.append(f"{rater}'s claims weren't all kept")
        for session_id in claimed:
            if len(store.labels(session_id, rater)) != LABELS_PER_CLAIM:
                problems.append(f"{rater}'s labels on a session weren't all kept")
    return problems


def clean_up(store: LabelStore, run: str) -> None:
    """Delete every row of this run's sessions."""
    _delete(store, "session_id LIKE ?", run + "%")


def remove_session(store: LabelStore, session_id: str) -> int:
    """Delete every row of one session (a dry run's), its label history included. Returns
    how many rows went."""
    return _delete(store, "session_id = ?", session_id)


def _delete(store: LabelStore, where: str, value: str) -> int:
    removed = 0
    for statement in TABLES:
        table = statement.split()[5]  # CREATE TABLE IF NOT EXISTS name
        removed += store._run(
            lambda tx, table=table: (
                tx.execute(f"DELETE FROM {table} WHERE {where}", (value,)).rowcount
            ),
            write=True,
        )
    return removed


def _any(session_id: str) -> bool:
    return True


def _rater(spec: str, rater: str, session_ids: list[str], start, results) -> None:
    """One rater taking sessions until none is left, labeling each as it's claimed."""
    try:
        store = LabelStore(spec)
        results.put("ready")
        start.wait(WAIT)
        claimed = []
        while session_id := store.claim_first(
            session_ids, rater, limit=PLACES, window=WINDOW, available=_any
        ):
            claimed.append(session_id)
            for position in range(LABELS_PER_CLAIM):
                store.set_label(session_id, rater, 1, "delivery", f"main:{position}", True)
        results.put((rater, claimed))
    except Exception as error:
        results.put(f"{type(error).__name__}: {error}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Check the label database with concurrent raters: the claim race, with and "
        "without the session guard, and several raters claiming and labeling at once."
    )
    parser.add_argument(
        "db", help="dsql://ENDPOINT?user=admin, a postgresql:// URL, or a SQLite file"
    )
    parser.add_argument("--raters", type=int, default=RATERS)
    parser.add_argument("--sessions", type=int, default=SESSIONS)
    parser.add_argument(
        "--remove-session",
        metavar="SESSION_ID",
        help="instead of checking, delete every row of this session (a dry run's labels)",
    )
    args = parser.parse_args(argv)
    if args.remove_session:
        removed = remove_session(LabelStore(args.db), args.remove_session)
        print(f"Removed {removed} rows of that session.")
        return
    problems = check(args.db, args.raters, args.sessions)
    if problems:
        print("The label database failed the check:\n- " + "\n- ".join(problems))
        sys.exit(1)
    print("The label database passed. Its check sessions were deleted.")


if __name__ == "__main__":
    main()
