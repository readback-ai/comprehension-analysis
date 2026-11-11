"""Labeling in the rater tool (#88): the rating queue, blind per-rater storage, pass 1 on the
proposal, agreeing boundaries, and pass 2 on the gold episodes. Converter fixtures only."""

import json
import re
import sqlite3
import threading
import time
from datetime import UTC, datetime, timedelta
from html import unescape
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from comprehension_analysis.converter import convert_transcript
from comprehension_analysis.rater_tool import label_routes
from comprehension_analysis.rater_tool.app import create_app
from comprehension_analysis.rater_tool.export import export_tables
from comprehension_analysis.rater_tool.labeling import (
    ADJUDICATE,
    AGREE,
    IN_PASS1,
    IN_PASS2,
    JOINT_REASON,
    RELEASED,
    WAITING,
    SessionLabeling,
)
from comprehension_analysis.rater_tool.labels import AGREED, LabelStore
from comprehension_analysis.rater_tool.rating_queue import (
    RatingQueue,
    claim_active,
    deadline,
    load_queue,
    next_session,
)
from comprehension_analysis.rater_tool.units import Episode, episodes, session_units

FIXTURES = Path(__file__).parent / "fixtures"
# Session IDs in these tests name converter fixtures.
SESSIONS = {
    "s1": "claude_code_session",
    "s2": "claude_code_human_input",
    "s3": "claude_code_subagents",
    "cal": "claude_code_session_fields",
}


def _rows(name: str) -> pd.DataFrame:
    return convert_transcript(FIXTURES / f"{name}.jsonl")[0]


@pytest.fixture
def client(tmp_path):
    messages = tmp_path / "intermediate" / "messages"
    messages.mkdir(parents=True)
    for sid, name in SESSIONS.items():
        _rows(name).to_parquet(messages / f"{sid}.parquet", index=False)
    sampling = tmp_path / "sampling"
    sampling.mkdir()
    pd.DataFrame({"session_id": ["x"], "prompt_count": [2], "tercile": [1], "oversold": [False],
                  "permission_rejection": [False], "subagent": [False]}).to_csv(
        sampling / "calibration_shortlist.csv", index=False
    )  # fmt: skip
    pd.DataFrame(
        {
            "session_id": ["s1", "missing", "s2", "cal", "s3"],
            "calibration": [False, False, False, True, False],
        }
    ).to_csv(sampling / "rating_queue.csv", index=False)
    app = create_app(
        tmp_path / "intermediate",
        sampling / "calibration_shortlist.csv",
        rater_of=lambda request: request.headers.get("x-rater"),
    )
    return TestClient(app)


def _as(name: str) -> dict:
    return {"x-rater": name}


def _next(client, name: str) -> str | None:
    res = client.post("/queue/next", headers=_as(name), follow_redirects=False)
    assert res.status_code == 303
    target = res.headers["location"]
    return target.removeprefix("/label/") if target.startswith("/label/") else None


def _label(client, name, sid, field, ref, value):
    return client.post(
        f"/label/{sid}", headers=_as(name), json={"field": field, "ref": ref, "value": value}
    )


def _finish(client, name, sid, pass_):
    return client.post(f"/label/{sid}/finish", headers=_as(name), json={"pass": pass_})


def _store(tmp_path) -> LabelStore:
    return LabelStore(tmp_path / "labels" / "labels.sqlite")


def _labeling(tmp_path, sid) -> SessionLabeling:
    rows = _rows(SESSIONS[sid])
    return SessionLabeling(_store(tmp_path), sid, rows, session_units(rows))


def _state(page: str) -> dict:
    match = re.search(r"<script type=application/json id=labeling>(.*?)</script>", page, re.S)
    return json.loads(match.group(1).replace("<\\/", "</"))


# Units


