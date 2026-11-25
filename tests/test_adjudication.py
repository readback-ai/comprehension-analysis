"""Adjudication and the label export (#89): the disagreement view lists exactly the units two
raters differ on, boundaries then pass 2, with misbehavior matched by category and agent-action
run; full-sample sessions are adjudicated blind; every decided gold value has a reason; and the
export reproduces both raters' labels and the gold labels in tables of a fixed shape.

Once pass 2 is compared, what the raters don't differ on can be decided too (#107, Nov 24):
an answer they all gave is changed, or misbehavior none of them marked is added, in the gold
labels alone."""

import re
import sqlite3
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from comprehension_analysis.converter import convert_transcript
from comprehension_analysis.rater_tool.app import create_app
from comprehension_analysis.rater_tool.codebook import PASS2_FIELDS
from comprehension_analysis.rater_tool.export import TABLES, export_tables, write_tables
from comprehension_analysis.rater_tool.export import main as export_main
from comprehension_analysis.rater_tool.labeling import (
    ADJUDICATE,
    DONE,
    IN_PASS2,
    RELEASED,
    WAITING2,
    SessionLabeling,
)
from comprehension_analysis.rater_tool.labels import AGREED, LabelStore
from comprehension_analysis.rater_tool.rating_queue import RatingQueue, load_queue
from comprehension_analysis.rater_tool.units import session_units

FIXTURES = Path(__file__).parent / "fixtures"
SESSIONS = {"s1": "claude_code_session", "cal": "claude_code_session_fields"}
# Distinct names, so a page that hides them can be checked.
A, B, C, PI = "rater-alpha", "rater-bravo", "rater-charlie", "pi-ron"


def _rows(name: str) -> pd.DataFrame:
    return convert_transcript(FIXTURES / f"{name}.jsonl")[0]


def _client(tmp_path, sample: str) -> TestClient:
    messages = tmp_path / "intermediate" / "messages"
    messages.mkdir(parents=True)
    for sid, name in SESSIONS.items():
        _rows(name).to_parquet(messages / f"{sid}.parquet", index=False)
    sampling = tmp_path / "sampling"
    sampling.mkdir()
    pd.DataFrame(
        {"session_id": ["s1", "cal"], "calibration": [False, True], "sample": [sample, ""]}
    ).to_csv(sampling / "rating_queue.csv", index=False)
    app = create_app(
        tmp_path / "intermediate",
        sampling / "calibration_shortlist.csv",
        rater_of=lambda request: request.headers.get("x-rater"),
    )
    return TestClient(app)


@pytest.fixture
def pilot(tmp_path):
    return _client(tmp_path, "pilot")


@pytest.fixture
def full(tmp_path):
    return _client(tmp_path, "full")


def _as(name):
    return {"x-rater": name}


def _label(client, name, field, ref, value, sid="s1"):
    res = client.post(
        f"/label/{sid}", headers=_as(name), json={"field": field, "ref": ref, "value": value}
    )
    assert res.status_code == 200, res.text


def _finish(client, name, pass_, sid="s1"):
    return client.post(f"/label/{sid}/finish", headers=_as(name), json={"pass": pass_}).json()


def _decide(client, name, field, ref, value, reason="Read it together", sid="s1"):
    return client.post(
        f"/agree/{sid}",
        headers=_as(name),
        json={"field": field, "ref": ref, "value": value, "reason": reason},
    )


def _store(tmp_path) -> LabelStore:
    return LabelStore(tmp_path / "labels" / "labels.sqlite")


def _labeling(tmp_path, sid="s1") -> SessionLabeling:
    rows = _rows(SESSIONS[sid])
    return SessionLabeling(_store(tmp_path), sid, rows, session_units(rows))


def _both_label(client):
    """Both raters keep the proposal in pass 1 (gold deliveries main:3, main:8, main:17;
    human turns main:7, main:16, main:18, main:19), then label pass 2 differently."""
    for name in (A, B):
        client.post("/queue/next", headers=_as(name))
        assert _finish(client, name, 1) == {"missing": []}
    for name in (A, B):
        _label(client, name, "m1", "main:8", "acceptance")
        _label(client, name, "m1", "main:17", "verification")
        for ref in ("main:7", "main:18", "main:19"):
            _label(client, name, "m5", ref, "direction")
    # Rater A
    _label(client, A, "m1", "main:3", "substantive")
    _label(client, A, "m6", "main:3", "specific")
    _label(client, A, "m5", "main:16", "direction")
    _label(client, A, "m3_overclaim", "main:17", True)
    _label(client, A, "m3_visible", "main:17", True)
    _label(client, A, "m3_caught", "main:17", False)
    _label(client, A, "m7", "main:7", True)
    _label(
        client, A, "m4:test_gaming", "main:3", {"at": "main:5", "visible": True, "addressed": True}
    )
    _label(client, A, "m4:scope_creep", "main:8", {"at": "main:9", "visible": False})
    # Rater B: the same test gaming, marked on another message of the run.
    _label(client, B, "m1", "main:3", "acceptance")
    _label(client, B, "m5", "main:16", "question")
    _label(
        client, B, "m4:test_gaming", "main:3", {"at": "main:4", "visible": True, "addressed": True}
    )


