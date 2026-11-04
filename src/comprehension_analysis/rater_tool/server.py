"""The hosted rater tool (#74): `rater-tool-server`, for every contributor on one server.

It's the same app as `uv run rater-tool`, with Hugging Face sign-in instead of `--rater`
(login.py), the label database on the server's disk (hosting.py) and scheduled backups
(backup.py). It's configured from the environment, so the host's settings and secrets set it:

- `CA_STORAGE`: the server's disk, mounted here (default `/data`). The label database is
  `labels.sqlite` there, and the pilot pack is downloaded to `pack/` there;
- `CA_DATA_REPO`: the private Hugging Face dataset with the pilot pack (`pack/`, from `uv run
  load-pilot`) and the backups (`backups/`);
- `HF_TOKEN`: a Hugging Face token that can read and write that dataset;
- `CA_PUBLIC_URL`: the tool's address, as raters open it (`https://….fly.dev`);
- `CA_ALLOWED_ORG`: the Hugging Face organization whose members may sign in;
- `OAUTH_CLIENT_ID` and `OAUTH_CLIENT_SECRET`: the Hugging Face OAuth app's;
- `CA_BACKUP_MINUTES`: minutes between backups (default 10);
- `CA_RESTORE`: a backup's name. On the next start, it's put in place of the database (the
  replaced one is kept beside it), once per name.

At start it, in order: checks the disk and takes the writer lock (refusing to start if the
disk is missing, unmounted, held by another copy, or unsafe for SQLite); starts a new database
if there's none and no backups either (the first start), but refuses if there are backups,
since that's a lost disk to restore (`CA_RESTORE`) or a second server that mustn't write;
downloads and verifies the pilot pack; checks that every
queue session opens with the judge collection's references; backs up once; and serves on
`$PORT` (default 8080). Stopping it backs up once more. `/status` shows the last backup to
signed-in raters.
"""

from __future__ import annotations

import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import IO

import pandas as pd

from comprehension_analysis.rater_tool.app import create_app
from comprehension_analysis.rater_tool.backup import (
    INTERVAL,
    BackupError,
    Backups,
    FolderTarget,
    HubTarget,
    Target,
    restore,
)
from comprehension_analysis.rater_tool.hosting import (
    LABELS_FILE_NAME,
    LOCK_WAIT,
    StorageError,
    open_storage,
)
from comprehension_analysis.rater_tool.login import (
    HuggingFaceLogin,
    LoginClient,
    add_login,
    rater_of,
    session_secret,
)
from comprehension_analysis.rater_tool.pilot_load import check_queue, verify_pack
from comprehension_analysis.rater_tool.rating_queue import QUEUE_FILE

log = logging.getLogger("rater_tool.server")

PACK_DIR = "pack"
RESTORED_FILE = "restored.txt"  # the CA_RESTORE names already restored, one per line
LOCAL_ONLY = {"/coverage", "/pick"}  # the PI's calibration pick, on their own machine


class StartError(RuntimeError):
    """The tool can't start safely; the message says why."""


@dataclass(frozen=True)
class ServerConfig:
    storage: Path
    data_repo: str | None
    public_url: str
    org: str
    client_id: str
    client_secret: str
    queue: Path = QUEUE_FILE
    backup_folder: Path | None = None  # back up to a folder, not the dataset (rehearsals)
    backup_minutes: float = INTERVAL / 60
    restore: str | None = None
    require_mount: bool = True
    port: int = 8080
    lock_wait: float = LOCK_WAIT

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> ServerConfig:
        env = dict(os.environ if env is None else env)
        required = ["CA_PUBLIC_URL", "CA_ALLOWED_ORG", "OAUTH_CLIENT_ID", "OAUTH_CLIENT_SECRET"]
        missing = [name for name in required if not env.get(name)]
        if not env.get("CA_DATA_REPO") and not env.get("CA_BACKUP_FOLDER"):
            missing.append("CA_DATA_REPO")
        if missing:
            raise StartError(f"Set {', '.join(missing)} (docs/rater-tool.md, Hosting)")
        folder = env.get("CA_BACKUP_FOLDER")
        return cls(
            storage=Path(env.get("CA_STORAGE", "/data")),
            data_repo=env.get("CA_DATA_REPO") or None,
            public_url=env["CA_PUBLIC_URL"],
            org=env["CA_ALLOWED_ORG"],
            client_id=env["OAUTH_CLIENT_ID"],
            client_secret=env["OAUTH_CLIENT_SECRET"],
            backup_folder=Path(folder) if folder else None,
            backup_minutes=float(env.get("CA_BACKUP_MINUTES", INTERVAL / 60)),
            restore=env.get("CA_RESTORE") or None,
            require_mount=env.get("CA_STORAGE_UNMOUNTED_OK") != "1",
            port=int(env.get("PORT", "8080")),
        )