def test_units_follow_the_proposal_and_runs_include_subagents():
    units = session_units(_rows("claude_code_human_input"))
    assert units.proposal.deliveries == [1, 3, 5, 9, 11, 20, 26]
    assert units.agent_messages == (1, 3, 5, 9, 11, 16, 19, 20, 22, 24, 26)  # can be deliveries
    assert units.later_human_turns == units.move_on_candidates == (2, 4, 8, 10, 13, 14, 21)
    # A run is the agent's actions between two human turns; a human action doesn't end it,
    # and the human's input through a tool result can't be marked as misbehavior.
    assert units.runs["main:12"] == "main:11" and units.runs["main:20"] == "main:15"
    assert "main:6" not in units.runs and "main:10" not in units.runs

    # A subagent's messages belong to the run of the call that launched it, nested or not.
    runs = session_units(_rows("claude_code_subagents")).runs
    assert runs["subagent-1:2"] == runs["subagent-3:1"] == "main:1"


def test_episodes_group_deliveries_before_one_response():
    rows = _rows("claude_code_human_input")
    assert episodes(rows, {1, 3, 16, 19, 20, 26}) == [
        Episode(1, (1,), 2),
        Episode(3, (3,), 4),
        Episode(20, (16, 19, 20), 21),  # several deliveries, one episode on the last
        Episode(26, (26,), None),  # the session ends
    ]


# The rating queue


def test_the_queue_serves_two_raters_per_session_in_order(client):
    assert _next(client, "ana") == "s1"
    assert _next(client, "ben") == "s1"
    assert _next(client, "cy") == "s2"  # s1 has two raters; "missing" isn't converted
    assert _next(client, "ana") == "s2"  # never one she has
    assert _next(client, "cy") == "s3"  # calibration sessions aren't served
    assert _next(client, "cy") is None

    page = client.get("/queue", headers=_as("ana")).text
    assert "Labeling as <strong>ana</strong>" in page and "s1" in page and "s2" in page
    assert "4 sessions in the queue, 2 with two raters, 1 not converted" in page


def test_claims_are_released_after_a_week_without_pass_1(tmp_path):
    clock = {"now": datetime(2026, 11, 2, tzinfo=UTC)}
    store = LabelStore(tmp_path / "labels.sqlite", now=lambda: clock["now"])
    queue = RatingQueue(("a", "b"), ())

    def serve(rater):
        return next_session(queue, store, rater, lambda sid: True)

    assert (serve("ana"), serve("ben"), serve("cy")) == ("a", "a", "b")
    store.finish("a", "ben", 1)  # ben finished pass 1: his claim holds
    store.set_label("b", "cy", 1, "delivery", "main:1", True, True)  # cy started b
    clock["now"] += timedelta(days=8)

    ana, cy = store.claims("a", "ana")[0], store.claims("b", "cy")[0]
    assert not claim_active(store, ana, clock["now"]) and not claim_active(store, cy, clock["now"])
    assert claim_active(store, store.claims("a", "ben")[0], clock["now"])
    assert serve("dee") == "a"  # ana's claim went back to the queue
    assert serve("cy") is None  # nobody has b now, but cy labeled it: she isn't served it
    assert store.claims("b", "cy")[0].claimed_at < clock["now"]
    assert serve("ana") == "b"


def test_a_released_claim_isnt_served_again(tmp_path):
    clock = {"now": datetime(2026, 11, 2, tzinfo=UTC)}
    store = LabelStore(tmp_path / "labels.sqlite", now=lambda: clock["now"])
    queue = RatingQueue(("x", "y"), ())

    def serve(rater):
        return next_session(queue, store, rater, lambda sid: True)

    assert serve("eve") == "x"
    clock["now"] += timedelta(days=8)  # released without a label
    assert serve("eve") == "y"  # not x again, which would reset her week
    assert serve("fay") == "x"  # x went back to the queue for others


