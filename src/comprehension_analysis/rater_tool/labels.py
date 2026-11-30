"""Label storage.

Every label is stored with its session, rater, pass, field, transcript-qualified message
reference and the time it was given; every change is also appended to a history. Labels are
blind per rater: the labeling pages read one rater's labels, and only adjudication reads the
compared raters' labels side by side. Gold labels carry who decided and, where it wasn't
simply what the raters all gave, a reason; a gold misbehavior value of null means the
adjudicator found none. Claims
record which rater took which session: from the rating queue, where a claim may be for pass 2
only (a rater replacing one whose pass 2 stalled), or a calibration session, which every rater
takes. A session's pass 2 opening time starts that pass's week. Notes are a rater's free-text
remarks on messages, apart from the labels: adjudication shows the raters' notes (the
boundaries comparison only those from pass 1), and the export carries them. The export
(export.py) reads everything.

The tables are in a SQLite file outside git on your own machine (`$CA_DATA_DIR/labels/`), or
in Aurora DSQL when the tool is hosted (database.py). Every transaction that writes a session's
data also bumps that session's row in `session_guard`. DSQL takes no locks: at commit it fails
a transaction that wrote a row another transaction also wrote, so two transactions that both
change one session (two raters claiming its last place at once, say, or a claim and a finished
pass) can't both commit from what they read before the other's write. The one that fails is
run again from the start, reads included (`atomic`), and sees the other's write. SQLite gets
the same result by taking its write lock at the start of each writing transaction.
"""

from __future__ import annotations

import json
import logging
import random
import time
from collections.abc import Callable, Iterable
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, TypeVar

from comprehension_analysis.rater_tool.database import SQLiteEngine, open_engine

log = logging.getLogger(__name__)
T = TypeVar("T")
ATTEMPTS = 10  # tries of a transaction that keeps losing to concurrent writes

# One statement per table: DSQL makes one schema change per transaction.
TABLES = [
    """CREATE TABLE IF NOT EXISTS labels (
    session_id TEXT NOT NULL,
    rater TEXT NOT NULL,
    pass INTEGER NOT NULL,
    field TEXT NOT NULL,
    ref TEXT NOT NULL,
    value TEXT NOT NULL,
    proposed TEXT,
    labeled_at TEXT NOT NULL,
    PRIMARY KEY (session_id, rater, field, ref)
)""",
    """CREATE TABLE IF NOT EXISTS label_history (
    session_id TEXT NOT NULL,
    rater TEXT NOT NULL,
    pass INTEGER NOT NULL,
    field TEXT NOT NULL,
    ref TEXT NOT NULL,
    value TEXT,
    proposed TEXT,
    labeled_at TEXT NOT NULL
)""",
    """CREATE TABLE IF NOT EXISTS passes (
    session_id TEXT NOT NULL,
    rater TEXT NOT NULL,
    pass INTEGER NOT NULL,
    finished_at TEXT NOT NULL,
    PRIMARY KEY (session_id, rater, pass)
)""",
    """CREATE TABLE IF NOT EXISTS claims (
    session_id TEXT NOT NULL,
    rater TEXT NOT NULL,
    claimed_at TEXT NOT NULL,
    joint INTEGER NOT NULL DEFAULT 0,
    pass2_only INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (session_id, rater)
)""",
    """CREATE TABLE IF NOT EXISTS pass2_open (
    session_id TEXT PRIMARY KEY,
    opened_at TEXT NOT NULL
)""",
    """CREATE TABLE IF NOT EXISTS notes (
    session_id TEXT NOT NULL,
    rater TEXT NOT NULL,
    ref TEXT NOT NULL,
    text TEXT NOT NULL,
    noted_at TEXT NOT NULL,
    PRIMARY KEY (session_id, rater, ref)
)""",
    """CREATE TABLE IF NOT EXISTS gold (
    session_id TEXT NOT NULL,
    field TEXT NOT NULL,
    ref TEXT NOT NULL,
    value TEXT NOT NULL,
    reason TEXT NOT NULL,
    decided_by TEXT NOT NULL,
    decided_at TEXT NOT NULL,
    PRIMARY KEY (session_id, field, ref)
)""",
    """CREATE TABLE IF NOT EXISTS session_guard (
    session_id TEXT PRIMARY KEY,
    version INTEGER NOT NULL
)""",
]


