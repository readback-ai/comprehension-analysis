"""The hosted rater tool (#74, #107): `rater-tool-server`, for every contributor, on AWS Lambda
behind a function URL (deploy/aws.yaml), with the labels in Aurora DSQL.

It's the same app as `uv run rater-tool`, with Hugging Face sign-in instead of `--rater`
(login.py). It keeps nothing itself: the labels are in the database, which AWS Backup backs up,
and the pilot's session files are read from a private S3 bucket when it starts. So any number
of copies can run at once (Lambda starts more when raters overlap), a redeploy loses nothing,
and the database keeps concurrent writes apart (labels.py). It's configured from the
environment:

- `CA_DB`: the label database, `dsql://ENDPOINT` (the cluster's endpoint; it connects as
  `rater_tool_app` with the function's IAM role), or a SQLite file for a rehearsal;
- `CA_PACK`: the pilot pack from `uv run load-pilot`, `s3://BUCKET/PREFIX`, or a folder;
- `CA_ALLOWED_ORG`: the Hugging Face organization whose members may sign in;
- `OAUTH_CLIENT_ID` and `OAUTH_CLIENT_SECRET`: the Hugging Face OAuth app's;
- `CA_PUBLIC_URL`: the tool's address, if not the address requests come to (rehearsals);
- `PORT`: where it listens (8080; the Lambda Web Adapter forwards requests there).

At start it opens the database (refusing if its tables are missing), downloads the pack and
checks every file against the pack's manifest, and checks that every queue session is in it.
The full check of the sessions (the judge collection's references) runs before the upload, in
`load-pilot`.
"""

from __future__ import annotations

import logging
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from comprehension_analysis.rater_tool.app import create_app
from comprehension_analysis.rater_tool.database import StoreError
from comprehension_analysis.rater_tool.labels import LabelStore
from comprehension_analysis.rater_tool.login import (
    HuggingFaceLogin,
    LoginClient,
    add_login,
    rater_of,
    session_secret,
)
from comprehension_analysis.rater_tool.pilot_load import verify_pack
from comprehension_analysis.rater_tool.rating_queue import QUEUE_FILE

log = logging.getLogger("rater_tool.server")

PACK_COPY = Path("/tmp/rater-tool-pack")  # Lambda's only writable folder
FETCHERS = 16  # pack files downloaded at once
LOCAL_ONLY = {"/coverage", "/pick"}  # the PI's calibration pick, on their own machine


class StartError(RuntimeError):
    """The tool can't start as configured; the message says why."""


@dataclass(frozen=True)
class ServerConfig:
    db: str
    pack: str
    org: str
    client_id: str
    client_secret: str
    public_url: str | None = None
    queue: Path = QUEUE_FILE
    port: int = 8080

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> ServerConfig:
        env = dict(os.environ if env is None else env)
        required = ["CA_DB", "CA_PACK", "CA_ALLOWED_ORG", "OAUTH_CLIENT_ID", "OAUTH_CLIENT_SECRET"]
        missing = [name for name in required if not env.get(name)]
        if missing:
            raise StartError(f"Set {', '.join(missing)} (docs/rater-tool.md, Hosting)")
        return cls(
            db=env["CA_DB"],
            pack=env["CA_PACK"],
            org=env["CA_ALLOWED_ORG"],
            client_id=env["OAUTH_CLIENT_ID"],
            client_secret=env["OAUTH_CLIENT_SECRET"],
            public_url=env.get("CA_PUBLIC_URL") or None,
            port=int(env.get("PORT", "8080")),
        )


def prepare(config: ServerConfig, login: LoginClient | None = None, s3=None):
    """The app, after the start-up checks (see the module docstring). `login` and `s3` (a
    boto3 S3 client) are for tests; by default they're Hugging Face's and AWS's."""
    try:
        store = LabelStore(config.db)
    except StoreError as error:
        raise StartError(str(error)) from None
    except Exception as error:  # no network, no AWS credentials, no such cluster
        raise StartError(f"Couldn't open the label database: {error}") from None
    pack = fetch_pack(config.pack, s3)
    problems = verify_pack(pack)
    if problems:
        raise StartError(
            f"The pilot pack at {config.pack} is incomplete or changed ({len(problems)} files): "
            "run `uv run load-pilot` and upload it again"
        )
    queue = pd.read_csv(config.queue, dtype={"session_id": str})
    messages = pack / "intermediate" / "messages"
    absent = [
        number
        for number, session_id in enumerate(queue["session_id"], start=1)
        if not (messages / f"{session_id}.parquet").exists()
    ]
    if absent:
        rows = ", ".join(map(str, absent[:10]))
        raise StartError(f"Queue sessions missing from the pack (queue rows {rows})")
    app = create_app(
        pack / "intermediate",
        pack / "no-shortlist.csv",  # the calibration pick stays local
        pack / "transluce",
        queue_path=config.queue,
        rater_of=rater_of,
        store=store,
    )
    add_login(
        app,
        login or HuggingFaceLogin(config.client_id, config.client_secret),
        public_url=config.public_url,
        org=config.org,
        secret=session_secret(config.client_secret),
        closed_paths=LOCAL_ONLY,
        home="/queue",
    )
    log.info("Serving %d queue sessions; labels in %s", len(queue), store.engine.describe())
    return app


def fetch_pack(where: str, s3=None) -> Path:
    """The pack as a folder: `where` itself, or a copy of `s3://BUCKET/PREFIX` in /tmp.

    The files download `FETCHERS` at a time: one after another, the pilot's 103 took Lambda
    more than the 10 seconds it gives a function to start."""
    if not where.startswith("s3://"):
        return Path(where)
    bucket, _, prefix = where.removeprefix("s3://").partition("/")
    prefix = prefix.rstrip("/") + "/" if prefix else ""
    if s3 is None:
        import boto3
        from botocore.config import Config

        s3 = boto3.client("s3", config=Config(max_pool_connections=FETCHERS))
    try:
        needed = []
        pages = s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix)
        for page in pages:
            for item in page.get("Contents", []):
                name = item["Key"].removeprefix(prefix)
                if not name or name.endswith("/"):
                    continue
                local = PACK_COPY / name
                if local.exists() and local.stat().st_size == item["Size"]:
                    continue  # a warm start that already has it (the manifest checks content)
                needed.append((item["Key"], local))
        with ThreadPoolExecutor(FETCHERS) as pool:
            list(pool.map(lambda job: _download(s3, bucket, *job), needed))
    except Exception as error:
        raise StartError(f"Couldn't read the pilot pack from {where}: {error}") from None
    return PACK_COPY


def _download(s3, bucket: str, key: str, local: Path) -> None:
    """One file, saved under its own name only once it's all there, so that a download cut
    short (Lambda stops a start that runs too long) isn't kept as the file."""
    local.parent.mkdir(parents=True, exist_ok=True)
    partial = local.with_name(local.name + ".part")
    partial.write_bytes(s3.get_object(Bucket=bucket, Key=key)["Body"].read())
    partial.replace(local)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        config = ServerConfig.from_env()
        app = prepare(config)
    except StartError as error:
        log.error("Not starting: %s", error)
        sys.exit(1)
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=config.port, proxy_headers=True, forwarded_allow_ips="*")


if __name__ == "__main__":
    main()