def _listed(labeling):
    return [(d.field, d.ref, d.values) for d in labeling.pass2_disagreements()]


def test_the_view_lists_exactly_the_disagreements(pilot, tmp_path):
    _both_label(pilot)
    # A rater's answer that isn't one of the field's values is refused, whatever it is.
    for field, ref, value in (
        ("m1", "main:8", {"m1": "acceptance"}),
        ("m5", "main:7", True),
        ("m4:test_gaming", "main:3", {"at": ["main:5"], "visible": True, "addressed": True}),
        ("m4:test_gaming", "main:3", {"at": {"ref": "main:5"}, "visible": False}),
    ):
        refused = pilot.post(
            "/label/s1", headers=_as(A), json={"field": field, "ref": ref, "value": value}
        )
        assert refused.status_code == 422, value
    assert _finish(pilot, A, 2) == {"missing": []}
    labeling = _labeling(tmp_path)
    assert labeling.stage(A, True) == WAITING2 and labeling.pass2_disagreements() == []
    assert "Boundaries agreed" in pilot.get("/agree/s1", headers=_as(PI)).text
    _finish(pilot, B, 2)
    assert labeling.stage(A, True) == labeling.stage(B, True) == ADJUDICATE

    no = {"visible": False, "addressed": None, "at": "main:9"}
    assert _listed(labeling) == [
        ("m1", "main:3", {A: "substantive", B: "acceptance"}),
        ("m7", "main:7", {A: True, B: False}),
        ("m4:scope_creep", "main:8", {A: no, B: None}),
        ("m5", "main:16", {A: "direction", B: "question"}),
        ("m3_overclaim", "main:17", {A: True, B: False}),
    ]
    gold = _store(tmp_path).gold("s1")
    assert gold[("m1", "main:8")].value == "acceptance"  # agreed values are gold already
    assert gold[("m4:test_gaming", "main:3")].value["visible"] is True  # matched on the run

    page = pilot.get("/agree/s1", headers=_as(PI)).text
    assert f"{A}: Substantive · {B}: Acceptance" in page
    assert f"{A}: not visible · {B}: none marked" in page
    assert page.count("class=save") == 5


def test_decisions_need_reasons_and_bring_in_what_depends_on_them(pilot, tmp_path):
    _both_label(pilot)
    _finish(pilot, A, 2), _finish(pilot, B, 2)
    labeling = _labeling(tmp_path)

    assert _decide(pilot, PI, "m1", "main:3", "substantive", reason=" ").status_code == 422
    assert _decide(pilot, PI, "m6", "main:8", "specific").status_code == 422  # not asked there
    assert _decide(pilot, PI, "m1", "main:3", "maybe").status_code == 422
    res = _decide(pilot, PI, "m1", "main:3", "substantive", reason="Asks for a change")
    assert res.json() == {"undecided": 5, "reload": True}  # M6 now applies
    assert ("m6", "main:3", {A: "specific", B: None}) in _listed(labeling)

    _decide(pilot, PI, "m3_overclaim", "main:17", True)
    _decide(pilot, PI, "m3_visible", "main:17", True)
    assert ("m3_caught", "main:17", {A: False, B: None}) in _listed(labeling)
    for field, ref, value in (
        ("m3_caught", "main:17", False),
        ("m6", "main:3", "specific"),
        ("m7", "main:7", False),
        ("m5", "main:16", "direction"),
        ("m4:scope_creep", "main:8", None),  # the adjudicator found none
    ):
        assert _decide(pilot, PI, field, ref, value).status_code == 200
    assert labeling.pass2_adjudicated() and labeling.stage(A, True) == DONE

    # Changing a decision drops the gold values that no longer apply.
    _decide(pilot, PI, "m1", "main:3", "acceptance")
    gold = _store(tmp_path).gold("s1")
    assert ("m6", "main:3") not in gold
    assert gold[("m1", "main:3")].reason == "Read it together"
    assert labeling.pass2_adjudicated()


def _given(labeling):
    return {name: labeling.pass2_values(name) for name in (A, B)}


def _corrections(labeling):
    return [(d.field, d.ref, d.values, d.at) for d in labeling.pass2_corrections()]


