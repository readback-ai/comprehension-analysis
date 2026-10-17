"""Secrets and data must never be committable; test fixtures must stay committable."""

import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

MUST_BE_IGNORED = [
    ".env",
    "docent.env",
    "data/sessions.parquet",
    "conversations.parquet",
    "notebooks/scratch.parquet",
    ".venv/bin/python",
]
MUST_NOT_BE_IGNORED = [
    ".env.example",
    "tests/fixtures/session.jsonl",
    "src/comprehension_analysis/config.py",
]


def is_ignored(relative_path: str) -> bool:
    result = subprocess.run(
        ["git", "check-ignore", "--quiet", "--no-index", relative_path],
        cwd=REPO_ROOT,
        capture_output=True,
    )
    if result.returncode == 128:
        pytest.skip("not inside a git checkout")
    return result.returncode == 0


@pytest.mark.parametrize("path", MUST_BE_IGNORED)
def test_secrets_and_data_are_ignored(path):
    assert is_ignored(path)


@pytest.mark.parametrize("path", MUST_NOT_BE_IGNORED)
def test_code_examples_and_fixtures_are_not_ignored(path):
    assert not is_ignored(path)
