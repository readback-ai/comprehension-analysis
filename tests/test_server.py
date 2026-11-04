"""The hosted rater tool (#74): sign-in, the start-up checks, and a dry run in which one
contributor claims, labels and exports a session. Hugging Face is faked: the OAuth provider
and the dataset."""

from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx2
import pandas as pd
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.testclient import TestClient

from comprehension_analysis.converter import convert_transcript
from comprehension_analysis.rater_tool.backup import Backups, FolderTarget, restore
from comprehension_analysis.rater_tool.export import export_tables
from comprehension_analysis.rater_tool.hosting import writer_lock
from comprehension_analysis.rater_tool.labels import LabelStore
from comprehension_analysis.rater_tool.login import HuggingFaceLogin, member_of
from comprehension_analysis.rater_tool.pilot_load import pack
from comprehension_analysis.rater_tool.rating_queue import load_queue
from comprehension_analysis.rater_tool.server import ServerConfig, StartError, prepare

FIXTURES = Path(__file__).parent / "fixtures"
MEMBER = {"preferred_username": "ana", "groups": ["readback"]}


class FakeLogin:
    """Hugging Face's consent page, answered at once with `user`."""

    def __init__(self, user):
        self.user_info = user

    async def redirect(self, request, redirect_uri):
        request.session["state"] = "s"
        return RedirectResponse(f"{redirect_uri}?code=c&state=s", status_code=302)

    async def user(self, request):
        if request.query_params.get("state") != request.session.get("state"):
            raise ValueError("state mismatch")
        return self.user_info


@pytest.fixture
def setup(tmp_path):
    """A server disk with nothing on it yet, a pack of three sessions (one for calibration)
    in its place, the queue that lists them, and a folder for backups."""
    intermediate = tmp_path / "laptop" / "intermediate"
    (intermediate / "messages").mkdir(parents=True)
    for sid, name in {
        "s1": "claude_code_session",
        "s2": "claude_code_human_input",
        "cal": "claude_code_session_fields",
    }.items():
        rows = convert_transcript(FIXTURES / f"{name}.jsonl")[0]
        rows.to_parquet(intermediate / "messages" / f"{sid}.parquet", index=False)
    queue = tmp_path / "rating_queue.csv"
    table = pd.DataFrame(
        {"session_id": ["cal", "s1", "s2"], "calibration": [True, False, False], "sample": "pilot"}
    )
    table.to_csv(queue, index=False)
    storage = tmp_path / "data"
    storage.mkdir()
    pack(table, intermediate, tmp_path / "laptop" / "transluce", storage / "pack")
    config = ServerConfig(
        storage=storage,
        data_repo=None,
        public_url="http://testserver",
        org="readback",
        client_id="id",
        client_secret="secret",
        queue=queue,
        backup_folder=tmp_path / "backups",
        require_mount=False,
        lock_wait=0,
    )
    return config, intermediate


def _signed_in(server) -> TestClient:
    client = TestClient(server.app)
    res = client.get("/login?next=/queue")
    assert res.status_code == 200 and res.url.path == "/queue", res.text
    return client


def test_every_page_needs_a_signed_in_member(setup):
    config, _ = setup
    login = FakeLogin({"preferred_username": "eve", "groups": ["other"]})
    server = prepare(config, login=login)
    try:
        client = TestClient(server.app, follow_redirects=False)
        assert client.get("/healthz").text == "ok"
        for path in ("/queue", "/session/s1", "/label/s1", "/"):
            res = client.get(path)
            assert res.status_code == 303
            assert parse_qs(urlparse(res.headers["location"]).query)["next"] == [path]
        assert client.post("/queue/next").status_code == 401
        assert (
            client.post("/label/s1", json={"field": "delivery", "ref": "main:1"}).status_code == 401
        )

        outsider = TestClient(server.app)
        res = outsider.get("/login")
        assert res.status_code == 403 and "isn't a member of readback" in res.text
        assert outsider.get("/queue", follow_redirects=False).status_code == 303

        login.user_info = MEMBER
        member = _signed_in(server)
        assert member.get("/", follow_redirects=False).headers["location"] == "/queue"
        assert member.get("/session/s1").status_code == 200
        assert member.get("/pick").status_code == 404  # the calibration pick stays local
        assert member.get("/status").json()["last_backup"].startswith("labels-")
        member.get("/logout")
        assert member.get("/queue", follow_redirects=False).status_code == 303
    finally:
        server.stop()


