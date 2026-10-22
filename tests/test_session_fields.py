"""Session fields (spec §3 and §4), on a fixture.

tests/fixtures/claude_code_session_fields.jsonl is hand-written: one response logged as three
entries, a permission prompt the human declines, a human turn logged without a permission
mode, a tool result without an is_error flag, and a PR link.
"""

import json
from pathlib import Path

import pandas as pd
import pytest

from comprehension_analysis.converter import _write_parquet, convert_transcript, session_table
from comprehension_analysis.session_fields import commit_links, session_fields

FIXTURE = Path(__file__).parent / "fixtures" / "claude_code_session_fields.jsonl"


@pytest.fixture(scope="module")
def converted():
    return convert_transcript(FIXTURE)


def test_responses_count_once_and_a_declined_prompt_is_a_rejection(converted):
    frame, skipped = converted
    checkpoints = pd.DataFrame(
        {
            "checkpoint_pk": ["cp-a", "cp-b", "cp-other"],
            "session_pks": ['["s1"]', '["s1", "s2"]', '["s2"]'],
            "commit_shas": ['["c1"]', '["c2", "c1"]', '["c9"]'],
        }
    )

    fields = session_fields("s1", frame, skipped, commit_links(checkpoints))

    assert fields["agent_messages"] == 3  # msg_1 was logged as three entries
    assert fields["agent_actions"] == 2
    assert fields["permission_rejections"] == 1
    assert fields["tool_errors"] == 1
    assert fields["first_agent_action"] == 1
    assert (fields["human_turns"], fields["human_turns_after_first_action"]) == (3, 2)
    assert fields["qualifies"]
    assert fields["pr_links"] == 1
    assert (fields["checkpoints"], fields["commit_shas"]) == (["cp-a", "cp-b"], ["c1", "c2"])
    assert fields["models"] == ["claude-opus-4-6"]


def test_fields_the_log_leaves_out_stay_empty(converted):
    frame, skipped = converted

    fields = session_fields("s1", frame, skipped, links=None)  # no checkpoints table

    assert json.loads(fields["permission_mode_mix"]) == {"acceptEdits": 1, "default": 1}
    assert fields["human_turns_without_permission_mode"] == 1  # not counted as "default"
    assert fields["tool_results_without_error_flag"] == 1  # not counted as "no error"
    assert fields["checkpoints"] is None and fields["commit_shas"] is None
    assert session_fields("s3", frame, skipped, links={})["commit_shas"] == []


def test_session_files_share_one_schema_and_read_back(converted, tmp_path):
    frame, skipped = converted
    linked = session_table(session_fields("s1", frame, skipped, links={"s1": (["cp"], ["c1"])}))
    unlinked = session_table(session_fields("s3", frame, skipped, links={}))
    _write_parquet((linked, tmp_path / "s1.parquet"), (unlinked, tmp_path / "s3.parquet"))

    assert linked.schema == unlinked.schema  # an empty list is still a list of strings
    back = pd.concat([pd.read_parquet(tmp_path / f"{s}.parquet") for s in ("s1", "s3")])
    assert [list(shas) for shas in back["commit_shas"]] == [["c1"], []]
