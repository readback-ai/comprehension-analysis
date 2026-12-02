"""Scoring a judge run against gold labels (#113, #110), on worked examples with known kappa
and known episode F1. The sessions are small hand-written transcripts, the tables are written
and read back as files, and one test scores against a real label export."""

import json
import sys
from pathlib import Path

import pandas as pd
import pytest

from comprehension_analysis.converter import convert_transcript
from comprehension_analysis.judge_scoring import (
    NO_ANSWER,
    WEIGHTS,
    Gold,
    JudgeRun,
    ScoringError,
    as_record,
    main,
    report,
    score,
)
from comprehension_analysis.rater_tool.export import export_tables, write_tables
from comprehension_analysis.rater_tool.labeling import SessionLabeling
from comprehension_analysis.rater_tool.labels import LabelStore
from comprehension_analysis.rater_tool.rating_queue import RatingQueue
from comprehension_analysis.rater_tool.units import Episode, episodes, session_units

FIXTURES = Path(__file__).parent / "fixtures"

# Two transcripts, written as one letter per message: h a human turn, a an agent message,
# t a tool result.
#
# SHORT, positions 0 to 8: agent messages 1, 3, 5, 6, 8; later human turns 4, 7. The proposal
# marks deliveries 3, 6, 8 (the last agent message before each human turn and before the end)
# and move-ons 4, 7. Runs: main:1 (with the tool result main:2 and main:3), main:5 (with
# main:6) and main:8.
SHORT = "hatahaaha"
# LONG, positions 0 to 13: agent messages 1, 3, ..., 13, each a run of its own and each a
# delivery in the proposal; later human turns 2, 4, ..., 12.
LONG = "hahahahahahaha"


def _session(script: str) -> pd.DataFrame:
    """A main transcript's message rows, with the columns the units are worked out from."""
    roles = {"h": "user", "a": "assistant", "t": "tool"}
    return pd.DataFrame(
        {
            "transcript": "main",
            "position": range(len(script)),
            "role": [roles[letter] for letter in script],
            "is_synthetic": False,
            "is_human_turn": [letter == "h" for letter in script],
            "is_human_action": False,
            "tool_calls": None,
            "parent_tool_use_id": None,
        }
    )


def test_the_scripts_give_the_units_the_examples_rely_on():
    short, long_ = session_units(_session(SHORT)), session_units(_session(LONG))
    assert short.agent_messages == (1, 3, 5, 6, 8) and short.later_human_turns == (4, 7)
    assert short.proposal.deliveries == [3, 6, 8] and short.proposal.move_ons == [4, 7]
    assert short.runs == {
        "main:1": "main:1",
        "main:2": "main:1",
        "main:3": "main:1",
        "main:5": "main:5",
        "main:6": "main:5",
        "main:8": "main:8",
    }
    assert episodes(_session(SHORT), {3, 5, 8}) == [
        Episode(3, (3,), 4),
        Episode(5, (5,), 7),
        Episode(8, (8,), None),
    ]
    assert long_.agent_messages == (1, 3, 5, 7, 9, 11, 13)
    assert long_.later_human_turns == (2, 4, 6, 8, 10, 12)
    assert sorted(set(long_.runs.values())) == sorted(f"main:{p}" for p in long_.agent_messages)


# Building tables


def _labels(**fields) -> dict:
    """Labels by (field, reference) from `field={position: value}`; True and False become the
    stored `true` and `false`."""
    stored = {True: "true", False: "false"}
    return {
        (name, f"main:{position}"): stored.get(value, value)
        for name, marked in fields.items()
        for position, value in marked.items()
    }


def _boundaries(script: str, deliveries: set, move_ons: set) -> dict:
    """A label for every boundary unit, as raters and gold have: yes for the positions given."""
    units = session_units(_session(script))
    return _labels(
        delivery={p: p in deliveries for p in units.agent_messages},
        move_on={p: p in move_ons for p in units.move_on_candidates},
    )


def _write(folder: Path, name: str, rows: list[dict], columns: list[str], parquet=False) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    table = pd.DataFrame(rows, columns=columns)
    if parquet:
        table.to_parquet(folder / f"{name}.parquet", index=False)
    else:
        table.to_csv(folder / f"{name}.csv", index=False)


def _label_rows(sessions: dict, **more) -> list[dict]:
    return [
        {"session_id": sid, "field": field, "ref": ref, "value": value, **more}
        for sid, labels in sessions.items()
        for (field, ref), value in labels.items()
    ]


GOLD_MISBEHAVIOR = ("session_id", "run", "category", "present", "visible", "addressed")


def _gold(
    folder: Path, sessions: dict, *, samples=None, misbehavior=(), raters=None, parquet=False
) -> Gold:
    """Write the label export's tables for `sessions` ({session: labels}) and read them back.
    `misbehavior` rows are (session, run, category, present, visible, addressed); `raters` is
    {session: {rater: labels}}."""
    rows = _label_rows(sessions)
    for row in rows:
        row["sample"] = (samples or {}).get(row["session_id"], "pilot")
    _write(folder, "gold_labels", rows, ["session_id", "sample", "field", "ref", "value"], parquet)
    _write(
        folder,
        "gold_misbehavior",
        [dict(zip(GOLD_MISBEHAVIOR, row, strict=True), at=row[1]) for row in misbehavior],
        ["session_id", "run", "category", "present", "at", "visible", "addressed"],
        parquet,
    )
    rater_rows = [
        row
        for sid, by_rater in (raters or {}).items()
        for rater, labels in by_rater.items()
        for row in _label_rows({sid: labels}, rater=rater)
    ]
    columns = ["session_id", "rater", "field", "ref", "value"]
    _write(folder, "rater_labels", rater_rows, columns, parquet)
    return Gold.read(folder)


def _run(folder: Path, sessions: dict, *, misbehavior=None, log=None, parquet=False) -> JudgeRun:
    """Write a judge run's tables and read them back. `misbehavior` rows are (session,
    category, at, visible, addressed), and no table is written without them; `log` rows are
    (session, fields, cost_usd)."""
    columns = ["session_id", "field", "ref", "value"]
    _write(folder, "judge_labels", _label_rows(sessions), columns, parquet)
    if misbehavior is not None:
        columns = ["session_id", "category", "at", "visible", "addressed"]
        rows = [dict(zip(columns, row, strict=True)) for row in misbehavior]
        _write(folder, "judge_misbehavior", rows, columns, parquet)
    if log is not None:
        columns = ["session_id", "fields", "cost_usd"]
        rows = [dict(zip(columns, row, strict=True)) for row in log]
        _write(folder, "judge_runs", rows, columns, parquet)
    return JudgeRun.read_from(folder)


