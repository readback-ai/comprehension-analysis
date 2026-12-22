"""Collecting the sessions Entire saved in public GitHub repos, on made-up repos."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_judge_own import _hub, _log, entire_repo, made_up_repos

from comprehension_analysis.collect import collect, pull_all, session_name
from comprehension_analysis.judge_ui.github import Session
from comprehension_analysis.redact import RedactionError, Redactor


@pytest.fixture(scope="module")
def served(tmp_path_factory) -> Path:
    return made_up_repos(tmp_path_factory.mktemp("collect"))


def _redactor(secrets=()):
    return Redactor(lambda text: [], lambda data: list(secrets))


def _collect(repos, out, served, redactor=None, **more):
    said = []
    manifest = collect(repos, out, _hub(served), redactor or _redactor(), say=said.append, **more)
    return manifest.set_index("session_id"), said


def test_a_repos_sessions_are_collected_pinned_and_converted(served, tmp_path):
    manifest, said = _collect(["a-dev/exporter"], tmp_path / "out", served)

    ids = {"first", "went-on", "third", "fourth", "fifth"}
    ours = {f"2026-11-20-{one}" for one in ids}
    assert ours < set(manifest.index) and len(manifest) == 6
    assert manifest.loc[list(ours), "converted"].all()
    other = manifest.drop(index=list(ours)).iloc[0]  # Codex: kept, and not converted
    assert other["agent"] == "Codex" and not other["converted"] and not other["failure"]
    for session_id, row in manifest.iterrows():
        assert len(row["commit"]) == 40 and len(row["raw_sha256"]) == 64 and row["may_pass_on"]
        assert (tmp_path / "out" / "logs" / f"{session_id}.jsonl").exists()
    # The fullest copy of a session that went on over two checkpoints.
    assert manifest.loc["2026-11-20-went-on", "checkpoint"] == "bbbbbbbbbbbb"
    assert manifest.loc["2026-11-20-went-on", "raw_bytes"] == len(_log("went-on"))
    messages = tmp_path / "out" / "intermediate" / "messages"
    assert {path.stem for path in messages.glob("*.parquet")} == ours
    # Told of by its place: no repo, session or person on the console.
    assert said == [
        "Repo 1: 6 sessions, 5 converted, 0 failed; 0 already in SWE-chat, 0 notes from the pull."
    ]
    assert not (tmp_path / "out" / "scratch").exists()


def test_a_repo_without_a_license_to_pass_on_is_left_unless_asked_for(served, tmp_path):
    repos = ["a-dev/unlicensed", "a-dev/moved"]
    manifest, said = _collect(repos, tmp_path / "out", served)
    assert set(manifest["repo"]) == {"a-dev/moved"}
    assert said[0].startswith("Repo 1: left out, no license")

    manifest, _ = _collect(repos, tmp_path / "out", served, any_license=True)
    assert manifest.groupby("repo")["may_pass_on"].first().to_dict() == {
        "a-dev/moved": True,
        "a-dev/unlicensed": False,
    }


def test_a_repo_that_isnt_said_to_be_public_is_left(served, tmp_path):
    said = []
    hub = _hub(served, record=lambda name: None)
    collect(["a-dev/moved"], tmp_path / "out", hub, _redactor(), any_license=True, say=said.append)
    assert "GitHub didn't say that it is public" in said[0]
    assert not (tmp_path / "out" / "logs").exists()


def test_sessions_swe_chat_has_are_left(served, tmp_path):
    # SWE-chat's ID may have a day in front where Entire's doesn't, or the other way round.
    manifest, said = _collect(["a-dev/moved"], tmp_path / "out", served, known={"moved-one"})

    assert list(manifest.index) == ["2026-11-20-moved-two"]
    assert "1 already in SWE-chat" in said[0]


def test_nothing_is_written_before_it_is_redacted(served, tmp_path):
    word = next(
        r["sessionId"] for r in map(json.loads, _log("moved-one").splitlines()) if "sessionId" in r
    )
    manifest, _ = _collect(
        ["a-dev/moved"], tmp_path / "out", served, _redactor([(word, "Example")])
    )
    logs = list((tmp_path / "out" / "logs").glob("*moved-one*"))
    assert logs and all(word.encode() not in path.read_bytes() for path in logs)
    assert json.loads(manifest.loc["2026-11-20-moved-one", "redactions"])["secret"] > 0

    class Cant(Redactor):
        def log(self, data):
            raise RedactionError("the scanner stopped")

    manifest, _ = _collect(["a-dev/moved"], tmp_path / "none", served, Cant(None, None))
    assert manifest["failure"].str.startswith("not redacted, so not kept").all()
    assert not (tmp_path / "none" / "logs").exists()


def test_collecting_again_replaces_a_repos_sessions_and_keeps_the_others(served, tmp_path):
    _collect(["a-dev/moved"], tmp_path / "out", served)
    _collect(["a-dev/exporter"], tmp_path / "out", served)
    manifest, _ = _collect(["a-dev/moved"], tmp_path / "out", served)
    assert len(manifest) == 8 and manifest.index.is_unique


def test_a_batch_too_large_for_one_pull_is_pulled_singly(served, tmp_path, monkeypatch):
    from comprehension_analysis.judge_ui import github

    monkeypatch.setattr(github, "MOST_SESSIONS", 2)
    hub = _hub(served)
    sessions, notes = pull_all(hub, hub.look("a-dev/exporter"), tmp_path / "scratch")
    assert len(sessions) == 6 and not notes


def test_what_a_repo_wrote_chooses_no_path():
    def named(session_id):
        return session_name("a/b", Session("c", "0", b"", "commit", "ref", session_id=session_id))

    assert named("2026-11-20-some-session") == "2026-11-20-some-session"
    for odd in ("../../../etc/passwd", "", "a/b", "x" * 300, ".hidden-name"):
        assert named(odd).startswith("github-") and "/" not in named(odd)


def test_it_writes_into_no_repository(served, tmp_path):
    (tmp_path / ".git").mkdir()
    with pytest.raises(SystemExit):
        _collect(["a-dev/moved"], tmp_path / "out", served)


def test_a_repo_with_no_checkpoints_has_none(tmp_path):
    entire_repo(tmp_path, "a-dev/empty", {}, {})
    hub = _hub(tmp_path / "served")
    assert hub.checkpoint_ids(hub.look("a-dev/empty"), tmp_path / "s") == []