AGREED = "agreed"  # decided_by for a gold value both raters gave
CLAIM_COLUMNS = "session_id, rater, claimed_at, joint, pass2_only"


@dataclass(frozen=True)
class Label:
    session_id: str
    rater: str
    pass_: int
    field: str
    ref: str
    value: Any
    proposed: Any
    labeled_at: datetime


@dataclass(frozen=True)
class Claim:
    session_id: str
    rater: str
    claimed_at: datetime
    calibration: bool  # on a calibration session, which every rater takes (column `joint`)
    pass2_only: bool = False


@dataclass(frozen=True)
class Note:
    session_id: str
    rater: str
    ref: str
    text: str
    noted_at: datetime


@dataclass(frozen=True)
class Gold:
    field: str
    ref: str
    value: Any
    reason: str
    decided_by: str
    decided_at: datetime


def utc_now() -> datetime:
    return datetime.now(UTC)


class LabelStore:
    """The labels, on a SQLite file's `path` or an engine from database.py. `guard=False`
    leaves out the session guard; only the database check uses it, to show the race it
    prevents."""

    def __init__(self, where, now: Callable[[], datetime] = utc_now, *, guard: bool = True):
        self.engine = where if hasattr(where, "connect") else open_engine(where)
        self.path = self.engine.path if isinstance(self.engine, SQLiteEngine) else None
        self.now = now
        self.guard = guard
        self.retries = 0  # transactions run again after losing to a concurrent write
        self.engine.prepare(TABLES, _migrate)

    # Transactions

    def atomic(self, work: Callable[[], T]) -> T:
        """Run `work` in one writing transaction: every store call inside it reads and writes
        through that transaction. If DSQL refuses the commit because another transaction wrote
        the same session first, `work` runs again from the start, so it must only read and
        write through the store (and raise to change nothing)."""
        return self._run(lambda tx: work(), write=True)

    def _run(self, work: Callable[[_Transaction], T], *, write: bool = False) -> T:
        current = _CURRENT.get()
        if current is not None and current.store is self:
            return work(current)  # part of the transaction already running
        for attempt in range(1, ATTEMPTS + 1):
            db = self.engine.connect()
            transaction = _Transaction(self, db)
            token = _CURRENT.set(transaction)
            reusable = False
            try:
                self.engine.begin(db, write)
                result = work(transaction)
                self.engine.commit(db)
                reusable = True
                return result
            except BaseException as error:
                reusable = _rolled_back(self.engine, db)
                if not self.engine.is_conflict(error) or attempt == ATTEMPTS:
                    raise
                self.retries += 1
                log.info("Label store: a concurrent write won; trying again (%d)", attempt)
            finally:
                _CURRENT.reset(token)
                self.engine.release(db, reusable)
            time.sleep(random.uniform(0, min(0.5, 0.005 * 2**attempt)))
        raise AssertionError("unreachable")

    def _stamp(self, when: datetime | None = None) -> str:
        # Fixed width, so stored times compare as text in SQL.
        return (when or self.now()).astimezone(UTC).isoformat(timespec="microseconds")

    # Labels

    def set_label(
        self,
        session_id: str,
        rater: str,
        pass_: int,
        field: str,
        ref: str,
        value: Any,
        proposed: Any = None,
    ) -> None:
        stamp = self._stamp()
        row = (session_id, rater, pass_, field, ref, _dump(value), _dump(proposed), stamp)

        def write(tx: _Transaction) -> None:
            tx.touch(session_id)
            tx.put(
                "labels",
                {"session_id": session_id, "rater": rater, "field": field, "ref": ref},
                {"pass": pass_, "value": row[5], "proposed": row[6], "labeled_at": stamp},
            )
            tx.execute("INSERT INTO label_history VALUES (?, ?, ?, ?, ?, ?, ?, ?)", row)

        self._run(write, write=True)

    def clear_label(self, session_id: str, rater: str, pass_: int, field: str, ref: str) -> None:
        def write(tx: _Transaction) -> None:
            tx.touch(session_id)
            tx.execute(
                "DELETE FROM labels WHERE session_id = ? AND rater = ? AND field = ? AND ref = ?",
                (session_id, rater, field, ref),
            )
            tx.execute(
                "INSERT INTO label_history VALUES (?, ?, ?, ?, ?, NULL, NULL, ?)",
                (session_id, rater, pass_, field, ref, self._stamp()),
            )

        self._run(write, write=True)

    def labels(self, session_id: str, rater: str, pass_: int | None = None) -> dict:
        """One rater's labels on a session, by (field, ref)."""
        query = "SELECT * FROM labels WHERE session_id = ? AND rater = ?"
        params: tuple = (session_id, rater)
        if pass_ is not None:
            query += " AND pass = ?"
            params += (pass_,)
        rows = self._run(lambda tx: tx.all(query, params))
        return {(row[3], row[4]): _label(row) for row in rows}

    def has_pass_labels(self, session_id: str, pass_: int) -> bool:
        """Whether any rater has a label from this pass on the session."""
        query = "SELECT 1 FROM labels WHERE session_id = ? AND pass = ? LIMIT 1"
        return self._run(lambda tx: tx.one(query, (session_id, pass_))) is not None

    def has_labels(self, session_id: str, rater: str) -> bool:
        query = "SELECT 1 FROM labels WHERE session_id = ? AND rater = ? LIMIT 1"
        return self._run(lambda tx: tx.one(query, (session_id, rater))) is not None

    # Passes

    def finish(self, session_id: str, rater: str, pass_: int, *, again: bool = False) -> None:
        """Record a finished pass, once: finishing it `again` (a rater asked questions again
        after finishing, labeling.asked_again) moves the time to now. It changes which claims
        count as active, so it takes the session's guard like a claim."""

        def write(tx: _Transaction) -> None:
            tx.touch(session_id)
            (tx.put if again else tx.add_missing)(
                "passes",
                {"session_id": session_id, "rater": rater, "pass": pass_},
                {"finished_at": self._stamp()},
            )

        self._run(write, write=True)

    def finished(self, session_id: str, rater: str, pass_: int) -> bool:
        return rater in self.finished_raters(session_id, pass_)

    def finished_raters(self, session_id: str, pass_: int) -> list[str]:
        """Raters who finished a pass on a session, first to finish first."""
        query = (
            "SELECT rater FROM passes WHERE session_id = ? AND pass = ? ORDER BY finished_at, rater"
        )
        return [row[0] for row in self._run(lambda tx: tx.all(query, (session_id, pass_)))]

    def finish_times(self, session_id: str, pass_: int) -> dict[str, datetime]:
        """When each rater finished a pass on a session."""
        query = "SELECT rater, finished_at FROM passes WHERE session_id = ? AND pass = ?"
        rows = self._run(lambda tx: tx.all(query, (session_id, pass_)))
        return {row[0]: datetime.fromisoformat(row[1]) for row in rows}

    def finished_after(self, session_id: str, pass_: int, when: datetime) -> list[str]:
        """Raters who finished a pass on a session after `when`, first to finish first."""
        query = (
            "SELECT rater FROM passes WHERE session_id = ? AND pass = ? AND finished_at > ? "
            "ORDER BY finished_at, rater"
        )
        params = (session_id, pass_, self._stamp(when))
        return [row[0] for row in self._run(lambda tx: tx.all(query, params))]

    # Claims

    def claim_first(
        self,
        session_ids: Iterable[str],
        rater: str,
        *,
        limit: int,
        window: timedelta,
        available: Callable[[str], bool],
    ) -> str | None:
        """Claim the first session the rater has never claimed or labeled and that has fewer
        than `limit` active claims (see claim_deadline), in one transaction that takes the
        claimed session's guard: if another claim on it commits first, this one is retried and
        counts it. Once a session's pass 2 is open, the claim is for pass 2 only. Returns it,
        or None."""
        session_ids = list(session_ids)

        def claim(tx: _Transaction) -> str | None:
            now = self.now()
            for session_id in session_ids:
                if not available(session_id):
                    continue
                mine = (session_id, rater)
                if tx.one("SELECT 1 FROM claims WHERE session_id = ? AND rater = ?", mine) or (
                    tx.one("SELECT 1 FROM labels WHERE session_id = ? AND rater = ? LIMIT 1", mine)
                ):
                    continue
                finished = _finished(tx, session_id)
                opened = _opened(tx, session_id)
                rows = tx.all(
                    f"SELECT {CLAIM_COLUMNS} FROM claims WHERE session_id = ?", (session_id,)
                )
                active = sum(
                    claim_is_active(_claim(row), finished, opened, now, window) for row in rows
                )
                if active >= limit:
                    continue
                if self._after_count is not None:
                    self._after_count()
                tx.touch(session_id)
                tx.execute(
                    "INSERT INTO claims VALUES (?, ?, ?, 0, ?)",
                    (session_id, rater, self._stamp(), int(opened is not None)),
                )
                return session_id
            return None

        return self._run(claim, write=True)

    _after_count: Callable[[], None] | None = None  # the database check pauses here

    def claim_calibration(self, session_id: str, rater: str) -> None:
        """Take a calibration session, which every rater labels on their own: the rater's own
        claim, unless they have one. It can be taken at any time, also once its boundaries are
        agreed, so every rater can label it whenever they get to it. The claim takes the
        session's guard, like every write of a session's claims. It has no deadline
        (claim_deadline)."""

        def claim(tx: _Transaction) -> None:
            if tx.one(
                "SELECT 1 FROM claims WHERE session_id = ? AND rater = ?", (session_id, rater)
            ):
                return
            tx.touch(session_id)
            tx.execute(
                "INSERT INTO claims VALUES (?, ?, ?, 1, 0)", (session_id, rater, self._stamp())
            )

        self._run(claim, write=True)

    def claims(self, session_id: str | None = None, rater: str | None = None) -> list[Claim]:
        query, params = f"SELECT {CLAIM_COLUMNS} FROM claims WHERE 1 = 1", ()
        if session_id is not None:
            query, params = query + " AND session_id = ?", (*params, session_id)
        if rater is not None:
            query, params = query + " AND rater = ?", (*params, rater)
        rows = self._run(lambda tx: tx.all(query + " ORDER BY claimed_at, rater", params))
        return [_claim(row) for row in rows]

    def finished_passes(self, session_id: str) -> set[tuple[str, int]]:
        """(rater, pass) for every pass finished on the session."""
        return self._run(lambda tx: _finished(tx, session_id))

    # Pass 2 opening

    def open_pass2(self, session_id: str) -> None:
        """Record when the session's pass 2 opened (its boundaries were agreed); once only.
        It starts pass 2's week for the claims, so it takes the session's guard too."""

        def write(tx: _Transaction) -> None:
            tx.touch(session_id)
            tx.add_missing("pass2_open", {"session_id": session_id}, {"opened_at": self._stamp()})

        self._run(write, write=True)

    def pass2_opened_at(self, session_id: str) -> datetime | None:
        return self._run(lambda tx: _opened(tx, session_id))

    # Gold

    def set_gold(
        self, session_id: str, field: str, ref: str, value: Any, reason: str, decided_by: str
    ) -> None:
        def write(tx: _Transaction) -> None:
            tx.touch(session_id)
            tx.put(
                "gold",
                {"session_id": session_id, "field": field, "ref": ref},
                {
                    "value": json.dumps(value, sort_keys=True),
                    "reason": reason,
                    "decided_by": decided_by,
                    "decided_at": self._stamp(),
                },
            )

        self._run(write, write=True)

    def delete_gold(self, session_id: str, field: str, ref: str) -> None:
        def write(tx: _Transaction) -> None:
            tx.touch(session_id)
            tx.execute(
                "DELETE FROM gold WHERE session_id = ? AND field = ? AND ref = ?",
                (session_id, field, ref),
            )

        self._run(write, write=True)

    def gold(self, session_id: str) -> dict[tuple[str, str], Gold]:
        rows = self._run(
            lambda tx: tx.all("SELECT * FROM gold WHERE session_id = ?", (session_id,))
        )
        return {
            (row[1], row[2]): Gold(
                row[1], row[2], json.loads(row[3]), row[4], row[5], datetime.fromisoformat(row[6])
            )
            for row in rows
        }

    # Notes

    def set_note(self, session_id: str, rater: str, ref: str, text: str) -> None:
        """A rater's note on a message; an empty text removes it."""
        key = {"session_id": session_id, "rater": rater, "ref": ref}

        def write(tx: _Transaction) -> None:
            tx.touch(session_id)
            if not text.strip():
                tx.execute(
                    "DELETE FROM notes WHERE session_id = ? AND rater = ? AND ref = ?",
                    (session_id, rater, ref),
                )
                return
            tx.put("notes", key, {"text": text.strip(), "noted_at": self._stamp()})

        self._run(write, write=True)

    def notes(self, session_id: str, rater: str | None = None) -> list[Note]:
        """A session's notes, one rater's or everyone's, in message order of writing."""
        query = "SELECT * FROM notes WHERE session_id = ?"
        params: tuple = (session_id,)
        if rater is not None:
            query += " AND rater = ?"
            params += (rater,)
        return [
            _note(row) for row in self._run(lambda tx: tx.all(query + " ORDER BY noted_at", params))
        ]

    # Everything, for the export

    def all_notes(self) -> list[Note]:
        query = "SELECT * FROM notes ORDER BY session_id, rater, noted_at"
        return [_note(row) for row in self._run(lambda tx: tx.all(query))]

    def all_labels(self) -> list[Label]:
        query = "SELECT * FROM labels ORDER BY session_id, rater, pass, field, ref"
        return [_label(row) for row in self._run(lambda tx: tx.all(query))]

    def all_finished(self) -> set[tuple[str, str, int]]:
        """(session_id, rater, pass) for every finished pass."""
        rows = self._run(lambda tx: tx.all("SELECT session_id, rater, pass FROM passes"))
        return {(row[0], row[1], row[2]) for row in rows}

    def sessions(self) -> list[str]:
        """Every session with a claim."""
        query = "SELECT DISTINCT session_id FROM claims ORDER BY 1"
        return [row[0] for row in self._run(lambda tx: tx.all(query))]


