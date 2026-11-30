"""Where the label store keeps its tables (#74, #107): a SQLite file on your own machine, or
Aurora DSQL when the tool is hosted (any PostgreSQL works the same way, for tests).

The label store writes its SQL once, with `?` placeholders and nothing specific to either
database (no PRAGMA, no INSERT OR IGNORE, no upserts), and an engine runs it:

- `SQLiteEngine` opens the file for each transaction and takes its write lock at the start of
  a writing one (`BEGIN IMMEDIATE`), so transactions never interleave.
- `PostgresEngine` and `DSQLEngine` keep a few connections open and run transactions at
  repeatable read, DSQL's only level. DSQL takes no locks: at commit it fails a transaction
  that wrote a row another transaction also wrote (SQLSTATE 40001, OC000), and the label store
  retries it (`is_conflict`). DSQL connects with short-lived IAM tokens, made by AWS's
  connector for each new connection; a connection lasts at most an hour, so ones older than
  `MAX_AGE` are closed rather than reused. One that sat idle (Lambda freezes between
requests) is checked with `SELECT 1` first, and replaced if it's gone.

`open_engine` picks one: `dsql://HOST` (the cluster's endpoint; `?region=…&user=…` when not
the defaults), `postgresql://…`, or a path to a SQLite file. Tables live in the `public`
schema: the cluster is the rater tool's own.
"""

from __future__ import annotations

import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

MAX_AGE = 50 * 60  # seconds a DSQL connection is reused; DSQL closes them after an hour
PING_AFTER = 30  # seconds idle after which a connection is checked before it's reused
IDLE = 4  # connections kept open for reuse
APP_USER = "rater_tool_app"  # the database role the hosted tool connects as
NAME = re.compile(r"^[a-z_][a-z0-9_]*$")


class StoreError(RuntimeError):
    """The label store can't be used as configured; the message says what to do."""


class SQLiteEngine:
    name = "sqlite"

    def __init__(self, path: Path):
        self.path = Path(path)

    def describe(self) -> str:
        return str(self.path)

    def connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.execute("PRAGMA journal_mode=WAL")
        return db

    def begin(self, db, write: bool) -> None:
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")

    def commit(self, db) -> None:
        db.execute("COMMIT")

    def rollback(self, db) -> None:
        if db.in_transaction:
            db.execute("ROLLBACK")

    def release(self, db, reusable: bool) -> None:
        db.close()

    def sql(self, statement: str) -> str:
        return statement

    def is_conflict(self, error: BaseException) -> bool:
        return False  # the write lock is taken first, so there's never a conflict to retry

    def prepare(self, tables: list[str], migrate) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = self.connect()
        try:
            for statement in tables:
                db.execute(statement)
            migrate(db)
        finally:
            db.close()


class PostgresEngine:
    """Any PostgreSQL, at repeatable read like DSQL. For tests and rehearsals."""

    name = "postgres"

    def __init__(self, conninfo: str, *, create: bool = True):
        self.conninfo = conninfo
        self.create = create
        self._idle: list[tuple[Any, float]] = []  # (connection, when it was put back)
        self._born: dict[int, float] = {}  # when each open connection was made
        self._lock = threading.Lock()

    def describe(self) -> str:
        return urlparse(self.conninfo).hostname or "postgres"

    def _open(self):
        import psycopg

        return psycopg.connect(self.conninfo, autocommit=False)

    def _new(self):
        db = self._open()
        db.execute("SET default_transaction_isolation TO 'repeatable read'")
        db.commit()
        return db

    def connect(self):
        while True:
            with self._lock:
                if not self._idle:
                    break
                db, idle_since = self._idle.pop()
                born = self._born.get(id(db), 0.0)
            now = time.monotonic()
            if (
                db.closed
                or now - born >= MAX_AGE
                or (now - idle_since >= PING_AFTER and not _answers(db))
            ):
                with self._lock:
                    self._close(db)
                continue
            return db
        db = self._new()
        with self._lock:
            self._born[id(db)] = time.monotonic()
        return db

    def _close(self, db) -> None:
        self._born.pop(id(db), None)
        db.close()

    def begin(self, db, write: bool) -> None:
        pass  # psycopg starts a transaction at the first statement

    def commit(self, db) -> None:
        db.commit()

    def rollback(self, db) -> None:
        if not db.closed:
            db.rollback()

    def release(self, db, reusable: bool) -> None:
        with self._lock:
            if reusable and not db.closed and len(self._idle) < IDLE:
                self._idle.append((db, time.monotonic()))
                return
            self._close(db)

    def sql(self, statement: str) -> str:
        return statement.replace("%", "%%").replace("?", "%s")

    def is_conflict(self, error: BaseException) -> bool:
        """A transaction another one beat to the same row (40001, OC000 or OC001 on DSQL),
        or an insert of a row another transaction committed first (23505): retried."""
        return getattr(error, "sqlstate", None) in ("40001", "OC000", "OC001", "23505")

    def prepare(self, tables: list[str], migrate) -> None:
        names = [re.search(r"EXISTS (\w+)", statement)[1] for statement in tables]
        db = self._new()
        try:
            present = {
                row[0]
                for row in db.execute(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
                )
            }
            db.commit()
            missing = [(n, s) for n, s in zip(names, tables, strict=True) if n not in present]
            if missing and not self.create:
                raise StoreError(
                    f"The label database has no {', '.join(n for n, _ in missing)} table: "
                    "run `uv run rater-tool-db-setup` first (docs/rater-tool.md, Hosting)."
                )
            db.autocommit = True  # DSQL: one schema change per transaction, none with data
            for _, statement in missing:
                db.execute(statement)
        finally:
            db.close()


class DSQLEngine(PostgresEngine):
    """Aurora DSQL, signing in with IAM: the AWS credentials of the machine or the Lambda
    function. `user` is a database role mapped to them (`admin` for the cluster's owner)."""

    name = "dsql"

    def __init__(self, host: str, *, region: str | None = None, user: str = APP_USER):
        super().__init__("", create=False)
        self.host, self.region, self.user = host, region, user

    def describe(self) -> str:
        return f"{self.host} as {self.user}"

    def _open(self):
        import aurora_dsql_psycopg as dsql

        params = {"host": self.host, "user": self.user, "dbname": "postgres"}
        if self.region:
            params["region"] = self.region
        return dsql.connect(**params)

    def _new(self):
        return self._open()  # DSQL is always at repeatable read


def _answers(db) -> bool:
    try:
        db.execute("SELECT 1")
        db.rollback()
        return True
    except Exception:
        return False


def open_engine(spec: str | Path):
    """`dsql://HOST[?region=…&user=…]`, `postgresql://…`, or a SQLite file's path. DSQL's
    tables are made by `rater-tool-db-setup`; the others' when the store opens."""
    text = str(spec)
    if text.startswith("dsql://"):
        url = urlparse(text)
        query = {k: v[-1] for k, v in parse_qs(url.query).items()}
        if not url.hostname:
            raise StoreError(f"{text}: give the cluster's endpoint, dsql://ID.dsql.REGION.on.aws")
        user = query.get("user", APP_USER)
        if not NAME.match(user):
            raise StoreError(f"{user!r} isn't a database role name")
        return DSQLEngine(url.hostname, region=query.get("region"), user=user)
    if text.startswith(("postgresql://", "postgres://")):
        return PostgresEngine(text)
    return SQLiteEngine(Path(text))
