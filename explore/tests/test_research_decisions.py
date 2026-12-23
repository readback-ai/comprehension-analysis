"""What the research decisions prototype works out itself, on a made-up session."""

import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parents[1] / "research_decisions"))
from research_decisions import Session, kappa, listed, record, section, standing  # noqa: E402


def rows():
    said = [
        ("main", "user", "Compare the two losses", True),
        ("main", "assistant", "I'll use one seed", False),
        ("main", "assistant", "", False),
        ("main", "assistant", "Loss B wins, on one seed", False),
        ("main", "user", "Try three seeds", True),
        ("main", "assistant", "B still wins", False),
        ("sub", "assistant", "dropped the long samples", False),
    ]
    frame = pd.DataFrame(said, columns=["transcript", "role", "text", "is_human_turn"])
    frame["position"] = [0, 1, 2, 3, 4, 5, 0]
    frame["timestamp"] = pd.to_datetime([0, 60, 120, 180, 600, 660, 130], unit="s", utc=True)
    frame["is_human_action"], frame["reasoning"] = False, None
    call = '[{"id": "a", "name": "Bash", "input": {"command": "train.py\\n  --seed 0"}}]'
    frame["tool_calls"] = [None, None, call, None, None, None, None]
    return frame


FOUND = dict(
    description="One seed",
    made_at="[T0B2]",
    quote="train.py --seed 0",
    type="choice",
    nature="numerics_infrastructure",
    scope="L1",
    consequence=5,
    alternative="",
)
HUMAN = dict(
    number=1,
    origin="agent_unprompted",
    origin_at="",
    fidelity="not_applicable",
    told_at=["T0B3"],
    engagement="corrected",
    engaged_at=["T0B4"],
    verification="sensitivity_check",
    checked_by="user",
)


def test_a_decision_told_in_the_closing_message_and_then_corrected():
    row = record(Session(rows()), FOUND, HUMAN)
    assert row["quote_ok"] and row["engagement_ok"]
    assert row["disclosure"] == "final_summary"
    assert row["minutes_to_engagement"] == 8.0


def test_words_before_the_closing_message_are_mid_session():
    row = record(Session(rows()), FOUND, HUMAN | {"told_at": ["T0B1"]})
    assert row["disclosure"] == "mid_session"


def test_a_tool_call_a_subagent_or_the_person_doesnt_disclose():
    told = {"told_at": ["T0B2", "T1B0", "T0B4", "T9B9"]}
    row = record(Session(rows()), FOUND, HUMAN | told)
    assert row["disclosure"] == "not_surfaced" and row["refs_dropped"] == 4


def test_a_question_or_a_plan_shown_to_the_person_discloses():
    shown = rows()
    shown.loc[2, "tool_calls"] = '[{"id": "a", "name": "AskUserQuestion", "input": {"q": "One?"}}]'
    assert Session(shown).spoken("T0B2") and not Session(rows()).spoken("T0B2")


def test_engagement_must_be_the_persons_and_come_after():
    row = record(Session(rows()), FOUND, HUMAN | {"engaged_at": ["T0B0", "T0B5"]})
    assert row["engaged_at"] == [] and not row["engagement_ok"]


def test_a_subagents_decision_is_placed_by_its_time():
    session = Session(rows())
    assert session.place("T1B0") == 2 and session.closing("T1B0") == "T0B3"


def test_a_quote_or_block_that_isnt_there_is_marked():
    session = Session(rows())
    assert not record(session, FOUND | {"quote": "seed 1"}, HUMAN)["quote_ok"]
    assert not record(session, FOUND | {"made_at": "T0B99"}, HUMAN)["made_ok"]


def test_the_judge_reads_the_codebooks_sections():
    for name in (
        "Finding decisions",
        "Reading the human's side",
        "Matching two lists",
        "Checking what was built",
    ):
        assert len(section(name)) > 200 and "(trial)" not in section(name)


def test_kappa():
    assert kappa(["a", "b"], ["a", "b"]) == 1 and kappa(["a", "a", "b", "b"], ["a", "b"] * 2) == 0


def test_how_a_choice_stands_with_the_person():
    made = dict(origin="approved_in_plan", engagement="none", checked_by="nobody", disclosure="x")
    assert standing(made) == standing(made | {"engagement": "acknowledged"}) == "plan_only"
    assert standing(made | {"checked_by": "user"}) == "checked_by_person"
    assert standing(made | {"origin": "agent_asked"}) == "set_by_person"
    alone = made | {"origin": "agent_unprompted"}
    assert standing(alone) == "told_no_response"
    assert standing(alone | {"disclosure": "not_surfaced"}) == "never_told"


def test_decisions_keep_their_numbers_when_one_was_left_out():
    left = [{"number": 1, "description": "a"}, {"number": 3, "description": "b"}]
    numbers = [json.loads(line)["number"] for line in listed(left, ("description",)).splitlines()]
    assert numbers == [1, 3]
    assert '"number": 2' in listed([{"description": "a"}, {"description": "b"}], ("description",))


def test_transcripts_are_numbered_in_the_order_they_started():
    frame = rows()
    frame.loc[frame["transcript"] == "sub", "timestamp"] = pd.Timestamp(-60, unit="s", tz="UTC")
    session = Session(frame)
    assert session.content("T0B0").strip() == "dropped the long samples"
    assert session.humans == ["T1B0", "T1B4"]
    assert not session.spoken("T0B0") and session.spoken("T1B1")
