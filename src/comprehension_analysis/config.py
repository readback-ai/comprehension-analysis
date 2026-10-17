"""Project settings: secrets from .env, data paths outside git, and the pinned SWE-chat release.

Secrets and paths come from environment variables, or from a .env file found by searching
upward from the current directory. Real environment variables take precedence over .env.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values, find_dotenv

# Spec §3: every count and result is reported against this release.
SWE_CHAT_REPO_ID = "SALT-NLP/SWE-chat"
SWE_CHAT_REVISION = "f66cca95b14caaa4177f7ed5eaa424608dadcffa"

DEFAULT_DATA_DIR = Path.home() / "comprehension-analysis-data"


@dataclass(frozen=True)
class Settings:
    """Everything the pipeline needs to know about secrets and where data lives."""

    hf_token: str | None = field(repr=False)
    docent_api_key: str | None = field(repr=False)
    data_dir: Path
    swe_chat_repo_id: str = SWE_CHAT_REPO_ID
    swe_chat_revision: str = SWE_CHAT_REVISION
    env_file: Path | None = None

    @property
    def swe_chat_dir(self) -> Path:
        """Downloaded SWE-chat files, one folder per release revision."""
        return self.data_dir / "swe-chat" / self.swe_chat_revision[:8]

    @property
    def transluce_dir(self) -> Path:
        """Transluce exports (published overselling labels, run ID mappings)."""
        return self.data_dir / "transluce"

    @property
    def intermediate_dir(self) -> Path:
        """Files the converter writes and the metrics read."""
        return self.data_dir / "intermediate"

    @property
    def is_pinned_release(self) -> bool:
        return (self.swe_chat_repo_id, self.swe_chat_revision) == (
            SWE_CHAT_REPO_ID,
            SWE_CHAT_REVISION,
        )

    def ensure_data_dirs(self) -> None:
        for path in (self.swe_chat_dir, self.transluce_dir, self.intermediate_dir):
            path.mkdir(parents=True, exist_ok=True)

    def redact(self, text: str) -> str:
        """Replace any secret value that appears in text, so error messages are safe to print."""
        for secret in (self.hf_token, self.docent_api_key):
            if secret:
                text = text.replace(secret, "***")
        return text


def load_settings(
    env_file: str | Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> Settings:
    """Load settings from the environment and a .env file.

    With no env_file, the nearest .env from the current directory upward is used. One .env in
    the folder that holds your worktrees therefore serves every worktree.
    """
    environ = os.environ if environ is None else environ
    if env_file is None:
        found = find_dotenv(usecwd=True)
        env_file = Path(found) if found else None
    else:
        env_file = Path(env_file)
    file_values = dotenv_values(env_file) if env_file else {}

    def get(key: str) -> str | None:
        for source in (environ, file_values):
            value = (source.get(key) or "").strip()
            if value:
                return value
        return None

    return Settings(
        hf_token=get("HF_TOKEN"),
        docent_api_key=get("DOCENT_API_KEY"),
        data_dir=_resolve_data_dir(get("CA_DATA_DIR"), environ, env_file),
        swe_chat_repo_id=get("SWE_CHAT_REPO_ID") or SWE_CHAT_REPO_ID,
        swe_chat_revision=get("SWE_CHAT_REVISION") or SWE_CHAT_REVISION,
        env_file=env_file,
    )


def _resolve_data_dir(value: str | None, environ: Mapping[str, str], env_file: Path | None) -> Path:
    if not value:
        return DEFAULT_DATA_DIR
    path = Path(value).expanduser()
    if not path.is_absolute():
        # A relative path set in .env is relative to that file; one set in the shell, to cwd.
        from_shell = bool((environ.get("CA_DATA_DIR") or "").strip())
        base = Path.cwd() if from_shell or env_file is None else env_file.parent
        path = base / path
    return path.resolve()
