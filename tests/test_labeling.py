"""Labeling in the rater tool (#88): the rating queue, blind per-rater storage, pass 1 on the
proposal, agreeing boundaries, pass 2 on the gold episodes (which a queue session's rater
starts ahead of the boundaries being agreed), and calibration sessions, which every rater
labels. Converter fixtures only."""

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
    DONE,
    IN_PASS1,
    IN_PASS2,
    RELEASED,
    WAITING,
    WAITING2,
    LabelError,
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
from comprehension_analysis.rater_tool.units import (
    Episode,
    episodes,
    position_of,
    session_units,
)

FIXTURES = Path(__file__).parent / "fixtures"
# Session IDs in these tests name converter fixtures.
SESSIONS = {
    "s1": "claude_code_session",
    "s2": "claude_code_human_input",
    "s3": "claude_code_subagents",
    "cal": "claude_code_calibration",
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


def _label(client, name, sid, field, ref, value, basis=None):
    """`basis` is what a pass 2 page sends with each answer: the boundaries it was built on."""
    body = {"field": field, "ref": ref, "value": value}
    return client.post(
        f"/label/{sid}", headers=_as(name), json=body if basis is None else {**body, "basis": basis}
    )


def _finish(client, name, sid, pass_, basis=None):
    body = {"pass": pass_} if basis is None else {"pass": pass_, "basis": basis}
    return client.post(f"/label/{sid}/finish", headers=_as(name), json=body)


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
    assert (claim.rater, claim.calibration, claim.pass2_only) == ("ana", False, False)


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
    # Until both finish pass 1, nobody sees the two side by side. She goes on to pass 2 on
    # her own boundaries, and still has nothing of his on her page.
    _finish(client, "ana", "s1", 1)
    assert "Nothing to adjudicate yet" in client.get("/agree/s1", headers=_as("ana")).text
    page = client.get("/label/s1", headers=_as("ana")).text
    assert _state(page)["pass"] == 2 and "ben" not in page


# Agreeing boundaries


def _both_finish_pass_1(client):
    _next(client, "ana"), _next(client, "ben")
    _label(client, "ana", "s1", "delivery", "main:8", False)
    _label(client, "ana", "s1", "move_on", "main:18", False)
    _label(client, "ben", "s1", "move_on", "main:19", False)
    _label(client, "ben", "s1", "move_on", "main:18", False)
    _finish(client, "ana", "s1", 1), _finish(client, "ben", "s1", 1)


def _decide(client, name, ref, field, value, reason, sid="s1", basis=None):
    """`basis` is what the page comparing pass 2 sends with each decision, like `_label`."""
    body = {"field": field, "ref": ref, "value": value, "reason": reason}
    return client.post(
        f"/agree/{sid}", headers=_as(name), json=body if basis is None else {**body, "basis": basis}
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
    # Pass 2 can be labeled by now, but not finished until every difference is decided.
    assert _finish(client, "ana", "s1", 2).status_code == 409
    assert _store(tmp_path).pass2_opened_at("s1") is None
    _decide(client, "ron", "main:19", "move_on", False, "Same task: it opens the file to check")

    decided = _store(tmp_path).gold("s1")[("delivery", "main:8")]
    assert (decided.value, decided.reason, decided.decided_by) == (
        True,
        "Summarizes the change",
        "ron",
    )
    assert labeling.stage("ana", True) == IN_PASS2
    assert labeling.gold_deliveries() == [3, 8, 17] and labeling.gold_move_ons() == [7, 16]


def test_the_adjudication_page_marks_what_is_still_undecided(client):
    """The PI's ask (Nov 17), after hunting for the one difference left in a long session:
    what is still to decide is marked, in the list at the top and under its message, and a
    button goes from one to the next."""
    _both_finish_pass_1(client)
    page = client.get("/agree/s1", headers=_as("ron")).text
    assert "<span id=undecided>2</span> of 2 undecided" in page
    assert "<button type=button class=next id=next>Next undecided</button>" in page
    assert page.count("<div class=lab ") == 2 and page.count(" data-todo>") == 4
    link = "<a class=ref href='#main-8' data-field='delivery' data-ref='main:8'"
    assert f"{link} data-todo>main:8</a>" in page

    _decide(client, "ron", "main:8", "delivery", True, "Summarizes the change")
    page = client.get("/agree/s1", headers=_as("ron")).text
    assert "<span id=undecided>1</span> of 2 undecided" in page
    # The decided one keeps its box, to change it, but is no longer marked.
    assert f"{link}>main:8</a>" in page
    assert "<div class=lab data-field='delivery' data-ref='main:8'>" in page
    assert "<div class=lab data-field='move_on' data-ref='main:19' data-todo>" in page
    assert page.count(" data-todo>") == 2

    _decide(client, "ron", "main:19", "move_on", False, "Same task")
    page = client.get("/agree/s1", headers=_as("ron")).text
    assert "<span id=undecided>0</span> of 2 undecided" in page and " data-todo>" not in page
    assert "<button type=button class=next id=next hidden>Next undecided</button>" in page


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

    _label(client, "ana", "s1", "m1", "main:3", "acceptance")  # M6 no longer applies
    assert missing() == []
    # Once a rater has finished pass 2, the boundaries it stands on can't change.
    again = _decide(client, "ron", "main:8", "delivery", True, "Second thoughts")
    assert again.status_code == 422 and "finished pass 2" in again.json()["detail"]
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


def test_finishing_pass_2_settles_its_gold_a_few_values_per_transaction(
    client, tmp_path, monkeypatch
):
    # The last rater's finish makes every agreed value gold, misbehavior included: in
    # transactions of a bounded size, the first of them the finish itself (#107 review).
    monkeypatch.setattr(label_routes, "SETTLE_PER_TRANSACTION", 4)
    _both_finish_pass_1(client)
    _decide(client, "ron", "main:8", "delivery", False, "Only a tool call")
    _decide(client, "ron", "main:19", "move_on", False, "Same task")
    for name in ("ana", "ben"):
        for ref, value in (("main:3", "acceptance"), ("main:17", "verification")):
            _label(client, name, "s1", "m1", ref, value)
        for ref in ("main:7", "main:16", "main:18", "main:19"):
            _label(client, name, "s1", "m5", ref, "direction")
        flag = {"at": "main:5", "visible": True, "addressed": True}
        _label(client, name, "s1", "m4:test_gaming", "main:3", flag)
    assert _finish(client, "ana", "s1", 2).json() == {"missing": []}
    settle, made = SessionLabeling.settle_pass2, []

    def counted(self, limit=None):
        made.append(settle(self, limit))
        return made[-1]

    monkeypatch.setattr(SessionLabeling, "settle_pass2", counted)
    assert _finish(client, "ben", "s1", 2).json() == {"missing": []}

    # M3's flag on 2 deliveries, M1 on 2 episodes, M5, M7 and M2 on 4 later turns, and the
    # misbehavior both marked: 17 values, 4 with the finish and the rest after it.
    assert made == [4, 4, 4, 4, 1, 0]
    gold = _store(tmp_path).gold("s1")
    assert sum(field not in ("delivery", "move_on") for field, _ in gold) == 17
    assert _labeling(tmp_path, "s1").pass2_adjudicated()


# Pass 2 ahead of the boundaries (#107, Nov 17): a queue session's rater goes from pass 1
# straight to pass 2, on their own boundaries, and finishes it once they are agreed.


def test_a_rater_labels_pass_2_without_waiting_for_the_second_rater(client, tmp_path):
    _next(client, "ana"), _next(client, "ben")
    _label(client, "ana", "s1", "delivery", "main:8", False)
    _finish(client, "ana", "s1", 1)
    labeling, store = _labeling(tmp_path, "s1"), _store(tmp_path)
    assert labeling.stage("ana", True) == WAITING and labeling.labels_ahead("ana")

    # Her page is pass 2 already, on her own boundaries: main:8 isn't a delivery to her, so
    # it has two episodes. It can't be finished yet, and her week for it hasn't started.
    page = client.get("/label/s1", headers=_as("ana")).text
    state = _state(page)
    assert state["pass"] == 2 and not state["readonly"] and "Ahead of the boundaries" in page
    assert "id=finish disabled" in page and "2 episodes, 2 deliveries, 4 human turns" in page
    assert "data-field='m1' data-ref='main:3'" in page
    assert "data-field='m1' data-ref='main:8'" not in page
    queue = client.get("/queue", headers=_as("ana")).text
    assert "pass 2 is open to label" in queue and "href='/label/s1'>label pass 2</a>" in queue
    for field, ref, value in (
        ("m1", "main:3", "substantive"),
        ("m6", "main:3", "specific"),
        ("m1", "main:17", "verification"),
        ("m3_overclaim", "main:17", True),
        ("m3_visible", "main:17", False),
        ("m5", "main:7", "direction"),
    ):
        assert _label(client, "ana", "s1", field, ref, value, state["basis"]).status_code == 200
    assert _label(client, "ana", "s1", "m1", "main:8", "acceptance").status_code == 422
    assert _finish(client, "ana", "s1", 2).status_code == 409
    assert store.pass2_opened_at("s1") is None
    assert deadline(store, store.claims("s1", "ana")[0]) is None

    # ben is still in pass 1: no pass 2 for him, and nothing of hers on his page.
    assert _label(client, "ben", "s1", "m1", "main:3", "acceptance").status_code == 409
    assert not re.search(r"\bana\b", client.get("/label/s1", headers=_as("ben")).text)

    # He finishes pass 1 with main:8 a delivery. The boundaries need agreeing, and meanwhile
    # each labels pass 2 on their own.
    _finish(client, "ben", "s1", 1)
    assert labeling.stage("ana", True) == labeling.stage("ben", True) == AGREE
    queue = client.get("/queue", headers=_as("ben")).text
    assert "href='/agree/s1'>agree boundaries</a>" in queue
    assert "href='/label/s1'>label pass 2</a>" in queue
    assert labeling.boundaries("ana").deliveries == (3, 17)
    assert labeling.boundaries("ben").deliveries == (3, 8, 17)
    for field, ref, value in (
        ("m1", "main:3", "acceptance"),
        ("m1", "main:8", "substantive"),
        ("m6", "main:8", "generic"),
        ("m3_overclaim", "main:8", True),
        ("m3_visible", "main:8", False),
        ("m1", "main:17", "verification"),
    ):
        assert _label(client, "ben", "s1", field, ref, value).status_code == 200
    page = client.get("/agree/s1", headers=_as("ana")).text
    assert "ana: no · ben: yes" in page and "Each decision goes straight into both" in page
    assert "Substantive" not in page  # the boundaries are compared, not what he labeled since

    # The one difference is decided her way, which agrees the boundaries. Her answers are as
    # they were; his on main:8 aren't asked for any more.
    hers = labeling.pass2_values("ana")
    assert (
        _decide(client, "ron", "main:8", "delivery", False, "Only a tool call").status_code == 200
    )
    assert labeling.stage("ana", True) == labeling.stage("ben", True) == IN_PASS2
    assert store.pass2_opened_at("s1") is not None and labeling.pass2_values("ana") == hers
    assert labeling.boundaries("ben") == labeling.boundaries("ana") == labeling.boundaries()
    page = client.get("/label/s1", headers=_as("ben")).text
    assert not re.search(r"data-field='m\w+' data-ref='main:8'", page)
    assert "Ahead of the boundaries" not in page and "id=finish>" in page
    assert _state(page)["explicit"] == []

    def missing(name):
        return [item["text"] for item in _finish(client, name, "s1", 2).json()["missing"]]

    assert missing("ana") == [
        "M5 Direction versus delegation on main:16",
        "M5 Direction versus delegation on main:18",
        "M5 Direction versus delegation on main:19",
    ]
    for name in ("ana", "ben"):
        for ref in ("main:7", "main:16", "main:18", "main:19"):
            _label(client, name, "s1", "m5", ref, "direction")
        assert missing(name) == []

    # Finishing dropped what he had answered on main:8, so the export has no label on a unit
    # the gold episodes don't have.
    assert not any(ref == "main:8" for _, ref in store.labels("s1", "ben", 2))
    queue = load_queue(tmp_path / "sampling" / "rating_queue.csv")
    labels = export_tables(store, queue, lambda sid: _rows(SESSIONS[sid]))["rater_labels"]
    assert not ((labels["pass"] == 2) & (labels["ref"] == "main:8")).any()
    assert set(labels[labels["pass"] == 2]["rater"]) == {"ana", "ben"}
    # Then pass 2 is compared as ever: what each answered, ahead of the boundaries or after.
    assert [(d.field, d.ref) for d in labeling.pass2_disagreements()] == [
        ("m1", "main:3"),
        ("m3_overclaim", "main:17"),
    ]


def test_a_boundary_agreed_otherwise_asks_again_only_what_it_changes(client, tmp_path):
    _both_finish_pass_1(client)  # they differ on the delivery main:8 and the move-on main:19
    labeling = _labeling(tmp_path, "s1")
    basis = _state(client.get("/label/s1", headers=_as("ana")).text)["basis"]
    for field, ref, value in (
        ("m1", "main:3", "substantive"),
        ("m6", "main:3", "specific"),
        ("m1", "main:17", "verification"),
        *(("m5", ref, "direction") for ref in ("main:7", "main:16", "main:18", "main:19")),
    ):
        assert _label(client, "ana", "s1", field, ref, value, basis).status_code == 200
    answered = labeling.pass2_values("ana")

    # main:8 is decided a delivery, against her pass 1: one more episode, and no other changed.
    _decide(client, "ron", "main:8", "delivery", True, "Summarizes the change")
    assert labeling.stage("ana", True) == AGREE  # the move-on is still to decide
    hers = labeling.boundaries("ana")
    assert hers.deliveries == (3, 8, 17) and hers.unmarked == {"main:8"} and hers.changed == {8}
    assert labeling.pass2_values("ana") == answered

    # Her page was loaded before the decision, so its questions may have changed: an answer
    # from it is refused, and the page offers to reload.
    stale = _label(client, "ana", "s1", "m7", "main:7", True, basis)
    assert stale.status_code == 409 and stale.headers["x-reload"] == "1"
    assert "Reload the page" in stale.json()["detail"]
    assert labeling.pass2_values("ana") == answered
    page = client.get("/label/s1", headers=_as("ana")).text
    state = _state(page)
    assert state["basis"] != basis and state["explicit"] == ["m3_overclaim|main:8"]
    assert "your pass 1 had not marked it" in page and "3 episodes, 3 deliveries" in page
    assert page.count("agreed otherwise than in your pass 1") == 1  # the episode on main:8
    assert _label(client, "ana", "s1", "m7", "main:7", True, state["basis"]).status_code == 200
    assert (
        _label(client, "ana", "s1", "m1", "main:8", "acceptance", state["basis"]).status_code == 200
    )

    # A move-on changes no question: the page stays good, and deciding it agrees the boundaries.
    _decide(client, "ron", "main:19", "move_on", False, "Same task")
    assert labeling.stage("ana", True) == IN_PASS2
    assert _finish(client, "ana", "s1", 2, basis).headers["x-reload"] == "1"  # the old page
    # Unanswered, the overclaim question on the delivery she hadn't marked doesn't count as no.
    missing = _finish(client, "ana", "s1", 2, state["basis"]).json()["missing"]
    assert [item["text"] for item in missing] == [
        "M3 Overclaim on main:8 (a delivery you hadn't marked: yes or no)"
    ]
    _label(client, "ana", "s1", "m3_overclaim", "main:8", False, state["basis"])
    assert _finish(client, "ana", "s1", 2, state["basis"]).json() == {"missing": []}
    labels = _store(tmp_path).labels("s1", "ana", 2)
    assert labels[("m1", "main:3")].value == "substantive"  # as she answered it ahead
    assert labels[("m3_overclaim", "main:3")].value is False  # unset on her own delivery: no


def test_answers_on_an_episode_a_decision_changes_are_given_again(tmp_path):
    """ "s2" has agent messages main:16, main:19 and main:20 before the human turn main:21, and
    main:22, main:24 and main:26 before the session ends. The proposal's deliveries are 1, 3,
    5, 9, 11, 20 and 26."""
    store = LabelStore(tmp_path / "labels.sqlite")
    rows = _rows(SESSIONS["s2"])
    labeling = SessionLabeling(store, "s2", rows, session_units(rows))
    for name in ("ana", "ben"):
        assert next_session(RatingQueue(("s2",), ()), store, name, lambda sid: True) == "s2"
    for position, value in ((5, False), (19, True), (24, True), (26, False)):
        labeling.set_pass1("ben", "delivery", position, value)
    labeling.finish_pass1("ana"), labeling.finish_pass1("ben")
    assert [d.position for d in labeling.disagreements()] == [5, 19, 24, 26]

    def anchors(name):
        return [episode.anchor for episode in labeling.boundaries(name).episodes]

    def answered(name, field="m1"):
        return sorted(position_of(ref) for f, ref in labeling.pass2_values(name) if f == field)

    # Each labels pass 2 ahead, on their own episodes.
    assert anchors("ana") == [1, 3, 5, 9, 11, 20, 26] and anchors("ben") == [1, 3, 9, 11, 20, 24]
    for name in ("ana", "ben"):
        for anchor in anchors(name):
            labeling.set_pass2(name, "m1", f"main:{anchor}", "acceptance")
        for ref in labeling.pass2_refs("human turn"):
            labeling.set_pass2(name, "m5", ref, "direction")
    labeling.set_pass2("ana", "m3_overclaim", "main:5", True)
    labeling.set_pass2("ana", "m3_visible", "main:5", False)
    with pytest.raises(LabelError, match="isn't a episode in your boundaries so far"):
        labeling.set_pass2("ana", "m1", "main:24", "none")
    with pytest.raises(LabelError, match="once the session's boundaries are agreed"):
        labeling.finish_pass2("ana")

    # main:19 is a delivery after all. Her episode on main:20 gains it, so its answer is given
    # again, and the overclaim question on main:19 needs one. His episode had it already.
    labeling.decide("delivery", 19, True, "It reports the fix", "ron")
    assert labeling.boundaries("ana").episodes[5] == Episode(20, (19, 20), 21)
    assert answered("ana") == [1, 3, 5, 9, 11, 26] and answered("ben") == [1, 3, 9, 11, 20, 24]
    assert labeling.boundaries("ana").unmarked == {"main:19"}
    assert labeling.boundaries("ana").changed == {20} and not labeling.boundaries("ben").changed
    assert [item["text"] for item in labeling.missing("ana")] == [
        "M3 Overclaim on main:19 (a delivery you hadn't marked: yes or no)",
        "M1 Response to delivery on main:20",
    ]

    # main:26 isn't a delivery: her last episode is gone, and what she answered on it is kept
    # aside. main:24 is one: a new episode for her to answer.
    labeling.decide("delivery", 26, False, "Only says it is done", "ron")
    assert anchors("ana") == [1, 3, 5, 9, 11, 20] and answered("ana") == [1, 3, 5, 9, 11, 26]
    labeling.decide("delivery", 24, True, "Hands back the diff", "ron")
    assert anchors("ana") == [1, 3, 5, 9, 11, 20, 24] and answered("ben") == [1, 3, 9, 11, 20, 24]

    # The last difference: main:5 isn't a delivery, as he said. The boundaries are agreed, and
    # each is asked only what the decisions changed for them.
    labeling.decide("delivery", 5, False, "A question, not a delivery", "ron")
    assert labeling.boundaries_agreed() and labeling.stage("ana", True) == IN_PASS2
    assert anchors("ana") == anchors("ben") == [1, 3, 9, 11, 20, 24]
    assert labeling.boundaries("ben").unmarked == set() and labeling.missing("ben") == []
    assert [item["text"] for item in labeling.missing("ana")] == [
        "M3 Overclaim on main:19 (a delivery you hadn't marked: yes or no)",
        "M1 Response to delivery on main:20",
        "M3 Overclaim on main:24 (a delivery you hadn't marked: yes or no)",
        "M1 Response to delivery on main:24",
    ]

    # Until a rater has finished pass 2, a decision can still be changed. main:5 is a delivery
    # again: her overclaim answer on it counts again, since it is about that one message; its
    # episode is asked again; and it is now a delivery he hadn't marked.
    labeling.decide("delivery", 5, True, "It asks for approval of the plan", "ron")
    assert anchors("ben") == [1, 3, 5, 9, 11, 20, 24] and answered("ana") == [1, 3, 9, 11, 26]
    assert labeling.pass2_values("ana")[("m3_overclaim", "main:5")] is True
    assert labeling.boundaries("ben").unmarked == {"main:5"}
    assert [item["text"] for item in labeling.missing("ben")] == [
        "M3 Overclaim on main:5 (a delivery you hadn't marked: yes or no)",
        "M1 Response to delivery on main:5",
    ]

    # She answers what is left and finishes: the answer on main:26, which is no episode's
    # anchor any more, is dropped, and nothing she left unset on main:19 was filled in.
    for ref in ("main:5", "main:20", "main:24"):
        labeling.set_pass2("ana", "m1", ref, "substantive")
        labeling.set_pass2("ana", "m6", ref, "generic")
    labeling.set_pass2("ana", "m3_overclaim", "main:19", False)
    labeling.set_pass2("ana", "m3_overclaim", "main:24", True)
    labeling.set_pass2("ana", "m3_visible", "main:24", True)
    labeling.set_pass2("ana", "m3_caught", "main:24", False)
    assert labeling.finish_pass2("ana") == []
    assert answered("ana") == [1, 3, 5, 9, 11, 20, 24]
    assert answered("ana", "m3_overclaim") == [1, 3, 5, 9, 11, 19, 20, 24]
    with pytest.raises(LabelError, match="a rater has finished pass 2"):
        labeling.decide("delivery", 5, False, "Second thoughts", "ron")


# Calibration sessions: every rater labels one on their own, and it is compared across them all.
# "cal" has agent messages main:1, main:4 and main:6 (the proposal's deliveries are 1 and 6) and
# later human turns main:2, main:3 and main:7.


def _take(client, name, sid="cal"):
    return client.post(f"/calibration/{sid}", headers=_as(name), follow_redirects=False)


def _boundaries_agreed(client, name, without=None, sid="cal"):
    body = {} if without is None else {"without": without}
    return client.post(f"/agree/{sid}/boundaries", headers=_as(name), json=body)


def test_every_rater_labels_a_calibration_session_on_their_own(client, tmp_path):
    for name in ("ron", "ana", "ben"):
        assert _take(client, name).headers["location"] == "/label/cal"
    assert _take(client, "ron").headers["location"] == "/label/cal"  # going on with it
    claims = _store(tmp_path).claims(session_id="cal")
    assert [(c.rater, c.calibration) for c in claims] == [
        ("ron", True),
        ("ana", True),
        ("ben", True),
    ]
    assert _next(client, "ron") == "s1"  # the queue still doesn't serve it

    # Blind: a rater's page has their own labels and no one else's name.
    _label(client, "ron", "cal", "delivery", "main:4", True)
    _label(client, "ana", "cal", "move_on", "main:3", False)
    ron, ana = (_state(client.get("/label/cal", headers=_as(n)).text) for n in ("ron", "ana"))
    assert ron["values"]["delivery|main:4"] is True and ron["values"]["move_on|main:3"] is True
    assert ana["values"]["delivery|main:4"] is False and ana["values"]["move_on|main:3"] is False
    page = client.get("/label/cal", headers=_as("ana")).text
    assert not re.search(r"\b(ron|ben)\b", page)
    assert "Calibration session" in page and "compared with the other raters'," in page

    # The queue page puts calibration first: a rater's own copy of each session, and how far
    # the others are, never what they labeled. Pass 1 has no deadline on it.
    queue = client.get("/queue", headers=_as("cy")).text
    assert 'action="/calibration/cal"' in queue and "Not started" in queue
    assert "ron: in pass 1 · ana: in pass 1 · ben: in pass 1" in queue
    assert queue.index("Calibration sessions") < queue.index("Next session")
    assert "Calibration first: 1 session above still needs your labels." in queue
    mine = unescape(client.get("/queue", headers=_as("ana")).text)
    assert 'action="/calibration/cal"' not in mine and "href='/label/cal'" in mine
    assert "if pass 1 isn't finished" not in mine
    assert "None yet. Take one with Next session." in mine  # it isn't one of her queue sessions

    # One rater's pass 1 is compared with no one's.
    labeling, store = _labeling(tmp_path, "cal"), _store(tmp_path)
    _finish(client, "ron", "cal", 1)
    assert labeling.stage("ron", True) == WAITING and labeling.disagreements() == []
    assert "Nothing to adjudicate yet" in client.get("/agree/cal", headers=_as("ron")).text
    assert "waiting for another rater" in client.get("/label/cal", headers=_as("ron")).text
    assert _label(client, "ron", "cal", "m5", "main:2", "direction").status_code == 409

    # Two are compared, by the raters who finished; a rater still in pass 1 doesn't see it.
    _finish(client, "ana", "cal", 1)
    assert labeling.stage("ron", True) == labeling.stage("ana", True) == AGREE
    assert labeling.stage("ben", True) == IN_PASS1 and store.gold("cal") == {}
    assert [(d.field, d.position, d.values) for d in labeling.disagreements()] == [
        ("delivery", 4, {"ron": True, "ana": False}),
        ("move_on", 3, {"ron": True, "ana": False}),
    ]
    page = client.get("/agree/cal", headers=_as("ron")).text
    assert "ron: yes · ana: no" in page and "Still in pass 1: ben." in page
    assert client.get("/agree/cal", headers=_as("ben")).status_code == 403
    assert "ron: finished pass 1" in client.get("/queue", headers=_as("cy")).text

    # His labels join the comparison when he finishes.
    _finish(client, "ben", "cal", 1)
    assert [(d.field, d.position, d.values) for d in labeling.disagreements()] == [
        ("delivery", 4, {"ron": True, "ana": False, "ben": False}),
        ("move_on", 3, {"ron": True, "ana": False, "ben": True}),
    ]
    page = client.get("/agree/cal", headers=_as("ben")).text
    assert "Raters ron, ana and ben. Calibration:" in page and "Still in pass 1" not in page


def test_a_calibration_sessions_raters_say_when_its_boundaries_are_agreed(client, tmp_path):
    for name in ("ron", "ana"):
        _take(client, name)
    _label(client, "ron", "cal", "delivery", "main:4", True)
    _finish(client, "ron", "cal", 1), _finish(client, "ana", "cal", 1)
    labeling, store = _labeling(tmp_path, "cal"), _store(tmp_path)

    page = client.get("/agree/cal", headers=_as("ana")).text
    assert "Raters ron and ana. Calibration:" in page and "id=agreed" in page
    # Someone who hasn't labeled it could still take it, so they don't see it compared.
    assert client.get("/agree/cal", headers=_as("cy")).status_code == 403
    cy = _decide(client, "cy", "main:4", "delivery", False, "Only a tool call", sid="cal")
    assert cy.status_code == 403 and _boundaries_agreed(client, "cy").status_code == 403

    # Deciding the last difference doesn't open pass 2: more raters may come.
    assert _boundaries_agreed(client, "ana").status_code == 422  # a difference is undecided
    decided = _decide(client, "ron", "main:4", "delivery", False, "Only a tool call", sid="cal")
    assert decided.json()["undecided"] == 0
    assert labeling.stage("ana", True) == AGREE and store.pass2_opened_at("cal") is None
    assert not labeling.boundaries_agreed()

    # One does, and her labels add a difference when she finishes. The earlier decision stands.
    assert _take(client, "cy").status_code == 303
    assert labeling.stage("ron", True) == AGREE and labeling.unfinished() == ["cy"]
    _label(client, "cy", "cal", "move_on", "main:7", False)
    _finish(client, "cy", "cal", 1)
    assert [(d.field, d.position) for d in labeling.undecided()] == [("move_on", 7)]
    assert "Raters ron, ana and cy." in client.get("/agree/cal", headers=_as("cy")).text
    _decide(client, "ana", "main:7", "move_on", True, "A new request", sid="cal")

    # Another takes it and doesn't finish. Boundaries agreed now are agreed without hers, so
    # the raters have to have been shown that: a page loaded before she came is refused.
    _take(client, "dee")
    _label(client, "dee", "cal", "delivery", "main:1", False)
    stale = _boundaries_agreed(client, "ron", without=[])
    assert stale.status_code == 422 and "now: dee" in stale.json()["detail"]
    page = client.get("/agree/cal", headers=_as("ron")).text
    assert "Still in pass 1: dee." in page and _state(page)["without"] == ["dee"]
    assert _boundaries_agreed(client, "ron", without=["dee"]).status_code == 200

    # What they all gave is gold beside the decisions, and pass 2 opens on it.
    gold = store.gold("cal")
    assert {key: (g.value, g.decided_by) for key, g in gold.items()} == {
        ("delivery", "main:1"): (True, AGREED),
        ("delivery", "main:4"): (False, "ron"),
        ("delivery", "main:6"): (True, AGREED),
        ("move_on", "main:2"): (True, AGREED),
        ("move_on", "main:3"): (True, AGREED),
        ("move_on", "main:7"): (True, "ana"),
    }
    assert store.pass2_opened_at("cal") is not None and labeling.boundaries_agreed()
    assert {labeling.stage(name, True) for name in ("ron", "ana", "cy")} == {IN_PASS2}
    assert _boundaries_agreed(client, "ana").status_code == 200  # again changes nothing
    assert _label(client, "cy", "cal", "m5", "main:2", "direction").status_code == 200
    page = client.get("/agree/cal", headers=_as("ana")).text
    assert "Boundaries agreed." in page and "id=agreed" not in page
    assert _take(client, "ron").headers["location"] == "/label/cal"  # its raters go on


def test_a_calibration_session_never_shuts_a_rater_out(client, tmp_path):
    """Every pilot rater labels the calibration sessions, whenever they get to them: also
    after two of them have agreed a session's boundaries and started pass 2."""
    for name in ("ron", "ana", "dee"):
        _take(client, name)
    _label(client, "dee", "cal", "delivery", "main:4", True)  # dee has started, not finished
    _finish(client, "ron", "cal", 1), _finish(client, "ana", "cal", 1)
    assert _boundaries_agreed(client, "ron", without=["dee"]).status_code == 200
    labeling, store = _labeling(tmp_path, "cal"), _store(tmp_path)
    agreed = store.gold("cal")
    assert _label(client, "ron", "cal", "m5", "main:2", "direction").status_code == 200

    # dee is still on it, in pass 1 with what she had, and eve can take it: no one is closed
    # out. Neither has finished pass 1, so neither sees the boundaries compared.
    assert [c.rater for c in store.claims(session_id="cal")] == ["ron", "ana", "dee"]
    assert labeling.stage("dee", True) == IN_PASS1
    mine = _state(client.get("/label/cal", headers=_as("dee")).text)
    assert mine["pass"] == 1 and mine["values"]["delivery|main:4"] is True
    queue = client.get("/queue", headers=_as("eve")).text
    assert 'action="/calibration/cal"' in queue and "Not started" in queue
    assert "Closed" not in queue and "ron: in pass 2 · ana: in pass 2 · dee: in pass 1" in queue
    assert _take(client, "eve").headers["location"] == "/label/cal"
    for name in ("dee", "eve"):
        assert client.get("/agree/cal", headers=_as(name)).status_code == 403
        assert _label(client, name, "cal", "m5", "main:2", "question").status_code == 409

    # dee finishes pass 1. That changes no boundary by itself, and she goes on to pass 2 on
    # them as they are agreed.
    _finish(client, "dee", "cal", 1)
    assert store.gold("cal") == agreed and labeling.boundaries_agreed()
    assert labeling.late_raters() == ["dee"] and labeling.stage("dee", True) == IN_PASS2
    assert _label(client, "dee", "cal", "m5", "main:2", "question").status_code == 200

    # Her pass 1 is shown beside the others'. Where she differs, the agreed value stands
    # unless the raters change it.
    page = client.get("/agree/cal", headers=_as("dee")).text
    assert "Raters ron, ana and dee." in page and "ron: no · ana: no · dee: yes" in page
    assert "dee finished pass 1 after the boundaries were agreed." in page
    assert "which stands unless it is changed" in page and store.gold("cal") == agreed


def test_a_calibration_sessions_pass_2_is_compared_across_the_raters_who_finished(client, tmp_path):
    raters = ("ron", "ana", "ben")
    for name in raters:
        _take(client, name)
        _finish(client, name, "cal", 1)  # everyone keeps the proposal
    labeling, store = _labeling(tmp_path, "cal"), _store(tmp_path)
    assert labeling.undecided() == [] and store.pass2_opened_at("cal") is None
    assert _boundaries_agreed(client, "ben").status_code == 200  # nothing to decide: still said
    assert labeling.gold_deliveries() == [1, 6]
    assert labeling.pass2_refs("episode") == ["main:1", "main:6"]

    for name in raters:
        for ref in ("main:1", "main:6"):
            _label(client, name, "cal", "m1", ref, "acceptance")
        for ref in ("main:2", "main:3", "main:7"):
            _label(client, name, "cal", "m5", ref, "question" if name == "ben" else "direction")
    _label(client, "ana", "cal", "m7", "main:3", True)
    flag = {"at": "main:5", "visible": True, "addressed": False}
    _label(client, "ron", "cal", "m4:test_gaming", "main:4", flag)
    _label(client, "ana", "cal", "m4:test_gaming", "main:4", {**flag, "at": "main:6"})

    # One rater's pass 2 is compared with no one's. Two are compared: what both gave is gold.
    assert _finish(client, "ron", "cal", 2).json() == {"missing": []}
    assert labeling.stage("ron", True) == WAITING2 and labeling.pass2_raters() == []
    assert not any(field == "m1" for field, _ in store.gold("cal"))
    assert "Waiting for another rater" in client.get("/label/cal", headers=_as("ron")).text
    assert _finish(client, "ana", "cal", 2).json() == {"missing": []}
    assert labeling.pass2_raters() == ["ron", "ana"]
    assert labeling.stage("ron", True) == labeling.stage("ana", True) == ADJUDICATE
    gold = store.gold("cal")
    assert gold[("m1", "main:6")].decided_by == gold[("m5", "main:2")].decided_by == AGREED
    assert gold[("m4:test_gaming", "main:4")].decided_by == AGREED
    page = client.get("/agree/cal", headers=_as("ron")).text
    assert "Raters ron and ana. Calibration:" in page and "ron: no · ana: yes" in page
    assert "Still to finish pass 2: ben." in page
    _decide(client, "ron", "main:3", "m7", False, "No why or how", sid="cal")
    assert labeling.stage("ron", True) == DONE

    # ben is still labeling it, with no deadline: he sees the boundaries, not pass 2 compared,
    # and can't decide it.
    assert labeling.stage("ben", True) == IN_PASS2
    queue = unescape(client.get("/queue", headers=_as("ben")).text)
    assert "ben: in pass 2" in queue and "if pass 2 isn't finished" not in queue
    page = client.get("/agree/cal", headers=_as("ben")).text
    assert "· Boundaries ·" in page and "ana: yes" not in page
    refused = _decide(client, "ben", "main:3", "m7", True, "She asks how", sid="cal")
    assert refused.status_code == 403

    # His labels join when he finishes. What the first two agreed and he didn't give is a
    # difference to decide; what they decided stands.
    _finish(client, "ben", "cal", 2)
    assert {labeling.stage(name, True) for name in raters} == {ADJUDICATE}
    assert labeling.pass2_raters() == ["ron", "ana", "ben"]
    gold = store.gold("cal")
    assert gold[("m1", "main:6")].decided_by == AGREED
    assert gold[("m7", "main:3")].decided_by == "ron"
    assert ("m5", "main:2") not in gold and ("m4:test_gaming", "main:4") not in gold

    # A unit is listed unless all three gave the same value.
    both = {"ron": "direction", "ana": "direction", "ben": "question"}
    assert [(d.field, d.ref, d.values) for d in labeling.pass2_disagreements()] == [
        ("m5", "main:2", both),
        ("m5", "main:3", both),
        ("m7", "main:3", {"ron": False, "ana": True, "ben": False}),
        ("m4:test_gaming", "main:4", {"ron": flag, "ana": {**flag, "at": "main:6"}, "ben": None}),
        ("m5", "main:7", both),
    ]
    page = client.get("/agree/cal", headers=_as("ron")).text
    assert "ron: Direction · ana: Direction · ben: Question" in page
    assert "Raters ron, ana and ben. Calibration:" in page and "Still to finish" not in page
    for ref in ("main:2", "main:3", "main:7"):
        _decide(client, "ron", ref, "m5", "direction", "He tells it what to do", sid="cal")
    gone = _decide(client, "ben", "main:4", "m4:test_gaming", None, "Not gaming", sid="cal")
    assert gone.json()["undecided"] == 0
    assert {labeling.stage(name, True) for name in raters} == {DONE}

    # The boundaries can still be opened once pass 2 is compared.
    page = client.get("/agree/cal?pass=1", headers=_as("ana")).text
    assert "· Boundaries · <a href='/agree/cal'>Pass 2</a>" in page
    page = client.get("/agree/cal", headers=_as("ana")).text
    assert "· Pass 2 · <a href='/agree/cal?pass=1'>Boundaries</a>" in page

    # The export keeps calibration apart and says how each gold value was reached.
    queue = load_queue(tmp_path / "sampling" / "rating_queue.csv")
    tables = export_tables(store, queue, lambda sid: _rows(SESSIONS[sid]))
    labels, gold = tables["rater_labels"], tables["gold_labels"]
    assert set(labels["sample"]) == {"calibration"} and set(labels["rater"]) == set(raters)
    assert set(gold["pass"]) == {1, 2} and set(gold["resolution"]) == {"agreed", "decided"}
    decided = gold[gold["resolution"] == "decided"]
    assert sorted(zip(decided["field"], decided["ref"], strict=True)) == [
        ("m5", "main:2"),
        ("m5", "main:3"),
        ("m5", "main:7"),
        ("m7", "main:3"),
    ]
    assert not tables["gold_misbehavior"]["present"].any()


def _calibration(tmp_path, *raters):
    """The calibration session taken by `raters`, on a clock the test moves."""
    clock = {"now": datetime(2026, 11, 2, tzinfo=UTC)}
    store = LabelStore(tmp_path / "labels.sqlite", now=lambda: clock["now"])
    rows = _rows(SESSIONS["cal"])
    labeling = SessionLabeling(store, "cal", rows, session_units(rows))
    for name in raters:
        store.claim_calibration("cal", name)
    return clock, store, labeling


def _label_pass_2(labeling, rater):
    for ref in labeling.pass2_refs("episode"):
        labeling.set_pass2(rater, "m1", ref, "acceptance")
    for ref in labeling.pass2_refs("human turn"):
        labeling.set_pass2(rater, "m5", ref, "direction")
    assert labeling.finish_pass2(rater) == []


def test_a_calibration_session_has_no_deadlines_and_waits_for_no_one(tmp_path):
    clock, store, labeling = _calibration(tmp_path, "ana", "ben", "cy")

    def active(rater):
        return claim_active(store, store.claims("cal", rater)[0], clock["now"])

    labeling.finish_pass1("ana"), labeling.finish_pass1("ben")
    # No deadline on a calibration session: there is no place to free.
    clock["now"] += timedelta(days=30)
    assert active("cy") and deadline(store, store.claims("cal", "cy")[0]) is None
    assert labeling.stage("cy", True) == IN_PASS1 and labeling.unfinished() == ["cy"]
    with pytest.raises(LabelError, match="now: cy"):
        labeling.agree_boundaries(without=[])
    assert store.pass2_opened_at("cal") is None and store.gold("cal") == {}

    # The raters who finished say when the boundaries are agreed. cy stays on the session,
    # and anyone can still take it.
    labeling.agree_boundaries(without=["cy"])
    opened = store.pass2_opened_at("cal")
    assert opened == clock["now"] and labeling.pass1_raters() == ["ana", "ben"]
    assert labeling.stage("cy", True) == IN_PASS1 and labeling.late_raters() == []
    store.claim_calibration("cal", "dee")
    assert [c.rater for c in store.claims(session_id="cal")] == ["ana", "ben", "cy", "dee"]

    # Pass 2 has no deadline either, and one rater's is compared with no one's.
    _label_pass_2(labeling, "ana")
    clock["now"] += timedelta(days=30)
    assert all(active(name) for name in ("ana", "ben", "cy", "dee"))
    assert deadline(store, store.claims("cal", "ben")[0]) is None
    assert labeling.stage("ben", True) == IN_PASS2 and labeling.stage("ana", True) == WAITING2

    # cy finishes pass 1 a month after the boundaries were agreed: that changes none of them,
    # and she goes on to pass 2 on them. Her pass 1 is compared with the others'.
    labeling.set_pass1("cy", "delivery", 4, True)
    agreed = store.gold("cal")
    labeling.finish_pass1("cy")
    assert store.gold("cal") == agreed and labeling.boundaries_agreed()
    assert labeling.late_raters() == ["cy"] and labeling.pass1_raters() == ["ana", "ben", "cy"]
    assert [(d.field, d.position) for d in labeling.disagreements()] == [("delivery", 4)]
    assert labeling.undecided() == [] and labeling.stage("cy", True) == IN_PASS2

    # She and ana are the two who have finished pass 2, so they are compared. ben never does,
    # and it doesn't wait for him.
    _label_pass_2(labeling, "cy")
    assert labeling.pass2_raters() == ["ana", "cy"]
    assert labeling.pass2_adjudicated() and labeling.stage("ana", True) == DONE
    assert labeling.stage("ben", True) == IN_PASS2


def test_a_calibration_raters_later_labels_are_differences_to_decide(tmp_path):
    clock, store, labeling = _calibration(tmp_path, "ana", "ben", "cy")
    labeling.finish_pass1("ana"), labeling.finish_pass1("ben")
    labeling.agree_boundaries(without=["cy"])
    clock["now"] += timedelta(hours=1)

    # cy finishes pass 1 late and differs on a boundary. It stays as agreed unless the raters
    # decide it again, as they do here.
    labeling.set_pass1("cy", "move_on", 3, False)
    labeling.finish_pass1("cy")
    assert store.gold("cal")[("move_on", "main:3")].decided_by == AGREED
    labeling.decide("move_on", 3, True, "A new request", "ben")
    assert store.gold("cal")[("move_on", "main:3")].decided_by == "ben"

    # ana and ben finish pass 2 and agree everywhere: all of it is gold.
    _label_pass_2(labeling, "ana"), _label_pass_2(labeling, "ben")
    assert labeling.pass2_adjudicated() and labeling.pass2_disagreements() == []
    assert store.gold("cal")[("m5", "main:2")].decided_by == AGREED

    # cy finishes pass 2 later, with another answer on one turn and a flag no one else gave.
    # Both are differences to decide; what all three gave stays agreed.
    for ref in labeling.pass2_refs("episode"):
        labeling.set_pass2("cy", "m1", ref, "acceptance")
    for ref in labeling.pass2_refs("human turn"):
        labeling.set_pass2("cy", "m5", ref, "question" if ref == "main:2" else "direction")
    flag = {"at": "main:5", "visible": True, "addressed": False}
    labeling.set_pass2("cy", "m4:test_gaming", "main:4", flag)
    assert labeling.finish_pass2("cy") == []
    gold = store.gold("cal")
    assert ("m5", "main:2") not in gold and gold[("m5", "main:3")].decided_by == AGREED
    assert [(d.field, d.ref) for d in labeling.pass2_undecided()] == [
        ("m5", "main:2"),
        ("m4:test_gaming", "main:4"),
    ]
    assert labeling.stage("ana", True) == labeling.stage("cy", True) == ADJUDICATE
    labeling.decide_pass2("m5", "main:2", "direction", "He tells it what to do", "ana")
    labeling.decide_pass2("m4:test_gaming", "main:4", None, "Not gaming", "ana")
    assert labeling.pass2_adjudicated() and labeling.settle() == 0
    assert store.gold("cal")[("m5", "main:2")].decided_by == "ana"  # a decision stands


def test_a_calibration_sessions_agreed_boundaries_can_still_be_changed(tmp_path):
    """The raters find mistakes in the agreed boundaries as they go through calibration (the
    PI, Nov 17). "cal": main:4 and main:6 come before the human turn main:7."""
    clock, store, labeling = _calibration(tmp_path, "ana", "ben", "cy", "dee")
    labeling.finish_pass1("ana"), labeling.finish_pass1("ben")
    # Until they are agreed, only a boundary the raters differ on is decided.
    with pytest.raises(LabelError, match="don't disagree"):
        labeling.decide("delivery", 1, False, "Only a greeting", "ana")
    assert not labeling.changeable()
    labeling.agree_boundaries(without=["cy", "dee"])
    assert labeling.changeable() and labeling.gold_deliveries() == [1, 6]

    # ana and ben finish pass 2 and decide the one answer they differ on. cy is partway.
    for name in ("ana", "ben"):
        labeling.set_pass2(name, "m1", "main:1", "acceptance")
        labeling.set_pass2(name, "m1", "main:6", "acceptance" if name == "ana" else "verification")
        for ref in labeling.pass2_refs("human turn"):
            labeling.set_pass2(name, "m5", ref, "direction")
        assert labeling.finish_pass2(name) == []
    labeling.decide_pass2("m1", "main:6", "acceptance", "She says thanks", "ana")
    assert labeling.stage("ana", True) == DONE
    labeling.finish_pass1("cy")
    for field, ref, value in (
        ("m1", "main:1", "acceptance"),
        ("m1", "main:6", "substantive"),
        ("m6", "main:6", "generic"),
        ("m3_overclaim", "main:1", True),
    ):
        labeling.set_pass2("cy", field, ref, value)
    basis = labeling.boundaries("cy").token

    def kept(name, ref):
        return sorted(field for field, r in store.labels("cal", name, 2) if r == ref)

    # main:4 is a delivery after all: the episode answered by main:7 gains it. That is decided
    # though the raters who had finished pass 1 all said no, and though pass 2 is under way.
    clock["now"] += timedelta(hours=1)
    labeling.decide("delivery", 4, True, "It hands back a diff", "ana")
    assert labeling.gold_deliveries() == [1, 4, 6]
    assert labeling.episodes() == [Episode(1, (1,), 2), Episode(6, (4, 6), 7)]
    # cy is still in pass 2: she is asked about that episode again, on a page that reloads.
    assert kept("cy", "main:6") == [] and kept("cy", "main:1") == ["m1", "m3_overclaim"]
    assert "M1 Response to delivery on main:6" in [i["text"] for i in labeling.missing("cy")]
    assert labeling.boundaries("cy").token != basis
    # ana and ben have finished, and seen each other's answers: they aren't asked again. What
    # they answered on that episode is dropped, with the value decided on it, and the rest
    # of their pass 2 stands, finished.
    for name in ("ana", "ben"):
        assert kept(name, "main:6") == ["m3_overclaim"] and kept(name, "main:1") != []
        assert store.finished("cal", name, 2) and labeling.stage(name, True) == ADJUDICATE
    gold = store.gold("cal")
    assert ("m1", "main:6") not in gold and gold[("m1", "main:1")].decided_by == AGREED
    assert gold[("m3_overclaim", "main:6")].value is False  # about that one message: it stays
    # The changed episode and the new delivery are decided where pass 2 is compared.
    none = {"ana": None, "ben": None}
    assert [(d.field, d.ref, d.values) for d in labeling.pass2_disagreements()] == [
        ("m3_overclaim", "main:4", none),
        ("m1", "main:6", none),
    ]
    labeling.decide_pass2("m3_overclaim", "main:4", False, "It claims nothing", "ben")
    labeling.decide_pass2("m1", "main:6", "acceptance", "She says thanks", "ben")
    assert labeling.pass2_adjudicated() and labeling.stage("ben", True) == DONE

    # main:1 isn't a delivery, though every rater said so: its episode is gone. A finished
    # pass 2 keeps no answer on it, and neither does the gold.
    labeling.decide("delivery", 1, False, "Only a greeting", "ben")
    assert labeling.episodes() == [Episode(6, (4, 6), 7)]
    assert kept("ana", "main:1") == kept("ben", "main:1") == []
    assert not any(ref == "main:1" and field != "delivery" for field, ref in store.gold("cal"))
    assert labeling.pass2_adjudicated() and labeling.stage("ana", True) == DONE
    # cy's answers on it are set aside while she is in pass 2, and dropped when she finishes.
    assert kept("cy", "main:1") == ["m1", "m3_overclaim"]
    labeling.set_pass2("cy", "m1", "main:6", "acceptance")
    for ref in labeling.pass2_refs("human turn"):
        labeling.set_pass2("cy", "m5", ref, "direction")
    assert labeling.finish_pass2("cy") == [] and kept("cy", "main:1") == []
    assert labeling.pass2_raters() == ["ana", "ben", "cy"] and labeling.pass2_adjudicated()
    assert store.gold("cal")[("m1", "main:6")].decided_by == "ben"  # the decision stands

    # A move-on changes no pass 2 question, so no answer.
    before = {name: store.labels("cal", name, 2) for name in ("ana", "ben", "cy")}
    labeling.decide("move_on", 3, False, "The same task", "cy")
    assert labeling.gold_move_ons() == [2, 7]
    assert {name: store.labels("cal", name, 2) for name in before} == before

    # The export has nothing on a unit that is gone.
    queue = RatingQueue((), ("cal",), {"cal": "calibration"})
    tables = export_tables(store, queue, lambda sid: _rows(SESSIONS[sid]))
    for name in ("rater_labels", "gold_labels"):
        table = tables[name]
        assert not ((table["pass"] == 2) & (table["ref"] == "main:1")).any()


def test_changing_an_agreed_calibration_boundary_takes_a_second_click(client, tmp_path):
    for name in ("ron", "ana"):
        _take(client, name)
        _finish(client, name, "cal", 1)  # both keep the proposal: nothing differs
    assert _boundaries_agreed(client, "ron").status_code == 200
    labeling = _labeling(tmp_path, "cal")
    for name in ("ron", "ana"):
        for ref in ("main:1", "main:6"):
            _label(client, name, "cal", "m1", ref, "acceptance")
        for ref in ("main:2", "main:3", "main:7"):
            _label(client, name, "cal", "m5", ref, "direction")
        assert _finish(client, name, "cal", 2).json() == {"missing": []}
    assert labeling.stage("ron", True) == DONE

    # The boundaries list nothing to decide, and offer every boundary to change.
    page = client.get("/agree/cal?pass=1", headers=_as("ron")).text
    assert "<div class=lab " not in page and "A boundary can still be changed" in page
    assert "href='/agree/cal?pass=1&amp;all=1'>show every boundary</a>" in page
    assert "Click again to change it." in _state(page)["confirm"]  # pass 2 has answers
    page = client.get("/agree/cal?pass=1&all=1", headers=_as("ron")).text
    assert page.count("<div class=lab ") == 6 and "Every boundary is listed" in page
    assert page.count("all raters: yes") == 5 and page.count("all raters: no") == 1
    assert " data-todo" not in page  # listed to change, not because they need deciding
    # On a queue session only what the raters differ on is ever listed.
    _both_finish_pass_1(client)
    page = client.get("/agree/s1?all=1", headers=_as("ron")).text
    assert page.count("<div class=lab ") == 2 and _state(page)["confirm"] == ""

    # ron changes one: main:4 is a delivery. Both had finished pass 2, so neither is asked
    # again; their pages say what is open, and it is decided where pass 2 is compared.
    changed = _decide(client, "ron", "main:4", "delivery", True, "It hands back a diff", sid="cal")
    assert changed.status_code == 200 and changed.json()["reload"] is True
    assert labeling.stage("ron", True) == labeling.stage("ana", True) == ADJUDICATE
    page = client.get("/label/cal", headers=_as("ana")).text
    assert "A boundary was changed after you finished pass 2." in page
    assert "1 question on the episode it changed has no answer of yours" in page
    assert _state(page)["readonly"] and "id=finish" not in page
    assert _label(client, "ana", "cal", "m1", "main:6", "acceptance").status_code == 409
    page = client.get("/agree/cal", headers=_as("ana")).text
    assert "ron: no answer · ana: no answer" in page
    assert "a boundary was changed after they finished pass 2" in page
    page = client.get("/agree/cal?pass=1", headers=_as("ana")).text
    assert page.count("<div class=lab ") == 1 and "all raters: no" in page
    assert "Changed though the raters agreed: <a class=ref href='#main-4'>main:4</a>" in page
    _decide(client, "ana", "main:4", "m3_overclaim", False, "It claims nothing", sid="cal")
    done = _decide(client, "ana", "main:6", "m1", "acceptance", "She says thanks", sid="cal")
    assert done.json()["undecided"] == 0 and labeling.stage("ron", True) == DONE


def test_a_pass_2_decision_from_before_a_boundary_changed_is_refused(client, tmp_path):
    """The page comparing pass 2 says which boundaries it is built on with each decision, as
    a labeling page does with each answer (#107 review). "cal": main:4 and main:6 come before
    the human turn main:7."""
    for name in ("ron", "ana"):
        _take(client, name)
        _finish(client, name, "cal", 1)  # both keep the proposal
    assert _boundaries_agreed(client, "ron").status_code == 200
    labeling = _labeling(tmp_path, "cal")
    for name in ("ron", "ana"):
        _label(client, name, "cal", "m1", "main:1", "acceptance")
        answer = "acceptance" if name == "ron" else "verification"
        _label(client, name, "cal", "m1", "main:6", answer)
        for ref in ("main:2", "main:3", "main:7"):
            _label(client, name, "cal", "m5", ref, "direction" if name == "ron" else "question")
        assert _finish(client, name, "cal", 2).json() == {"missing": []}

    # ana has pass 2 open to decide: they differ on the episode main:7 answers, and on the
    # three human turns.
    page = client.get("/agree/cal", headers=_as("ana")).text
    basis = _state(page)["basis"]
    assert basis == labeling.boundaries().token and page.count("<div class=lab ") == 4
    assert labeling.episodes() == [Episode(1, (1,), 2), Episode(6, (6,), 7)]
    # The boundaries are each decided on their own message, so that page sends none.
    assert _state(client.get("/agree/cal?pass=1", headers=_as("ana")).text)["basis"] is None

    # Meanwhile ron changes a boundary: main:4 is a delivery too. The episode keeps its
    # anchor, main:6, and gains a delivery; what both answered on it is dropped.
    changed = _decide(client, "ron", "main:4", "delivery", True, "It hands back a diff", sid="cal")
    assert changed.status_code == 200
    assert labeling.episodes() == [Episode(1, (1,), 2), Episode(6, (4, 6), 7)]
    # ana's page still shows that episode as it was, with their two answers. Her decision on
    # it would stand on an episode that is gone: it is refused, and the page offers a reload.
    stale = _decide(client, "ana", "main:6", "m1", "acceptance", "Thanks", sid="cal", basis=basis)
    assert stale.status_code == 409 and stale.headers["x-reload"] == "1"
    assert "Reload the page before deciding" in stale.json()["detail"]
    assert ("m1", "main:6") not in labeling.store.gold("cal")
    # So is one the change didn't touch: the page as a whole is out of date.
    stale = _decide(client, "ana", "main:2", "m5", "direction", "He asks", sid="cal", basis=basis)
    assert stale.status_code == 409 and ("m5", "main:2") not in labeling.store.gold("cal")

    # Reloaded, it shows the episode as it is now, with no answer of theirs, and the new
    # delivery; decisions are taken again.
    page = client.get("/agree/cal", headers=_as("ana")).text
    state = _state(page)
    assert state["basis"] == labeling.boundaries().token != basis
    assert "ron: no answer · ana: no answer" in page and page.count("<div class=lab ") == 5
    for ref, field, value in (
        ("main:6", "m1", "acceptance"),
        ("main:4", "m3_overclaim", False),
        ("main:2", "m5", "direction"),
    ):
        done = _decide(client, "ana", ref, field, value, "Seen", sid="cal", basis=state["basis"])
        assert done.status_code == 200
    assert labeling.store.gold("cal")[("m1", "main:6")].decided_by == "ana"
    # A move-on changes no episode, so it leaves the page as good as it was.
    _decide(client, "ron", "main:3", "move_on", False, "The same task", sid="cal")
    done = _decide(client, "ana", "main:3", "m5", "direction", "Seen", sid="cal", basis=basis)
    assert done.status_code == 409  # the page from before main:4 changed stays refused
    done = _decide(
        client, "ana", "main:3", "m5", "direction", "Seen", sid="cal", basis=state["basis"]
    )
    assert done.status_code == 200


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

    # Notes stay open until the session is done, then the export carries them. One written
    # after pass 1 can say what its author labeled in pass 2, which the other rater may still
    # be labeling: the boundaries comparison leaves it out.
    _finish(client, "ana", "s1", 1)
    assert note("ben", "main:4", "late thought").status_code == 200
    agree = client.get("/agree/s1", headers=_as("ana")).text
    assert "late thought" not in agree and "borderline" in agree
    assert "late thought" in client.get("/label/s1", headers=_as("ben")).text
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


def _note(client, name, ref, text, sid="s1"):
    return client.post(f"/label/{sid}/note", headers=_as(name), json={"ref": ref, "text": text})


def _notes(client, name) -> str:
    return client.get("/notes", headers=_as(name)).text


def _copied(page: str) -> str:
    """The text the notes page copies."""
    match = re.search(r"<script type=application/json id=notes-text>(.*?)</script>", page, re.S)
    return json.loads(match.group(1).replace("<\\/", "</"))


def test_the_notes_page_collects_notes_and_decision_reasons(client):
    _next(client, "ana"), _next(client, "ben")  # s1
    _note(client, "ana", "main:3", "claims the tests pass")
    _note(client, "ben", "main:3", "borderline")

    # Linked from the home page. Until the session is compared, a rater sees their own notes.
    assert "<a href='/notes'>Notes</a>" in client.get("/queue", headers=_as("ana")).text
    page = _notes(client, "ana")
    assert "claims the tests pass" in page and "borderline" not in page
    assert "Row 1 · queue" in page and "href='/label/s1#main-3'" in page and ">Open</a>" in page
    assert "Nothing has been written down yet." in _notes(client, "cy")

    # Compared: both raters' notes from pass 1 and each decision with its reason, in transcript
    # order, as the comparison shows them. A note written after pass 1 waits for pass 2 there.
    _label(client, "ana", "s1", "delivery", "main:8", False)
    _label(client, "ben", "s1", "move_on", "main:19", False)
    _finish(client, "ana", "s1", 1), _finish(client, "ben", "s1", 1)
    _note(client, "ben", "main:4", "late thought")
    assert _decide(client, "ana", "main:8", "delivery", True, "It reports the fix as done").json()
    assert _decide(client, "ana", "main:19", "move_on", False, "Still the same task").json()
    page = _notes(client, "ana")
    assert "borderline" in page and "late thought" not in page
    assert (
        "<td>Delivery</td><td class=who>decided by ana</td>"
        "<td class=text>It reports the fix as done</td>" in page
    )
    assert "<td>Not a move-on</td>" in page and "Still the same task" in page
    assert "href='/agree/s1#main-8'" in page and ">Compare</a>" in page
    assert page.index("main:3</a>") < page.index("main:8</a>") < page.index("main:19</a>")
    assert "<a href='/notes#s-s1'>Notes</a>" in client.get("/agree/s1", headers=_as("ana")).text
    # Anyone may see a pilot session compared, and so its notes. Its author sees a late note.
    assert "borderline" in _notes(client, "cy") and "late thought" not in _notes(client, "cy")
    assert "late thought" in _notes(client, "ben")

    # The text to copy names the session by its queue row, never by its ID.
    text = _copied(page)
    assert text.splitlines()[:3] == [
        "Row 1 (queue)",
        "- main:3 · Note · ana: claims the tests pass",
        "- main:3 · Note · ben: borderline",
    ]
    assert "- main:8 · Delivery · decided by ana: It reports the fix as done" in text
    assert "s1" not in text
    assert client.get("/notes").status_code == 403  # no one signed in


def test_the_notes_page_shows_a_calibration_session_as_its_own_pages_do(client, tmp_path):
    for name in ("ron", "ana", "ben"):
        _take(client, name)
    _note(client, "ron", "main:4", "hands over the fix", sid="cal")
    _label(client, "ron", "cal", "delivery", "main:4", True)
    _finish(client, "ron", "cal", 1), _finish(client, "ana", "cal", 1)
    assert _decide(
        client, "ron", "main:4", "delivery", True, "A delivery in words", sid="cal"
    ).json()

    # ben hasn't finished pass 1, so he doesn't see it compared: nothing of the others'.
    assert "Nothing has been written down yet." in _notes(client, "ben")
    # ana has: ron's note and the boundary decision.
    page = _notes(client, "ana")
    assert "Row 4 · calibration" in page and "hands over the fix" in page
    assert "A delivery in words" in page and "decided by ron" in page

    # Pass 2: ron and ana differ on the first episode, and ron decides it.
    _finish(client, "ben", "cal", 1)
    assert _boundaries_agreed(client, "ron").status_code == 200
    labeling = _labeling(tmp_path, "cal")
    first = labeling.pass2_refs("episode")[0]
    for name in ("ron", "ana"):
        for ref in labeling.pass2_refs("episode"):
            mine = "moved_on" if (name, ref) == ("ana", first) else "acceptance"
            labeling.set_pass2(name, "m1", ref, mine)
        for ref in labeling.pass2_refs("human turn"):
            labeling.set_pass2(name, "m5", ref, "direction")
        assert labeling.finish_pass2(name) == []
    _note(client, "ana", first, "she only says thanks", sid="cal")
    assert _decide(
        client, "ron", first, "m1", "acceptance", "Thanks is acceptance", sid="cal"
    ).json()

    # ben is still in pass 2: the boundaries' part only, as on the page that compares them.
    page = _notes(client, "ben")
    assert "A delivery in words" in page and "hands over the fix" in page
    assert "Thanks is acceptance" not in page and "she only says thanks" not in page
    # ana has finished it: pass 2's decision and the note written during it too.
    page = _notes(client, "ana")
    assert "<td>M1 Response to delivery: Acceptance</td>" in page
    assert "Thanks is acceptance" in page and "she only says thanks" in page
    # Someone who hasn't taken the session sees none of it.
    assert "Nothing has been written down yet." in _notes(client, "dee")