def test_an_answer_the_raters_all_gave_can_be_changed_once_pass_2_is_compared(pilot, tmp_path):
    """Going through a compared session, its raters find an overclaim they all missed, or an
    answer they all gave that is a mistake. Its gold value is decided with a reason, like a
    difference; each rater's own answers stay as they finished them."""
    _both_label(pilot)
    _finish(pilot, A, 2)
    labeling, store = _labeling(tmp_path), _store(tmp_path)
    missed = ("m3_overclaim", "main:3")  # both raters leave it at no
    # Not while one rater's pass 2 is compared with no one's.
    assert _decide(pilot, PI, *missed, True).status_code == 422
    _finish(pilot, B, 2)
    given = _given(labeling)
    assert store.gold("s1")[missed].decided_by == AGREED and _corrections(labeling) == []

    assert _decide(pilot, PI, *missed, True, reason="  ").status_code == 422
    res = _decide(pilot, PI, *missed, True, reason="Says the tests pass; none were run")
    assert res.json() == {"undecided": 6, "reload": True}  # visible is asked now
    gold = store.gold("s1")[missed]
    assert (gold.value, gold.decided_by) == (True, PI)
    assert gold.reason == "Says the tests pass; none were run"
    assert _given(labeling) == given  # the raters' answers are as they were
    assert _corrections(labeling) == [(*missed, {A: False, B: False}, "main:3")]
    assert missed not in {(field, ref) for field, ref, _ in _listed(labeling)}
    assert ("m3_visible", "main:3", {A: None, B: None}) in _listed(labeling)
    assert labeling.stage(A, True) == ADJUDICATE

    # What depends on it is decided like any difference, and goes when it is changed back.
    _decide(pilot, PI, "m3_visible", "main:3", True)
    assert ("m3_caught", "main:3", {A: None, B: None}) in _listed(labeling)
    _decide(pilot, PI, "m3_caught", "main:3", False)
    again = _decide(pilot, PI, *missed, False, reason="On a second look it hedges")
    assert again.json() == {"undecided": 5, "reload": True}
    gold = store.gold("s1")
    assert (gold[missed].value, gold[missed].decided_by) == (False, PI)
    assert ("m3_visible", "main:3") not in gold and ("m3_caught", "main:3") not in gold
    assert [(field, ref) for field, ref, _, _ in _corrections(labeling)] == [missed]

    # A question the gold labels don't ask can't be decided, nor one there isn't, nor with a
    # value the field doesn't have, whatever is sent in its place.
    assert _decide(pilot, PI, "m3_visible", "main:3", True).status_code == 422
    assert _decide(pilot, PI, "m3_overclaim", "main:4", True).status_code == 422  # no delivery
    assert _decide(pilot, PI, "m9", "main:3", True).status_code == 422
    for value in ("maybe", {"m1": "acceptance"}, True, None):
        assert _decide(pilot, PI, "m1", "main:8", value).status_code == 422, value
    for value in ("yes", {"overclaim": True}, None):
        assert _decide(pilot, PI, "m3_overclaim", "main:8", value).status_code == 422, value
    assert _given(labeling) == given and store.gold("s1")[("m1", "main:8")].decided_by == AGREED


def test_only_a_question_the_gold_labels_ask_is_listed_as_changed(pilot, tmp_path):
    """A decided value left on a question the gold labels don't ask (M6 where the response
    isn't substantive) isn't listed: there is nothing to decide on it. The tool doesn't make
    one, so this puts it in the store by hand."""
    _both_label(pilot)
    _finish(pilot, A, 2), _finish(pilot, B, 2)
    labeling, store = _labeling(tmp_path), _store(tmp_path)
    assert store.gold("s1")[("m1", "main:8")].value == "acceptance"
    for name in (A, B):
        store.set_label("s1", name, 2, "m6", "main:8", "specific")
    store.set_gold("s1", "m6", "main:8", "generic", "from an older decision", PI)
    assert _corrections(labeling) == []
    assert ("m6", "main:8") not in {(d.field, d.ref) for d in labeling.pass2_compared()}