class _Transaction:
    """One transaction's connection, for the store's methods."""

    def __init__(self, store: LabelStore, db):
        self.store, self.db = store, db
        self.touched: set[str] = set()

    def execute(self, statement: str, params: tuple = ()):
        return self.db.execute(self.store.engine.sql(statement), params)

    def one(self, statement: str, params: tuple = ()):
        return self.execute(statement, params).fetchone()

    def all(self, statement: str, params: tuple = ()) -> list:
        return self.execute(statement, params).fetchall()

    def touch(self, session_id: str) -> None:
        """Write the session's guard row, once per transaction (see the module docstring)."""
        if not self.store.guard or session_id in self.touched:
            return
        bumped = self.execute(
            "UPDATE session_guard SET version = version + 1 WHERE session_id = ?", (session_id,)
        )
        if bumped.rowcount == 0:
            self.execute("INSERT INTO session_guard VALUES (?, 1)", (session_id,))
        self.touched.add(session_id)

    def put(self, table: str, key: dict, values: dict) -> None:
        """Insert the row, or update it if its key is there: an upsert without ON CONFLICT
        ... DO UPDATE, which the guard makes safe (no other writer of the session can commit
        in between)."""
        where = " AND ".join(f"{column} = ?" for column in key)
        sets = ", ".join(f"{column} = ?" for column in values)
        updated = self.execute(
            f"UPDATE {table} SET {sets} WHERE {where}", (*values.values(), *key.values())
        )
        if updated.rowcount == 0:
            self.add(table, {**key, **values})

    def add_missing(self, table: str, key: dict, values: dict) -> None:
        """Insert the row unless its key is there (INSERT OR IGNORE, portably)."""
        where = " AND ".join(f"{column} = ?" for column in key)
        if self.one(f"SELECT 1 FROM {table} WHERE {where}", tuple(key.values())) is None:
            self.add(table, {**key, **values})

    def add(self, table: str, row: dict) -> None:
        columns = ", ".join(row)
        marks = ", ".join("?" for _ in row)
        self.execute(f"INSERT INTO {table} ({columns}) VALUES ({marks})", tuple(row.values()))


