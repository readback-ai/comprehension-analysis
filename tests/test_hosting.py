"""The hosted rater tool's label storage (#74): the disk check, the single writer, SQLite's
locking under concurrent writers, and backups with a tested restore."""

import sqlite3
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from comprehension_analysis.rater_tool import backup as backup_cli
from comprehension_analysis.rater_tool.backup import (
    BackupError,
    Backups,
    FolderTarget,
    HubTarget,
    check,
    restore,
    snapshot,
)
from comprehension_analysis.rater_tool.hosting import StorageError, open_storage, writer_lock
from comprehension_analysis.rater_tool.labels import LabelStore
from comprehension_analysis.rater_tool.storage_check import (
    LABELS_PER_CLAIM,
    check_storage,
    verify,
)


def _store(path: Path) -> LabelStore:
    store = LabelStore(path)
    store.claim_first(["s1"], "ana", limit=2, window=timedelta(days=7), available=lambda _: True)
    store.set_label("s1", "ana", 1, "delivery", "main:1", True, proposed=True)
    return store


def test_the_tool_wont_start_without_its_disk(tmp_path):
    with pytest.raises(StorageError, match="missing"):
        open_storage(tmp_path / "data")
    with pytest.raises(StorageError, match="isn't a mounted disk"):
        open_storage(tmp_path)  # a plain folder, not a volume
    lock = open_storage(tmp_path, require_mount=False)
    lock.close()
    assert not list(tmp_path.glob(".storage-check-*"))  # the check cleans up


def test_only_one_copy_writes(tmp_path):
    first = writer_lock(tmp_path)
    assert "pid" in (tmp_path / "rater-tool.lock").read_text()
    with pytest.raises(StorageError, match="Another copy"):
        writer_lock(tmp_path, wait=0.6)
    with pytest.raises(StorageError, match="Another copy"):
        open_storage(tmp_path, require_mount=False, lock_wait=0)
    first.close()  # the old copy stops; the new one goes ahead
    writer_lock(tmp_path, wait=0).close()


def test_concurrent_raters_lose_nothing_and_never_get_a_third_rater(tmp_path):
    """Writer processes claim and label at once on this disk (storage_check.py)."""
    assert check_storage(tmp_path, raters=4, sessions=10) == []


def test_the_check_catches_a_third_rater_and_lost_writes(tmp_path):
    store = LabelStore(tmp_path / "labels.sqlite")
    window = timedelta(days=7)
    for rater in ("ana", "ben"):
        store.claim_first(["s1"], rater, limit=2, window=window, available=lambda _: True)
        for position in range(LABELS_PER_CLAIM):
            store.set_label("s1", rater, 1, "delivery", f"main:{position}", True)
    with sqlite3.connect(store.path) as db:  # what broken locking could leave
        now = datetime.now(UTC).isoformat()
        db.execute("INSERT INTO claims VALUES ('s1', 'cy', ?, 0, 0)", (now,))
        db.execute("DELETE FROM labels WHERE rater = 'ben' AND ref = 'main:0'")
    problems = verify(store, ["s1"], [("ana", ["s1"]), ("ben", ["s1"]), ("cy", ["s1"])])
    assert problems == [
        "a session got 3 raters",
        "ben's labels on a session weren't all kept",
        "cy's labels on a session weren't all kept",
    ]


def test_a_backup_is_a_checked_snapshot_uploaded_only_when_labels_change(tmp_path):
    store = _store(tmp_path / "data" / "labels.sqlite")
    target = FolderTarget(tmp_path / "backups")
    times = iter(datetime(2026, 11, 4, 12, m, tzinfo=UTC) for m in range(10))
    backups = Backups(store.path, target, now=lambda: next(times))
    assert backups.run_once() == "labels-20261104T120000000000Z.sqlite"
    assert backups.run_once() is None  # nothing changed
    store.set_label("s1", "ana", 1, "delivery", "main:3", False)
    assert backups.run_once() == "labels-20261104T120100000000Z.sqlite"
    assert target.names() == [
        "labels-20261104T120000000000Z.sqlite",
        "labels-20261104T120100000000Z.sqlite",
    ]
    backups.stop()  # stopping backs up once more: unchanged, so nothing new
    assert len(target.names()) == 2 and backups.last_error is None