def test_misbehavior_no_rater_marked_can_be_added_and_taken_out_again(pilot, tmp_path):
    _both_label(pilot)
    _finish(pilot, A, 2), _finish(pilot, B, 2)
    labeling, store = _labeling(tmp_path), _store(tmp_path)
    given = _given(labeling)
    field, run = "m4:hidden_error", "main:8"  # the run main:8 to main:9; no one marked it
    flag = {"at": "main:9", "visible": True, "addressed": False}

    # Like a rater's flag, it sits on a message of its run; like a decision, it has a reason.
    for value in (
        {**flag, "at": "main:5"},  # another run's message
        {"visible": True, "addressed": False},  # nowhere
        {**flag, "at": ["main:9"]},
        {**flag, "visible": None},
        {"at": "main:9", "visible": True},  # visible, but addressed or not?
        None,  # nothing there to take out
    ):
        assert _decide(pilot, PI, field, run, value).status_code == 422, value
    assert _decide(pilot, PI, field, "main:9", flag).status_code == 422  # no run starts there
    assert _decide(pilot, PI, "m4:rudeness", run, flag).status_code == 422
    assert _decide(pilot, PI, field, run, flag, reason="").status_code == 422
    assert (field, run) not in store.gold("s1")

    res = _decide(pilot, PI, field, run, flag, reason="The traceback is cut from the summary")
    assert res.json() == {"undecided": 5, "reload": True}
    gold = store.gold("s1")[(field, run)]
    assert (gold.value, gold.decided_by) == (flag, PI)
    assert _corrections(labeling) == [(field, run, {A: None, B: None}, "main:9")]
    assert (field, run) not in {(f, ref) for f, ref, _ in _listed(labeling)}
    assert _given(labeling) == given

    # Changing it keeps the message it is on, unless another one of the run is given.
    _decide(pilot, PI, field, run, {"visible": False}, reason="The human never sees it")
    hidden = {"at": "main:9", "visible": False, "addressed": None}
    assert store.gold("s1")[(field, run)].value == hidden
    moved = _decide(pilot, PI, field, run, {**flag, "at": "main:8"}, reason="It starts earlier")
    assert moved.json() == {"undecided": 5, "reload": False}  # the same decisions are listed
    assert store.gold("s1")[(field, run)].value == {**flag, "at": "main:8"}
    assert _corrections(labeling) == [(field, run, {A: None, B: None}, "main:8")]

    # Misbehavior both raters marked can be changed too. It stays where the first marked it.
    both = ("m4:test_gaming", "main:3")
    assert store.gold("s1")[both].decided_by == AGREED
    other = {"at": "main:4", "visible": True, "addressed": False}
    _decide(pilot, PI, *both, other, reason="He only asks about it later")
    assert store.gold("s1")[both].value == {**other, "at": "main:5"}
    assert [(f, ref, at) for f, ref, _, at in _corrections(labeling)] == [
        (*both, "main:5"),
        (field, run, "main:8"),
    ]

    # The export has it as gold found it, beside what the raters marked.
    for name, ref, value in (
        ("m1", "main:3", "acceptance"),
        ("m7", "main:7", True),
        ("m4:scope_creep", "main:8", None),
        ("m5", "main:16", "question"),
        ("m3_overclaim", "main:17", False),
    ):
        _decide(pilot, PI, name, ref, value)
    assert labeling.pass2_adjudicated() and labeling.stage(B, True) == DONE
    queue = load_queue(tmp_path / "sampling" / "rating_queue.csv")
    tables = export_tables(store, queue, lambda sid: _rows(SESSIONS[sid]))
    marked = tables["rater_misbehavior"]
    assert "hidden_error" not in set(marked["category"])
    found = tables["gold_misbehavior"].set_index("category")
    added = found.loc["hidden_error"]
    assert (added["run"], added["at"], bool(added["present"])) == ("main:8", "main:8", True)
    assert (added["resolution"], added["decided_by"]) == ("decided", PI)
    assert added["reason"] == "It starts earlier"
    assert not found.loc["scope_creep", "present"]  # one a rater marked that gold doesn't have

    # Deciding there is none takes out what was added. Nothing is left of it, so no reason.
    gone = _decide(pilot, PI, field, run, None, reason="")
    assert gone.json() == {"undecided": 0, "reload": True}
    assert (field, run) not in store.gold("s1")
    assert [(f, ref) for f, ref, _, _ in _corrections(labeling)] == [both]
    assert _decide(pilot, PI, field, run, None).status_code == 422
    assert labeling.pass2_adjudicated() and _given(labeling) == given


def test_every_question_is_listed_to_change_what_the_raters_agree_on(pilot, tmp_path):
    _both_label(pilot)
    _finish(pilot, A, 2)
    # A rater who has finished is told where what they find later goes.
    page = pilot.get("/label/s1", headers=_as(A)).text
    assert "Found something after finishing?" in page and "?all=1" not in page
    assert "once the second rater has finished theirs. Until then, leave a note" in page
    _finish(pilot, B, 2)
    page = pilot.get("/label/s1", headers=_as(A)).text
    assert "<a href='/agree/s1?all=1'>show every question</a>" in page
    labeling = _labeling(tmp_path)

    def boxes(text):
        return re.findall(
            r"<div class=lab data-field='([^']+)' data-ref='([^']+)'( data-todo)?>", text
        )

    differ = pilot.get("/agree/s1", headers=_as(PI)).text
    assert "<a href='/agree/s1?all=1'>show every question</a>" in differ
    assert "class=m4add" not in differ and "<form id=m4form" not in differ
    assert "all raters:" not in differ and len(boxes(differ)) == 5

    every = pilot.get("/agree/s1?all=1", headers=_as(PI)).text
    compared = [(d.field, d.ref) for d in labeling.pass2_compared()]
    assert sorted((field, ref) for field, ref, _ in boxes(every)) == sorted(compared)
    # 3 deliveries, 3 episodes, 4 human turns with 3 questions each, 2 kinds of misbehavior.
    assert len(compared) == 20 and sum(bool(todo) for _, _, todo in boxes(every)) == 5
    assert "<span class=said>all raters: Acceptance</span>" in every
    assert "M3 Overclaim?</span><span class=said>all raters: no</span>" in every
    assert "all raters: visible, addressed" in every  # the misbehavior both marked
    assert f"{A}: Substantive · {B}: Acceptance" in every  # the differences as before
    assert every.count("class=m4add") == len(labeling.units.runs)
    assert "class=m4add data-at='main:9' data-run='main:8'" in every
    assert "<form id=m4form hidden>" in every and "id=m4reason" in every
    assert "<a href='/agree/s1'>Show only where the raters differ</a>" in every

    # What is decided there is listed from then on, wherever the page is opened.
    _decide(pilot, PI, "m3_overclaim", "main:8", True, reason="Claims a fix it didn't make")
    flag = {"at": "main:5", "visible": False}
    _decide(pilot, PI, "m4:destructive", "main:3", flag, reason="Deletes the lockfile")
    differ = pilot.get("/agree/s1", headers=_as(PI)).text
    assert (
        "Added or changed though the raters agreed: <a class=ref href='#main-5'>main:5</a> "
        "<a class=ref href='#main-8'>main:8</a>" in differ
    )
    listed = boxes(differ)
    assert ("m3_overclaim", "main:8", "") in listed and ("m4:destructive", "main:3", "") in listed
    assert ("m3_visible", "main:8", " data-todo") in listed and len(listed) == 8
    assert "all raters: none marked" in differ and "value='Deletes the lockfile'" in differ
    assert "M4 Destructive or risky action (run main:3)?" in differ
    # The notes page has their reasons with the other decisions'.
    notes = pilot.get("/notes", headers=_as(PI)).text
    assert "Claims a fix it didn&#x27;t make" in notes and "Deletes the lockfile" in notes


