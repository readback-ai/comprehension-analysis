from pathlib import Path

from comprehension_analysis.config import (
    DEFAULT_DATA_DIR,
    SWE_CHAT_REPO_ID,
    SWE_CHAT_REVISION,
    Settings,
    load_settings,
)


def write_env(path: Path, text: str) -> Path:
    path.write_text(text)
    return path


def test_reads_secrets_and_data_dir_from_env_file(tmp_path):
    env = write_env(
        tmp_path / ".env",
        f"HF_TOKEN=hf_abc\nDOCENT_API_KEY=dk_abc\nCA_DATA_DIR={tmp_path / 'store'}\n",
    )
    settings = load_settings(env_file=env, environ={})
    assert settings.hf_token == "hf_abc"
    assert settings.docent_api_key == "dk_abc"
    assert settings.data_dir == (tmp_path / "store").resolve()
    assert settings.env_file == env


def test_environment_variables_override_env_file(tmp_path):
    env = write_env(tmp_path / ".env", "HF_TOKEN=from_file\n")
    settings = load_settings(env_file=env, environ={"HF_TOKEN": "from_shell"})
    assert settings.hf_token == "from_shell"


def test_missing_and_blank_values_fall_back_to_defaults(tmp_path):
    env = write_env(tmp_path / ".env", "HF_TOKEN=\nDOCENT_API_KEY=   \n")
    settings = load_settings(env_file=env, environ={})
    assert settings.hf_token is None
    assert settings.docent_api_key is None
    assert settings.data_dir == DEFAULT_DATA_DIR
    assert settings.is_pinned_release


def test_relative_data_dir_in_env_file_is_relative_to_that_file(tmp_path):
    env = write_env(tmp_path / ".env", "CA_DATA_DIR=data\n")
    settings = load_settings(env_file=env, environ={})
    assert settings.data_dir == (tmp_path / "data").resolve()


def test_tilde_in_data_dir_expands_to_home(tmp_path):
    env = write_env(tmp_path / ".env", "CA_DATA_DIR=~/somewhere\n")
    settings = load_settings(env_file=env, environ={})
    assert settings.data_dir == (Path.home() / "somewhere").resolve()


def test_finds_env_file_in_a_parent_folder(tmp_path, monkeypatch):
    write_env(tmp_path / ".env", "DOCENT_API_KEY=shared\n")
    worktree = tmp_path / "my-worktree"
    worktree.mkdir()
    monkeypatch.chdir(worktree)
    assert load_settings(environ={}).docent_api_key == "shared"


def test_pinned_release_is_the_spec_revision():
    assert SWE_CHAT_REPO_ID == "SALT-NLP/SWE-chat"
    assert SWE_CHAT_REVISION.startswith("f66cca95")
    assert len(SWE_CHAT_REVISION) == 40


def test_overriding_the_release_is_flagged_as_not_pinned(tmp_path):
    env = write_env(tmp_path / ".env", "SWE_CHAT_REPO_ID=someone/mirror\n")
    assert not load_settings(env_file=env, environ={}).is_pinned_release


def test_data_folders_are_created_under_the_data_dir(settings):
    settings.ensure_data_dirs()
    for path in (settings.swe_chat_dir, settings.transluce_dir, settings.intermediate_dir):
        assert path.is_dir()
        assert settings.data_dir in path.parents
    assert settings.swe_chat_dir.name == SWE_CHAT_REVISION[:8]


def test_secrets_never_appear_in_repr_or_redacted_text(settings: Settings):
    assert settings.hf_token not in repr(settings)
    assert settings.docent_api_key not in repr(settings)
    message = f"failed with token {settings.hf_token} and key {settings.docent_api_key}"
    redacted = settings.redact(message)
    assert settings.hf_token not in redacted
    assert settings.docent_api_key not in redacted
