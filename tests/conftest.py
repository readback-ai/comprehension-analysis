from pathlib import Path

import pandas as pd
import pytest

from comprehension_analysis.config import Settings

FAKE_HF_TOKEN = "hf_fake_token_for_tests_0123456789"
FAKE_DOCENT_KEY = "dk_fake_key_for_tests_0123456789"
FAKE_SESSION_IDS = ["sess-aaaa-1111", "sess-bbbb-2222", "sess-cccc-3333", "sess-dddd-4444"]


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        hf_token=FAKE_HF_TOKEN,
        docent_api_key=FAKE_DOCENT_KEY,
        data_dir=tmp_path / "data",
    )


@pytest.fixture
def sessions_parquet(tmp_path: Path) -> Path:
    """A tiny stand-in for SWE-chat's sessions.parquet, including its noisy agent labels."""
    path = tmp_path / "sessions.parquet"
    pd.DataFrame(
        {
            "session_id": FAKE_SESSION_IDS,
            "agent": ["Claude Code", "Claude Code", "Agent", "claude-code"],
        }
    ).to_parquet(path)
    return path