def test_membership_is_read_from_groups_or_orgs():
    assert member_of({"groups": ["readback"]}, "readback")
    assert member_of({"orgs": [{"preferred_username": "readback"}]}, "readback")
    assert not member_of({"groups": ["other"], "orgs": [{"name": "other"}]}, "readback")
    assert not member_of({}, "readback")


def test_a_dry_run_claims_labels_and_exports_one_session(setup, tmp_path):
    config, intermediate = setup
    server = prepare(config, login=FakeLogin(MEMBER))
    try:
        client = _signed_in(server)
        res = client.post("/queue/next", follow_redirects=False)
        assert res.headers["location"] == "/label/s1"  # the queue's first non-calibration
        assert "Pass 1" in client.get("/label/s1").text
        saved = client.post(
            "/label/s1", json={"field": "delivery", "ref": "main:8", "value": False}
        )
        assert saved.status_code == 200, saved.text
        assert client.post("/label/s1/finish", json={"pass": 1}).json() == {"missing": []}
    finally:
        server.stop()  # stopping backs up once more

    # The export runs on a contributor's machine, from the latest backup.
    snapshot = tmp_path / "laptop" / "labels.sqlite"
    restore(FolderTarget(config.backup_folder), snapshot)
    tables = export_tables(
        LabelStore(snapshot),
        load_queue(config.queue),
        lambda sid: pd.read_parquet(intermediate / "messages" / f"{sid}.parquet"),
    )
    labels = tables["rater_labels"]
    assert set(labels["session_id"]) == {"s1"} and set(labels["rater"]) == {"ana"}
    assert ((labels["field"] == "delivery") & (labels["ref"] == "main:8")).any()


def test_a_lost_disk_is_restored_only_when_asked(setup):
    """An empty disk with backups is a lost disk, or a second server: it doesn't start a new
    database either way, and restores when told which backup."""
    config, _ = setup
    server = prepare(config, login=FakeLogin(MEMBER))
    _signed_in(server).post("/queue/next")
    server.stop()
    database = config.storage / "labels.sqlite"
    for path in config.storage.glob("labels.sqlite*"):
        path.unlink()
    with pytest.raises(StartError, match="no label database, but there are backups") as refused:
        prepare(config, login=FakeLogin(MEMBER))
    assert not database.exists()
    latest = FolderTarget(config.backup_folder).names()[-1]
    assert f"CA_RESTORE={latest}" in str(refused.value)
    prepare(ServerConfig(**{**config.__dict__, "restore": latest}), FakeLogin(MEMBER)).stop()
    assert [c.rater for c in LabelStore(database).claims(session_id="s1")] == ["ana"]


def test_ca_restore_replaces_the_database_once(setup):
    config, _ = setup
    first = prepare(config, login=FakeLogin(MEMBER))
    first.stop()
    (empty,) = FolderTarget(config.backup_folder).names()
    second = prepare(config, login=FakeLogin(MEMBER))
    _signed_in(second).post("/queue/next")
    second.stop()

    again = ServerConfig(**{**config.__dict__, "restore": empty})
    prepare(again, login=FakeLogin(MEMBER)).stop()
    database = config.storage / "labels.sqlite"
    assert LabelStore(database).claims() == []  # back to the first backup
    assert len(list(config.storage.glob("labels.sqlite.replaced-*"))) == 1
    LabelStore(database).claim_first(
        ["s1"], "ben", limit=2, window=pd.Timedelta(days=7), available=lambda _: True
    )
    prepare(again, login=FakeLogin(MEMBER)).stop()  # the same name again: not restored twice
    assert [c.rater for c in LabelStore(database).claims()] == ["ben"]


