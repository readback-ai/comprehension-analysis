"""Damaged log lines are repaired or left out and counted, not fatal (seen in the full release)."""

import json

from comprehension_analysis.claude_code import CLAUDE_CODE_FORMAT, transcript_format
from comprehension_analysis.converter import convert_transcript, session_table
from comprehension_analysis.session_fields import session_fields


def _record(rtype: str, **fields) -> str:
    return json.dumps({"type": rtype, "sessionId": "s", "uuid": f"{rtype}-1", **fields})


def test_damaged_lines_and_a_session_with_no_response(tmp_path):
    prompt = _record(
        "user",
        timestamp="2026-02-03T12:00:00.000Z",
        message={"role": "user", "content": "Fix the build"},
    )
    response = _record(
        "assistant",
        timestamp="2026-02-03T12:00:01.000Z",
        message={"id": "msg_1", "role": "assistant", "model": "m", "content": []},
    )
    overwritten = _record("system", content="build log")
    lines = [
        prompt + _record("file-history-snapshot"),  # two records, the newline missing
        "\x00" * 8 + _record("system"),  # NUL bytes before a record
        response[:40],  # cut off: the agent's only response is lost
        overwritten.replace("build", "\x00" * 5),  # partly overwritten: left out, not patched
    ]
    log = tmp_path / "damaged.jsonl"
    log.write_text("\n".join(lines) + "\n")

    assert transcript_format(log) == CLAUDE_CODE_FORMAT  # its only prompt is on a repaired line
    frame, skipped = convert_transcript(log)
    fields = session_fields("s", frame, skipped, links=None)
    session_table(fields)  # the fields fit the session table's types

    assert list(frame["kind"]) == ["prompt"]
    assert skipped["system"] == 1  # the padded one; the overwritten one isn't read
    assert (fields["repaired_lines"], fields["unreadable_lines"]) == (2, 2)
    assert (fields["agent_messages"], fields["agent_actions"]) == (0, 0)
    assert not fields["in_population"]  # the agent never answered
