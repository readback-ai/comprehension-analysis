from pathlib import Path

from comprehension_analysis import swe_chat
from comprehension_analysis.config import SWE_CHAT_REVISION


def test_counts_only_the_exact_claude_code_label(sessions_parquet):
    labels = swe_chat.read_agent_labels(sessions_parquet)
    assert len(labels) == 4
    # "Agent" and "claude-code" are noisy labels; the converter sorts them out by format.
    assert swe_chat.count_labelled_claude_code(labels) == 2


def test_reads_only_the_agent_column(sessions_parquet):
    labels = swe_chat.read_agent_labels(sessions_parquet)
    assert labels.name == "agent"


def test_fetch_downloads_the_pinned_sessions_file_into_the_data_folder(settings, monkeypatch):
    calls = []

    def fake_download(**kwargs):
        calls.append(kwargs)
        return str(Path(kwargs["local_dir"]) / kwargs["filename"])

    monkeypatch.setattr(swe_chat, "hf_hub_download", fake_download)
    path = swe_chat.fetch_sessions_parquet(settings)

    assert calls == [
        {
            "repo_id": "SALT-NLP/SWE-chat",
            "filename": "sessions.parquet",
            "repo_type": "dataset",
            "revision": SWE_CHAT_REVISION,
            "local_dir": settings.swe_chat_dir,
            "token": settings.hf_token,
        }
    ]
    assert path == settings.swe_chat_dir / "sessions.parquet"
    assert settings.swe_chat_dir.is_dir()