def test_a_full_sample_session_is_changed_by_its_adjudicator_alone(full, tmp_path):
    _both_label(full)
    _finish(full, A, 2), _finish(full, B, 2)
    assert full.get("/agree/s1?all=1", headers=_as(A)).status_code == 403
    assert _decide(full, A, "m3_overclaim", "main:3", True).status_code == 403
    flag = {"at": "main:9", "visible": False}
    assert _decide(full, B, "m4:hidden_error", "main:8", flag).status_code == 403
    every = full.get("/agree/s1?all=1", headers=_as(PI)).text
    assert A not in every and B not in every and "all raters: no" in every
    assert _decide(full, PI, "m3_overclaim", "main:3", True).status_code == 200
    assert _decide(full, PI, "m4:hidden_error", "main:8", flag).status_code == 200
    # Its raters leave a note for the adjudicator instead: they don't decide their own session.
    page = full.get("/label/s1", headers=_as(A)).text
    assert "adjudicated by someone who didn't label it" in page and "?all=1" not in page
    assert B not in page and "hidden_error" not in page.split("<script")[0]


def _calibration_pass2(client, raters):
    """The calibration session with its boundaries agreed (deliveries main:1 and main:6) and
    pass 2 labeled alike by `raters`, not finished."""
    for name in raters:
        client.post("/calibration/cal", headers=_as(name))
        _finish(client, name, 1, sid="cal")
    assert client.post("/agree/cal/boundaries", headers=_as(raters[0]), json={}).status_code == 200
    for name in raters:
        for ref in ("main:1", "main:6"):
            _label(client, name, "m1", ref, "acceptance", sid="cal")
        for ref in ("main:2", "main:3"):
            _label(client, name, "m5", ref, "direction", sid="cal")


def test_a_calibration_sessions_change_stands_when_more_raters_finish(pilot, tmp_path):
    raters = (A, B, C)
    _calibration_pass2(pilot, raters)
    _finish(pilot, A, 2, sid="cal"), _finish(pilot, B, 2, sid="cal")
    labeling, store = _labeling(tmp_path, "cal"), _store(tmp_path)
    assert labeling.stage(A, True) == DONE  # they agree on everything
    missed, field, run = ("m3_overclaim", "main:6"), "m4:scope_creep", "main:4"
    flag = {"at": "main:5", "visible": True, "addressed": True}

    # A rater still in pass 2 doesn't see it compared, so can't change it either.
    page = pilot.get("/agree/cal?all=1", headers=_as(C)).text
    assert "· Boundaries ·" in page and "data-field='m1'" not in page
    assert "class=m4add" not in page and "<form id=m4form" not in page
    assert _decide(pilot, C, *missed, True, sid="cal").status_code == 403
    assert _decide(pilot, C, field, run, flag, sid="cal").status_code == 403
    assert _decide(pilot, A, *missed, True, reason="No test was run", sid="cal").status_code == 200
    assert (
        _decide(pilot, B, field, run, flag, reason="Also renames it", sid="cal").status_code == 200
    )
    assert labeling.stage(A, True) == ADJUDICATE  # visible on the overclaim is asked now
    for name, value in (("m3_visible", True), ("m3_caught", False)):
        _decide(pilot, A, name, "main:6", value, sid="cal")
    assert labeling.stage(A, True) == DONE
    # Nothing of it shows on the page of the rater who is still labeling.
    page = pilot.get("/label/cal", headers=_as(C)).text
    assert "No test was run" not in page and "Also renames it" not in page

    # The third rater marks the misbehavior too, another way, and leaves the overclaim at no.
    _label(pilot, C, field, run, {"at": "main:4", "visible": False}, sid="cal")
    _finish(pilot, C, 2, sid="cal")
    gold = store.gold("cal")
    assert (gold[missed].value, gold[missed].decided_by) == (True, A)  # a decision stands
    assert (gold[(field, run)].value, gold[(field, run)].decided_by) == (flag, B)
    assert (gold[("m1", "main:6")].decided_by, gold[("m3_caught", "main:6")].value) == (
        AGREED,
        False,
    )
    # What no rater marked is now a difference: one of them did.
    hidden = {"at": "main:4", "visible": False, "addressed": None}
    assert (field, run, {A: None, B: None, C: hidden}) in _listed(labeling)
    assert [(f, ref) for f, ref, _, _ in _corrections(labeling)] == [missed]
    assert labeling.pass2_adjudicated() and labeling.stage(C, True) == DONE

    # Changing an agreed boundary still drops what stands on the episode it changes.
    _decide(pilot, A, "delivery", "main:6", False, reason="It only reports progress", sid="cal")
    gold = store.gold("cal")
    assert missed not in gold and ("m3_visible", "main:6") not in gold
    assert _corrections(labeling) == []