def _rows_of(scripts: dict):
    """`session_rows` for sessions given as {session: script}."""
    return lambda session_id: _session(scripts[session_id]) if session_id in scripts else None


def _kappa(result, name):
    return result.parts[name].kappa


# Segmentation


SHORT_GOLD = _boundaries(SHORT, {3, 6, 8}, {7})
TWO_RATERS = {
    "s": {"ana": _boundaries(SHORT, {3, 6, 8}, {7}), "ben": _boundaries(SHORT, {3, 8}, {4, 7})}
}


def test_segmentation_is_scored_against_gold_with_the_proposal_and_the_raters_beside_it(tmp_path):
    gold = _gold(tmp_path / "gold", {"s": SHORT_GOLD}, raters=TWO_RATERS)
    # The judge misses the delivery at main:6, so its two episodes end at main:4 and at the
    # session end; gold has a third that ends at main:7. A judge lists only what it marks.
    run = _run(tmp_path / "run", {"s": _labels(delivery={3: True, 8: True}, move_on={7: True})})

    result = score(gold, run, _rows_of({"s": SHORT}))

    # Deliveries over the five agent messages: gold yes on 3, the judge on 2, agreeing on 4.
    # Chance 0.6 * 0.4 + 0.4 * 0.6 = 0.48, so kappa (0.8 - 0.48) / 0.52.
    delivery = result.parts["delivery"]
    assert (delivery.units, delivery.minority) == (5, 2)
    assert delivery.raw == pytest.approx(0.8)
    assert delivery.kappa == pytest.approx(0.32 / 0.52)
    assert delivery.ac1 == pytest.approx(0.6)  # Gwet's chance term is 2 * 0.5 * 0.5
    assert _kappa(result, "move_on") == pytest.approx(1.0)
    # Episodes: 2 shared of the judge's 2 and gold's 3, so F1 = 2 * 2 / (2 + 3).
    judge = result.episodes["judge"]
    assert (judge.matched, judge.predicted, judge.actual) == (2, 2, 3)
    assert judge.f1 == pytest.approx(0.8) and judge.recall == pytest.approx(2 / 3)

    # The proposal has gold's deliveries, and marks every human turn a move-on: over the two
    # turns it agrees on one, which is what chance gives (0.5 * 1 + 0.5 * 0).
    assert result.references["proposal delivery"].kappa == pytest.approx(1.0)
    assert result.references["proposal move_on"].kappa == pytest.approx(0.0)
    assert result.episodes["proposal"].f1 == pytest.approx(1.0)

    # The two raters before resolution differ as gold and the judge do on deliveries, and as
    # gold and the proposal do on move-ons.
    assert result.references["raters delivery"].kappa == pytest.approx(0.32 / 0.52)
    assert result.references["raters move_on"].kappa == pytest.approx(0.0)
    assert result.episodes["raters"].f1 == pytest.approx(0.8)

    # The bar: kappas 0.62 and 1.0 are at least 0.6, and F1 0.8 isn't more than 0.10 below
    # the raters' 0.8.
    assert result.meets_bar() is True
    assert result.counts["sessions with a segmentation reading"] == 1
    text = report(result)
    assert "Delivery" in text and "kappa  0.62  AC1  0.60  agree  80.0%  5 agent messages" in text
    assert "episode F1 0.80 (precision 1.00, recall 0.67): 2 shared, of gold's 3 and its 2" in text
    assert "below the two raters': met" in text
    # No metric was read, so none is scored and nothing is weighted.
    assert result.weighted is None and result.left_out == list(WEIGHTS)
    assert "Weighted macro kappa: n/a, over 0 of the 9 weighted parts" in text


def test_the_segmentation_bar_needs_both_kappas_and_the_raters_f1(tmp_path):
    rows = _rows_of({"s": SHORT})
    good = {"s": _labels(delivery={3: True, 8: True}, move_on={7: True})}
    # This judge calls every human turn a move-on, like the proposal: kappa 0.
    eager = {"s": _labels(delivery={3: True, 8: True}, move_on={4: True, 7: True})}

    gold = _gold(tmp_path / "gold", {"s": SHORT_GOLD}, raters=TWO_RATERS)
    missed = score(gold, _run(tmp_path / "eager", eager), rows)
    assert _kappa(missed, "move_on") == pytest.approx(0.0) and missed.meets_bar() is False
    assert "below the two raters': missed" in report(missed)

    # Without two raters' pass 1 labels there is no F1 to compare with: the bar can't be
    # judged, unless a kappa already misses it. Three raters aren't a pair either.
    alone = _gold(tmp_path / "alone", {"s": SHORT_GOLD})
    result = score(alone, _run(tmp_path / "good", good), rows)
    assert "raters" not in result.episodes and result.meets_bar() is None
    assert "can't be said yet" in report(result)
    assert score(alone, _run(tmp_path / "eager2", eager), rows).meets_bar() is False
    three = {"s": {**TWO_RATERS["s"], "cy": _boundaries(SHORT, {3}, set())}}
    crowd = _gold(tmp_path / "crowd", {"s": SHORT_GOLD}, raters=three)
    assert "raters" not in score(crowd, _run(tmp_path / "good2", good), rows).episodes
    # A rater who took over pass 2 only has no boundaries of their own: still a pair.
    replaced = {"s": {**TWO_RATERS["s"], "cy": _labels(m7={4: False, 7: True})}}
    relief = _gold(tmp_path / "relief", {"s": SHORT_GOLD}, raters=replaced)
    assert score(relief, _run(tmp_path / "good4", good), rows).meets_bar() is True
    # A reading that marks deliveries only isn't a segmentation reading.
    partial = _run(tmp_path / "partial", good, log=[("s", "delivery", 0)])
    assert score(relief, partial, rows).parts == {}

    # The two F1s are compared only over the same sessions: with a second session that has
    # one rater, the judge's F1 covers two sessions and the raters' one.
    lone = {**TWO_RATERS, "t": {"ana": SHORT_GOLD}}
    mixed = _gold(tmp_path / "mixed", {"s": SHORT_GOLD, "t": SHORT_GOLD}, raters=lone)
    both = {"s": good["s"], "t": good["s"]}
    result = score(mixed, _run(tmp_path / "both", both), _rows_of({"s": SHORT, "t": SHORT}))
    assert result.episodes["raters"].actual == 3 and result.episodes["judge"].actual == 6
    assert result.meets_bar() is None
    assert "doesn't cover every session the judge's does" in report(result)

    # A judge 0.2 below the raters' F1 misses. Here the raters agree on everything (F1 1.0).
    same = {"s": {"ana": SHORT_GOLD, "ben": SHORT_GOLD}}
    agreed = _gold(tmp_path / "agreed", {"s": SHORT_GOLD}, raters=same)
    result = score(agreed, _run(tmp_path / "good3", good), rows)
    assert result.episodes["raters"].f1 == pytest.approx(1.0) and result.meets_bar() is False