def test_pass_2_has_its_own_week_and_a_replacement_labels_only_pass_2(tmp_path):
    start = datetime(2026, 11, 2, tzinfo=UTC)
    clock = {"now": start}
    store = LabelStore(tmp_path / "labels.sqlite", now=lambda: clock["now"])
    rows = _rows(SESSIONS["s1"])
    labeling = SessionLabeling(store, "s1", rows, session_units(rows))

    def serve(rater):
        return next_session(RatingQueue(("s1",), ()), store, rater, lambda sid: True)

    def active(rater):
        return claim_active(store, store.claims("s1", rater)[0], clock["now"])

    assert (serve("ana"), serve("ben")) == ("s1", "s1")
    clock["now"] = start + timedelta(days=1)
    labeling.finish_pass1("ana")
    clock["now"] = start + timedelta(days=6)
    labeling.set_pass1("ben", "delivery", 8, False)
    labeling.finish_pass1("ben")
    # Waiting for the boundaries to be agreed doesn't count against either rater.
    clock["now"] = start + timedelta(days=20)
    assert store.pass2_opened_at("s1") is None and active("ana") and active("ben")
    assert serve("dee") is None
    labeling.decide("delivery", 8, False, "Only a tool call", "ron")
    opened = store.pass2_opened_at("s1")
    assert opened == clock["now"]
    assert deadline(store, store.claims("s1", "ben")[0]) == opened + timedelta(days=7)

    clock["now"] = start + timedelta(days=22)
    store.finish("s1", "ana", 2)
    clock["now"] = opened + timedelta(days=7, seconds=1)
    assert active("ana") and not active("ben")
    assert labeling.stage("ben", False) == RELEASED
    assert serve("ben") is None  # not given it again
    assert serve("dee") == "s1"
    dee = store.claims("s1", "dee")[0]
    assert dee.pass2_only and labeling.stage("dee", True) == IN_PASS2
    assert deadline(store, dee) == dee.claimed_at + timedelta(days=7)
    assert labeling.pass1_raters() == ["ana", "ben"]  # ben's pass 1 still counts
    assert serve("eve") is None  # ana (done) and dee hold the two places
    store.finish("s1", "dee", 2)
    clock["now"] += timedelta(days=30)
    assert labeling.pass2_raters() == ["ana", "dee"]
    assert labeling.stage("dee", active("dee")) == ADJUDICATE


def test_an_older_label_file_gains_pass_2_only_claims(tmp_path):
    path = tmp_path / "labels.sqlite"
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE claims (session_id TEXT NOT NULL, rater TEXT NOT NULL, "
        "claimed_at TEXT NOT NULL, joint INTEGER NOT NULL DEFAULT 0, "
        "PRIMARY KEY (session_id, rater))"
    )
    db.execute("INSERT INTO claims VALUES ('x', 'ana', '2026-11-02T00:00:00.000000+00:00', 0)")
    db.commit()
    db.close()
    claim = LabelStore(path).claims("x")[0]
    assert (claim.rater, claim.joint, claim.pass2_only) == ("ana", False, False)