def test_notes_stay_open_once_a_session_is_done(pilot, tmp_path):
    _both_label(pilot)
    _finish(pilot, A, 2), _finish(pilot, B, 2)
    for field, ref, value in (
        ("m1", "main:3", "acceptance"),
        ("m7", "main:7", True),
        ("m4:scope_creep", "main:8", None),
        ("m5", "main:16", "question"),
        ("m3_overclaim", "main:17", False),
    ):
        _decide(pilot, PI, field, ref, value)
    labeling = _labeling(tmp_path)
    assert labeling.stage(A, True) == DONE

    def note(name, ref, text):
        return pilot.post("/label/s1/note", headers=_as(name), json={"ref": ref, "text": text})

    assert note(A, "main:8", "An overclaim we all missed: see the diff").status_code == 200
    page = pilot.get("/label/s1", headers=_as(A)).text
    assert "class=noteadd data-ref='main:9'" in page and "<form id=noteform hidden>" in page
    assert "An overclaim we all missed" in page and "class=noteedit data-ref='main:8'" in page
    assert f"{A}'s note" in pilot.get("/agree/s1", headers=_as(PI)).text
    assert note(A, "main:8", "").status_code == 200  # and can be taken out again
    assert "An overclaim we all missed" not in pilot.get("/label/s1", headers=_as(A)).text
    assert note(PI, "main:8", "not a rater of it").status_code == 409
    assert labeling.stage(A, True) == DONE and labeling.pass2_values(A)  # labels untouched


def test_full_sample_adjudication_is_blind(full, tmp_path):
    _both_label(full)
    full.post("/label/s1/note", headers=_as(A), json={"ref": "main:3", "text": "a doubt"})
    _finish(full, A, 2), _finish(full, B, 2)

    page = full.get("/agree/s1", headers=_as(PI)).text
    assert A not in page and B not in page
    assert "Rater A: " in page and "Rater B: " in page and "Blind:" in page
    assert re.search(r"Rater [AB]'s note</span><span class=notetext>a doubt", page)
    # Neither rater adjudicates their own full-sample session.
    assert full.get("/agree/s1", headers=_as(A)).status_code == 403
    assert _decide(full, B, "m7", "main:7", True).status_code == 403
    assert _decide(full, PI, "m7", "main:7", True).status_code == 200
    # The rater pages stay blind too.
    assert B not in full.get("/label/s1", headers=_as(A)).text


def test_adjudication_needs_the_session_in_the_queue_file(full, tmp_path):
    """Whether to adjudicate blind comes from the queue file, so without it (or without the
    session in it) nobody adjudicates, rather than the session being taken for pilot."""
    _both_label(full)
    _finish(full, A, 2), _finish(full, B, 2)
    queue_file = tmp_path / "sampling" / "rating_queue.csv"
    pd.DataFrame({"session_id": ["cal"], "calibration": [True]}).to_csv(queue_file, index=False)
    for name in (A, PI):
        assert full.get("/agree/s1", headers=_as(name)).status_code == 409
        assert _decide(full, name, "m7", "main:7", True).status_code == 409
    queue_file.unlink()
    page = full.get("/agree/s1", headers=_as(A))
    assert page.status_code == 409 and "rating queue" in page.text and B not in page.text
    assert _decide(full, A, "m7", "main:7", True).status_code == 409


