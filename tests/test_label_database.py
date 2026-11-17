"""The label store on PostgreSQL, which runs transactions as DSQL does (repeatable read, a
transaction that loses a write-write race fails), and the store's retries (#107). A local
PostgreSQL (pgserver) stands in for DSQL here; `rater-tool-check-db` runs the same race on the
real cluster."""

import sqlite3
import uuid
from datetime import timedelta
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from comprehension_analysis.converter import convert_transcript
from comprehension_analysis.rater_tool import db_check
from comprehension_analysis.rater_tool.app import create_app
from comprehension_analysis.rater_tool.database import (
    DSQLEngine,
    PostgresEngine,
    SQLiteEngine,
    StoreError,
    open_engine,
)
from comprehension_analysis.rater_tool.export import export_tables
from comprehension_analysis.rater_tool.labels import TABLES, LabelStore
from comprehension_analysis.rater_tool.rating_queue import load_queue

pgserver = pytest.importorskip("pgserver")

FIXTURES = Path(__file__).parent / "fixtures"
SESSIONS = {"s1": "claude_code_session", "cal": "claude_code_session_fields"}


@pytest.fixture(scope="module")
def postgres(tmp_path_factory):
    server = pgserver.get_server(tmp_path_factory.mktemp("pg"), cleanup_mode="stop")
    yield server
    server.cleanup()


@pytest.fixture
def database(postgres) -> str:
    """A new, empty database's URL."""
    name = "t" + uuid.uuid4().hex[:12]
    postgres.psql(f"CREATE DATABASE {name};")
    return postgres.get_uri(name)


def _rows(name: str) -> pd.DataFrame:
    return convert_transcript(FIXTURES / f"{name}.jsonl")[0]


def _flow(tmp_path: Path, store: LabelStore) -> dict[str, pd.DataFrame]:
    """Two raters label s1 and disagree once, each labels pass 2 ahead of the boundaries,
    the PI decides (and changes the decision, which asks an episode again), a note, and a
    calibration session two raters take, agree, and change a boundary of once one of them
    has finished pass 2; returns the export."""
    messages = tmp_path / "intermediate" / "messages"
    messages.mkdir(parents=True)
    for sid, name in SESSIONS.items():
        _rows(name).to_parquet(messages / f"{sid}.parquet", index=False)
    queue = tmp_path / "rating_queue.csv"
    pd.DataFrame({"session_id": ["cal", "s1"], "calibration": [True, False]}).to_csv(
        queue, index=False
    )
    app = create_app(
        tmp_path / "intermediate",
        tmp_path / "none.csv",
        queue_path=queue,
        rater_of=lambda request: request.headers.get("x-rater"),
        store=store,
    )
    client = TestClient(app)

    def post(rater, path, **body):
        res = client.post(path, headers={"x-rater": rater}, json=body, follow_redirects=False)
        assert res.status_code in (200, 303), res.text
        return res

    for rater in ("ana", "ben"):
        assert post(rater, "/queue/next").headers["location"] == "/label/s1"
    post("ana", "/label/s1", field="delivery", ref="main:8", value=False)
    post("ana", "/label/s1/note", ref="main:8", text="not handed back")
    post("ana", "/label/s1/finish", **{"pass": 1})
    post("ana", "/label/s1", field="m5", ref="main:7", value="direction")  # pass 2, ahead
    post("ben", "/label/s1/finish", **{"pass": 1})
    post("ben", "/label/s1", field="m1", ref="main:8", value="acceptance")
    assert client.get("/agree/s1", headers={"x-rater": "ron"}).status_code == 200
    # Decided, changed and changed back: bringing the delivery back drops ben's answer on
    # its episode, in the decision's transaction.
    for value, reason in ((True, "it is"), (False, "on reflection"), (True, "it is")):
        post("ron", "/agree/s1", field="delivery", ref="main:8", value=value, reason=reason)
    assert ("m1", "main:8") not in store.labels("s1", "ben", 2)
    assert ("m5", "main:7") in store.labels("s1", "ana", 2)
    for rater in ("cy", "dee"):
        post(rater, "/calibration/cal")
        post(rater, "/label/cal/finish", **{"pass": 1})
    post("dee", "/agree/cal/boundaries")
    # dee finishes pass 2 and cy answers one episode; then an agreed boundary is changed,
    # which drops both their answers on the episode it changes and no other.
    for ref in ("main:1", "main:6"):
        post("dee", "/label/cal", field="m1", ref=ref, value="acceptance")
    for ref in ("main:2", "main:3", "main:7"):
        post("dee", "/label/cal", field="m5", ref=ref, value="direction")
    assert post("dee", "/label/cal/finish", **{"pass": 2}).json() == {"missing": []}
    post("cy", "/label/cal", field="m1", ref="main:6", value="substantive")
    post("cy", "/agree/cal", field="delivery", ref="main:4", value=True, reason="a diff")
    for rater in ("cy", "dee"):
        assert ("m1", "main:6") not in store.labels("cal", rater, 2)
    assert ("m1", "main:1") in store.labels("cal", "dee", 2)
    assert client.get("/agree/cal?pass=1&all=1", headers={"x-rater": "dee"}).status_code == 200
    assert client.get("/label/s1", headers={"x-rater": "ana"}).status_code == 200
    return export_tables(
        store, load_queue(queue), lambda sid: pd.read_parquet(messages / f"{sid}.parquet")
    )


