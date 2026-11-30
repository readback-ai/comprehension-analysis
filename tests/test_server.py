"""The hosted rater tool (#74, #107): sign-in, the start-up checks, the pack from S3, and a dry
run in which one contributor claims, labels and exports a session. Hugging Face and S3 are
faked; the database is SQLite here (test_label_database.py runs the store on PostgreSQL)."""

import io
import threading
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx2
import pandas as pd
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.testclient import TestClient

from comprehension_analysis.converter import convert_transcript
from comprehension_analysis.rater_tool import server
from comprehension_analysis.rater_tool.export import export_tables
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
        self.redirect_uri = redirect_uri
        return RedirectResponse(f"{redirect_uri}?code=c&state=s", status_code=302)

    async def user(self, request):
        if request.query_params.get("state") != request.session.get("state"):
            raise ValueError("state mismatch")
        return self.user_info


@pytest.fixture
def setup(tmp_path):
    """A pack of three sessions (one for calibration), the queue that lists them, and an
    empty label database."""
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
    pack(table, intermediate, tmp_path / "laptop" / "transluce", tmp_path / "pack")
    config = ServerConfig(
        db=str(tmp_path / "labels.sqlite"),
        pack=str(tmp_path / "pack"),
        org="readback",
        client_id="id",
        client_secret="secret",
        public_url="http://testserver",
        queue=queue,
    )
    return config, intermediate


def _signed_in(app) -> TestClient:
    client = TestClient(app)
    res = client.get("/login?next=/queue")
    assert res.status_code == 200 and res.url.path == "/queue", res.text
    return client


def test_every_page_needs_a_signed_in_member(setup):
    config, _ = setup
    login = FakeLogin({"preferred_username": "eve", "groups": ["other"]})
    app = prepare(config, login=login)
    client = TestClient(app, follow_redirects=False)
    assert client.get("/healthz").text == "ok"
    for path in ("/queue", "/session/s1", "/label/s1", "/"):
        res = client.get(path)
        assert res.status_code == 303
        assert parse_qs(urlparse(res.headers["location"]).query)["next"] == [path]
    assert client.post("/queue/next").status_code == 401
    unsigned = client.post("/label/s1", json={"field": "delivery", "ref": "main:1"})
    assert unsigned.status_code == 401

    outsider = TestClient(app)
    res = outsider.get("/login")
    assert res.status_code == 403 and "isn't a member of readback" in res.text
    assert outsider.get("/queue", follow_redirects=False).status_code == 303

    login.user_info = MEMBER
    member = _signed_in(app)
    assert member.get("/", follow_redirects=False).headers["location"] == "/queue"
    assert member.get("/session/s1").status_code == 200
    assert member.get("/pick").status_code == 404  # the calibration pick stays local
    member.get("/logout")
    assert member.get("/queue", follow_redirects=False).status_code == 303


def test_membership_is_read_from_groups_or_orgs():
    assert member_of({"groups": ["readback"]}, "readback")
    assert member_of({"orgs": [{"preferred_username": "readback"}]}, "readback")
    assert not member_of({"groups": ["other"], "orgs": [{"name": "other"}]}, "readback")
    assert not member_of({}, "readback")


def test_an_org_named_like_ours_does_not_get_in(setup):
    # An org's full name is whatever its owner types; only its username is ours (#107 review).
    config, _ = setup
    impostor = {
        "preferred_username": "eve",
        "orgs": [{"preferred_username": "eves-org", "name": "readback"}],
    }
    assert not member_of(impostor, "readback")
    res = TestClient(prepare(config, login=FakeLogin(impostor))).get("/login")
    assert res.status_code == 403 and "isn't a member of readback" in res.text


def test_without_a_public_url_sign_in_returns_to_the_address_used(setup):
    """On Lambda the tool doesn't know its function URL; Hugging Face only accepts the
    redirect URL registered on the OAuth app, so the request's own address is safe to use."""
    config, _ = setup
    login = FakeLogin(MEMBER)
    app = prepare(ServerConfig(**{**config.__dict__, "public_url": None}), login=login)
    client = TestClient(app, base_url="https://abc.lambda-url.us-east-1.on.aws")
    client.get("/login", follow_redirects=False)
    assert login.redirect_uri == "https://abc.lambda-url.us-east-1.on.aws/login/callback"