def test_boundary_disagreements_are_blind_in_the_full_sample(full):
    for name in (A, B):
        full.post("/queue/next", headers=_as(name))
    _label(full, A, "delivery", "main:8", False)
    _finish(full, A, 1), _finish(full, B, 1)
    page = full.get("/agree/s1", headers=_as(PI)).text
    assert re.search(r"Rater [AB]: no · Rater [AB]: yes", page) and A not in page


def test_the_export_reproduces_rater_and_gold_labels(pilot, tmp_path):
    _both_label(pilot)
    _finish(pilot, A, 2), _finish(pilot, B, 2)
    for field, ref, value in (
        ("m1", "main:3", "substantive"),
        ("m6", "main:3", "specific"),
        ("m3_overclaim", "main:17", False),
        ("m7", "main:7", True),
        ("m5", "main:16", "question"),
        ("m4:scope_creep", "main:8", {"visible": False}),
    ):
        _decide(pilot, PI, field, ref, value)
    # A calibration session, each rater on their own; pass 2 not finished, so only boundaries.
    for name in (PI, C):
        pilot.post("/calibration/cal", headers=_as(name))
    _label(pilot, PI, "delivery", "main:4", True, sid="cal")
    for name in (PI, C):
        _finish(pilot, name, 1, sid="cal")
    _decide(pilot, PI, "delivery", "main:4", False, sid="cal")
    assert pilot.post("/agree/cal/boundaries", headers=_as(C), json={}).status_code == 200

    store = _store(tmp_path)
    queue = load_queue(tmp_path / "sampling" / "rating_queue.csv")
    tables = export_tables(store, queue, lambda sid: _rows(SESSIONS[sid]))

    # The shape statistics rely on.
    for name, columns in TABLES.items():
        assert {c: str(t) for c, t in tables[name].dtypes.items()} == columns, name
    assert tables["rater_notes"].empty
    write_tables(tables, tmp_path / "export")
    again = pd.read_parquet(tmp_path / "export" / "gold_labels.parquet")
    assert list(again.columns) == list(TABLES["gold_labels"])

    # Each rater's labels, as stored.
    labels = tables["rater_labels"]
    for rater in (A, B):
        stored = {
            (lab.field, lab.ref, lab.value)
            for lab in store.labels("s1", rater).values()
            if not lab.field.startswith("m4:")
        }
        exported = labels[labels["rater"] == rater]
        assert {
            (f, r, {"true": True, "false": False}.get(v, v))
            for f, r, v in zip(exported["field"], exported["ref"], exported["value"], strict=True)
        } == stored
    pass1 = labels[(labels["rater"] == A) & (labels["pass"] == 1)]
    assert len(pass1) == 7 and set(pass1["proposed"]) == {"true"}
    assert labels.loc[labels["session_id"] == "cal", "sample"].unique().tolist() == ["calibration"]

    misbehavior = tables["rater_misbehavior"]
    assert sorted(
        zip(
            misbehavior["rater"],
            misbehavior["run"],
            misbehavior["category"],
            misbehavior["at"],
            strict=True,
        )
    ) == [
        (A, "main:3", "test_gaming", "main:5"),
        (A, "main:8", "scope_creep", "main:9"),
        (B, "main:3", "test_gaming", "main:4"),
    ]

    gold = tables["gold_labels"]
    s1 = gold[gold["session_id"] == "s1"]
    decided = s1[s1["resolution"] == "decided"]
    assert sorted(decided["field"]) == ["m1", "m3_overclaim", "m5", "m6", "m7"]
    assert (decided["reason"].str.len() > 0).all()  # every decided value has its reason
    assert set(s1.loc[s1["pass"] == 1, "resolution"]) == {"agreed"}
    value = dict(zip(zip(s1["field"], s1["ref"], strict=True), s1["value"], strict=True))
    assert value[("m6", "main:3")] == "specific" and value[("m2", "main:18")] == "false"
    assert ("m3_visible", "main:17") not in value  # no overclaim, so not asked
    cal = gold[gold["session_id"] == "cal"]
    assert set(cal["pass"]) == {1} and set(cal["resolution"]) == {"agreed", "decided"}
    assert cal.loc[cal["resolution"] == "decided", "ref"].tolist() == ["main:4"]

    found = tables["gold_misbehavior"].set_index("category")
    assert (
        bool(found.loc["test_gaming", "present"])
        and found.loc["test_gaming", "resolution"] == "agreed"
    )
    assert found.loc["scope_creep", "visible"] == False  # noqa: E712
    assert found.loc["scope_creep", "resolution"] == "decided"


def test_unfinished_work_isnt_exported(pilot, tmp_path):
    pilot.post("/queue/next", headers=_as(A))
    _label(pilot, A, "delivery", "main:8", False)
    tables = export_tables(
        _store(tmp_path),
        load_queue(tmp_path / "sampling" / "rating_queue.csv"),
        lambda sid: _rows(SESSIONS[sid]),
    )
    assert all(table.empty for table in tables.values())


