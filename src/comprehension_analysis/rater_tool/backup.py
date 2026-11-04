"""Backups of the label database (#74), made with SQLite's backup API, never by copying the
live file (a copy taken mid-write, or without its WAL, can be damaged or stale).

`snapshot` copies the database page by page under SQLite's own locks, WAL included, while
the tool keeps running, then checks the copy (`check`: SQLite's integrity check, and every
table the tool uses). Backups go to a target: a private Hugging Face dataset (`HubTarget`;
it refuses a public one) or a folder (`FolderTarget`). Each backup is a new file,
`labels-<UTC time>.sqlite`, so none overwrites another.

`Backups.run_once` takes a snapshot and uploads it when the labels changed since the last
upload; `Backups.start` does that on a schedule in a background thread, and the hosted tool
runs it once more when it stops.

`restore` puts a backup in place of the database: it downloads and checks it first, and keeps
the database it replaces beside it (`labels.sqlite.replaced-<time>`, with its WAL). `uv run
rater-tool-restore` runs it; it takes the tool's writer lock, so it can't run while the tool
writes.
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from comprehension_analysis.rater_tool.labels import SCHEMA

log = logging.getLogger(__name__)

BACKUP_NAME = re.compile(r"^labels-\d{8}T\d{6}\d*Z\.sqlite$")
TABLES = tuple(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", SCHEMA))
HUB_FOLDER = "backups"
INTERVAL = 10 * 60  # seconds between scheduled backups


class BackupError(RuntimeError):
    pass


class Target(Protocol):
    def upload(self, local: Path, name: str) -> None: ...

    def names(self) -> list[str]: ...

    def download(self, name: str, dest: Path) -> None: ...


class FolderTarget:
    """Backups as files in a folder (a second disk, or a test's temporary folder)."""

    def __init__(self, folder: Path):
        self.folder = folder

    def upload(self, local: Path, name: str) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        partial = self.folder / f".{name}.partial"
        shutil.copyfile(local, partial)
        partial.replace(self.folder / name)

    def names(self) -> list[str]:
        if not self.folder.is_dir():
            return []
        return sorted(p.name for p in self.folder.iterdir() if BACKUP_NAME.match(p.name))

    def download(self, name: str, dest: Path) -> None:
        shutil.copyfile(self.folder / name, dest)


class HubTarget:
    """Backups in a private Hugging Face dataset, under `backups/`. `api` is a
    `huggingface_hub.HfApi` (made from `HF_TOKEN` when not given)."""

    def __init__(self, repo_id: str, api=None):
        if api is None:
            from huggingface_hub import HfApi

            api = HfApi()
        self.repo_id = repo_id
        self.api = api

    def check_private(self) -> None:
        info = self.api.repo_info(self.repo_id, repo_type="dataset")
        if not info.private:
            raise BackupError(
                f"The backup dataset {self.repo_id} is public. Labels must not be public: make "
                "it private before the tool backs up there."
            )

    def upload(self, local: Path, name: str) -> None:
        self.check_private()  # every time: someone may have made it public since
        self.api.upload_file(
            path_or_fileobj=str(local),
            path_in_repo=f"{HUB_FOLDER}/{name}",
            repo_id=self.repo_id,
            repo_type="dataset",
            commit_message=f"Label database backup {name}",
        )

    def names(self) -> list[str]:
        files = self.api.list_repo_files(self.repo_id, repo_type="dataset")
        prefix = f"{HUB_FOLDER}/"
        return sorted(
            f.removeprefix(prefix)
            for f in files
            if f.startswith(prefix) and BACKUP_NAME.match(f.removeprefix(prefix))
        )

    def download(self, name: str, dest: Path) -> None:
        with tempfile.TemporaryDirectory(dir=dest.parent) as scratch:
            got = self.api.hf_hub_download(
                self.repo_id, f"{HUB_FOLDER}/{name}", repo_type="dataset", local_dir=scratch
            )
            Path(got).replace(dest)


def snapshot(db_path: Path, dest: Path) -> None:
    """A consistent copy of the database at `dest`, made with SQLite's backup API, checked."""
    if not db_path.exists():
        raise BackupError(f"No label database at {db_path}")
    source = sqlite3.connect(db_path, timeout=30)
    target = sqlite3.connect(dest)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
    check(dest)


def check(path: Path) -> None:
    """Raise BackupError unless `path` is an undamaged label database."""
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
        query = "SELECT name FROM sqlite_master WHERE type = 'table'"
        tables = {row[0] for row in db.execute(query)}
    except sqlite3.DatabaseError as error:
        raise BackupError(f"{path.name} isn't a SQLite database: {error}") from None
    finally:
        db.close()
    if integrity != "ok":
        raise BackupError(f"{path.name} is damaged: {integrity}")
    missing = [table for table in TABLES if table not in tables]
    if missing:
        raise BackupError(f"{path.name} has no {', '.join(missing)} table: not a label database")


def digest(path: Path) -> str:
    """A hash of the database's contents (not its bytes, which can differ for the same data)."""
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        hashed = hashlib.sha256()
        for line in db.iterdump():
            hashed.update(line.encode() + b"\n")
        return hashed.hexdigest()
    finally:
        db.close()


def backup_name(when: datetime) -> str:
    return f"labels-{when.astimezone(UTC).strftime('%Y%m%dT%H%M%S%f')}Z.sqlite"


class Backups:
    """Scheduled backups of the database at `db_path` to `target`."""

    def __init__(
        self, db_path: Path, target: Target, now: Callable[[], datetime] = lambda: datetime.now(UTC)
    ):
        self.db_path = db_path
        self.target = target
        self.now = now
        self.last_digest: str | None = None
        self.last_upload: str | None = None
        self.last_error: str | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def run_once(self) -> str | None:
        """Back up now if the labels changed since the last upload. Returns the new backup's
        name, or None when nothing changed."""
        with self._lock, tempfile.TemporaryDirectory(dir=self.db_path.parent) as scratch:
            copy = Path(scratch) / "labels.sqlite"
            snapshot(self.db_path, copy)
            contents = digest(copy)
            if contents == self.last_digest:
                return None
            name = backup_name(self.now())
            self.target.upload(copy, name)
            self.last_digest, self.last_upload = contents, name
            return name

    def run_logged(self) -> None:
        try:
            name = self.run_once()
            self.last_error = None
            if name:
                log.info("Backed up the label database as %s", name)
        except Exception as error:  # keep serving; the next run tries again
            self.last_error = f"{type(error).__name__}: {error}"
            log.exception("Label database backup failed")

    def start(self, interval: float = INTERVAL) -> None:
        def loop() -> None:
            while not self._stop.wait(interval):
                self.run_logged()

        self._thread = threading.Thread(target=loop, name="label-backups", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop the schedule, then back up once more."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join()
        self.run_logged()


def restore(target: Target, dest: Path, name: str | None = None, now=None) -> str:
    """Put backup `name` (default: the latest) at `dest`, keeping any database already there
    beside it with its WAL. Returns the backup's name. Only call it while no copy of the tool
    writes to `dest` (the CLI holds the writer lock)."""
    names = target.names()
    if not names:
        raise BackupError("There are no backups to restore")
    name = name or names[-1]
    if name not in names:
        raise BackupError(f"No backup named {name}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as scratch:
        got = Path(scratch) / name
        target.download(name, got)
        check(got)
        if dest.exists():
            stamp = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")
            kept = f"{dest.name}.replaced-{stamp}"
            for suffix in ("", "-wal", "-shm"):
                live = dest.with_name(dest.name + suffix)
                if live.exists():
                    live.replace(dest.with_name(kept + suffix))
        got.replace(dest)
    return name


def target_from(repo: str | None, folder: Path | None) -> Target:
    if folder is not None:
        return FolderTarget(folder)
    if repo:
        target = HubTarget(repo)
        target.check_private()
        return target
    raise SystemExit("Say where the backups are: --repo OWNER/DATASET or --folder PATH")


def main() -> None:
    from comprehension_analysis.rater_tool.hosting import (
        LABELS_FILE_NAME,
        StorageError,
        writer_lock,
    )

    parser = argparse.ArgumentParser(description="Restore the label database from a backup.")
    parser.add_argument(
        "--repo",
        default=os.environ.get("CA_BACKUP_REPO"),
        help="the private Hugging Face dataset with the backups (or set CA_BACKUP_REPO)",
    )
    parser.add_argument("--folder", type=Path, help="a folder of backups instead")
    parser.add_argument("--list", action="store_true", help="list the backups and stop")
    parser.add_argument("--backup", help="the backup to restore (default: the latest)")
    parser.add_argument(
        "--to",
        type=Path,
        help=f"where to put it (default: $CA_STORAGE/{LABELS_FILE_NAME})",
    )
    parser.add_argument(
        "--force", action="store_true", help="replace a database that's there (it's kept)"
    )
    args = parser.parse_args()
    target = target_from(args.repo, args.folder)
    if args.list:
        print("\n".join(target.names()) or "No backups.")
        return
    dest = args.to
    if dest is None:
        storage = os.environ.get("CA_STORAGE")
        if not storage:
            parser.error("--to PATH, or set CA_STORAGE")
        dest = Path(storage) / LABELS_FILE_NAME
    if dest.exists() and not args.force:
        parser.error(f"{dest} exists; pass --force to replace it (it's kept beside the new one)")
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        lock = writer_lock(dest.parent, wait=0)
    except StorageError as error:
        raise SystemExit(f"{error}\nNothing was restored.") from None
    try:
        name = restore(target, dest, args.backup)
    except BackupError as error:
        raise SystemExit(f"{error}. Nothing was restored.") from None
    finally:
        lock.close()
    print(f"Restored {name} to {dest}.")


if __name__ == "__main__":
    main()