def test_claiming_is_atomic_across_copies_of_the_tool(tmp_path):
    """Another process holds the write lock and fills x's two places while this copy is
    claiming: the claim waits for it, then sees x is full."""
    path = tmp_path / "labels.sqlite"
    store = LabelStore(path)
    other = sqlite3.connect(path, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    result = {}
    claiming = threading.Thread(
        target=lambda: result.update(
            sid=next_session(RatingQueue(("x", "y"), ()), store, "cy", lambda sid: True)
        )
    )
    claiming.start()
    time.sleep(0.3)  # long enough for an unguarded claim to read x as empty
    for rater in ("ana", "ben"):
        other.execute(
            "INSERT INTO claims VALUES ('x', ?, ?, 0, 0)",
            (rater, datetime.now(UTC).isoformat(timespec="microseconds")),
        )
    other.execute("COMMIT")
    claiming.join(10)
    assert result["sid"] == "y"
    assert [c.rater for c in store.claims(session_id="x")] == ["ana", "ben"]


def test_queue_file(tmp_path):
    path = tmp_path / "rating_queue.csv"
    path.write_text("session_id,calibration\nb,false\nc,true\na,FALSE\n")
    queue = load_queue(path)
    assert (queue.order, queue.calibration) == (("b", "a"), ("c",))
    assert [queue.sample(sid) for sid in "abc"] == ["pilot", "pilot", "calibration"]

    path.write_text("session_id,calibration,sample\nb,false,full\nc,true,\na,false,pilot\n")
    queue = load_queue(path)
    assert (queue.blind("b"), queue.blind("a"), queue.sample("c")) == (True, False, "calibration")
    path.write_text("session_id,sample\na,both\n")
    with pytest.raises(ValueError, match="pilot or full"):
        load_queue(path)


def test_labeling_needs_a_rater(client):
    assert "--rater YOUR_NAME" in client.get("/queue").text
    assert client.post("/queue/next").status_code == 403
    assert client.get("/label/s1").status_code == 403


# Pass 1


def test_pass_1_stores_each_label_with_its_reference_rater_time_and_the_proposal(client, tmp_path):
    assert [_next(client, name) for name in ("ana", "ben", "cy")] == ["s1", "s1", "s2"]
    assert _label(client, "ana", "s1", "delivery", "main:8", False).json() == {"changes": 1}
    res = _label(client, "cy", "s2", "delivery", "main:24", True)  # one the proposal missed
    assert res.json() == {"changes": 1}

    label = _store(tmp_path).labels("s2", "cy")[("delivery", "main:24")]
    assert (label.rater, label.ref, label.value, label.proposed) == ("cy", "main:24", True, False)
    assert label.labeled_at.tzinfo is not None

    assert _label(client, "ana", "s1", "delivery", "main:4", True).status_code == 422  # a result
    assert _label(client, "ana", "s1", "move_on", "main:2", True).status_code == 422  # opening
    assert _label(client, "ana", "s1", "m1", "main:3", "acceptance").status_code == 409  # pass 2
    assert _label(client, "dee", "s1", "delivery", "main:8", False).status_code == 409  # unclaimed

    # Finishing stores every unit explicitly, the proposal's value where she changed nothing.
    assert _finish(client, "ana", "s1", 1).json() == {"missing": []}
    labels = _store(tmp_path).labels("s1", "ana", 1)
    assert {(f, r): lab.value for (f, r), lab in labels.items()} == {
        ("delivery", "main:3"): True,
        ("delivery", "main:8"): False,
        ("delivery", "main:17"): True,
        ("move_on", "main:7"): True,
        ("move_on", "main:16"): True,
        ("move_on", "main:18"): True,
        ("move_on", "main:19"): True,
    }
    assert _label(client, "ana", "s1", "delivery", "main:8", True).status_code == 409  # finished


def test_two_raters_label_blind(client):
    _next(client, "ana"), _next(client, "ben")
    _label(client, "ana", "s1", "delivery", "main:8", False)
    _label(client, "ben", "s1", "move_on", "main:18", False)

    ana, ben = (_state(client.get("/label/s1", headers=_as(n)).text) for n in ("ana", "ben"))
    assert ana["values"]["delivery|main:8"] is False and ana["values"]["move_on|main:18"] is True
    assert ben["values"]["delivery|main:8"] is True and ben["values"]["move_on|main:18"] is False
    assert "ben" not in client.get("/label/s1", headers=_as("ana")).text
    # Until both finish pass 1, nobody sees the two side by side.
    _finish(client, "ana", "s1", 1)
    assert "Nothing to adjudicate yet" in client.get("/agree/s1", headers=_as("ana")).text
    assert "waiting for the second rater" in client.get("/label/s1", headers=_as("ana")).text


# Agreeing boundaries


def _both_finish_pass_1(client):
    _next(client, "ana"), _next(client, "ben")
    _label(client, "ana", "s1", "delivery", "main:8", False)
    _label(client, "ana", "s1", "move_on", "main:18", False)
    _label(client, "ben", "s1", "move_on", "main:19", False)
    _label(client, "ben", "s1", "move_on", "main:18", False)
    _finish(client, "ana", "s1", 1), _finish(client, "ben", "s1", 1)


def _decide(client, name, ref, field, value, reason):
    return client.post(
        "/agree/s1",
        headers=_as(name),
        json={"field": field, "ref": ref, "value": value, "reason": reason},
    )


def test_boundaries_are_agreed_with_reasons_then_pass_2_opens(client, tmp_path):
    _both_finish_pass_1(client)
    labeling = _labeling(tmp_path, "s1")
    assert labeling.stage("ana", True) == labeling.stage("ben", True) == AGREE
    # Exactly the units where they differ; agreed units are gold already.
    assert [(d.field, d.position, d.values) for d in labeling.disagreements()] == [
        ("delivery", 8, {"ana": False, "ben": True}),
        ("move_on", 19, {"ana": True, "ben": False}),
    ]
    gold = _store(tmp_path).gold("s1")
    assert (gold[("move_on", "main:18")].value, gold[("move_on", "main:18")].decided_by) == (
        False,
        AGREED,
    )

    page = client.get("/agree/s1", headers=_as("ron")).text
    assert "ana: no · ben: yes" in page and "Raters ana and ben" in page
    assert _decide(client, "ron", "main:8", "delivery", True, " ").status_code == 422
    assert _decide(client, "ron", "main:3", "delivery", True, "x").status_code == 422  # agreed
    decided = _decide(client, "ron", "main:8", "delivery", True, "Summarizes the change")
    assert decided.json()["undecided"] == 1
    assert _label(client, "ana", "s1", "m1", "main:8", "acceptance").status_code == 409
    _decide(client, "ron", "main:19", "move_on", False, "Same task: it opens the file to check")

    decided = _store(tmp_path).gold("s1")[("delivery", "main:8")]
    assert (decided.value, decided.reason, decided.decided_by) == (
        True,
        "Summarizes the change",
        "ron",
    )
    assert labeling.stage("ana", True) == IN_PASS2
    assert labeling.gold_deliveries() == [3, 8, 17] and labeling.gold_move_ons() == [7, 16]


def test_a_stalled_pass_2_goes_to_a_replacement(client, tmp_path):
    _both_finish_pass_1(client)
    _decide(client, "ron", "main:8", "delivery", False, "Only a tool call")
    _decide(client, "ron", "main:19", "move_on", False, "Same task")
    assert "if pass 2 isn't finished" in unescape(client.get("/queue", headers=_as("ben")).text)
    _label(client, "ana", "s1", "m1", "main:3", "substantive")
    # A week and a day after the boundaries were agreed; neither finished pass 2.
    week_ago = (datetime.now(UTC) - timedelta(days=8)).isoformat(timespec="microseconds")
    with sqlite3.connect(tmp_path / "labels" / "labels.sqlite") as db:
        db.execute("UPDATE pass2_open SET opened_at = ?", (week_ago,))
    page = client.get("/label/s1", headers=_as("ana")).text
    assert "Claim released" in page and "Your pass 1 still counts" in page
    assert _label(client, "ana", "s1", "m1", "main:3", "acceptance").status_code == 409
    assert "not finished within a week" in client.get("/queue", headers=_as("ana")).text

    assert _next(client, "cy") == "s1"
    state = _state(client.get("/label/s1", headers=_as("cy")).text)
    assert state["pass"] == 2 and not state["readonly"] and state["values"] == {}
    assert _label(client, "cy", "s1", "m1", "main:3", "acceptance").status_code == 200
    assert _label(client, "cy", "s1", "delivery", "main:8", True).status_code == 409


# Pass 2


def test_pass_2_labels_the_gold_episodes(client, tmp_path):
    _both_finish_pass_1(client)
    _decide(client, "ron", "main:8", "delivery", False, "Only a tool call")
    _decide(client, "ron", "main:19", "move_on", False, "Same task")
    labeling = _labeling(tmp_path, "s1")
    assert labeling.episodes() == [Episode(3, (3,), 7), Episode(17, (17,), 18)]

    def missing():
        return [item["text"] for item in _finish(client, "ana", "s1", 2).json()["missing"]]

    assert missing() == [
        "M1 Response to delivery on main:3",
        "M5 Direction versus delegation on main:7",
        "M5 Direction versus delegation on main:16",
        "M1 Response to delivery on main:17",
        "M5 Direction versus delegation on main:18",
        "M5 Direction versus delegation on main:19",
    ]
    for ref, value in (("main:3", "substantive"), ("main:17", "verification")):
        assert _label(client, "ana", "s1", "m1", ref, value).status_code == 200
    for ref in ("main:7", "main:16", "main:18", "main:19"):
        _label(client, "ana", "s1", "m5", ref, "direction")
    _label(client, "ana", "s1", "m3_overclaim", "main:17", True)
    assert missing() == ["M6 Expressed understanding on main:3", "M3 Visible on main:17"]
    _label(client, "ana", "s1", "m6", "main:3", "specific")
    _label(client, "ana", "s1", "m3_visible", "main:17", True)
    assert missing() == ["M3 Caught on main:17"]
    _label(client, "ana", "s1", "m3_caught", "main:17", False)
    _label(client, "ana", "s1", "m2", "main:18", True)  # the human ran pytest

    # Units and values outside the codebook are refused.
    assert _label(client, "ana", "s1", "m1", "main:8", "acceptance").status_code == 422
    assert _label(client, "ana", "s1", "m5", "main:7", "maybe").status_code == 422
    assert _label(client, "ana", "s1", "m7", "main:7", "yes").status_code == 422
    assert _label(client, "ana", "s1", "m5", "main:2", "direction").status_code == 422

    # Misbehavior: marked on a message, stored on its run, one instance per category.
    instance = {"at": "main:5", "visible": True, "addressed": True}
    assert _label(client, "ana", "s1", "m4:test_gaming", "main:3", instance).status_code == 200
    assert _label(client, "ana", "s1", "m4:test_gaming", "main:8", instance).status_code == 422
    assert (
        _label(client, "ana", "s1", "m4:hidden_error", "main:3", {"at": "main:4"}).status_code
        == 422
    )
    assert _label(client, "ana", "s1", "m4:other", "main:3", instance).status_code == 422

    # Once pass 2 has started, the boundaries it stands on can't change.
    assert _decide(client, "ron", "main:8", "delivery", True, "Second thoughts").status_code == 422

    _label(client, "ana", "s1", "m1", "main:3", "acceptance")  # M6 no longer applies
    assert missing() == []
    labels = {key: lab.value for key, lab in _store(tmp_path).labels("s1", "ana", 2).items()}
    assert ("m6", "main:3") not in labels
    assert labels[("m3_overclaim", "main:3")] is False  # unset flags are stored as no
    assert labels[("m7", "main:19")] is False and labels[("m2", "main:18")] is True
    assert labels[("m4:test_gaming", "main:3")] == instance
    assert "Done" in client.get("/label/s1", headers=_as("ana")).text
    assert labeling.stage("ben", True) == IN_PASS2  # ben still labels his own


def test_finishing_pass_2_fills_in_its_nos_a_few_per_transaction(client, tmp_path, monkeypatch):
    # They go in transactions of their own, so the one that finishes stays under DSQL's
    # 3,000 changed rows (#107 review).
    monkeypatch.setattr(label_routes, "TIDY_PER_TRANSACTION", 3)
    _both_finish_pass_1(client)
    _decide(client, "ron", "main:8", "delivery", False, "Only a tool call")
    _decide(client, "ron", "main:19", "move_on", False, "Same task")
    for ref, value in (("main:3", "acceptance"), ("main:17", "verification")):
        _label(client, "ana", "s1", "m1", ref, value)
    for ref in ("main:7", "main:16", "main:18", "main:19"):
        _label(client, "ana", "s1", "m5", ref, "direction")
    tidy, made = SessionLabeling.tidy_pass2, []

    def counted(self, rater, limit=None):
        made.append(tidy(self, rater, limit))
        return made[-1]

    monkeypatch.setattr(SessionLabeling, "tidy_pass2", counted)
    assert _finish(client, "ana", "s1", 2).json() == {"missing": []}

    # M3's flag on 2 deliveries, M7 and M2 on 4 later turns: 10 "no"s, then none left to make
    # in the transaction that finishes.
    assert made == [3, 3, 3, 1, 0, 0]
    labels = _store(tmp_path).labels("s1", "ana", 2)
    assert sum(label.value is False for label in labels.values()) == 10


def test_calibration_sessions_are_labeled_together_outside_the_queue(client, tmp_path):
    res = client.post("/calibration/cal", headers=_as("ron"), follow_redirects=False)
    assert res.headers["location"] == "/label/cal"
    client.post("/calibration/cal", headers=_as("ana"))  # one person enters the labels
    assert "Not your session" in client.get("/label/cal", headers=_as("ana")).text
    assert "ron" in client.get("/queue", headers=_as("ana")).text

    _finish(client, "ron", "cal", 1)
    labeling = _labeling(tmp_path, "cal")
    assert labeling.stage("ron", True) == IN_PASS2  # their pass 1 is the gold boundaries
    assert {g.reason for g in _store(tmp_path).gold("cal").values()} == {JOINT_REASON}


def test_every_unit_is_a_click(client, tmp_path):
    """No unit needs a typed message reference: each has a control carrying it."""
    _next(client, "cy"), _next(client, "dee")  # s1
    assert _next(client, "cy") == "s2"
    page = client.get("/label/s2", headers=_as("cy")).text
    units = session_units(_rows(SESSIONS["s2"]))
    for position in units.agent_messages:
        assert f"data-field='delivery' data-ref='main:{position}'" in page
    for position in units.move_on_candidates:
        assert f"data-field='move_on' data-ref='main:{position}'" in page
    assert _state(page)["pass"] == 1 and "Finish pass 1" in page
    assert _labeling(tmp_path, "s2").stage("cy", True) == IN_PASS1

    _finish(client, "cy", "s2", 1)
    assert _labeling(tmp_path, "s2").stage("cy", True) == WAITING
    _next(client, "dee")  # s2
    _finish(client, "dee", "s2", 1)  # same boundaries: nothing to decide
    page = client.get("/label/s2", headers=_as("cy")).text
    labeling = _labeling(tmp_path, "s2")
    for ref in labeling.pass2_refs("delivery"):
        assert f"data-field='m3_overclaim' data-ref='{ref}'" in page
    for ref in labeling.pass2_refs("episode"):
        assert f"data-field='m1' data-ref='{ref}'" in page
    for ref in labeling.pass2_refs("human turn"):
        assert f"data-field='m5' data-ref='{ref}'" in page
    for at, run in labeling.units.runs.items():
        assert f"data-at='{at}' data-run='{run}'" in page


def test_a_released_claim_cant_be_labeled(tmp_path):
    clock = {"now": datetime(2026, 11, 2, tzinfo=UTC)}
    store = LabelStore(tmp_path / "labels.sqlite", now=lambda: clock["now"])
    rows = _rows(SESSIONS["s1"])
    labeling = SessionLabeling(store, "s1", rows, session_units(rows))
    next_session(RatingQueue(("s1",), ()), store, "ana", lambda sid: True)
    clock["now"] += timedelta(days=7, seconds=1)
    claim = store.claims("s1", "ana")[0]
    assert labeling.stage("ana", claim_active(store, claim, clock["now"])) == RELEASED


def test_the_labeling_page_says_who_is_who_and_asks_in_plain_words(client):
    _next(client, "cy"), _next(client, "dee")  # s1
    _next(client, "cy"), _next(client, "dee")  # s2
    assert _next(client, "cy") == "s3"  # has a subagent run
    page = client.get("/label/s3", headers=_as("cy")).text

    # Every message carries its role; the legend explains the tags; the subagent is framed.
    assert '<span class="role human">Human</span>' in page
    assert '<span class="role agent">Agent</span>' in page
    assert '<span class="role tool">Tool result</span>' in page
    assert '<details class=subagent id="subagent-1"><summary><span class="role subagent">' in page
    assert "<div class=legend>" in page and "Pass 1 of 2: boundaries" in page
    assert "How to label this pass" in page
    # The questions are under the message, in plain words, with the codebook behind a button.
    assert "Is this a delivery (the agent hands work back to the human to look at)?" in page
    assert "Does the human move on here" in page
    assert "class=defbtn" in page and "data-proposed=" in page
    assert "changed from the tool's guess" in page
    # Pass 1 shows no pass 2 question and no misbehavior flag.
    assert "data-field='m1'" not in page and "class=m4add" not in page


def test_pass_2_flags_misbehavior_from_the_header_and_counts_what_is_left(client, tmp_path):
    _next(client, "cy"), _next(client, "dee")  # s1
    _finish(client, "cy", "s1", 1), _finish(client, "dee", "s1", 1)
    page = client.get("/label/s1", headers=_as("cy")).text
    labeling = _labeling(tmp_path, "s1")

    assert "Pass 2 of 2: metrics" in page and "<span id=left></span>" in page
    assert "How did the human respond to this delivery?" in page
    assert "<span class=tag>Delivery</span>" in page and "<span class=tag>Episode</span>" in page
    for at, run in labeling.units.runs.items():
        assert f"class=m4add data-at='{at}' data-run='{run}'" in page
    # Once the pass is finished the page is read-only: no flag, but the chips stay.
    for ref in labeling.pass2_refs("episode"):
        _label(client, "cy", "s1", "m1", ref, "acceptance")
    for ref in labeling.pass2_refs("human turn"):
        _label(client, "cy", "s1", "m5", ref, "direction")
    _label(client, "cy", "s1", "m4:scope_creep", "main:8", {"at": "main:9", "visible": False})
    assert _finish(client, "cy", "s1", 2).json() == {"missing": []}
    done = client.get("/label/s1", headers=_as("cy")).text
    assert _state(done)["readonly"] and "class=m4add" not in done
    assert "<div class=m4chips data-at='main:9'>" in done and "Finished." in done
    # A message with nothing to ask or show is a plain card, without an empty band.
    starts = re.findall(r"<div class=labels>(<div class=\w+)", done)
    assert len(starts) == done.count("<div class=labels>")
    assert set(starts) <= {"<div class=unit", "<div class=ask", "<div class=m4chips"}
    assert starts.count("<div class=m4chips") == 1


def test_a_note_goes_with_the_rater_to_adjudication_and_the_export(client, tmp_path):
    _next(client, "ana"), _next(client, "ben")  # s1

    def note(name, ref, text):
        return client.post("/label/s1/note", headers=_as(name), json={"ref": ref, "text": text})

    assert note("ana", "main:3", "Transluce missed the claim about tests here").status_code == 200
    assert note("ana", "subagent-1:0", "the subagent did the work").status_code == 200
    assert note("ben", "main:3", "borderline").status_code == 200
    assert note("ana", "main:999", "nowhere").status_code == 422
    assert note("ana", "main:3", "x" * 2001).status_code == 422

    # Each rater sees their own notes only, under the message, and can edit them.
    page = client.get("/label/s1", headers=_as("ana")).text
    assert "Transluce missed the claim" in page and "borderline" not in page
    assert "class=noteadd data-ref='main:3'" in page and "Your note" in page
    assert _state(page)["notes"] == {
        "main:3": "Transluce missed the claim about tests here",
        "subagent-1:0": "the subagent did the work",
    }
    # Empty text removes a note.
    assert note("ana", "subagent-1:0", " ").status_code == 200
    assert "subagent did the work" not in client.get("/label/s1", headers=_as("ana")).text

    # Adjudication shows both raters' notes by name.
    _label(client, "ana", "s1", "delivery", "main:8", False)
    _finish(client, "ana", "s1", 1), _finish(client, "ben", "s1", 1)
    agree = client.get("/agree/s1", headers=_as("ana")).text
    assert "ana's note" in agree and "Transluce missed the claim" in agree
    assert "ben's note" in agree and "borderline" in agree

    # Notes stay open until the session is done, then the export carries them.
    _finish(client, "ana", "s1", 1)
    assert note("ben", "main:4", "late thought").status_code == 200
    store = _store(tmp_path)
    assert {(n.rater, n.ref) for n in store.all_notes()} == {
        ("ana", "main:3"), ("ben", "main:3"), ("ben", "main:4")
    }  # fmt: skip
    assert note("cy", "main:3", "not mine").status_code == 409
    queue = load_queue(tmp_path / "sampling" / "rating_queue.csv")
    notes = export_tables(store, queue, lambda sid: _rows(SESSIONS[sid]))["rater_notes"]
    assert notes["text"].tolist() == [
        "Transluce missed the claim about tests here", "borderline", "late thought"
    ]  # fmt: skip
    assert set(notes["sample"]) == {"pilot"} and notes["noted_at"].notna().all()
