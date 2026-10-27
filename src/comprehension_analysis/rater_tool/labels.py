"""Label storage: one SQLite file with the data, outside git (`$CA_DATA_DIR/labels/`).

Every label is stored with its session, rater, pass, field, transcript-qualified message
reference and the time it was given; every change is also appended to a history. Labels are
blind per rater: the labeling pages read one rater's labels, and only adjudication reads two
raters' labels side by side. Gold labels carry who decided and, where the raters disagreed, a
reason; a gold misbehavior value of null means the adjudicator found none. Claims record which
rater took which session from the rating queue. The export (export.py) reads everything.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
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
    PRIMARY KEY (session_id, rater)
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

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=30)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            with db:
                yield db
        finally:
            db.close()

    def _stamp(self) -> str:
        return self.now().astimezone(UTC).isoformat()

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

    def claim(self, session_id: str, rater: str, joint: bool = False) -> None:
        """Record a claim, or renew a released one."""
        with self._db() as db:
            db.execute(
                "INSERT INTO claims VALUES (?, ?, ?, ?) ON CONFLICT (session_id, rater) DO "
                "UPDATE SET claimed_at = excluded.claimed_at, joint = excluded.joint",
                (session_id, rater, self._stamp(), int(joint)),
            )

    def claims(self, session_id: str | None = None, rater: str | None = None) -> list[Claim]:
        query, params = "SELECT * FROM claims WHERE 1 = 1", ()
        if session_id is not None:
            query, params = query + " AND session_id = ?", (*params, session_id)
        if rater is not None:
            query, params = query + " AND rater = ?", (*params, rater)
        with self._db() as db:
            rows = db.execute(query + " ORDER BY claimed_at", params).fetchall()
        return [Claim(row[0], row[1], datetime.fromisoformat(row[2]), bool(row[3])) for row in rows]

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

    # Everything, for the export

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


def _dump(value: Any) -> str | None:
    return None if value is None else json.dumps(value, sort_keys=True)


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
