"""Smoke test: read the pinned SWE-chat release and check the Docent connection.

Run it with `make smoke` (or `uv run smoke-test`). It prints counts only: no secrets, user
or repository names, or session identifiers.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path
from typing import TextIO

from comprehension_analysis.config import (
    SWE_CHAT_REPO_ID,
    SWE_CHAT_REVISION,
    Settings,
    load_settings,
)
from comprehension_analysis.docent_check import DocentStatus, check_docent
from comprehension_analysis.swe_chat import (
    count_labelled_claude_code,
    fetch_sessions_parquet,
    read_agent_labels,
)

HF_HINT = (
    "Check that HF_TOKEN is set in your .env and that you have accepted the dataset's terms at "
    f"https://huggingface.co/datasets/{SWE_CHAT_REPO_ID}"
)


def run(
    settings: Settings,
    out: TextIO = sys.stdout,
    fetch: Callable[[Settings], Path] = fetch_sessions_parquet,
    docent_check: Callable[[Settings], DocentStatus] = check_docent,
) -> int:
    """Run both checks and print the results. Returns the process exit code."""

    def say(line: str = "") -> None:
        print(settings.redact(line), file=out)

    passed = True
    say(f"Settings: {settings.env_file or 'no .env file found'}")
    say(f"Data folder: {settings.data_dir}")
    say()

    say(f"SWE-chat: {settings.swe_chat_repo_id} @ {settings.swe_chat_revision[:8]}")
    if not settings.is_pinned_release:
        say(
            f"  Note: this is not the pinned release ({SWE_CHAT_REPO_ID} @ "
            f"{SWE_CHAT_REVISION[:8]}). Report counts against the pinned release only."
        )
    try:
        agent_labels = read_agent_labels(fetch(settings))
    except Exception as exc:
        passed = False
        say(f"  FAILED: {type(exc).__name__}: {exc}")
        say(f"  {HF_HINT}")
    else:
        say(
            f"  OK: {len(agent_labels):,} sessions, "
            f"{count_labelled_claude_code(agent_labels):,} labelled Claude Code"
        )

    status = docent_check(settings)
    say(f"Docent: {'OK' if status.ok else 'FAILED'}: {status.detail}")
    passed = passed and status.ok

    say()
    say("Smoke test passed." if passed else "Smoke test failed.")
    return 0 if passed else 1


def main() -> None:
    sys.exit(run(load_settings()))


if __name__ == "__main__":
    main()
