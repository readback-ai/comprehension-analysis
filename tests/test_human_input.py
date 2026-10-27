"""Human input that reaches the log inside tool results (#92): explicit feedback and approvals
are human turns; acting without words (declining, an empty answer) is a human action, which is
not a turn.

tests/fixtures/claude_code_human_input.jsonl is hand-written in Claude Code's log format.
"""

from pathlib import Path

from comprehension_analysis.claude_code import (
    classify_tool_result,
    main_transcript_rows,
    read_records,
)
from comprehension_analysis.converter import convert_transcript
from comprehension_analysis.session_fields import session_fields

FIXTURE = Path(__file__).parent / "fixtures" / "claude_code_human_input.jsonl"


def test_words_and_choices_are_human_turns_and_wordless_acts_are_human_actions():
    rows, _ = main_transcript_rows(read_records(FIXTURE))
    kinds = [(row["position"], row["role"], row["kind"], row["is_human_turn"]) for row in rows]
    actions = [row["position"] for row in rows if row["is_human_action"]]

    assert kinds == [
        (0, "user", "prompt", True),
        (1, "assistant", "response", False),
        (2, "tool", "question_answer", True),  # the human answered the agent's question
        (3, "assistant", "response", False),
        (4, "tool", "rejection_feedback", True),  # declined, and said what to do instead
        (5, "assistant", "response", False),
        (6, "tool", "rejection", False),  # declined without a word: an action, not a turn
        (7, "user", "interrupt", False),
        (8, "user", "prompt", True),
        (9, "assistant", "response", False),
        (10, "tool", "plan_approval", True),  # approved the plan as written
        (11, "assistant", "response", False),
        (12, "tool", "tool_result", False),
        (13, "user", "queued_prompt", True),  # typed while the tool ran, beside its result
        (14, "tool", "question_answer", True),  # Conductor's question tool
        (15, "tool", "tool_result", False),  # the question failed: no answer
        (16, "assistant", "response", False),
        (17, "tool", "tool_result", False),
        (18, "user", "injected", False),  # "Tool loaded." is Claude Code's
        (19, "assistant", "response", False),
        (20, "assistant", "response", False),
        (21, "tool", "edited_plan_approval", True),  # edited the plan, then approved it
        (22, "assistant", "response", False),
        (23, "tool", "chat_about_this", False),  # Claude Code's template, not the human's words
        (24, "assistant", "response", False),
        (25, "tool", "empty_answer", False),  # submitted the questions with no answer
        (26, "assistant", "response", False),
    ]
    assert actions == [6, 23, 25]
    assert rows[4]["is_permission_rejection"] and rows[6]["is_permission_rejection"]
    assert rows[13]["text"] == "and add a test for the picker"

    fields = session_fields("s", *convert_transcript(FIXTURE), links=None)
    assert (fields["human_turns"], fields["human_actions"]) == (8, 3)


def test_tool_result_kinds_need_the_human_input():
    said = "The user doesn't want to proceed with this tool use. ... the user said:\nno"

    assert classify_tool_result("12 passing", "Bash") == "tool_result"
    assert classify_tool_result("User responses:\n1. Yes", "Bash") == "tool_result"
    assert classify_tool_result(said, "Edit") == "rejection"  # not Claude Code's feedback wording
    approved = "User has approved exiting plan mode."
    assert classify_tool_result(approved, None) == "plan_approval"
