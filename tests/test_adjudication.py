"""Adjudication and the label export (#89): the disagreement view lists exactly the units two
raters differ on, boundaries then pass 2, with misbehavior matched by category and agent-action
run; full-sample sessions are adjudicated blind; every decided gold value has a reason; and the
export reproduces both raters' labels and the gold labels in tables of a fixed shape."""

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
from comprehension_analysis.rater_tool.labels import LabelStore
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
    assert _decide(pilot, PI, "m1", "main:8", "substantive").status_code == 422  # agreed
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