_CURRENT: ContextVar[_Transaction | None] = ContextVar("label_transaction", default=None)


def _rolled_back(engine, db) -> bool:
    """Roll back after an error; False if the connection can't (it's broken: don't reuse it)."""
    try:
        engine.rollback(db)
        return True
    except Exception:
        return False


def _migrate(db) -> None:
    """Bring an older SQLite label file up to date."""
    columns = {row[1] for row in db.execute("PRAGMA table_info(claims)")}
    if "pass2_only" not in columns:  # a label file from before pass 2 releases
        db.execute("ALTER TABLE claims ADD COLUMN pass2_only INTEGER NOT NULL DEFAULT 0")


def claim_deadline(
    claim: Claim,
    finished: set[tuple[str, int]],
    pass2_opened_at: datetime | None,
    window: timedelta,
) -> datetime | None:
    """When the claim is released unless its rater finishes the pass they're on, or None while
    nothing is counting against them. They have `window` for each pass: for pass 1 from the
    claim, for pass 2 from when it opened (from the claim, for a pass-2-only replacement).
    Waiting for the other raters, or for the boundaries to be agreed, doesn't count. A
    calibration session has no place to free and waits for no one, so a claim on it has no
    deadline: every rater labels it whenever they get to it."""
    if claim.calibration:
        return None
    if claim.pass2_only:
        return None if (claim.rater, 2) in finished else claim.claimed_at + window
    if (claim.rater, 1) not in finished:
        return claim.claimed_at + window
    if pass2_opened_at is None or (claim.rater, 2) in finished:
        return None
    return pass2_opened_at + window


