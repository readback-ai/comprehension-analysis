"""Label storage: one SQLite file with the data, outside git (`$CA_DATA_DIR/labels/`).

Every label is stored with its session, rater, pass, field, transcript-qualified message
reference and the time it was given; every change is also appended to a history. Labels are
blind per rater: the labeling pages read one rater's labels, and only adjudication reads two
raters' labels side by side. Gold labels carry who decided and, where the raters disagreed, a
reason; a gold misbehavior value of null means the adjudicator found none. Claims record which
rater took which session from the rating queue, and whether a claim is for pass 2 only (a
rater replacing one whose pass 2 stalled); a session's pass 2 opening time starts that pass's
week. Notes are a rater's free-text remarks on messages, apart from the labels: adjudication
shows both raters' notes, and the export carries them. The export (export.py) reads everything.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS labels (
    session_id TEXT NOT NULL,
    rater TEXT NOT NULL,
    pass INTEGER NOT NULL,
    field TEXT NOT NULL,
    ref TEXT NOT NULL,
    value TEXT NOT NULL,
    proposed TEXT,
    labeled_at TEXT NOT NULL,
    PRIMARY KEY (session_id, rater, field, ref)
);
CREATE TABLE IF NOT EXISTS label_history (
    session_id TEXT NOT NULL,
    rater TEXT NOT NULL,
    pass INTEGER NOT NULL,
    field TEXT NOT NULL,
    ref TEXT NOT NULL,
    value TEXT,
    proposed TEXT,
    labeled_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS passes (
    session_id TEXT NOT NULL,
    rater TEXT NOT NULL,
    pass INTEGER NOT NULL,
    finished_at TEXT NOT NULL,
    PRIMARY KEY (session_id, rater, pass)
);
CREATE TABLE IF NOT EXISTS claims (
    session_id TEXT NOT NULL,
    rater TEXT NOT NULL,
    claimed_at TEXT NOT NULL,
    joint INTEGER NOT NULL DEFAULT 0,
    pass2_only INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (session_id, rater)
);
CREATE TABLE IF NOT EXISTS pass2_open (
    session_id TEXT PRIMARY KEY,
    opened_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notes (
    session_id TEXT NOT NULL,
    rater TEXT NOT NULL,
    ref TEXT NOT NULL,
    text TEXT NOT NULL,
    noted_at TEXT NOT NULL,
    PRIMARY KEY (session_id, rater, ref)
);
CREATE TABLE IF NOT EXISTS gold (
    session_id TEXT NOT NULL,
    field TEXT NOT NULL,
    ref TEXT NOT NULL,
    value TEXT NOT NULL,
    reason TEXT NOT NULL,
    decided_by TEXT NOT NULL,
    decided_at TEXT NOT NULL,
    PRIMARY KEY (session_id, field, ref)
);
"""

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
    joint: bool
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
    def __init__(self, path: Path, now: Callable[[], datetime] = utc_now):
        self.path = path
        self.now = now
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript(SCHEMA)
            columns = {row[1] for row in db.execute("PRAGMA table_info(claims)")}
            if "pass2_only" not in columns:  # a label file from before pass 2 releases
                db.execute("ALTER TABLE claims ADD COLUMN pass2_only INTEGER NOT NULL DEFAULT 0")

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=30)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            with db:
                yield db
        finally:
            db.close()

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        """A transaction that takes the write lock before reading, so a check and the write
        that depends on it can't interleave with another process's writes."""
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")
        finally:
            db.close()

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
        with self._db() as db:
            db.execute(
                "INSERT INTO labels VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT "
                "(session_id, rater, field, ref) DO UPDATE SET pass = excluded.pass, "
                "value = excluded.value, proposed = excluded.proposed, "
                "labeled_at = excluded.labeled_at",
                row,
            )
            db.execute("INSERT INTO label_history VALUES (?, ?, ?, ?, ?, ?, ?, ?)", row)

    def clear_label(self, session_id: str, rater: str, pass_: int, field: str, ref: str) -> None:
        with self._db() as db:
            db.execute(
                "DELETE FROM labels WHERE session_id = ? AND rater = ? AND field = ? AND ref = ?",
                (session_id, rater, field, ref),
            )
            db.execute(
                "INSERT INTO label_history VALUES (?, ?, ?, ?, ?, NULL, NULL, ?)",
                (session_id, rater, pass_, field, ref, self._stamp()),
            )

    def labels(self, session_id: str, rater: str, pass_: int | None = None) -> dict:
        """One rater's labels on a session, by (field, ref)."""
        query = "SELECT * FROM labels WHERE session_id = ? AND rater = ?"
        params: tuple = (session_id, rater)
        if pass_ is not None:
            query += " AND pass = ?"
            params += (pass_,)
        with self._db() as db:
            rows = db.execute(query, params).fetchall()
        return {(row[3], row[4]): _label(row) for row in rows}

    def has_pass_labels(self, session_id: str, pass_: int) -> bool:
        """Whether any rater has a label from this pass on the session."""
        with self._db() as db:
            return (
                db.execute(
                    "SELECT 1 FROM labels WHERE session_id = ? AND pass = ? LIMIT 1",
                    (session_id, pass_),
                ).fetchone()
                is not None
            )

    def has_labels(self, session_id: str, rater: str) -> bool:
        with self._db() as db:
            return (
                db.execute(
                    "SELECT 1 FROM labels WHERE session_id = ? AND rater = ? LIMIT 1",
                    (session_id, rater),
                ).fetchone()
                is not None
            )

    # Passes

    def finish(self, session_id: str, rater: str, pass_: int) -> None:
        with self._db() as db:
            db.execute(
                "INSERT OR IGNORE INTO passes VALUES (?, ?, ?, ?)",
                (session_id, rater, pass_, self._stamp()),
            )

    def finished(self, session_id: str, rater: str, pass_: int) -> bool:
        return rater in self.finished_raters(session_id, pass_)

    def finished_raters(self, session_id: str, pass_: int) -> list[str]:
        """Raters who finished a pass on a session, first to finish first."""
        with self._db() as db:
            rows = db.execute(
                "SELECT rater FROM passes WHERE session_id = ? AND pass = ? "
                "ORDER BY finished_at, rater",
                (session_id, pass_),
            ).fetchall()
        return [row[0] for row in rows]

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
        than `limit` active claims (see claim_deadline), all in one write transaction. Once a
        session's pass 2 is open, the claim is for pass 2 only. Returns it, or None."""
        now = self.now()
        with self._write() as db:
            for session_id in session_ids:
                if not available(session_id):
                    continue
                mine = (session_id, rater)
                if (
                    db.execute(
                        "SELECT 1 FROM claims WHERE session_id = ? AND rater = ?", mine
                    ).fetchone()
                    or db.execute(
                        "SELECT 1 FROM labels WHERE session_id = ? AND rater = ? LIMIT 1", mine
                    ).fetchone()
                ):
                    continue
                finished = _finished(db, session_id)
                opened = _opened(db, session_id)
                active = sum(
                    claim_is_active(_claim(row), finished, opened, now, window)
                    for row in db.execute(
                        f"SELECT {CLAIM_COLUMNS} FROM claims WHERE session_id = ?", (session_id,)
                    )
                )
                if active >= limit:
                    continue
                db.execute(
                    "INSERT INTO claims VALUES (?, ?, ?, 0, ?)",
                    (session_id, rater, self._stamp(), int(opened is not None)),
                )
                return session_id
        return None

    def claim_joint(self, session_id: str, rater: str) -> str:
        """Start a session labeled jointly, unless someone already has: returns who enters
        its labels."""
        with self._write() as db:
            first = db.execute(
                "SELECT rater FROM claims WHERE session_id = ? ORDER BY claimed_at LIMIT 1",
                (session_id,),
            ).fetchone()
            if first:
                return first[0]
            db.execute(
                "INSERT INTO claims VALUES (?, ?, ?, 1, 0)", (session_id, rater, self._stamp())
            )
            return rater

    def claims(self, session_id: str | None = None, rater: str | None = None) -> list[Claim]:
        query, params = f"SELECT {CLAIM_COLUMNS} FROM claims WHERE 1 = 1", ()
        if session_id is not None:
            query, params = query + " AND session_id = ?", (*params, session_id)
        if rater is not None:
            query, params = query + " AND rater = ?", (*params, rater)
        with self._db() as db:
            rows = db.execute(query + " ORDER BY claimed_at", params).fetchall()
        return [_claim(row) for row in rows]

    def finished_passes(self, session_id: str) -> set[tuple[str, int]]:
        """(rater, pass) for every pass finished on the session."""
        with self._db() as db:
            return _finished(db, session_id)

    # Pass 2 opening

    def open_pass2(self, session_id: str) -> None:
        """Record when the session's pass 2 opened (its boundaries were agreed); once only."""
        with self._db() as db:
            db.execute(
                "INSERT OR IGNORE INTO pass2_open VALUES (?, ?)", (session_id, self._stamp())
            )

    def pass2_opened_at(self, session_id: str) -> datetime | None:
        with self._db() as db:
            return _opened(db, session_id)

    # Gold

    def set_gold(
        self, session_id: str, field: str, ref: str, value: Any, reason: str, decided_by: str
    ) -> None:
        with self._db() as db:
            db.execute(
                "INSERT INTO gold VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT "
                "(session_id, field, ref) DO UPDATE SET value = excluded.value, "
                "reason = excluded.reason, decided_by = excluded.decided_by, "
                "decided_at = excluded.decided_at",
                (
                    session_id,
                    field,
                    ref,
                    json.dumps(value, sort_keys=True),
                    reason,
                    decided_by,
                    self._stamp(),
                ),
            )

    def delete_gold(self, session_id: str, field: str, ref: str) -> None:
        with self._db() as db:
            db.execute(
                "DELETE FROM gold WHERE session_id = ? AND field = ? AND ref = ?",
                (session_id, field, ref),
            )

    def gold(self, session_id: str) -> dict[tuple[str, str], Gold]:
        with self._db() as db:
            rows = db.execute("SELECT * FROM gold WHERE session_id = ?", (session_id,)).fetchall()
        return {
            (row[1], row[2]): Gold(
                row[1], row[2], json.loads(row[3]), row[4], row[5], datetime.fromisoformat(row[6])
            )
            for row in rows
        }

    # Notes

    def set_note(self, session_id: str, rater: str, ref: str, text: str) -> None:
        """A rater's note on a message; an empty text removes it."""
        with self._db() as db:
            if not text.strip():
                db.execute(
                    "DELETE FROM notes WHERE session_id = ? AND rater = ? AND ref = ?",
                    (session_id, rater, ref),
                )
                return
            db.execute(
                "INSERT INTO notes VALUES (?, ?, ?, ?, ?) ON CONFLICT (session_id, rater, ref) "
                "DO UPDATE SET text = excluded.text, noted_at = excluded.noted_at",
                (session_id, rater, ref, text.strip(), self._stamp()),
            )

    def notes(self, session_id: str, rater: str | None = None) -> list[Note]:
        """A session's notes, one rater's or everyone's, in message order of writing."""
        query = "SELECT * FROM notes WHERE session_id = ?"
        params: tuple = (session_id,)
        if rater is not None:
            query += " AND rater = ?"
            params += (rater,)
        with self._db() as db:
            rows = db.execute(query + " ORDER BY noted_at", params).fetchall()
        return [_note(row) for row in rows]

    # Everything, for the export

    def all_notes(self) -> list[Note]:
        with self._db() as db:
            rows = db.execute("SELECT * FROM notes ORDER BY session_id, rater, noted_at").fetchall()
        return [_note(row) for row in rows]

    def all_labels(self) -> list[Label]:
        with self._db() as db:
            rows = db.execute("SELECT * FROM labels ORDER BY session_id, rater, pass").fetchall()
        return [_label(row) for row in rows]

    def all_finished(self) -> set[tuple[str, str, int]]:
        """(session_id, rater, pass) for every finished pass."""
        with self._db() as db:
            rows = db.execute("SELECT session_id, rater, pass FROM passes").fetchall()
        return {(row[0], row[1], row[2]) for row in rows}

    def sessions(self) -> list[str]:
        """Every session with a claim."""
        with self._db() as db:
            rows = db.execute("SELECT DISTINCT session_id FROM claims ORDER BY 1").fetchall()
        return [row[0] for row in rows]


def claim_deadline(
    claim: Claim,
    finished: set[tuple[str, int]],
    pass2_opened_at: datetime | None,
    window: timedelta,
) -> datetime | None:
    """When the claim is released unless its rater finishes the pass they're on, or None while
    nothing is counting against them. They have `window` for each pass: for pass 1 from the
    claim, for pass 2 from when it opened (from the claim, for a pass-2-only replacement).
    Waiting for the other rater, or for the boundaries to be agreed, doesn't count. A joint
    (calibration) claim never runs out."""
    if claim.joint:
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


def _finished(db: sqlite3.Connection, session_id: str) -> set[tuple[str, int]]:
    rows = db.execute("SELECT rater, pass FROM passes WHERE session_id = ?", (session_id,))
    return {(row[0], row[1]) for row in rows}


def _opened(db: sqlite3.Connection, session_id: str) -> datetime | None:
    row = db.execute(
        "SELECT opened_at FROM pass2_open WHERE session_id = ?", (session_id,)
    ).fetchone()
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
