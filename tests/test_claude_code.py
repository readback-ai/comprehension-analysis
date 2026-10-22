"""The converter's human-turn rule and model attribution (spec §3 and §10), on a fixture.

tests/fixtures/claude_code_session.jsonl is hand-written in Claude Code's log format.
"""

from pathlib import Path

import pytest

from comprehension_analysis.claude_code import (
    classify_user_text,
    main_transcript_rows,
    read_records,
)

FIXTURE = Path(__file__).parent / "fixtures" / "claude_code_session.jsonl"
OPUS, SONNET = "claude-opus-4-6", "claude-sonnet-4-6"


@pytest.fixture(scope="module")
def rows():
    rows, _ = main_transcript_rows(read_records(FIXTURE))
    return rows


def test_only_typed_messages_are_human_turns(rows):
    kinds = [(row["role"], row["kind"], row["is_human_turn"]) for row in rows]

    assert kinds == [
        ("user", "injected", False),  # local-command caveat
        ("user", "slash_command", True),
        ("user", "prompt", True),
        ("assistant", "response", False),
        ("tool", "tool_result", False),
        ("tool", "tool_result", False),
        ("user", "interrupt", False),
        ("user", "prompt", True),
        ("assistant", "response", False),
        ("tool", "tool_result", False),
        ("user", "injected", False),  # "Tool loaded." beside a tool result
        ("user", "skill_body", False),
        ("assistant", "response", False),  # <synthetic>
        ("user", "compact_summary", False),
        ("user", "task_notification", False),
        ("user", "system_instruction", False),
        ("user", "plan_approval", True),  # the human approved the plan
        ("assistant", "response", False),
        ("user", "bash_input", True),
        ("user", "prompt", True),  # IDE context plus a typed question
    ]
    assert [row["is_interrupt"] for row in rows].count(True) == 1


def test_a_response_split_across_entries_is_one_message(rows):
    first = rows[3]

    assert first["api_message_id"] == "msg_1"
    assert [call["id"] for call in first["tool_calls"]] == ["toolu_1", "toolu_2"]
    assert first["reasoning"] and first["text"]
    assert len(first["source_lines"]) == 4
    # The tool results that arrived between its parts follow it.
    assert [(row["tool_use_id"], row["tool_name"], row["is_error"]) for row in rows[4:6]] == [
        ("toolu_1", "Read", None),
        ("toolu_2", "Bash", True),
    ]


def test_rows_take_the_nearest_earlier_real_model(rows):
    attributed = [row["attributed_model"] for row in rows]

    assert attributed[:3] == [None, None, None]  # before any agent message: unknown
    assert set(attributed[3:17]) == {OPUS}  # including the <synthetic> message and after it
    assert attributed[17:] == [SONNET, SONNET, SONNET]
    assert rows[12]["model"] == "<synthetic>" and rows[12]["is_synthetic"]


def test_text_typed_after_app_instructions_is_a_human_turn_and_teammates_are_not():
    conductor = "<system_instruction>You are working inside Conductor.</system_instruction>\n\n"
    teammate = '<teammate-message teammate_id="dev-agent">Tests pass.</teammate-message>'

    assert classify_user_text(conductor, {}) == "system_instruction"
    assert classify_user_text(conductor + "fix the failing tests", {}) == "prompt"
    assert classify_user_text(teammate, {}) == "teammate_message"