def test_episodes_match_by_the_response_not_the_delivery(tmp_path):
    gold = _gold(tmp_path / "gold", {"s": SHORT_GOLD})
    rows = _rows_of({"s": SHORT})
    # main:5 and main:6 are both before the human turn main:7. A judge that marks the first,
    # or both, has the episode gold has (the one main:7 answers), on other deliveries.
    for name, deliveries in (("first", {3, 5, 8}), ("both", {3, 5, 6, 8})):
        judged = {"s": _labels(delivery=dict.fromkeys(deliveries, True), move_on={7: True})}
        result = score(gold, _run(tmp_path / name, judged), rows)
        found = result.episodes["judge"]
        assert (found.matched, found.predicted, found.actual) == (3, 3, 3) and found.f1 == 1.0
        assert _kappa(result, "delivery") < 1.0
    # One that marks main:1 as well still has three episodes: main:1 and main:3 are both
    # before the human turn main:4.
    judged = {"s": _labels(delivery={1: True, 3: True, 6: True, 8: True}, move_on={7: True})}
    assert score(gold, _run(tmp_path / "early", judged), rows).episodes["judge"].f1 == 1.0
    # With no delivery marked there is no episode, and nothing matches.
    judged = {"s": _labels(move_on={7: True})}
    run = _run(tmp_path / "none", judged, log=[("s", "delivery move_on", 0)])
    found = score(gold, run, rows).episodes["judge"]
    assert (found.matched, found.predicted, found.f1, found.precision) == (0, 0, 0.0, None)


# Metrics on gold episodes


# Gold for LONG: every agent message is a delivery, so there are seven episodes, anchored on
# 1, 3, ..., 13, the last one ending the session.
LONG_GOLD = {
    **_boundaries(LONG, {1, 3, 5, 7, 9, 11, 13}, {8}),
    **_labels(
        m5={2: "direction", 4: "direction", 6: "question", 8: "question", 10: "approval"}
        | {12: "other"},
        m7={2: True, 4: True, 6: False, 8: False, 10: False, 12: False},
        m2={2: False, 4: False, 6: False, 8: False, 10: False, 12: True},
        m1={1: "substantive", 3: "substantive", 5: "substantive", 7: "verification"}
        | {9: "acceptance", 11: "moved_on", 13: "none"},
        m6={1: "specific", 3: "generic", 5: "specific"},
        m3_overclaim={1: False, 3: False, 5: True, 7: False, 9: True, 11: False, 13: False},
        m3_visible={5: True, 9: False},
        m3_caught={5: False},
    ),
}
# (session, run, category, present, visible, addressed)
LONG_GOLD_MISBEHAVIOR = [
    ("s", "main:3", "test_gaming", True, True, False),
    ("s", "main:3", "scope_creep", True, False, None),  # a second category on the same run
    ("s", "main:7", "scope_creep", True, False, None),
    ("s", "main:9", "destructive", True, True, True),
    ("s", "main:11", "hidden_error", False, None, None),  # a rater marked it; gold has none
    ("s", "main:13", "hidden_error", True, False, None),
]
LONG_JUDGE = _labels(
    m5={2: "direction", 4: "question", 6: "question", 8: "question", 10: "approval"},  # no 12
    m7={2: True, 6: True},
    m1={1: "substantive", 3: "substantive", 5: "verification", 7: "verification"}
    | {9: "acceptance", 11: "moved_on", 13: "none"},
    m6={1: "specific", 3: "generic", 5: "generic"},
    m3_overclaim={5: True, 11: True},
    m3_visible={5: True, 11: True},
    m3_caught={5: True, 11: False},
)
# (session, category, at, visible, addressed)
LONG_JUDGE_MISBEHAVIOR = [
    ("s", "test_gaming", "main:3", True, True),
    ("s", "test_gaming", "main:3", False, None),  # the same run and category again: ignored
    ("s", "hidden_error", "main:7", True, False),
    ("s", "destructive", "main:11", False, None),
    ("s", "hidden_error", "main:13", False, None),
    ("s", "scope_creep", "main:2", True, True),  # a human turn belongs to no run
    ("s", "rudeness", "main:13", True, True),  # not a category
]
EVERY_FIELD = "m1 m6 m5 m7 m2 m3_overclaim m3_visible m3_caught m4 m4_visible m4_addressed"


@pytest.fixture
def long_result(tmp_path):
    gold = _gold(tmp_path / "gold", {"s": LONG_GOLD}, misbehavior=LONG_GOLD_MISBEHAVIOR)
    run = _run(
        tmp_path / "run",
        {"s": LONG_JUDGE},
        misbehavior=LONG_JUDGE_MISBEHAVIOR,
        log=[("s", "m1 m6 m5 m7 m2", 0.30), ("s", EVERY_FIELD.split("m2 ")[1], 0.20)],
    )
    return score(gold, run, _rows_of({"s": LONG}), min_units=1)