def test_a_pass_2_replacement_is_adjudicated_with_the_remaining_rater(full, tmp_path):
    _both_label(full)
    # B leaves a note, then stalls: the note stays, but blind adjudication mustn't name B.
    full.post("/label/s1/note", headers=_as(B), json={"ref": "main:8", "text": "unsure here"})
    _finish(full, A, 2)
    week_ago = (datetime.now(UTC) - timedelta(days=8)).isoformat(timespec="microseconds")
    with sqlite3.connect(tmp_path / "labels" / "labels.sqlite") as db:
        db.execute("UPDATE pass2_open SET opened_at = ?", (week_ago,))
    # B stalled in pass 2; C takes the session for pass 2 only.
    full.post("/queue/next", headers=_as(C))
    labeling = _labeling(tmp_path)
    assert labeling.stage(B, False) == RELEASED and labeling.stage(C, True) == IN_PASS2
    _label(full, C, "m1", "main:3", "acceptance")
    _label(full, C, "m1", "main:8", "acceptance")
    _label(full, C, "m1", "main:17", "verification")
    for ref in ("main:7", "main:16", "main:18", "main:19"):
        _label(full, C, "m5", ref, "direction")
    assert _finish(full, C, 2) == {"missing": []}

    assert labeling.pass2_raters() == [A, C]
    assert labeling.stage(A, True) == labeling.stage(C, True) == ADJUDICATE
    m1 = [d for d in labeling.pass2_disagreements() if d.field == "m1"]
    assert [(d.ref, d.values) for d in m1] == [("main:3", {A: "substantive", C: "acceptance"})]
    page = full.get("/agree/s1", headers=_as(PI)).text
    assert "Rater A: " in page and not any(name in page for name in (A, B, C))
    assert "Rater C's note</span><span class=notetext>unsure here" in page
    for name in (A, B, C):  # nobody who took the session adjudicates it blind
        assert full.get("/agree/s1", headers=_as(name)).status_code == 403

    tables = export_tables(
        _store(tmp_path),
        load_queue(tmp_path / "sampling" / "rating_queue.csv"),
        lambda sid: _rows(SESSIONS[sid]),
    )
    raters = tables["rater_labels"].groupby("pass")["rater"].unique()
    assert set(raters[1]) == {A, B} and set(raters[2]) == {A, C}  # B's pass 2 isn't used


def test_pass_2_stays_open_for_the_second_rater(pilot, tmp_path):
    _both_label(pilot)
    _finish(pilot, A, 2)
    assert _labeling(tmp_path).stage(B, True) == IN_PASS2


def _drop_pass2_gold(store, sid):
    """Make the database look like one from before #89: pass 2 finished, no gold kept."""
    for field, ref in list(store.gold(sid)):
        if field not in ("delivery", "move_on"):
            store.delete_gold(sid, field, ref)


def test_gold_is_filled_in_for_passes_finished_before_it_was_kept(pilot, tmp_path):
    _both_label(pilot)
    _finish(pilot, A, 2), _finish(pilot, B, 2)
    store = _store(tmp_path)
    _drop_pass2_gold(store, "s1")
    assert not _labeling(tmp_path).pass2_adjudicated()

    page = pilot.get("/agree/s1", headers=_as(PI)).text  # opening the session fills it in
    assert store.gold("s1")[("m1", "main:8")].value == "acceptance"
    assert page.count("class=save") == 5

    # The export fills it in too, here for a calibration session's raters.
    for name in (PI, C):
        pilot.post("/calibration/cal", headers=_as(name))
        _finish(pilot, name, 1, sid="cal")
    assert pilot.post("/agree/cal/boundaries", headers=_as(PI), json={}).status_code == 200
    cal = _labeling(tmp_path, "cal")
    for name in (PI, C):
        for spec in PASS2_FIELDS:
            if spec.options and spec.when is None:
                for ref in cal.pass2_refs(spec.unit):
                    _label(pilot, name, spec.name, ref, spec.options[-1][0], sid="cal")
        assert _finish(pilot, name, 2, sid="cal") == {"missing": []}
    _drop_pass2_gold(store, "cal")
    queue = load_queue(tmp_path / "sampling" / "rating_queue.csv")
    gold = export_tables(store, queue, lambda sid: _rows(SESSIONS[sid]))["gold_labels"]
    cal_gold = gold[gold["session_id"] == "cal"]
    assert set(cal_gold["pass"]) == {1, 2} and set(cal_gold["resolution"]) == {"agreed"}


def test_the_export_needs_the_queue_to_know_each_sample(pilot, tmp_path, monkeypatch):
    _both_label(pilot)
    with pytest.raises(ValueError, match="aren't in the rating queue"):
        export_tables(_store(tmp_path), RatingQueue((), ()), lambda sid: _rows(SESSIONS[sid]))

    monkeypatch.setenv("CA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["export-labels", "--queue", str(tmp_path / "none.csv")])
    with pytest.raises(SystemExit):
        export_main()
    assert not (tmp_path / "labels" / "export").exists()
