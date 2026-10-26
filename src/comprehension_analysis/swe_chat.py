"""Read the pinned SWE-chat release from Hugging Face (SALT-NLP/SWE-chat, arXiv 2604.20779).

SWE-chat data carries ODC-By attribution. The dataset is gated: accept its terms on Hugging
Face and set HF_TOKEN before downloading.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
from huggingface_hub import hf_hub_download

from comprehension_analysis.config import Settings

SESSIONS_FILE = "sessions.parquet"
CLAUDE_CODE_LABEL = "Claude Code"


def fetch_sessions_parquet(settings: Settings) -> Path:
    """Download sessions.parquet for the configured release into the data folder.

    Hugging Face skips the download when the file is already there.
    """
    settings.ensure_data_dirs()
    path = hf_hub_download(
        repo_id=settings.swe_chat_repo_id,
        filename=SESSIONS_FILE,
        repo_type="dataset",
        revision=settings.swe_chat_revision,
        local_dir=settings.swe_chat_dir,
        token=settings.hf_token,
    )
    return Path(path)


def labelled_claude_code_sessions(settings: Settings) -> list[str]:
    """Session IDs whose SWE-chat agent label is exactly "Claude Code", sorted.

    The label is noisy. Spec §3 identifies a Claude Code session by its transcript format;
    the full-release run (#68) reconciles the two.
    """
    sessions = pd.read_parquet(fetch_sessions_parquet(settings), columns=["session_id", "agent"])
    return sorted(sessions.loc[sessions["agent"] == CLAUDE_CODE_LABEL, "session_id"])