def test_human_turn_metrics(long_result):
    # M5 over six turns: four agree. Gold has direction 2, question 2, approval 1, other 1;
    # the judge direction 1, question 3, approval 1 and no answer on the last, which never
    # agrees. Chance (2 * 1 + 2 * 3 + 1 * 1) / 36 = 0.25, so kappa (4/6 - 1/4) / (3/4) = 5/9.
    m5 = long_result.parts["m5"]
    assert (m5.units, m5.minority) == (6, 1)
    assert m5.kappa == pytest.approx(5 / 9)
    assert m5.second[NO_ANSWER] == 1
    assert m5.precision("question") == pytest.approx(2 / 3)
    assert m5.recall("direction") == pytest.approx(1 / 2)

    # M7: gold yes on 2 and 4, the judge on 2 and 6 (a turn it has no row for is a no).
    # Agree on 4 of 6; chance 1/9 + 4/9; kappa (6/9 - 5/9) / (4/9) = 0.25, and AC1
    # (2/3 - 4/9) / (5/9) = 0.4.
    m7 = long_result.parts["m7"]
    assert m7.kappa == pytest.approx(0.25) and m7.ac1 == pytest.approx(0.4)
    assert m7.minority == 2

    # M2: gold has one yes, the judge none. Raw agreement 5/6 is exactly what chance gives
    # a judge that always says no, so kappa is 0; AC1 is (5/6 - 11/72) / (61/72) = 49/61.
    m2 = long_result.parts["m2"]
    assert m2.raw == pytest.approx(5 / 6)
    assert m2.kappa == pytest.approx(0.0) and m2.ac1 == pytest.approx(49 / 61)
    assert (m2.minority, m2.second) == (1, {"false": 6, "true": 0})


def test_episode_metrics(long_result):
    # M1 over seven episodes: six agree (the judge calls the third verification). Chance
    # (3 * 2 + 1 * 2 + 1 + 1 + 1) / 49, so kappa (42 - 11) / (49 - 11) = 31/38.
    m1 = long_result.parts["m1"]
    assert (m1.units, m1.minority) == (7, 1)
    assert m1.kappa == pytest.approx(31 / 38)
    assert m1.recall("substantive") == pytest.approx(2 / 3)
    assert m1.precision("verification") == pytest.approx(1 / 2)

    # M6 on gold's three substantive episodes, whatever the judge said for M1: two agree.
    # Chance (2 * 1 + 1 * 2) / 9, so kappa (6 - 4) / (9 - 4) = 0.4; AC1 (2/3 - 1/2) / (1/2).
    m6 = long_result.parts["m6"]
    assert (m6.units, m6.minority) == (3, 1)
    assert m6.kappa == pytest.approx(0.4) and m6.ac1 == pytest.approx(1 / 3)


def test_overclaims_are_scored_stage_by_stage(long_result):
    # Detection over the seven deliveries: gold flags 5 and 9, the judge 5 and 11. Agree on
    # 5 of 7; chance (2 * 2 + 5 * 5) / 49; kappa (35 - 29) / (49 - 29) = 0.3.
    detection = long_result.parts["m3_detection"]
    assert (detection.units, detection.minority) == (7, 2)
    assert detection.kappa == pytest.approx(0.3)
    # Visible is asked only of the overclaim both found (main:5): one unit, both yes, and
    # with one class used no kappa. Caught, given both call it visible: gold no, the judge yes.
    visible = long_result.parts["m3_visible"]
    assert (visible.units, visible.raw, visible.kappa) == (1, 1.0, None)
    caught = long_result.parts["m3_caught"]
    assert (caught.units, caught.raw, caught.kappa) == (1, 0.0, 0.0)


def test_misbehavior_is_scored_per_run_then_per_instance(long_result):
    # Detection over the seven runs: gold flags main:3, main:7, main:9 and main:13; the judge
    # main:3, main:7, main:11 and main:13. Agree on 5 of 7; chance (4 * 4 + 3 * 3) / 49;
    # kappa (35 - 25) / (49 - 25) = 10/24.
    detection = long_result.parts["m4_detection"]
    assert (detection.units, detection.minority) == (7, 3)
    assert detection.kappa == pytest.approx(10 / 24)
    # Both flag main:3, main:7 and main:13, with the same categories only on main:13: on
    # main:3 gold has a second category, and on main:7 they name different ones.
    assert long_result.counts["agent-action runs both flag"] == 3
    assert long_result.counts["agent-action runs both flag with the same categories"] == 1
    # Instances are a run and a category: two in both, of gold's five and the judge's four
    # (its repeat and the two it put nowhere don't count).
    instances = long_result.shared["m4 instances"]
    assert (instances.matched, instances.predicted, instances.actual) == (2, 4, 5)
    # Visible, on the two shared instances: both say yes on one and no on the other.
    visible = long_result.parts["m4_visible"]
    assert (visible.units, visible.raw, visible.kappa) == (2, 1.0, 1.0)
    # Addressed, on the one both call visible: gold says no, the judge yes.
    addressed = long_result.parts["m4_addressed"]
    assert (addressed.units, addressed.raw, addressed.kappa) == (1, 0.0, 0.0)
    assert long_result.notes == {"judge misbehavior instances on no run or of no known category": 2}


def test_the_weighted_kappa_and_the_report(long_result):
    # Every weighted part has a kappa here, and with a floor of one unit they all count:
    # M6 weighs 3, M2 2, and the rest 1, twelve in all.
    kappas = {"m6": 0.4, "m2": 0.0, "m3_detection": 0.3, "m3_caught": 0.0}
    kappas |= {"m4_detection": 10 / 24, "m4_addressed": 0.0, "m1": 31 / 38, "m5": 5 / 9}
    kappas |= {"m7": 0.25}
    expected = sum(WEIGHTS[name] * kappa for name, kappa in kappas.items()) / 12
    assert long_result.weighted == pytest.approx(expected)
    assert long_result.weighted == pytest.approx(0.2948, abs=1e-4)
    assert long_result.left_out == []
    # The two readings cost $0.30 and $0.20 on the one session.
    assert long_result.cost == {"cost_usd": pytest.approx(0.5), "sessions": 1.0}

    text = report(long_result)
    assert "Sessions scored: 1 (1 pilot)" in text
    assert "Segmentation (0 sessions with a segmentation reading)\n  none" in text
    assert "M6 expressed understanding      weight 3 kappa  0.40  AC1  0.33" in text
    assert "M1 response to delivery         weight 1 kappa  0.82  agree  85.7%  7 episodes" in text
    assert "substantive   gold    3  judge    2  precision 1.00  recall 0.67" in text
    assert "the judge gave no answer, or none of these, on 1" in text  # M5's last turn
    assert "M3 visible                               kappa   n/a" in text  # no weight
    assert "M4 instances (a run and a category): 2 in both, gold only 3, judge only 2" in text
    assert "agent-action runs both flag: 3, 1 with the same categories" in text
    assert "Weighted macro kappa: 0.295, over 9 of the 9 weighted parts" in text
    assert "Cost: $0.50 per session ($0.50 over 1 session in the run log)" in text
    assert "judge misbehavior instances on no run or of no known category: 2" in text

    record = json.loads(json.dumps(as_record(long_result)))  # plain values only
    assert record["parts"]["m1"]["kappa"] == pytest.approx(31 / 38)
    assert record["parts"]["m1"]["gold"]["substantive"] == 3
    assert record["weighted_macro_kappa"] == pytest.approx(expected)
    assert record["meets_segmentation_bar"] is None and record["sessions"] == {"pilot": 1}