def test_start_refuses_a_broken_pack_a_missing_session_or_a_second_copy(setup):
    config, intermediate = setup
    holder = writer_lock(config.storage)
    with pytest.raises(StartError, match="Another copy"):
        prepare(config, login=FakeLogin(MEMBER))
    holder.close()

    (config.storage / "pack" / "intermediate" / "messages" / "s2.parquet").write_bytes(b"x")
    with pytest.raises(StartError, match="incomplete or changed"):
        prepare(config, login=FakeLogin(MEMBER))

    # A pack that's complete, but the queue lists a session it doesn't have.
    pd.DataFrame({"session_id": ["cal", "s1", "s9"], "calibration": [True, False, False]}).to_csv(
        config.queue, index=False
    )
    packed = pd.DataFrame({"session_id": ["cal", "s1"]})
    pack(packed, intermediate, intermediate.parent / "transluce", config.storage / "pack")
    with pytest.raises(StartError, match="row 3: not converted"):
        prepare(config, login=FakeLogin(MEMBER))
    writer_lock(config.storage, wait=0).close()  # a refused start leaves the lock free


def test_config_comes_from_the_environment():
    with pytest.raises(StartError, match="CA_PUBLIC_URL, CA_ALLOWED_ORG"):
        ServerConfig.from_env({})
    config = ServerConfig.from_env(
        {
            "CA_PUBLIC_URL": "https://raters.example",
            "CA_ALLOWED_ORG": "readback",
            "OAUTH_CLIENT_ID": "id",
            "OAUTH_CLIENT_SECRET": "secret",
            "CA_DATA_REPO": "readback/rater-tool",
        }
    )
    assert (config.storage, config.require_mount, config.backup_minutes) == (
        Path("/data"),
        True,
        10,
    )


def test_backups_keep_running_after_a_failed_upload(setup):
    config, _ = setup

    class Flaky(FolderTarget):
        fail = True

        def upload(self, local, name):
            if self.fail:
                raise OSError("no network")
            super().upload(local, name)

    store = LabelStore(config.storage / "labels.sqlite")
    target = Flaky(config.backup_folder)
    backups = Backups(store.path, target)
    backups.run_logged()
    assert backups.last_error == "OSError: no network" and target.names() == []
    target.fail = False
    backups.run_logged()
    assert backups.last_error is None and len(target.names()) == 1


def test_sign_in_with_the_real_oauth_client_against_a_fake_provider(setup):
    """Authlib's flow end to end: the redirect carries a state, the callback trades the code
    for a token and reads userinfo; a callback with another state is refused."""
    provider = FastAPI()
    seen = {}

    @provider.get("/.well-known/openid-configuration")
    def metadata():
        base = "https://hf.test"
        return {
            "issuer": base,
            "authorization_endpoint": f"{base}/oauth/authorize",
            "token_endpoint": f"{base}/oauth/token",
            "userinfo_endpoint": f"{base}/oauth/userinfo",
        }

    @provider.post("/oauth/token")
    async def token(request: Request):
        seen["code"] = parse_qs((await request.body()).decode())["code"][0]
        return {"access_token": "at", "token_type": "Bearer", "scope": "openid profile"}

    @provider.get("/oauth/userinfo")
    def userinfo(request: Request):
        seen["auth"] = request.headers.get("authorization")
        return {"sub": "1", "preferred_username": "ana", "groups": ["readback"]}

    login = HuggingFaceLogin(
        "id", "secret", provider="https://hf.test", transport=httpx2.ASGITransport(app=provider)
    )
    config, _ = setup
    server = prepare(config, login=login)
    try:
        client = TestClient(server.app, follow_redirects=False)
        res = client.get("/login?next=/queue")
        location = urlparse(res.headers["location"])
        query = parse_qs(location.query)
        assert (location.netloc, location.path) == ("hf.test", "/oauth/authorize")
        assert query["scope"] == ["openid profile read-memberships"]
        assert query["redirect_uri"] == ["http://testserver/login/callback"]
        forged = client.get("/login/callback?code=x&state=forged")
        assert forged.status_code == 400
        client.get("/login?next=/queue")  # start again after the refusal cleared the session
        state = parse_qs(urlparse(client.get("/login").headers["location"]).query)["state"][0]
        done = client.get(f"/login/callback?code=good&state={state}")
        assert done.status_code == 303, done.text
        assert seen == {"code": "good", "auth": "Bearer at"}
        assert client.get("/queue").status_code == 200
    finally:
        server.stop()
