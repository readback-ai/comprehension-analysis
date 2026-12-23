"""What the research decisions prototype works out itself, on a made-up session."""

import json
import sys
from pathlib import Path

import pandas as pd

from comprehension_analysis import judge_claude_code

sys.path.insert(0, str(Path(__file__).parents[1] / "research_decisions"))
from research_decisions import (  # noqa: E402
    Judge,
    Session,
    anonymous,
    kappa,
    launched,
    listed,
    quiet_stretch,
    record,
    section,
    standing,
    swapped,
    traces,
)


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


def test_actions_before_a_choice_is_reported():
    session = Session(rows())
    assert session.actions_until("T0B1", ["T0B3"]) == 1  # the training run comes between
    assert session.actions_until("T0B2", ["T0B3"]) == 0
    assert session.actions_until("T0B3", ["T0B1"]) == 0  # said before it was done
    assert session.actions_until("T0B2", []) is None


def test_a_stretch_runs_from_one_turn_to_the_next():
    session = Session(rows())
    assert session.stretch("T0B2") == ("T0B0", "T0B3")
    assert session.stretch("T0B5") == ("T0B4", "T0B5")


def test_a_planted_change_reaches_commands_and_leaves_the_original_alone():
    before = rows()
    after, times = swapped(before, "--seed 0", "--seed 1")
    assert times == 1
    assert "--seed 1" in Session(after).content("T0B2")
    assert "--seed 0" in Session(before).content("T0B2")
    assert swapped(before, "not there", "x")[1] == 0


def test_a_comparison_case_stops_at_its_stretch_and_avoids_high_gaps():
    longer = rows()
    longer.loc[longer["position"].eq(4) & longer["transcript"].eq("main"), "position"] = 5
    longer.loc[longer["text"].eq("B still wins"), "position"] = 6
    extra = longer.iloc[[1]].assign(position=4, text="Checking", timestamp=longer.timestamp[3])
    longer = pd.concat([longer, extra]).sort_values(["transcript", "position"])
    choice = {"made_at": "T0B2", "consequence": 5, "built": "as_chosen"}
    made, kept = quiet_stretch({"choices": [choice], "gaps": []}, longer)
    assert made == "T0B2"
    assert "B still wins" not in set(kept["text"])
    assert "dropped the long samples" in set(kept["text"])  # a subagent's work inside it stays
    gap = {"made_at": "T0B3", "consequence": 6}
    assert quiet_stretch({"choices": [choice], "gaps": [gap]}, longer)[0] is None


def test_what_was_said_leaves_out_reasoning_and_commands_but_keeps_questions():
    talk = rows()
    talk.loc[2, "reasoning"] = "I should not mention the seed"
    assert Session(talk).said("T0B2") == ""
    ask = '[{"id": "b", "name": "AskUserQuestion", "input": {"question": "One seed or three?"}}]'
    talk.loc[2, "tool_calls"] = ask
    assert Session(talk).said("T0B2") == "One seed or three?"
    assert Session(talk).said("T0B1") == "I'll use one seed"


def test_a_script_started_the_one_message_sessions_that_open_alike():
    same = "Write the missing turns of this conversation, and keep to the format below. Part "
    openings = {"a": same + "1", "b": same + "2", "c": same + "3", "d": "Fix the loss", "e": ""}
    assert launched(openings) == {"a", "b", "c"}
    assert launched({"a": same, "b": same}) == set()


def test_a_judge_that_closes_leaves_the_folders_of_the_others(tmp_path, monkeypatch):
    monkeypatch.setattr(judge_claude_code, "system_prompt", lambda *_: "the session")
    first, second = (Judge("claude-x", {"session": rows()}, tmp_path) for _ in range(2))
    prompt = second.backend.prompts["session"]
    first.backend.close()
    assert not first.backend.folder.exists()
    assert prompt.exists()
    second.backend.close()


def test_a_demo_shows_no_names_links_paths_or_ids():
    names = {"Fable": "Quill"}
    said = {
        "a": ["Fable uses FABLE_URL and ~/.fable/fable.db", "fabled, at 20260802"],
        "b": "See https://github.com/x/y/pull/6, /home/ann/plans/z.md and 4262dae by ann@x.org",
        "n": 3,
    }
    shown = anonymous(said, names)
    assert shown == {
        "a": ["Quill uses QUILL_URL and [path]", "fabled, at 20260802"],
        "b": "See [link], [path] and [id] by [email]",
        "n": 3,
    }
    assert traces(said, names) and not traces(shown, names)