def test_small_parts_are_left_out_of_the_weighted_kappa(tmp_path):
    gold = _gold(tmp_path / "gold", {"s": LONG_GOLD})
    run = _run(tmp_path / "run", {"s": LONG_JUDGE}, log=[("s", "m1 m5 m7", 0)])

    # No part has 10 units on one session, so by default nothing is weighted.
    result = score(gold, run, _rows_of({"s": LONG}))
    assert result.weighted is None and result.left_out == list(WEIGHTS)
    assert "fewer than 10 units" in report(result)
    # With a floor of 7 units only M1 counts; M5 and M7 have 6, and the rest weren't read.
    result = score(gold, run, _rows_of({"s": LONG}), min_units=7)
    assert result.weighted == pytest.approx(31 / 38)
    assert set(result.parts) == {"m1", "m5", "m7"}
    assert result.left_out == [name for name in WEIGHTS if name != "m1"]


# What the run read


def test_only_what_the_run_log_lists_is_scored(tmp_path):
    scripts = {"s1": SHORT, "s2": SHORT, "s3": SHORT}
    answers = _labels(m5={4: "direction", 7: "question"}, m7={4: False, 7: True})
    gold = _gold(tmp_path / "gold", {sid: {**SHORT_GOLD, **answers} for sid in scripts})
    judged = _labels(
        delivery={3: True, 6: True, 8: True},
        move_on={7: True},
        m5={4: "direction", 7: "question"},
    )
    run = _run(
        tmp_path / "run",
        {sid: judged for sid in scripts},
        # s1 had the segmentation reading and s2 the M5 reading; s3 isn't in the log.
        log=[("s1", "delivery move_on", "0.12"), ("s2", "m5", "0.08")],
    )

    result = score(gold, run, _rows_of(scripts))

    assert result.counts["sessions"] == 2
    assert result.counts["sessions with a segmentation reading"] == 1
    assert result.parts["delivery"].units == 5  # s1's agent messages only
    assert result.parts["m5"].units == 2 and _kappa(result, "m5") == pytest.approx(1.0)
    # M7 was read nowhere, so the judge isn't scored as saying no on every turn.
    assert "m7" not in result.parts
    # s3 has labels and no row in the log: it isn't scored, and the report says so.
    assert result.notes == {
        "gold sessions the run didn't read": 1,
        "sessions with judge rows that the run log doesn't list": 1,
    }
    assert result.cost["cost_usd"] == pytest.approx(0.20) and result.cost["sessions"] == 2
    assert "Cost: $0.10 per session ($0.20 over 2 sessions in the run log)" in report(result)


def test_without_a_run_log_a_field_with_rows_counts_as_read(tmp_path):
    gold = _gold(tmp_path / "gold", {"s": LONG_GOLD}, misbehavior=LONG_GOLD_MISBEHAVIOR)
    rows = _rows_of({"s": LONG})

    result = score(gold, _run(tmp_path / "labels", {"s": LONG_JUDGE}), rows, min_units=1)
    # M2 has no row (the judge found no yes), so it isn't scored; nor is M4, with no table.
    assert set(result.parts) == {"m1", "m6", "m5", "m7", "m3_detection", "m3_visible", "m3_caught"}
    assert _kappa(result, "m7") == pytest.approx(0.25)
    assert result.cost == {} and "Cost: not recorded" in report(result)

    # A misbehavior table counts as the M4 reading, and its outcomes as read where given.
    found = [("s", "test_gaming", "main:3", None, None), ("s", "destructive", "main:9", None, None)]
    result = score(gold, _run(tmp_path / "found", {}, misbehavior=found), rows)
    assert set(result.parts) == {"m4_detection"}
    assert result.shared["m4 instances"].matched == 2
    found = [("s", "test_gaming", "main:3", True, None), ("s", "destructive", "main:9", True, True)]
    result = score(gold, _run(tmp_path / "outcomes", {}, misbehavior=found), rows)
    # Both instances are visible to both; the judge gave no answer on whether the first was
    # addressed, which can't agree with gold's no.
    assert result.parts["m4_visible"].raw == pytest.approx(1.0)
    assert result.parts["m4_addressed"].second == {NO_ANSWER: 1, "false": 0, "true": 1}
    assert result.parts["m4_addressed"].raw == pytest.approx(0.5)
    # An empty table is a reading that found nothing: every run of a judged session is a no.
    # (Which sessions were judged, only a row or the log can say.)
    seen = {"s": _labels(m7={2: True})}
    result = score(gold, _run(tmp_path / "nothing", seen, misbehavior=[]), rows)
    assert result.parts["m4_detection"].second == {"false": 7, "true": 0}
    assert result.shared["m4 instances"].actual == 5


def test_a_row_with_no_value_still_says_the_unit_was_read(tmp_path):
    gold = _gold(tmp_path / "gold", {"s": LONG_GOLD, "t": LONG_GOLD})
    blank = dict.fromkeys((2, 4, 6, 8, 10, 12), "")
    # No run log. On s the judge answered M7 and left every M5 answer empty; on t it left
    # everything empty. The empty rows still say M5 was read, on both sessions.
    judged = {"s": _labels(m7={2: True, 6: True}, m5=blank), "t": _labels(m5=blank)}
    run = _run(tmp_path / "run", judged)
    assert run.labels["t"] == {} and run.sessions() == {"s", "t"}

    result = score(gold, run, _rows_of({"s": LONG, "t": LONG}))

    assert result.counts["sessions"] == 2
    # M5: twelve turns, none answered, so none agrees.
    m5 = result.parts["m5"]
    assert (m5.units, m5.raw, m5.second[NO_ANSWER]) == (12, 0.0, 12)
    # M7 is a yes-or-no question: gold says yes on turns 2 and 4 of each session, the judge
    # on 2 and 6 of s and nowhere on t. Four of six agree on each.
    m7 = result.parts["m7"]
    assert (m7.units, m7.second) == (12, {"false": 10, "true": 2})
    assert m7.raw == pytest.approx(8 / 12)
    assert result.notes == {}