@dataclass
class Server:
    app: object
    backups: Backups
    lock: IO[str]

    def stop(self) -> None:
        self.backups.stop()
        self.lock.close()


def prepare(config: ServerConfig, login: LoginClient | None = None, hub=None) -> Server:
    """Everything before serving (see the module docstring). `login` and `hub` (an `HfApi`)
    are for tests; by default they're Hugging Face's."""
    try:
        lock = open_storage(
            config.storage, require_mount=config.require_mount, lock_wait=config.lock_wait
        )
    except StorageError as error:
        raise StartError(str(error)) from None
    try:
        target = _target(config, hub)
        database = config.storage / LABELS_FILE_NAME
        _restore_if_needed(config, target, database)
        pack = config.storage / PACK_DIR
        if config.data_repo:
            _download_pack(config, pack, hub)
        problems = verify_pack(pack)
        if problems:
            raise StartError(
                f"The pilot pack in {pack} is incomplete or changed ({len(problems)} files): "
                "run `uv run load-pilot` and upload it again"
            )
        queue = pd.read_csv(config.queue, dtype={"session_id": str})
        checked = check_queue(queue, pack / "intermediate" / "messages")
        if checked.problems:
            raise StartError("Queue sessions that won't open:\n- " + "\n- ".join(checked.problems))
        app = create_app(
            pack / "intermediate",
            config.storage / "no-shortlist.csv",  # the calibration pick stays local
            pack / "transluce",
            labels_path=database,
            queue_path=config.queue,
            rater_of=rater_of,
        )
        backups = Backups(database, target)
        _add_status(app, backups)
        add_login(
            app,
            login or HuggingFaceLogin(config.client_id, config.client_secret),
            public_url=config.public_url,
            org=config.org,
            secret=session_secret(config.client_secret),
            closed_paths=LOCAL_ONLY,
            home="/queue",
        )
        backups.run_logged()
        backups.start(config.backup_minutes * 60)
    except BaseException:
        lock.close()
        raise
    log.info("Serving %s sessions from the queue; labels in %s", checked.rows, database)
    return Server(app=app, backups=backups, lock=lock)


def _target(config: ServerConfig, hub) -> Target:
    if config.backup_folder is not None:
        return FolderTarget(config.backup_folder)
    target = HubTarget(config.data_repo, api=hub)
    try:
        target.check_private()
    except BackupError as error:
        raise StartError(str(error)) from None
    return target


def _restore_if_needed(config: ServerConfig, target: Target, database: Path) -> None:
    done_file = config.storage / RESTORED_FILE
    done = set(done_file.read_text().split()) if done_file.exists() else set()
    if config.restore and config.restore not in done:
        try:
            name = restore(target, database, config.restore)
        except BackupError as error:
            raise StartError(f"CA_RESTORE: {error}") from None
        with done_file.open("a") as lines:
            lines.write(name + "\n")
        log.warning("Restored the label database from %s (CA_RESTORE)", name)
    elif not database.exists():
        names = target.names()
        if names:
            raise StartError(
                f"The disk has no label database, but there are backups (the latest is "
                f"{names[-1]}). If the disk was lost, set CA_RESTORE={names[-1]} to restore it. "
                "If the tool is running on another server, stop this copy: only one may write."
            )
        log.info("No label database and no backups: starting a new database")


def _download_pack(config: ServerConfig, pack: Path, hub) -> None:
    if hub is None:
        from huggingface_hub import HfApi

        hub = HfApi()
    try:
        hub.snapshot_download(
            config.data_repo,
            repo_type="dataset",
            allow_patterns=[f"{PACK_DIR}/**"],
            local_dir=config.storage,
        )
    except Exception as error:
        if verify_pack(pack):
            raise StartError(f"Couldn't download the pilot pack: {error}") from None
        log.warning("Couldn't check for a newer pilot pack (%s); using the one on disk", error)


def _add_status(app, backups: Backups) -> None:
    @app.get("/status")
    def status() -> dict:
        return {"last_backup": backups.last_upload, "backup_error": backups.last_error}


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        config = ServerConfig.from_env()
        server = prepare(config)
    except StartError as error:
        log.error("Not starting: %s", error)
        sys.exit(1)
    import uvicorn

    try:
        uvicorn.run(
            server.app,
            host="0.0.0.0",
            port=config.port,
            proxy_headers=True,
            forwarded_allow_ips="*",
        )
    finally:
        server.stop()


if __name__ == "__main__":
    main()
