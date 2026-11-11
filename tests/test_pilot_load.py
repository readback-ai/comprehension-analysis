"""Loading the pilot into the rater tool (#74): the seeded rating queue, the check that each
session opens with the judge collection's references, and the pack for the server."""

import json
import random
import sys
from pathlib import Path

import pandas as pd
import pytest

from comprehension_analysis.converter import convert_transcript
from comprehension_analysis.docent_runs import agent_run, block_refs
from comprehension_analysis.rater_tool import rating_queue
from comprehension_analysis.rater_tool.pilot_load import (
    check_queue,
    pack,
    session_problems,
    verify_pack,
)
from comprehension_analysis.rater_tool.rating_queue import (
    PILOT_SAMPLE,
    QUEUE_FILE,
    QUEUE_SEED,
    load_queue,
    seed_queue,
)

ROOT = Path(__file__).parent.parent
FIXTURES = Path(__file__).parent / "fixtures"


def _rows(name: str) -> pd.DataFrame:
    return convert_transcript(FIXTURES / f"{name}.jsonl")[0]


def _sample(drawn: int = 6) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "session_id": ["c1", "c2"] + [f"d{i}" for i in range(drawn)],
            "role": ["calibration"] * 2 + ["drawn"] * drawn,
        }
    )


def test_the_queue_marks_calibration_and_shuffles_the_drawn_with_the_seed():
    queue = seed_queue(_sample())
    assert queue["calibration"].tolist() == [True, True] + [False] * 6
    assert set(queue["sample"]) == {"pilot"}
    drawn = sorted(f"d{i}" for i in range(6))
    random.Random(QUEUE_SEED).shuffle(drawn)
    assert queue["session_id"].tolist()[2:] == drawn
    # The sample file's row order doesn't matter; another seed gives another order.
    reordered = _sample().iloc[::-1].reset_index(drop=True)
    assert seed_queue(reordered)["session_id"].tolist()[2:] == drawn
    assert seed_queue(_sample(), seed=1)["session_id"].tolist()[2:] != drawn


def test_the_queue_refuses_an_unknown_role_or_a_repeat():
    with pytest.raises(ValueError, match="unknown roles"):
        seed_queue(pd.DataFrame({"session_id": ["a"], "role": ["spare"]}))
    with pytest.raises(ValueError, match="twice"):
        seed_queue(pd.DataFrame({"session_id": ["a", "a"], "role": ["drawn", "drawn"]}))


def test_the_committed_queue_is_the_pilot_sample_in_the_seeded_order():
    sample = pd.read_csv(ROOT / PILOT_SAMPLE, dtype={"session_id": str})
    committed = (ROOT / QUEUE_FILE).read_text()
    assert committed == seed_queue(sample).to_csv(index=False)
    queue = load_queue(ROOT / QUEUE_FILE)
    assert (len(queue.calibration), len(queue.order)) == (5, 45)
    assert set(queue.calibration) == set(sample.loc[sample["role"] == "calibration", "session_id"])


def test_seed_queue_wont_replace_another_order(tmp_path, monkeypatch, capsys):
    sample, out = tmp_path / "sample.csv", tmp_path / "queue.csv"
    _sample().to_csv(sample, index=False)
    run = ["seed-queue", "--sample", str(sample), "--out", str(out)]
    monkeypatch.setattr(sys, "argv", run)
    rating_queue.main()
    assert "2 calibration sessions, then 6" in capsys.readouterr().out
    assert "seed 20261104" in (tmp_path / "queue.md").read_text()
    rating_queue.main()  # the same order again: fine
    out.write_text(out.read_text().replace("d", "x"))
    with pytest.raises(SystemExit, match="different order"):
        rating_queue.main()
    monkeypatch.setattr(sys, "argv", [*run, "--force"])
    rating_queue.main()
    assert out.read_text() == seed_queue(_sample()).to_csv(index=False)


