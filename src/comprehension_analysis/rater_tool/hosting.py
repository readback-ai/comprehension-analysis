"""The rater tool on a server for every contributor (#74): the label database's disk.

The label database is one SQLite file on the server's own disk, `<storage>/labels.sqlite`.
Before the hosted tool serves anything, `open_storage` makes sure that disk is safe to write:

- `<storage>` exists and is a mounted disk (the server's volume), not a folder on the
  container's throwaway disk. Otherwise the tool refuses to start, rather than create a new
  empty database where it would be lost;
- only one copy of the tool writes: it holds an exclusive lock on `<storage>/rater-tool.lock`
  for as long as it runs. A second copy (a restart that overlaps the old one, say) waits for
  the lock, and gives up after `LOCK_WAIT` seconds without opening the database;
- SQLite's WAL mode and locking work there, with several writers at once (storage_check.py).
"""

from __future__ import annotations

import fcntl
import os
import socket
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import IO

from comprehension_analysis.rater_tool.storage_check import check_storage

LABELS_FILE_NAME = "labels.sqlite"
LOCK_FILE_NAME = "rater-tool.lock"
LOCK_WAIT = 120  # seconds a new copy waits for an old one to stop


class StorageError(RuntimeError):
    """The label database's disk isn't safe to write; the tool doesn't start."""


def open_storage(
    storage: Path, *, require_mount: bool = True, lock_wait: float = LOCK_WAIT
) -> IO[str]:
    """Check `storage` and take the writer lock. Returns the lock file, to be kept open while
    the tool runs (closing it, or the process ending, releases the lock)."""
    if not storage.is_dir():
        raise StorageError(
            f"{storage} is missing. The label database lives on the server's disk, mounted "
            "there; the tool won't start without it, rather than create an empty database "
            "that a restart would lose."
        )
    if require_mount and not os.path.ismount(storage):
        raise StorageError(
            f"{storage} isn't a mounted disk, so it may be the container's throwaway disk. "
            "Mount the server's volume there."
        )
    lock = writer_lock(storage, wait=lock_wait)
    problems = check_storage(storage)
    if problems:
        lock.close()
        raise StorageError(
            f"SQLite isn't safe in {storage}:\n- " + "\n- ".join(problems) + "\nUse a server "
            "with its own disk for the label database (docs/rater-tool.md, Hosting)."
        )
    return lock


def writer_lock(storage: Path, wait: float = LOCK_WAIT) -> IO[str]:
    """The exclusive lock that makes this the only copy of the tool writing to `storage`."""
    handle = (storage / LOCK_FILE_NAME).open("a+")
    deadline = time.monotonic() + wait
    while True:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if time.monotonic() >= deadline:
                handle.seek(0)
                holder = handle.read().strip() or "unknown"
                handle.close()
                raise StorageError(
                    f"Another copy of the rater tool is writing to {storage} ({holder}). "
                    "Only one copy may write; stop it first."
                ) from None
            time.sleep(0.5)
    handle.seek(0)
    handle.truncate()
    started = datetime.now(UTC).isoformat(timespec="seconds")
    handle.write(f"pid {os.getpid()} on {socket.gethostname()}, since {started}\n")
    handle.flush()
    return handle