def test_a_dry_run_claims_labels_and_exports_one_session(setup):
    config, intermediate = setup
    client = _signed_in(prepare(config, login=FakeLogin(MEMBER)))
    res = client.post("/queue/next", follow_redirects=False)
    assert res.headers["location"] == "/label/s1"  # the queue's first non-calibration
    assert "Pass 1" in client.get("/label/s1").text
    saved = client.post("/label/s1", json={"field": "delivery", "ref": "main:8", "value": False})
    assert saved.status_code == 200, saved.text
    assert client.post("/label/s1/finish", json={"pass": 1}).json() == {"missing": []}

    # The export reads the database directly (`export-labels --db`).
    tables = export_tables(
        LabelStore(config.db),
        load_queue(config.queue),
        lambda sid: pd.read_parquet(intermediate / "messages" / f"{sid}.parquet"),
    )
    labels = tables["rater_labels"]
    assert set(labels["session_id"]) == {"s1"} and set(labels["rater"]) == {"ana"}
    assert ((labels["field"] == "delivery") & (labels["ref"] == "main:8")).any()


class FakeS3:
    """The two calls the pack download makes, over a local folder of objects."""

    def __init__(self, root: Path):
        self.root, self.downloads = root, 0
        self.lock = threading.Lock()

    def get_paginator(self, name):
        root = self.root

        class Pages:
            def paginate(self, Bucket, Prefix):
                keys = [
                    {"Key": str(p.relative_to(root)), "Size": p.stat().st_size}
                    for p in sorted(root.rglob("*"))
                    if p.is_file() and str(p.relative_to(root)).startswith(Prefix)
                ]
                return [{"Contents": keys}]

        return Pages()

    def get_object(self, Bucket, Key):
        with self.lock:
            self.downloads += 1
        return {"Body": io.BytesIO((self.root / Key).read_bytes())}


def test_the_pack_comes_from_s3_and_is_checked(setup, tmp_path, monkeypatch):
    config, _ = setup
    bucket = tmp_path / "bucket"
    (bucket / "pack").parent.mkdir(exist_ok=True)
    Path(config.pack).rename(bucket / "pack")
    monkeypatch.setattr(server, "PACK_COPY", tmp_path / "lambda-tmp" / "pack")
    s3 = FakeS3(bucket)
    from_s3 = ServerConfig(**{**config.__dict__, "pack": "s3://bucket/pack/"})
    _signed_in(prepare(from_s3, login=FakeLogin(MEMBER), s3=s3))
    first = s3.downloads
    assert first > 0
    prepare(from_s3, login=FakeLogin(MEMBER), s3=s3)  # a warm start keeps what it has
    assert s3.downloads == first

    (tmp_path / "lambda-tmp" / "pack" / "intermediate" / "messages" / "s2.parquet").write_bytes(
        b"x" * (bucket / "pack" / "intermediate" / "messages" / "s2.parquet").stat().st_size
    )
    with pytest.raises(StartError, match="incomplete or changed"):
        prepare(from_s3, login=FakeLogin(MEMBER), s3=s3)


def test_start_refuses_a_missing_session_or_an_unreachable_database(setup, tmp_path):
    config, intermediate = setup
    pd.DataFrame({"session_id": ["cal", "s1", "s9"], "calibration": [True, False, False]}).to_csv(
        config.queue, index=False
    )
    with pytest.raises(StartError, match=r"queue rows 3\b"):
        prepare(config, login=FakeLogin(MEMBER))
    unreachable = ServerConfig(**{**config.__dict__, "db": "dsql://no-such.dsql.invalid"})
    with pytest.raises(StartError, match="Couldn't open the label database"):
        prepare(unreachable, login=FakeLogin(MEMBER))


def test_config_comes_from_the_environment():
    with pytest.raises(StartError, match="CA_DB, CA_PACK, CA_ALLOWED_ORG"):
        ServerConfig.from_env({})
    config = ServerConfig.from_env(
        {
            "CA_DB": "dsql://abc.dsql.us-east-1.on.aws",
            "CA_PACK": "s3://bucket/pack/",
            "CA_ALLOWED_ORG": "readback",
            "OAUTH_CLIENT_ID": "id",
            "OAUTH_CLIENT_SECRET": "secret",
        }
    )
    assert (config.public_url, config.port) == (None, 8080)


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
    client = TestClient(prepare(config, login=login), follow_redirects=False)
    res = client.get("/login?next=/queue")
    location = urlparse(res.headers["location"])
    query = parse_qs(location.query)
    assert (location.netloc, location.path) == ("hf.test", "/oauth/authorize")
    assert query["scope"] == ["openid profile read-memberships"]
    assert query["redirect_uri"] == ["http://testserver/login/callback"]
    forged = client.get("/login/callback?code=x&state=forged")
    assert forged.status_code == 400
    state = parse_qs(urlparse(client.get("/login").headers["location"]).query)["state"][0]
    done = client.get(f"/login/callback?code=good&state={state}")
    assert done.status_code == 303, done.text
    assert seen == {"code": "good", "auth": "Bearer at"}
    assert client.get("/queue").status_code == 200