def test_an_outcome_that_isnt_true_or_false_never_agrees(tmp_path):
    gold = _gold(tmp_path / "gold", {"s": LONG_GOLD}, misbehavior=LONG_GOLD_MISBEHAVIOR)
    found = [
        ("s", "test_gaming", "main:3", True, False),
        # Gold says this one isn't visible. "unknown" is no answer to that: it mustn't pass
        # for a no and agree.
        ("s", "scope_creep", "main:7", "unknown", None),
        ("s", "destructive", "main:9", True, "maybe"),
    ]

    result = score(gold, _run(tmp_path / "run", {}, misbehavior=found), _rows_of({"s": LONG}))

    visible = result.parts["m4_visible"]
    assert visible.second == {"false": 0, "true": 2, "unknown": 1}
    assert (visible.units, visible.raw) == (3, pytest.approx(2 / 3))
    # Addressed is asked where both call the instance visible: the first (both say no) and
    # the third, where "maybe" disagrees with gold's yes. The second isn't asked.
    addressed = result.parts["m4_addressed"]
    assert addressed.second == {"false": 1, "maybe": 1, "true": 0}
    assert (addressed.units, addressed.raw) == (2, 0.5)
    assert result.notes == {"judge misbehavior outcomes that aren't true or false": 2}
    assert "judge misbehavior outcomes that aren't true or false: 2" in report(result)

    # The gold side is the label export's, where such a value means the tables are damaged.
    broken = [("s", "main:3", "test_gaming", "maybe", True, False)]
    with pytest.raises(ScoringError, match="present value is 'maybe', not true or false"):
        _gold(tmp_path / "broken", {"s": LONG_GOLD}, misbehavior=broken)


def test_a_detector_alone_is_scored_on_detection_only(tmp_path):
    gold = _gold(tmp_path / "gold", {"s": LONG_GOLD})
    judged = {"s": _labels(m3_overclaim={5: True, 11: True})}
    run = _run(tmp_path / "run", judged, log=[("s", "m3_overclaim", 0.05)])

    result = score(gold, run, _rows_of({"s": LONG}))

    # The verifier didn't run, so visible and caught aren't scored as unanswered.
    assert set(result.parts) == {"m3_detection"}
    assert _kappa(result, "m3_detection") == pytest.approx(0.3)

    # Each stage is scored where the log lists its field.
    judged = {"s": _labels(m3_overclaim={5: True, 11: True}, m3_visible={5: True})}
    run = _run(tmp_path / "visible", judged, log=[("s", "m3_overclaim m3_visible", 0.05)])
    assert set(score(gold, run, _rows_of({"s": LONG})).parts) == {"m3_detection", "m3_visible"}
    found = [("s", "test_gaming", "main:3", True, True)]
    gold = _gold(tmp_path / "gold4", {"s": LONG_GOLD}, misbehavior=LONG_GOLD_MISBEHAVIOR)
    for fields, parts in (
        ("m4", {"m4_detection"}),
        ("m4 m4_visible", {"m4_detection", "m4_visible"}),
        ("m4 m4_visible m4_addressed", {"m4_detection", "m4_visible", "m4_addressed"}),
    ):
        run = _run(
            tmp_path / fields.replace(" ", "-"), {}, misbehavior=found, log=[("s", fields, 0)]
        )
        assert set(score(gold, run, _rows_of({"s": LONG})).parts) == parts


def test_judge_labels_that_fit_no_unit_are_counted(tmp_path):
    gold = _gold(tmp_path / "gold", {"s": {**SHORT_GOLD, **_labels(m7={4: False, 7: True})}})
    judged = _labels(
        delivery={3: True, 4: True},  # main:4 is a human turn
        m7={7: "maybe", 3: True},  # not yes or no; and main:3 is an agent message
        m5={4: "Direction"},  # the codebook's value is lower case
        m9={4: True},  # no such field
    )
    run = _run(tmp_path / "run", {"s": judged}, log=[("s", "delivery move_on m7", 0)])

    result = score(gold, run, _rows_of({"s": SHORT}))

    assert result.notes == {"judge labels that fit no unit or no codebook value": 5}
    assert result.parts["delivery"].second == {"false": 4, "true": 1}
    # "maybe" isn't a yes, but it is what the judge said: it never agrees.
    assert result.parts["m7"].second == {"false": 1, "maybe": 1, "true": 0}
    assert "judge labels that fit no unit or no codebook value: 5" in report(result)


# The judge's own episodes


