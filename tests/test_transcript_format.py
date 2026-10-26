"""Claude Code sessions are identified by transcript format, not agent label (spec §3)."""

import json
from pathlib import Path

from comprehension_analysis.claude_code import CLAUDE_CODE_FORMAT, transcript_format

FIXTURES = Path(__file__).parent / "fixtures"


def test_claude_code_logs_are_told_apart_from_other_agents_logs(tmp_path):
    codex = tmp_path / "codex.jsonl"
    codex.write_text(
        json.dumps({"timestamp": "2026-02-03T10:00:00Z", "type": "session_meta", "payload": {}})
        + "\n"
        + json.dumps({"type": "response_item", "payload": {"type": "message", "role": "user"}})
        + "\n"
    )
    opencode = tmp_path / "opencode.jsonl"  # a pretty-printed JSON document under .jsonl
    opencode.write_text(json.dumps({"info": {"id": "s"}, "messages": [{"role": "user"}]}, indent=2))
    empty = tmp_path / "empty.jsonl"
    empty.write_text("\n")

    assert transcript_format(FIXTURES / "claude_code_session.jsonl") == CLAUDE_CODE_FORMAT
    assert transcript_format(codex) == transcript_format(opencode) == "other"
    assert transcript_format(empty) == "empty"
