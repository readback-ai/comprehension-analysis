"""Collecting the sessions Entire saved in public GitHub repos, on made-up repos."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pandas as pd
import pytest
from test_judge_own import _hub, _log, entire_repo, made_up_repos

from comprehension_analysis import collect as collect_module
from comprehension_analysis.collect import collect, download, pull_all, session_name
from comprehension_analysis.judge_ui.github import GitHubError, Session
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


def test_a_log_that_carries_a_swe_chat_session_under_another_id_is_left(served, tmp_path):
    log = _log("moved-one")
    carried = next(r["sessionId"] for r in map(json.loads, log.splitlines()) if "sessionId" in r)
    hub = _hub(served)
    pulled = hub.pull

    def renamed(*args, **more):
        done = pulled(*args, **more)
        done.sessions = [
            replace(one, session_id=f"renamed-{n}") for n, one in enumerate(done.sessions)
        ]
        return done

    hub.pull = renamed
    manifest = collect(
        ["a-dev/moved"], tmp_path / "out", hub, _redactor(), known={carried}, say=lambda _: None
    )
    assert len(manifest) == 1


def _files(out: Path) -> dict[str, bytes]:
    return {str(p.relative_to(out)): p.read_bytes() for p in out.rglob("*") if p.is_file()}


def test_a_session_that_fails_when_collected_again_mixes_no_versions(served, tmp_path, monkeypatch):
    out = tmp_path / "out"
    _collect(["a-dev/moved"], out, served)
    before = _files(out)

    class Cant(Redactor):
        def log(self, data):
            raise RedactionError("the scanner stopped")

    # Not redacted: nothing new was written, so what was here stays, manifest row and all.
    manifest, said = _collect(["a-dev/moved"], out, served, Cant(None, None))
    assert _files(out) == before and not manifest["failure"].any()
    assert "2 failed" in said[0]

    # Not converted: the log is the new one, so the old conversion goes.
    from comprehension_analysis import collect as module

    def broken(*_):
        raise ValueError

    monkeypatch.setattr(module, "convert_transcript", broken)
    manifest, _ = _collect(["a-dev/moved"], out, served)
    assert not manifest["converted"].any()
    assert not list((out / "intermediate").rglob("*.parquet"))


def _listed(manifest, **changes):
    columns = ["repo", "checkpoint", "place", "raw_sha256"]
    return manifest.reset_index()[["session_id", *columns]].assign(**changes)


def test_a_list_downloads_just_its_sessions_from_where_they_are(served, tmp_path):
    repos = ["a-dev/exporter", "a-dev/unlicensed"]
    ours, _ = _collect(repos, tmp_path / "ours", served, any_license=True)
    wanted = _listed(ours).groupby("repo").head(1)
    said = []
    theirs = download(wanted, tmp_path / "theirs", _hub(served), _redactor(), say=said.append)

    assert set(theirs["session_id"]) == set(wanted["session_id"]) and len(theirs) == 2
    # Someone who downloads a session is told on what terms they have it.
    assert theirs.set_index("repo")["may_pass_on"].to_dict() == {
        "a-dev/exporter": True,
        "a-dev/unlicensed": False,
    }
    for name in wanted["session_id"]:
        mine, other = (tmp_path / who / "logs" / f"{name}.jsonl" for who in ("ours", "theirs"))
        assert mine.read_bytes() == other.read_bytes()
    assert said == ["Repo 1: 1 of 1 sessions downloaded.", "Repo 2: 1 of 1 sessions downloaded."]


def test_a_listed_session_that_changed_or_whose_repo_is_gone_is_told_of(served, tmp_path):
    ours, _ = _collect(["a-dev/moved"], tmp_path / "ours", served)
    listed = _listed(ours)
    listed.loc[0, "raw_sha256"] = "0" * 64
    gone = _listed(ours, repo="a-dev/gone")
    said = []
    theirs = download(
        pd.concat([listed, gone]), tmp_path / "theirs", _hub(served), _redactor(), say=said.append
    )
    assert theirs["session_id"].tolist() == [listed.loc[1, "session_id"]]
    assert said[0] == (
        "Repo 1: 1 of 2 sessions downloaded; 1 no longer there as it was when listed."
    )
    assert said[1].startswith("Repo 2: no public repo of that name")


WENT_ON = "2026-11-20-went-on"  # the made-up session that is in two checkpoints


def _listed_before_it_went_on(served, tmp_path) -> tuple[pd.DataFrame, bytes]:
    """A list of a repo's sessions that has one of them as its first checkpoint holds it, and
    that copy. The session went on, and another checkpoint on the list holds more of it."""
    ours, _ = _collect(["a-dev/exporter"], tmp_path / "ours", served)
    listed = _listed(ours)
    went_on = listed["session_id"] == WENT_ON
    assert listed.loc[went_on, "checkpoint"].item() == "bbbbbbbbbbbb"
    assert (listed["checkpoint"] == "bbbbbbbbbbbb").sum() == 2  # the other agent's log too
    began = b"\n".join(_log("went-on").splitlines()[:6]) + b"\n"
    first = hashlib.sha256(began).hexdigest()
    listed.loc[went_on, ["checkpoint", "raw_sha256"]] = ["0123456789ab", first]
    return listed, began


def test_a_listed_copy_is_found_where_another_listed_checkpoint_holds_more(served, tmp_path):
    # A pull of both checkpoints keeps the fuller copy, which isn't the one listed. The
    # listed one is still where it was, so it is the one downloaded.
    listed, began = _listed_before_it_went_on(served, tmp_path)
    said = []

    theirs = download(listed, tmp_path / "theirs", _hub(served), _redactor(), say=said.append)

    assert said == [f"Repo 1: {len(listed)} of {len(listed)} sessions downloaded."]
    row = theirs.set_index("session_id").loc[WENT_ON]
    assert (row["checkpoint"], row["raw_bytes"]) == ("0123456789ab", len(began))
    assert row["raw_sha256"] == hashlib.sha256(began).hexdigest()
    kept = (tmp_path / "theirs" / "logs" / f"{WENT_ON}.jsonl").read_bytes()
    assert kept == _redactor().log(began)[0]  # that copy, redacted as any log is

    # A copy that is in neither place is still told of as changed, and nothing stands in.
    listed.loc[listed["session_id"] == WENT_ON, "raw_sha256"] = "0" * 64
    said.clear()
    again = download(listed, tmp_path / "again", _hub(served), _redactor(), say=said.append)
    assert said == [
        f"Repo 1: {len(listed) - 1} of {len(listed)} sessions downloaded; 1 no longer there as it"
        " was when listed."
    ]
    assert WENT_ON not in set(again["session_id"])


def test_a_listed_copy_that_cant_be_pulled_is_not_told_of_as_changed(served, tmp_path, monkeypatch):
    # The copy may be where it was: the repo is told of with the error, as for any pull of it
    # that fails, and is downloaded when the command is run again.
    listed, _ = _listed_before_it_went_on(served, tmp_path)
    hub = _hub(served)
    pull = hub.pull

    def fails_alone(repo, scratch, ids=(), latest=0):
        if list(ids) == ["0123456789ab"]:
            raise GitHubError("the fetch failed")
        return pull(repo, scratch, ids, latest)

    monkeypatch.setattr(hub, "pull", fails_alone)
    said = []

    theirs = download(listed, tmp_path / "theirs", hub, _redactor(), say=said.append)

    assert said == ["Repo 1: the fetch failed."]
    assert theirs.empty and not (tmp_path / "theirs" / "logs").exists()


@pytest.mark.parametrize(
    ("command", "arguments"),
    [(collect_module.main, ["--repos"]), (collect_module.main_download, ["--list"])],
)
def test_without_trufflehog_a_command_stops_before_it_fetches_anything(
    command, arguments, tmp_path, monkeypatch
):
    given = tmp_path / "given"
    given.write_text("repo\na-dev/moved\n")
    monkeypatch.setattr("sys.argv", ["command", *arguments, str(given)])
    monkeypatch.setenv("CA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("PATH", str(tmp_path))  # nothing is installed here

    def fetched(*_, **__):
        raise AssertionError("it went on without TruffleHog")

    for name in ("GitHub", "fetch_sessions_parquet", "_tokenizer"):
        monkeypatch.setattr(collect_module, name, fetched)

    with pytest.raises(SystemExit, match="brew install trufflehog"):
        command()
    assert not (tmp_path / "data").exists()
