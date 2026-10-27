"""Human input that reaches the log inside tool results is a human turn (#92).

tests/fixtures/claude_code_human_input.jsonl is hand-written in Claude Code's log format.
"""

from pathlib import Path

from comprehension_analysis.claude_code import (
    classify_tool_result,
    main_transcript_rows,
    read_records,
)

FIXTURE = Path(__file__).parent / "fixtures" / "claude_code_human_input.jsonl"


def test_answers_feedback_approvals_and_mid_tool_messages_are_human_turns():
    rows, _ = main_transcript_rows(read_records(FIXTURE))
    kinds = [(row["position"], row["role"], row["kind"], row["is_human_turn"]) for row in rows]

    assert kinds == [
        (0, "user", "prompt", True),
        (1, "assistant", "response", False),
        (2, "tool", "question_answer", True),  # the human answered the agent's question
        (3, "assistant", "response", False),
        (4, "tool", "rejection_feedback", True),  # declined, and said what to do instead
        (5, "assistant", "response", False),
        (6, "tool", "tool_result", False),  # declined without a word: not a turn
        (7, "user", "interrupt", False),
        (8, "user", "prompt", True),
        (9, "assistant", "response", False),
        (10, "tool", "plan_approval", True),  # approved the plan in the session
        (11, "assistant", "response", False),
        (12, "tool", "tool_result", False),
        (13, "user", "queued_prompt", True),  # typed while the tool ran, beside its result
        (14, "tool", "question_answer", True),  # Conductor's question tool
        (15, "tool", "tool_result", False),  # the question failed: no answer
        (16, "assistant", "response", False),
        (17, "tool", "tool_result", False),
        (18, "user", "injected", False),  # "Tool loaded." is Claude Code's
        (19, "assistant", "response", False),
    ]
    assert rows[4]["is_permission_rejection"] and rows[6]["is_permission_rejection"]
    assert rows[13]["text"] == "and add a test for the picker"


def test_tool_result_kinds_need_the_human_input():
    said = "The user doesn't want to proceed with this tool use. ... the user said:\nno"

    assert classify_tool_result("12 passing", "Bash") == "tool_result"
    assert classify_tool_result("User responses:\n1. Yes", "Bash") == "tool_result"
    assert classify_tool_result(said, "Edit") == "tool_result"  # not Claude Code's wording
    assert classify_tool_result("User has approved exiting plan mode.", None) == "plan_approval"