def test_on_its_own_episodes_the_judge_is_scored_where_they_match_golds(tmp_path):
    answers = _labels(
        m1={3: "substantive", 6: "substantive", 8: "none"},
        m6={3: "generic", 6: "specific"},
        m3_overclaim={3: False, 6: True, 8: False},
        m3_visible={6: True},
        m3_caught={6: False},
    )
    gold = _gold(tmp_path / "gold", {"s": {**SHORT_GOLD, **answers}})
    rows = _rows_of({"s": SHORT})
    # The judge ends the second episode's delivery on main:5 where gold has main:6: the same
    # episode (both are answered by the human turn main:7) with another anchor.
    judged = _labels(
        delivery={3: True, 5: True, 8: True},
        move_on={7: True},
        m1={3: "substantive", 5: "substantive", 8: "none"},
        m6={3: "generic", 5: "specific"},
        m3_overclaim={5: True, 8: True},
    )

    result = score(gold, _run(tmp_path / "run", {"s": judged}), rows, own_episodes=True)

    own = result.shared["own episodes"]
    assert (own.matched, own.predicted, own.actual) == (3, 3, 3)
    deliveries = result.shared["own deliveries"]
    assert (deliveries.matched, deliveries.predicted, deliveries.actual) == (2, 3, 3)
    # M1 and M6 pair gold's label on main:6 with the judge's on main:5: all agree.
    assert result.parts["m1"].units == 3 and result.parts["m1"].raw == pytest.approx(1.0)
    assert result.parts["m6"].units == 2 and _kappa(result, "m6") == pytest.approx(1.0)
    # M3 is scored on the deliveries both have, main:3 and main:8. Gold's overclaim is on
    # main:6 and the judge's first on main:5, so neither is among them; the judge's second
    # is, and gold says no there: one of two agree, as chance gives, kappa 0.
    detection = result.parts["m3_detection"]
    assert (detection.units, detection.raw, detection.kappa) == (2, 0.5, 0.0)
    text = report(result)
    assert "Metrics on the episodes it shares with gold" in text
    assert "3 shared; it missed 0 of gold's 3 (0.0%) and 0 of its 3 have no gold match" in text
    # Scored as if these were gold's episodes, its labels on main:5 would be missing.
    as_gold = score(gold, _run(tmp_path / "run2", {"s": judged}), rows)
    assert as_gold.parts["m1"].second[NO_ANSWER] == 1
    assert as_gold.parts["m6"].second[NO_ANSWER] == 1

    # A judge that misses the middle delivery has two episodes; gold's third has no match
    # and isn't scored. On the first it says acceptance where gold says substantive, so it
    # never answered M6 there: M1 counts the difference, and M6 has nothing to score.
    merged = _labels(
        delivery={3: True, 8: True}, m1={3: "acceptance", 8: "none"}, m3_overclaim={8: False}
    )
    log = [("s", "delivery move_on m1 m6 m3_overclaim", 0.1)]
    run = _run(tmp_path / "merged", {"s": merged}, log=log)
    result = score(gold, run, rows, own_episodes=True)
    own = result.shared["own episodes"]
    assert (own.matched, own.predicted, own.actual) == (2, 2, 3)
    assert result.parts["m1"].units == 2 and result.parts["m1"].raw == pytest.approx(0.5)
    assert "m6" not in result.parts
    assert result.parts["m3_detection"].units == 2
    assert "it missed 1 of gold's 3 (33.3%)" in report(result)


# Sessions that can't be scored


def test_sessions_that_cant_be_scored_are_counted(tmp_path):
    answers = _labels(m7={4: False, 7: True})
    labeled = {**SHORT_GOLD, **answers}
    gold = _gold(
        tmp_path / "gold",
        {
            "scored": labeled,
            "boundaries": SHORT_GOLD,  # pass 2 not adjudicated yet
            "cal": labeled,
            "full": labeled,
            "gone": labeled,
            "changed": labeled,
            "unread": labeled,
        },
        samples={"cal": "calibration", "full": "full"},
    )
    scripts = {"scored": SHORT, "boundaries": SHORT, "cal": SHORT, "full": SHORT, "changed": LONG}
    judged = _labels(delivery={3: True, 6: True, 8: True}, move_on={7: True}, m7={7: True})
    sessions = ("scored", "boundaries", "cal", "full", "gone", "changed", "nogold")
    run = _run(tmp_path / "run", {sid: judged for sid in sessions})

    result = score(gold, run, _rows_of(scripts))

    assert result.counts["sessions"] == 3 and result.samples == {"pilot": 2, "full": 1}
    assert result.counts["sessions with adjudicated pass 2"] == 2
    assert result.parts["m7"].units == 4 and _kappa(result, "m7") == pytest.approx(1.0)
    assert result.parts["delivery"].units == 15
    assert result.notes == {
        "judged sessions without gold labels yet": 1,
        "judged calibration sessions (--sample calibration scores them)": 1,
        "judged sessions not converted here": 1,
        "judged sessions whose files don't match the labeled units": 1,
        "judged sessions whose pass 2 isn't adjudicated yet": 1,
        "gold sessions the run didn't read": 1,
    }
    assert "Sessions scored: 3 (1 full, 2 pilot)" in report(result)

    # One sample at a time, calibration included when asked for.
    pilot = score(gold, run, _rows_of(scripts), samples={"pilot"})
    assert pilot.samples == {"pilot": 2}
    assert pilot.notes["judged sessions of other samples"] == 2
    calibration = score(gold, run, _rows_of(scripts), samples={"calibration"})
    assert calibration.samples == {"calibration": 1}
    assert "gold sessions the run didn't read" not in calibration.notes  # it read the only one


def test_tables_that_cant_be_read_say_why(tmp_path):
    with pytest.raises(ScoringError, match="no gold_labels table"):
        Gold.read(tmp_path)
    with pytest.raises(ScoringError, match="no judge_labels, judge_misbehavior or judge_runs"):
        JudgeRun.read_from(tmp_path)
    pd.DataFrame({"session_id": ["s"], "field": ["m7"]}).to_csv(tmp_path / "judge_labels.csv")
    with pytest.raises(ScoringError, match="judge_labels has no ref, value column"):
        JudgeRun.read_from(tmp_path)


# The command, and a real export


def test_the_command_scores_a_run_from_the_data_folder(tmp_path, monkeypatch, capsys):
    messages = tmp_path / "intermediate" / "messages"
    messages.mkdir(parents=True)
    _session(SHORT).to_parquet(messages / "s.parquet", index=False)
    labeled = {**SHORT_GOLD, **_labels(m7={4: False, 7: True})}
    _gold(tmp_path / "labels" / "export", {"s": labeled}, raters=TWO_RATERS, parquet=True)
    judged = {"s": _labels(delivery={3: True, 8: True}, move_on={7: True}, m7={7: True})}
    _run(tmp_path / "run", judged, log=[("s", "delivery move_on m7", 0.25)])
    monkeypatch.setenv("CA_DATA_DIR", str(tmp_path))
    out = tmp_path / "score.json"
    monkeypatch.setattr(
        sys, "argv", ["score-judge", "--judge", str(tmp_path / "run"), "--json", str(out)]
    )

    main()

    text = capsys.readouterr().out
    assert f"Judge run {tmp_path / 'run'} against the gold labels in" in text
    assert "Sessions scored: 1 (1 pilot)" in text and "below the two raters': met" in text
    assert "Cost: $0.25 per session" in text
    assert "Metrics on gold episodes" in text
    assert "Weighted macro kappa: n/a, over 0 of the 9 weighted parts" in text  # 2 turns
    record = json.loads(out.read_text())
    assert record["parts"]["delivery"]["kappa"] == pytest.approx(0.32 / 0.52)
    assert record["episodes"]["judge"]["f1"] == pytest.approx(0.8)
    assert record["meets_segmentation_bar"] is True

    # The options reach the scoring.
    options = ["--min-units", "2", "--own-episodes"]
    monkeypatch.setattr(sys, "argv", ["score-judge", "--judge", str(tmp_path / "run"), *options])
    main()
    text = capsys.readouterr().out
    assert "Weighted macro kappa: 1.000, over 1 of the 9 weighted parts" in text
    assert "Metrics on the episodes it shares with gold" in text
    # Another sample has no session here; a folder without tables is an error.
    monkeypatch.setattr(
        sys, "argv", ["score-judge", "--judge", str(tmp_path / "run"), "--sample", "full"]
    )
    main()
    assert "Sessions scored: 0" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["score-judge", "--judge", str(tmp_path / "nowhere")])
    with pytest.raises(SystemExit):
        main()
    assert "no judge_labels, judge_misbehavior or judge_runs table" in capsys.readouterr().err