@pytest.mark.parametrize(
    "name", ["claude_code_session", "claude_code_human_input", "claude_code_subagents"]
)
def test_converted_sessions_have_the_judge_collections_references(name):
    rows = _rows(name)
    assert session_problems("s", rows) == []
    run = agent_run("s", rows, "rev")
    blocks = block_refs(rows)
    assert len(blocks) == len(rows)
    for index, transcript in enumerate(run.transcripts):
        assert blocks[f"{transcript.name}:0"] == f"T{index}B0"
    if name == "claude_code_subagents":
        assert {b[:2] for b in blocks.values()} >= {"T0", "T1"}


def test_a_session_that_wont_match_the_judges_is_reported():
    rows = _rows("claude_code_session")
    gap = rows.copy()
    gap.loc[gap.index[gap["transcript"] == "main"][-1], "position"] += 1
    assert session_problems("s", gap) == ["transcript main's positions skip or repeat"]
    old = rows.drop(columns=["is_human_action"])
    assert "older converter" in session_problems("s", old)[0]


def test_queue_problems_are_given_by_row_not_session_id(tmp_path):
    messages = tmp_path / "messages"
    messages.mkdir()
    _rows("claude_code_session").to_parquet(messages / "secret-one.parquet", index=False)
    queue = pd.DataFrame({"session_id": ["secret-one", "secret-two"]})
    checked = check_queue(queue, messages)
    assert (checked.rows, checked.problems) == (2, ["row 2: not converted"])


def test_the_pack_holds_the_sessions_and_their_part_of_the_transluce_export(tmp_path):
    intermediate, transluce = tmp_path / "intermediate", tmp_path / "transluce"
    (intermediate / "messages").mkdir(parents=True)
    for sid in ("a", "b", "other"):
        _rows("claude_code_session").to_parquet(
            intermediate / "messages" / f"{sid}.parquet", index=False
        )
    (transluce / "message_keys").mkdir(parents=True)
    pd.DataFrame(
        {
            "session_id": ["a", "other"],
            "result_id": ["r-a", "r-other"],
            "agent_run_id": ["run-a", "run-other"],
            "status": ["completed", "completed"],
        }
    ).to_parquet(transluce / "overselling_labels.parquet", index=False)
    (transluce / "overselling_reasoning.jsonl").write_text(
        json.dumps({"result_id": "r-a", "text": "A"})
        + "\n"
        + json.dumps({"result_id": "r-other", "text": "O"})
        + "\n"
    )
    for run in ("run-a", "run-other"):
        (transluce / "message_keys" / f"{run}.json").write_text("{}")

    out = tmp_path / "pack"
    manifest = pack(pd.DataFrame({"session_id": ["a", "b"]}), intermediate, transluce, out)
    assert manifest["sessions"] == 2
    assert sorted(manifest["files"]) == [
        "intermediate/messages/a.parquet",
        "intermediate/messages/b.parquet",
        "transluce/message_keys/run-a.json",
        "transluce/overselling_labels.parquet",
        "transluce/overselling_reasoning.jsonl",
    ]
    assert pd.read_parquet(out / "transluce/overselling_labels.parquet")["session_id"].tolist() == [
        "a"
    ]
    assert "r-other" not in (out / "transluce/overselling_reasoning.jsonl").read_text()
    assert verify_pack(out) == []
    (out / "intermediate/messages/b.parquet").write_bytes(b"changed")
    (out / "transluce/message_keys/run-a.json").unlink()
    assert verify_pack(out) == [
        "intermediate/messages/b.parquet",
        "transluce/message_keys/run-a.json",
    ]


def test_a_session_too_big_to_finish_in_one_dsql_transaction_is_reported(monkeypatch):
    from comprehension_analysis.rater_tool import pilot_load

    monkeypatch.setattr(pilot_load, "MAX_UNITS", 3)
    (problem,) = session_problems("s", _rows("claude_code_session"))
    assert "more than 3: finishing pass 1 wouldn't fit" in problem


def test_a_session_whose_pass_2_might_not_settle_in_one_dsql_transaction_is_reported(
    monkeypatch,
):
    from comprehension_analysis.rater_tool import pilot_load

    monkeypatch.setattr(pilot_load, "MAX_PASS2_GOLD", 10)
    (problem,) = session_problems("s", _rows("claude_code_session"))
    assert "more than 10: settling pass 2 wouldn't fit" in problem