def _comparable(table: pd.DataFrame) -> pd.DataFrame:
    times = [c for c in table.columns if c.endswith("_at")]
    table = table.drop(columns=times).astype(str)
    return table.sort_values(list(table.columns)).reset_index(drop=True)


def test_the_store_gives_the_same_labels_on_postgres_as_on_sqlite(tmp_path, database):
    on_sqlite = _flow(tmp_path / "a", LabelStore(tmp_path / "labels.sqlite"))
    on_postgres = _flow(tmp_path / "b", LabelStore(database))
    assert on_sqlite.keys() == on_postgres.keys()
    assert all(len(on_postgres[t]) for t in ("rater_labels", "gold_labels", "rater_notes"))
    for name in on_sqlite:
        pd.testing.assert_frame_equal(_comparable(on_postgres[name]), _comparable(on_sqlite[name]))


def test_two_raters_racing_for_the_last_place_get_one_place(database):
    """Both count the session's raters before either writes. Without the guard both claims
    commit and the session has three raters; with it, one claim fails, runs again, counts two
    and takes nothing."""
    LabelStore(database)
    assert db_check.race(database, "raced-unguarded", guard=False) == (3, 0)
    raters, retried = db_check.race(database, "raced-guarded", guard=True)
    assert raters == 2 and retried >= 1


def test_concurrent_raters_lose_nothing_and_never_get_a_third_rater(database):
    LabelStore(database)
    assert db_check.concurrent_raters(database, 4, [f"c{i}" for i in range(8)]) == []


def test_the_check_command_reports_and_cleans_up(database, capsys):
    db_check.main([database, "--raters", "3", "--sessions", "4"])
    out = capsys.readouterr().out
    assert "Upserts (ON CONFLICT ... DO UPDATE): works" in out
    assert "without the guard: 3 raters" in out and "with the guard: 2 raters" in out
    assert "passed" in out
    store = LabelStore(database)
    for statement in TABLES:
        table = statement.split()[5]
        left = store._run(lambda tx, t=table: tx.all(f"SELECT * FROM {t}"))
        assert left == [], table


def test_the_check_runs_on_sqlite_without_the_race(tmp_path, capsys):
    db_check.main([str(tmp_path / "labels.sqlite"), "--raters", "3", "--sessions", "4"])
    out = capsys.readouterr().out
    assert "skipped on SQLite" in out and "passed" in out


def test_a_missing_table_on_the_hosted_database_says_to_run_setup(database):
    with pytest.raises(StoreError, match="rater-tool-db-setup"):
        LabelStore(PostgresEngine(database, create=False))


def test_a_transaction_that_loses_runs_again_from_the_start(tmp_path):
    """A conflict at commit (DSQL's OC000) reruns the whole transaction, reads included;
    any other error rolls back and isn't retried."""

    class Conflict(Exception):
        sqlstate = "40001"

    class Flaky(SQLiteEngine):
        losses = 2

        def commit(self, db):
            if self.losses:
                self.losses -= 1
                db.execute("ROLLBACK")
                raise Conflict
            super().commit(db)

        def is_conflict(self, error):
            return isinstance(error, Conflict)

    store = LabelStore(Flaky(tmp_path / "labels.sqlite"))
    runs = []

    def work():
        runs.append(len(store.claims()))
        store.claim_calibration("cal", "cy")

    store.atomic(work)
    assert runs == [0, 0, 0] and store.retries == 2
    assert [c.rater for c in store.claims()] == ["cy"]

    def broken():
        store.set_label("cal", "cy", 1, "delivery", "main:1", True)
        raise ValueError("refused")

    with pytest.raises(ValueError, match="refused"):
        store.atomic(broken)
    assert store.labels("cal", "cy") == {}  # nothing of it was kept