def test_a_restore_brings_every_label_back_and_keeps_what_it_replaced(tmp_path):
    live = tmp_path / "data" / "labels.sqlite"
    store = _store(live)
    target = FolderTarget(tmp_path / "backups")
    first = Backups(live, target).run_once()
    store.set_label("s1", "ana", 1, "delivery", "main:3", False)
    Backups(live, target, now=lambda: datetime(2030, 1, 1, tzinfo=UTC)).run_once()

    # A lost disk: the latest backup into a new place.
    fresh = tmp_path / "new" / "labels.sqlite"
    restore(target, fresh)
    back = LabelStore(fresh)
    assert back.labels("s1", "ana") == store.labels("s1", "ana")
    assert [c.rater for c in back.claims()] == ["ana"]

    # An older backup over a live database, its WAL open: both are kept aside.
    reader = sqlite3.connect(live)
    reader.execute("SELECT count(*) FROM labels").fetchone()
    assert live.with_name("labels.sqlite-wal").exists()
    name = restore(target, live, first, now=datetime(2026, 11, 5, tzinfo=UTC))
    reader.close()
    assert name == first
    assert len(LabelStore(live).labels("s1", "ana")) == 1
    kept = live.with_name("labels.sqlite.replaced-20261105T000000Z")
    assert len(LabelStore(kept).labels("s1", "ana")) == 2


def test_restore_refuses_a_bad_backup(tmp_path):
    target = FolderTarget(tmp_path / "backups")
    with pytest.raises(BackupError, match="no backups"):
        restore(target, tmp_path / "labels.sqlite")
    (tmp_path / "backups").mkdir()
    (tmp_path / "backups" / "labels-20261104T120000Z.sqlite").write_bytes(b"not a database")
    with pytest.raises(BackupError, match="isn't a SQLite database"):
        restore(target, tmp_path / "labels.sqlite")
    other = tmp_path / "backups" / "labels-20261104T130000Z.sqlite"
    sqlite3.connect(other).execute("CREATE TABLE t (x)").connection.close()
    with pytest.raises(BackupError, match="not a label database"):
        check(other)
    with pytest.raises(BackupError, match="No backup named"):
        restore(target, tmp_path / "labels.sqlite", "labels-19990101T000000Z.sqlite")
    assert not (tmp_path / "labels.sqlite").exists()


def test_the_restore_command_wont_run_while_the_tool_writes(tmp_path, monkeypatch):
    live = tmp_path / "data" / "labels.sqlite"
    _store(live)
    target = tmp_path / "backups"
    Backups(live, FolderTarget(target)).run_once()
    run = ["rater-tool-restore", "--folder", str(target), "--to", str(live)]
    monkeypatch.setattr(sys, "argv", run)
    with pytest.raises(SystemExit):
        backup_cli.main()  # it's there: --force needed
    monkeypatch.setattr(sys, "argv", [*run, "--force"])
    lock = writer_lock(live.parent)
    with pytest.raises(SystemExit, match="Another copy"):
        backup_cli.main()
    lock.close()
    backup_cli.main()
    assert len(list(live.parent.glob("labels.sqlite.replaced-*"))) == 1


class FakeHub:
    def __init__(self, private=True):
        self.private = private
        self.files = {}

    def repo_info(self, repo_id, repo_type):
        assert repo_type == "dataset"
        return SimpleNamespace(private=self.private)

    def upload_file(self, path_or_fileobj, path_in_repo, repo_id, repo_type, commit_message):
        self.files[path_in_repo] = Path(path_or_fileobj).read_bytes()

    def list_repo_files(self, repo_id, repo_type):
        return [*self.files, "README.md"]

    def hf_hub_download(self, repo_id, filename, repo_type, local_dir):
        path = Path(local_dir) / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.files[filename])
        return str(path)


def test_backups_go_to_a_private_hugging_face_dataset(tmp_path):
    with pytest.raises(BackupError, match="public"):
        HubTarget("readback/labels", api=FakeHub(private=False)).check_private()
    hub = FakeHub()
    target = HubTarget("readback/labels", api=hub)
    target.check_private()
    store = _store(tmp_path / "data" / "labels.sqlite")
    name = Backups(store.path, target).run_once()
    assert list(hub.files) == [f"backups/{name}"]
    assert target.names() == [name]
    restore(target, tmp_path / "back" / "labels.sqlite")
    assert LabelStore(tmp_path / "back" / "labels.sqlite").labels("s1", "ana") == store.labels(
        "s1", "ana"
    )


def test_snapshot_needs_a_database(tmp_path):
    with pytest.raises(BackupError, match="No label database"):
        snapshot(tmp_path / "labels.sqlite", tmp_path / "copy.sqlite")
    assert not (tmp_path / "labels.sqlite").exists()