def claim_is_active(
    claim: Claim,
    finished: set[tuple[str, int]],
    pass2_opened_at: datetime | None,
    now: datetime,
    window: timedelta,
) -> bool:
    deadline = claim_deadline(claim, finished, pass2_opened_at, window)
    return deadline is None or now < deadline


def _claim(row) -> Claim:
    return Claim(row[0], row[1], datetime.fromisoformat(row[2]), bool(row[3]), bool(row[4]))


def _finished(tx: _Transaction, session_id: str) -> set[tuple[str, int]]:
    rows = tx.all("SELECT rater, pass FROM passes WHERE session_id = ?", (session_id,))
    return {(row[0], row[1]) for row in rows}


def _opened(tx: _Transaction, session_id: str) -> datetime | None:
    row = tx.one("SELECT opened_at FROM pass2_open WHERE session_id = ?", (session_id,))
    return datetime.fromisoformat(row[0]) if row else None


def _dump(value: Any) -> str | None:
    return None if value is None else json.dumps(value, sort_keys=True)


def _note(row) -> Note:
    return Note(row[0], row[1], row[2], row[3], datetime.fromisoformat(row[4]))


def _label(row) -> Label:
    return Label(
        session_id=row[0],
        rater=row[1],
        pass_=row[2],
        field=row[3],
        ref=row[4],
        value=json.loads(row[5]),
        proposed=None if row[6] is None else json.loads(row[6]),
        labeled_at=datetime.fromisoformat(row[7]),
    )
