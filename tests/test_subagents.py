"""Subagent transcripts (spec §10, Ingest path), on a fixture.

tests/fixtures/claude_code_subagents.jsonl is hand-written: the main loop launches two
subagents in parallel (A and B), A launches a nested one (C), and B's result never comes back
to the main transcript.
"""

from pathlib import Path

import pytest

from comprehension_analysis.claude_code import read_records, session_rows
from comprehension_analysis.converter import convert_transcript
from comprehension_analysis.docent_runs import agent_run

FIXTURE = Path(__file__).parent / "fixtures" / "claude_code_subagents.jsonl"
OPUS, SONNET, HAIKU = "claude-opus-4-6", "claude-sonnet-4-6", "claude-haiku-4-5-20251001"


@pytest.fixture(scope="module")
def rows():
    rows, _ = session_rows(read_records(FIXTURE))
    return rows


def _transcript(rows, name):
    return [row for row in rows if row["transcript"] == name]


def test_each_subagent_run_is_its_own_transcript(rows):
    assert list(dict.fromkeys(row["transcript"] for row in rows)) == [
        "main",
        "subagent-1",
        "subagent-2",
        "subagent-3",
    ]
    shapes = {
        name: [(row["position"], row["role"], row["kind"]) for row in _transcript(rows, name)]
        for name in ("subagent-1", "subagent-2", "subagent-3")
    }
    # Parallel runs interleave in the log but not in their transcripts. A's two tool calls
    # were logged as two entries of one response, so they are one row.
    assert shapes["subagent-1"] == [
        (0, "user", "subagent_prompt"),
        (1, "assistant", "response"),
        (2, "tool", "tool_result"),
        (3, "tool", "tool_result"),  # the nested subagent's result, relayed to A
    ]
    assert (
        shapes["subagent-2"]
        == shapes["subagent-3"]
        == [
            (0, "user", "subagent_prompt"),
            (1, "assistant", "response"),
            (2, "tool", "tool_result"),
        ]
    )
    assert [row["parent_tool_use_id"] for row in rows if row["position"] == 0][1:] == [
        "toolu_A",
        "toolu_B",
        "toolu_C",
    ]
    assert not any(row["is_human_turn"] for row in rows if row["transcript"] != "main")
    assert [row["kind"] for row in _transcript(rows, "main")] == [
        "prompt",
        "response",
        "tool_result",
        "interrupt",
        "prompt",
    ]


def test_a_subagent_prompt_takes_the_model_of_the_call_that_launched_it(rows):
    attributed = {
        name: [row["attributed_model"] for row in _transcript(rows, name)]
        for name in ("subagent-1", "subagent-2", "subagent-3")
    }
    assert attributed["subagent-1"] == [OPUS, HAIKU, HAIKU, HAIKU]
    assert attributed["subagent-2"] == [OPUS, SONNET, SONNET]
    assert attributed["subagent-3"] == [HAIKU, HAIKU, HAIKU]  # launched from inside A


def test_docent_transcripts_link_to_the_block_that_started_them():
    frame, _ = convert_transcript(FIXTURE)
    run = agent_run("fixture", frame, "rev")

    assert [t.name for t in run.transcripts] == ["main", "subagent-1", "subagent-2", "subagent-3"]
    links = {
        t.name: (t.metadata["started_by"], t.metadata["relayed"], t.metadata["subagent_type"])
        for t in run.transcripts[1:]
    }
    assert links == {
        "subagent-1": ("T0B1", True, "Explore"),
        "subagent-2": ("T0B1", False, "general-purpose"),  # never relayed
        "subagent-3": ("T1B1", True, "Explore"),  # nested: started by a call in subagent-1
    }
    assert run.transcripts[1].messages[0].content == "Find where retries are configured"
    assert str(run.transcripts[3].created_at) == "2026-02-03 11:00:04.100000+00:00"


def test_older_sidechain_runs_become_subagent_transcripts():
    def entry(uuid, parent, rtype, content, sidechain=False, **message):
        record = {"type": rtype, "uuid": uuid, "parentUuid": parent, "isSidechain": sidechain}
        record["timestamp"] = f"2025-09-01T10:00:0{uuid[-1]}Z"
        record["message"] = {"role": rtype, "content": content, **message}
        return record

    call = {"type": "tool_use", "id": "toolu_T", "name": "Task", "input": {"prompt": "Find it"}}
    records = [
        entry("m1", None, "user", "Where is the config loaded?"),
        entry("m2", "m1", "assistant", [call], id="msg_1", model=SONNET),
        entry("s3", None, "user", "Find it", sidechain=True),  # the chain starts at the prompt
        entry("s4", "s3", "assistant", "In settings.py.", True, id="msg_2", model=SONNET),
        entry("m5", "m2", "user", [{"type": "tool_result", "tool_use_id": "toolu_T"}]),
    ]
    rows, skipped = session_rows(list(enumerate(records, 1)))
    sub = _transcript(rows, "subagent-1")

    assert [(row["kind"], row["text"]) for row in sub] == [
        ("subagent_prompt", "Find it"),
        ("response", "In settings.py."),
    ]
    assert {row["parent_tool_use_id"] for row in sub} == {"toolu_T"}
    assert not any(row["is_human_turn"] for row in sub)
    assert skipped["quirk: sidechain entry"] == 2
