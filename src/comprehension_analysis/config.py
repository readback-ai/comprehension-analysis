"""Project settings: secrets from .env, data paths outside git, and the pinned SWE-chat releases.

Secrets and paths come from environment variables, or from a .env file found by searching
upward from the current directory. Real environment variables take precedence over .env.
"""

from __future__ import annotations

import argparse
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

from dotenv import dotenv_values, find_dotenv

# Spec §3: two pinned releases. Every count and result says which one it is from.
SWE_CHAT_REPO_ID = "SALT-NLP/SWE-chat"
# The study population's: SWE-chat v2 (October 2026), its files as uploaded. The `v2` tag has
# the same files but for the README.
SWE_CHAT_REVISION = "df393df57195593d4227aefc31f691f01d4b81a5"
# The validation samples': April 2026. The cluster split, the calibration pick, the pilot and
# Transluce's labels were all made on it, and raters and judges must read the same text, so
# they stay on it. Every session in it is in v2 too, some with other redactions or more turns.
VALIDATION_REVISION = "f66cca95b14caaa4177f7ed5eaa424608dadcffa"
RELEASES = {"october": SWE_CHAT_REVISION, "april": VALIDATION_REVISION}

COMMIT = re.compile(r"^[0-9a-f]{40}$")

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
        """Files the converter writes and the metrics read, apart for each release: one session
        can differ between two. The validation release keeps the plain name it has always had,
        and so does a data folder that is already one release's own."""
        short = self.swe_chat_revision[:8]
        plain = (
            self.swe_chat_revision == VALIDATION_REVISION
            or self._mirrors_validation
            or not COMMIT.match(self.swe_chat_revision)  # not a SWE-chat release at all
            or self.data_dir.name == short
        )
        return self.data_dir / ("intermediate" if plain else f"intermediate-{short}")

    @property
    def _mirrors_validation(self) -> bool:
        """Whether another repo is configured: the project's mirror, which holds the
        validation release."""
        return self.swe_chat_repo_id != SWE_CHAT_REPO_ID

    def at_release(self, revision: str) -> Settings:
        """These settings, reading `revision` of SWE-chat itself."""
        return replace(self, swe_chat_repo_id=SWE_CHAT_REPO_ID, swe_chat_revision=revision)

    def for_validation(self) -> Settings:
        """These settings, reading the release the validation samples were drawn from: the
        project's mirror of it where one is configured, else SWE-chat's own."""
        return self if self._mirrors_validation else self.at_release(VALIDATION_REVISION)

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

    repo_id = get("SWE_CHAT_REPO_ID") or SWE_CHAT_REPO_ID
    # The project's mirror holds the April release, so that is what it is read at.
    pinned = SWE_CHAT_REVISION if repo_id == SWE_CHAT_REPO_ID else VALIDATION_REVISION
    return Settings(
        hf_token=get("HF_TOKEN"),
        docent_api_key=get("DOCENT_API_KEY"),
        data_dir=_resolve_data_dir(get("CA_DATA_DIR"), environ, env_file),
        swe_chat_repo_id=repo_id,
        swe_chat_revision=get("SWE_CHAT_REVISION") or pinned,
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


def add_release_option(parser: argparse.ArgumentParser, default: str | None = None) -> None:
    """`--release`, for a command that can read either pinned release."""
    said = default or "the one your .env names, else october"
    parser.add_argument(
        "--release",
        choices=sorted(RELEASES),
        default=default,
        help="which SWE-chat release: october, the study population's, or april, which the"
        f" pilot, the calibration sessions and Transluce's labels are from (default: {said})",
    )


def settings_for(release: str | None) -> Settings:
    """This machine's settings, at the release `--release` names if it names one."""
    settings = load_settings()
    if release is None:
        return settings
    revision = RELEASES[release]
    if revision == VALIDATION_REVISION:
        return settings.for_validation()
    return settings.at_release(revision)
