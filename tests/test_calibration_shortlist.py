"""The calibration shortlist the PI picks the 5 calibration sessions from (spec §6)."""

import json

import pandas as pd
import pytest

from comprehension_analysis.calibration_shortlist import draw_shortlist, scan_transcript


def _line(entry_type, *blocks, tool_use_result=None):
    entry = {"type": entry_type, "message": {"role": entry_type, "content": list(blocks)}}
    if tool_use_result is not None:
        entry["toolUseResult"] = tool_use_result
    return json.dumps(entry)


def _tool_use(name):
    return {"type": "tool_use", "id": "t1", "name": name, "input": {}}


def _tool_result(text, is_error=False):
    return {"type": "tool_result", "tool_use_id": "t1", "content": text, "is_error": is_error}


REJECTION = (
    "The user doesn't want to proceed with this tool use. The tool use was rejected (eg. if it "
    "was a file edit, the new_string was NOT written to the file). STOP what you are doing and "
    "wait for the user to tell you how to proceed."
)


def test_scan_finds_a_permission_rejection_and_a_subagent_call():
    lines = [
        _line("assistant", _tool_use("Bash")),
        _line("user", _tool_result(REJECTION, is_error=True), tool_use_result="User rejected"),
        _line("assistant", _tool_use("Task")),
        _line("user", _tool_result("subagent report")),
    ]

    flags = scan_transcript(lines)

    assert flags.permission_rejection
    assert flags.subagent


def test_scan_ignores_look_alikes():
    lines = [
        _line("assistant", _tool_use("TaskCreate"), _tool_use("TaskUpdate")),
        _line("user", _tool_result("Error: permission denied (os error 13)", is_error=True)),
        _line("assistant", {"type": "text", "text": "I won't proceed until the user agrees."}),
        "not json at all",
    ]

    flags = scan_transcript(lines)

    assert not flags.permission_rejection
    assert not flags.subagent


def test_scan_ignores_the_rejection_sentence_quoted_in_ordinary_tool_output():
    lines = [_line("user", _tool_result(f"tests/fixtures.py:3: {REJECTION!r}"))]

    assert not scan_transcript(lines).permission_rejection


def test_scan_counts_the_agent_tool_as_a_subagent():
    assert scan_transcript([_line("assistant", _tool_use("Agent"))]).subagent


def _frame():
    """60 sessions in 20 clusters of 3. Rejections, subagents and oversold sessions are rare."""
    rows = []
    for i in range(60):
        rows.append(
            {
                "session_id": f"s{i:02d}",
                "cluster_id": f"c{i // 3:02d}",
                "tercile": 1 + i % 3,
                "oversold": i % 7 == 0,
                "permission_rejection": i in (17, 29, 44),
                "subagent": i in (8, 33, 52),
            }
        )
    return pd.DataFrame(rows)


def test_draw_meets_coverage_within_the_cluster_cap():
    frame = _frame()

    shortlist = draw_shortlist(frame, size=10, seed=3)

    drawn = shortlist.sessions
    assert len(drawn) == 10
    assert set(drawn["session_id"]) <= set(frame["session_id"])
    assert drawn["cluster_id"].value_counts().max() <= 2
    assert drawn["oversold"].sum() >= 2
    assert drawn["permission_rejection"].any()
    assert drawn["subagent"].any()
    assert set(drawn["tercile"]) == {1, 2, 3}
    assert shortlist.draws >= 1


def test_draw_is_reproducible_from_its_seed():
    frame = _frame()

    first = draw_shortlist(frame, size=10, seed=3)
    second = draw_shortlist(frame, size=10, seed=3)

    assert list(first.sessions["session_id"]) == list(second.sessions["session_id"])
    assert first.draws == second.draws


def test_draw_refuses_a_frame_that_cannot_meet_coverage():
    frame = _frame().assign(subagent=False)

    with pytest.raises(ValueError, match="subagent"):
        draw_shortlist(frame, size=10, seed=3)


def test_draw_refuses_when_no_five_sessions_can_cover_everything():
    # Each special feature sits alone on a separate tercile-1 session, so covering two oversold,
    # a rejection, a subagent and all three terciles takes six sessions, not five.
    frame = _frame().assign(oversold=False, permission_rejection=False, subagent=False)
    frame.loc[frame["session_id"].isin(["s00", "s03"]), "oversold"] = True
    frame.loc[frame["session_id"] == "s06", "permission_rejection"] = True
    frame.loc[frame["session_id"] == "s09", "subagent"] = True

    with pytest.raises(ValueError, match="five"):
        draw_shortlist(frame, size=10, seed=3)