def test_every_session_write_bumps_its_guard(tmp_path):
    store = LabelStore(tmp_path / "labels.sqlite")
    store.claim_first(["s1"], "ana", limit=2, window=timedelta(days=7), available=lambda _: 1)
    store.atomic(
        lambda: (
            store.set_label("s1", "ana", 1, "delivery", "main:1", True),
            store.set_note("s1", "ana", "main:1", "x"),
            store.finish("s1", "ana", 1),
        )
    )
    store.open_pass2("s1")
    with sqlite3.connect(store.path) as db:
        # one for the claim, one for the transaction of three writes, one for pass 2
        assert db.execute("SELECT * FROM session_guard").fetchall() == [("s1", 3)]


def test_engines_are_chosen_by_address(tmp_path):
    dsql = open_engine("dsql://abc.dsql.us-east-1.on.aws?user=admin&region=us-east-1")
    assert isinstance(dsql, DSQLEngine)
    assert (dsql.host, dsql.user, dsql.region) == (
        "abc.dsql.us-east-1.on.aws",
        "admin",
        "us-east-1",
    )
    assert open_engine("dsql://abc.dsql.us-east-1.on.aws").user == "rater_tool_app"
    with pytest.raises(StoreError, match="role name"):
        open_engine("dsql://abc.dsql.us-east-1.on.aws?user=Robert');")
    assert isinstance(open_engine("postgresql://localhost/x"), PostgresEngine)
    assert isinstance(open_engine(tmp_path / "labels.sqlite"), SQLiteEngine)
    assert PostgresEngine("").sql("a = ? AND b LIKE '%'") == "a = %s AND b LIKE '%%'"


def test_setup_gives_the_app_role_its_tables_and_nothing_more(database):
    import psycopg

    from comprehension_analysis.rater_tool.db_setup import apply, statements

    LabelStore(database)  # the tables
    with psycopg.connect(database, autocommit=True) as db:
        first = apply(db, statements(None))
        assert first[0].endswith("CREATE ROLE rater_tool_app WITH LOGIN")
        assert apply(db, statements(None))[0] == (
            "already there: CREATE ROLE rater_tool_app WITH LOGIN"
        )
        db.execute("SET ROLE rater_tool_app")
        db.execute("INSERT INTO session_guard VALUES ('x', 1)")
        db.execute("DELETE FROM session_guard WHERE session_id = 'x'")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute("DROP TABLE labels")


def test_setup_maps_only_an_iam_role():
    from comprehension_analysis.rater_tool.db_setup import statements

    arn = "arn:aws:iam::123456789012:role/rater-tool-FunctionRole-ABC"
    assert f"AWS IAM GRANT rater_tool_app TO '{arn}'" in statements(arn)
    for bad in ("arn:aws:iam::123456789012:user/liam", "x'; DROP TABLE labels; --"):
        with pytest.raises(ValueError, match="isn't an IAM role ARN"):
            statements(bad)


def test_a_dry_runs_session_can_be_removed(tmp_path, capsys):
    store = LabelStore(tmp_path / "labels.sqlite")
    window = timedelta(days=7)
    store.claim_first(["s1"], "ana", limit=2, window=window, available=lambda _: True)
    store.set_label("s1", "ana", 1, "delivery", "main:1", True)
    store.claim_first(["s2"], "ana", limit=2, window=window, available=lambda _: True)
    db_check.main([str(tmp_path / "labels.sqlite"), "--remove-session", "s1"])
    assert "Removed 4 rows" in capsys.readouterr().out  # claim, label, history, guard
    assert [c.session_id for c in store.claims()] == ["s2"]
    assert store.claim_first(["s1"], "ben", limit=2, window=window, available=lambda _: True)


def test_a_connection_that_went_away_while_idle_is_replaced(database, monkeypatch):
    from comprehension_analysis.rater_tool import database as engines

    store = LabelStore(database)
    store.claims()  # leaves one connection idle in the pool
    ((idle, _),) = store.engine._idle
    idle.close()  # what a frozen Lambda's connection can come back as
    assert store.claims() == []
    ((alive, _),) = store.engine._idle
    monkeypatch.setattr(engines, "PING_AFTER", 0)
    alive.pgconn.finish()  # gone without psycopg noticing: only a query finds out
    assert store.claims() == []
    assert store.engine._idle[0][0] is not alive
