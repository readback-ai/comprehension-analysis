"""Two pinned SWE-chat releases: the study population's, and the one the validation samples
(cluster split, calibration pick, pilot, Transluce's labels) were drawn from."""

from __future__ import annotations

import sys

import pytest

from comprehension_analysis import cluster_split, config, converter, judge_runner, reconcile
from comprehension_analysis.config import (
    SWE_CHAT_REPO_ID,
    SWE_CHAT_REVISION,
    VALIDATION_REVISION,
    load_settings,
    settings_for,
)
from comprehension_analysis.judge_ui import pool
from comprehension_analysis.judge_ui.own import OwnSessions


def _settings(tmp_path, **environ):
    environ = {"CA_DATA_DIR": str(tmp_path), **environ}
    return load_settings(env_file=tmp_path / "no.env", environ=environ)


def test_the_study_population_is_read_from_october(tmp_path):
    settings = _settings(tmp_path)

    assert settings.swe_chat_revision == SWE_CHAT_REVISION != VALIDATION_REVISION
    assert settings.swe_chat_dir == tmp_path / "swe-chat" / SWE_CHAT_REVISION[:8]


def test_each_releases_conversions_are_kept_apart(tmp_path):
    settings = _settings(tmp_path)

    october, april = settings.intermediate_dir, settings.for_validation().intermediate_dir
    assert october == tmp_path / f"intermediate-{SWE_CHAT_REVISION[:8]}"
    # Where the converted calibration and pilot sessions have always been.
    assert april == tmp_path / "intermediate"


def test_folders_that_hold_one_release_keep_the_plain_name(tmp_path):
    settings = _settings(tmp_path)

    new = pool.Pool(settings)
    assert new.messages == new.folder / "intermediate" / "messages"
    # The converter the pool starts reads its settings from the environment: the same place.
    child = _settings(new.folder, SWE_CHAT_REVISION=new.revision)
    assert child.intermediate_dir / "messages" == new.messages
    own = OwnSessions(settings)
    assert own.messages == own.folder / "intermediate" / "messages"


def test_a_configured_mirror_is_the_validation_release(tmp_path):
    mirror = _settings(tmp_path, SWE_CHAT_REPO_ID="a/mirror", SWE_CHAT_REVISION="b" * 40)

    assert mirror.for_validation() == mirror
    assert mirror.intermediate_dir == tmp_path / "intermediate"
    october = mirror.at_release(SWE_CHAT_REVISION)
    assert (october.swe_chat_repo_id, october.swe_chat_revision) == (
        SWE_CHAT_REPO_ID,
        SWE_CHAT_REVISION,
    )


def test_the_release_option(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "load_settings", lambda: _settings(tmp_path))

    assert settings_for(None).swe_chat_revision == SWE_CHAT_REVISION
    assert settings_for("october").swe_chat_revision == SWE_CHAT_REVISION
    assert settings_for("april").swe_chat_revision == VALIDATION_REVISION


@pytest.mark.parametrize("command", [converter, reconcile])
def test_the_commands_take_a_release(command, monkeypatch):
    asked = []

    def stop(release):
        asked.append(release)
        raise SystemExit(0)

    monkeypatch.setattr(command, "settings_for", stop)
    for argv in ([], ["--release", "april"]):
        monkeypatch.setattr(sys, "argv", ["command", *argv])
        with pytest.raises(SystemExit):
            command.main()
    assert asked == [None, "april"]


def test_the_split_and_the_pilot_are_drawn_from_april_whatever_is_configured(tmp_path, monkeypatch):
    for environ in ({}, {"SWE_CHAT_REPO_ID": "a/mirror", "SWE_CHAT_REVISION": "b" * 40}):
        monkeypatch.setattr(
            cluster_split, "load_settings", lambda environ=environ: _settings(tmp_path, **environ)
        )
        monkeypatch.setattr(cluster_split, "fetch_sessions_parquet", lambda settings: settings)
        read = cluster_split.validation_sessions_parquet(None)
        assert (read.swe_chat_repo_id, read.swe_chat_revision) == (
            SWE_CHAT_REPO_ID,
            VALIDATION_REVISION,
        )


@pytest.mark.parametrize("asked", [["--calibration", "--episodes", "own"], ["--episodes", "gold"]])
def test_a_judge_isnt_compared_with_the_raters_on_another_text(asked, monkeypatch, capsys):
    argv = ["run-judge", "--candidate", "gpt-6.1-sol", "--prompts", "v0", "--release", "october"]
    monkeypatch.setattr(sys, "argv", [*argv, *asked])

    with pytest.raises(SystemExit):
        judge_runner.main()
    assert "on the april release" in capsys.readouterr().err


def test_a_mirror_with_no_revision_named_is_read_at_the_release_it_holds(tmp_path):
    # As .env.example has it: the mirror's name, and the revision left blank.
    mirror = _settings(tmp_path, SWE_CHAT_REPO_ID="a/mirror", SWE_CHAT_REVISION="")
    assert mirror.swe_chat_revision == VALIDATION_REVISION
    assert mirror.for_validation() == mirror

    named = _settings(tmp_path, SWE_CHAT_REPO_ID="a/mirror", SWE_CHAT_REVISION="b" * 40)
    assert named.swe_chat_revision == "b" * 40
    assert _settings(tmp_path).swe_chat_revision == SWE_CHAT_REVISION