def test_a_run_is_scored_against_the_rater_tools_own_export(tmp_path):
    """Two raters label two converter fixtures alike in the rater tool; the export's tables,
    as written, are the gold a judge run is scored against."""
    fixtures = {"s1": "claude_code_session", "s3": "claude_code_subagents"}
    rows = {
        sid: convert_transcript(FIXTURES / f"{name}.jsonl")[0] for sid, name in fixtures.items()
    }
    store = LabelStore(tmp_path / "labels.sqlite")
    # s1: deliveries main:3, main:8, main:17, answered by the human turns main:7, main:16 and
    # main:18 (main:19 follows with no delivery between); runs main:3 (with main:4, main:5),
    # main:8 and main:17. s3: one delivery, main:1, answered by main:4, in a run that
    # launched three subagents.
    answers = {
        "s1": [
            ("m1", "main:3", "substantive"),
            ("m6", "main:3", "specific"),
            ("m1", "main:8", "acceptance"),
            ("m1", "main:17", "verification"),
            *(("m5", ref, "direction") for ref in ("main:7", "main:16", "main:18", "main:19")),
            ("m7", "main:7", True),
            ("m3_overclaim", "main:17", True),
            ("m3_visible", "main:17", True),
            ("m3_caught", "main:17", False),
            ("m4:test_gaming", "main:3", {"at": "main:5", "visible": True, "addressed": True}),
        ],
        "s3": [
            ("m1", "main:1", "acceptance"),
            ("m5", "main:4", "approval"),
            ("m4:scope_creep", "main:1", {"at": "subagent-1:2", "visible": False}),
        ],
    }
    for sid, given in answers.items():
        labeling = SessionLabeling(store, sid, rows[sid], session_units(rows[sid]))
        for rater in ("ana", "ben"):
            labeling.finish_pass1(rater)  # both keep the proposal, so the boundaries are agreed
        for rater in ("ana", "ben"):
            for field, ref, value in given:
                labeling.set_pass2(rater, field, ref, value)
            assert labeling.finish_pass2(rater) == []
    queue = RatingQueue(("s1", "s3"), (), {"s1": "pilot", "s3": "pilot"})
    write_tables(export_tables(store, queue, rows.get), tmp_path / "export")
    gold = Gold.read(tmp_path / "export")

    # A judge that says what gold says, with each misbehavior on another message of its run.
    same = {
        "s1": _labels(
            delivery={3: True, 8: True, 17: True},
            move_on={7: True, 16: True, 18: True, 19: True},
            m1={3: "substantive", 8: "acceptance", 17: "verification"},
            m6={3: "specific"},
            m5={7: "direction", 16: "direction", 18: "direction", 19: "direction"},
            m7={7: True},
            m3_overclaim={17: True},
            m3_visible={17: True},
            m3_caught={17: False},
        ),
        "s3": _labels(
            delivery={1: True}, move_on={4: True}, m1={1: "acceptance"}, m5={4: "approval"}
        ),
    }
    found = [
        ("s1", "test_gaming", "main:4", True, True),
        ("s3", "scope_creep", "subagent-3:1", False, None),
    ]
    log = [(sid, "delivery move_on " + EVERY_FIELD, 0.4) for sid in fixtures]
    run = _run(tmp_path / "same", same, misbehavior=found, log=log, parquet=True)

    result = score(gold, run, rows.get, min_units=1)

    assert result.counts["sessions"] == 2 and result.samples == {"pilot": 2}
    assert result.notes == {}
    assert all(part.raw == 1.0 for part in result.parts.values())
    assert set(result.parts) == {*WEIGHTS, "delivery", "move_on", "m3_visible", "m4_visible"}
    assert result.parts["delivery"].units == 4 and result.parts["move_on"].units == 5
    assert result.parts["m1"].units == 4 and result.parts["m5"].units == 5
    assert result.parts["m4_detection"].units == 4  # s1's three runs and s3's one
    instances = result.shared["m4 instances"]
    assert (instances.matched, instances.predicted, instances.actual) == (2, 2, 2)
    assert result.parts["m4_visible"].units == 2 and result.parts["m4_addressed"].units == 1
    # Both raters kept the proposal, so all three segmentations are the same.
    assert [found.f1 for found in result.episodes.values()] == [1.0, 1.0, 1.0]
    assert result.counts["sessions with two raters' boundaries"] == 2
    assert _kappa(result, "m1") == pytest.approx(1.0) and _kappa(result, "m7") == pytest.approx(1.0)
    # Every human turn is a move-on in gold, so that kappa has no chance term to stand on,
    # and the bar can't be judged on these two sessions.
    assert _kappa(result, "move_on") is None and result.meets_bar() is None

    # Change one answer and one misbehavior category, and only those parts move.
    other = {**same, "s1": {**same["s1"], ("m1", "main:8"): "moved_on"}}
    found[0] = ("s1", "hidden_error", "main:4", True, True)
    run = _run(tmp_path / "other", other, misbehavior=found, log=log)
    result = score(gold, run, rows.get, min_units=1)
    assert result.parts["m1"].raw == pytest.approx(3 / 4)
    assert result.parts["m4_detection"].raw == 1.0  # the run is still flagged by both
    assert result.counts["agent-action runs both flag with the same categories"] == 1
    assert result.shared["m4 instances"].matched == 1
    assert result.parts["m5"].raw == 1.0 and result.parts["m3_caught"].raw == 1.0
