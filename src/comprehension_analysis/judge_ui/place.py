"""Where the judge pages run (docs/judge-ui.md): what they read, who is at a page, how a run
is started and what one may cost.

`Place` is your own machine: the runs in your data folder, the Docent key in your `.env`, a
run sent by this process in the background, and whoever started the page looking at it. An
app that hosts the pages gives `add_judge_routes` a place of its own, which says who is signed
in and starts runs somewhere that can hold a key.
"""

from __future__ import annotations

import secrets
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from fastapi import Request

from comprehension_analysis.config import Settings
from comprehension_analysis.judge_prompts import PROMPTS_DIR, PromptError, version_hash
from comprehension_analysis.judge_runner import (
    CANDIDATES,
    RUNS_FOLDER,
    Plan,
    RunError,
    load_sessions,
    run_folder,
)
from comprehension_analysis.judge_scoring import read_table
from comprehension_analysis.judge_ui import pages
from comprehension_analysis.judge_ui.runs import Job, Jobs, calibration_ids, calibration_rows

DEFAULT_MAX_USD = 50.0
# Whether a converted session can be read, kept while its file is unchanged: checking reads
# the whole session, and the first page asks about every calibration session.
_READABLE: dict[tuple[str, int, int], str] = {}
HIDDEN_HERE = (
    "The judge's labels on this session aren't shown here: it is outside the calibration"
    " sessions, and a rater who hasn't finished labeling it mustn't see them. Someone who"
    " isn't rating it can start the page with --all-sessions."
)


@dataclass(frozen=True)
class Viewer:
    """The person at a page: which sessions' judge labels they may see, and whether they may
    start a run. On your own machine that is you; a hosted app says who is signed in."""

    sees: Callable[[str], bool]
    may_run: bool = True
    hidden_reason: str = HIDDEN_HERE
    name: str = ""  # who they are, where the app knows: a run they start says so


def local_viewer(all_sessions: bool = False) -> Viewer:
    """Whoever runs the page on their own machine. They see the judge's labels on the
    calibration sessions, which every rater has finished; on other sessions only when they
    say they aren't rating them (`--all-sessions`)."""
    if all_sessions:
        return Viewer(sees=lambda session_id: True)
    calibration = set(calibration_ids())
    return Viewer(sees=lambda session_id: session_id in calibration)


def run_converter(session_ids: Sequence[str]) -> tuple[bool, str]:
    """Convert sessions with the current converter, in a process of its own. Returns whether
    it finished cleanly and what it printed: counts, and a session that failed by its place
    in the list, never an ID."""
    command = [sys.executable, "-m", "comprehension_analysis.converter", *session_ids]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=1800)
    except subprocess.TimeoutExpired:
        return False, "The converter was stopped after 30 minutes."
    said = "\n".join(part.strip() for part in (done.stdout, done.stderr) if part.strip())
    return done.returncode == 0, said[-4000:]


def prompt_versions(candidate: str) -> list[str]:
    """A candidate's complete prompt versions, newest first."""
    folder = PROMPTS_DIR / candidate
    found = []
    for path in folder.iterdir() if folder.is_dir() else []:
        if not path.is_dir():
            continue
        try:
            version_hash(candidate, path.name)
        except PromptError:
            continue
        found.append(path.name)

    def order(name: str) -> tuple[int, str]:
        numbered = name[1:] if name.startswith("v") else ""
        return (int(numbered) if numbered.isdigit() else -1, name)

    return sorted(found, key=order, reverse=True)


def versions_check() -> tuple[str, str, str]:
    """The setup line on the prompt versions written here."""
    listed = "; ".join(
        f"{name}: {', '.join(found)}" for name in CANDIDATES if (found := prompt_versions(name))
    )
    if listed:
        return ("ok", f"Prompt versions here: {listed}.", "")
    return ("missing", "No prompt version is written.", "uv run write-judge-prompts")


class Place:
    """Your own machine, for whoever starts the page there."""

    links: tuple[tuple[str, str], ...] = ()  # other places the pages' bar links to
    offers_gold = True  # reading on the raters' episodes, and the score against them
    shows_collection = True  # the way to a run's Docent collection
    can_check = True  # the page that asks Docent's catalog about the judge's model
    no_gold = "needs the label export"
    no_runs = "No runs yet. Start one, or make one with run-judge."
    locked = (
        "Only the calibration sessions can be picked here: every rater has finished them."
        " Other sessions come with the hosted version, which knows who has finished what."
    )
    sending = (
        "Sending uploads the sessions to a Docent collection in your account and asks the"
        " model through Docent. Your Docent account's own key for the provider pays; without"
        " one, Docent's weekly free allowance does."
    )
    charged = (
        "Cost is tokens at the model's list price. Docent's Usage page and the provider's"
        " billing page have what was charged."
    )
    interrupted = (
        "This run didn't reach its end: the program running it stopped. What it had read is"
        " below. Running it again in the same collection goes on from there: Docent returns"
        " what it already answered without a new call."
    )
    stops = ""  # when a run is stopped before its end, where one is: the cost page says so
    # Which Docent collection the form picks until told otherwise: a new one, or the newest
    # run's, where what was answered before isn't asked or paid for again.
    reuses_collection = False
    collection_note = (
        "In an earlier run's collection, a request Docent has already answered comes back"
        " without a new call, so going on after a stop costs nothing twice."
    )

    def __init__(
        self,
        settings: Settings,
        *,
        all_sessions: bool = False,
        max_usd: float = DEFAULT_MAX_USD,
        token: str | None = None,
        jobs: Jobs | None = None,
        convert: Callable[[Sequence[str]], tuple[bool, str]] | None = run_converter,
    ) -> None:
        self.settings = settings
        self.max_usd = max_usd
        self.jobs = jobs or Jobs()
        self.convert = convert  # converts the calibration sessions; None: not from here
        self._token = token or secrets.token_urlsafe(16)
        self._viewer = local_viewer(all_sessions)

    # What the pages read

    @property
    def runs_dir(self) -> Path:
        """The folder of runs, a folder each."""
        return self.settings.data_dir / RUNS_FOLDER

    @property
    def messages(self) -> Path:
        """The converted sessions."""
        return self.settings.intermediate_dir / "messages"

    @property
    def gold_dir(self) -> Path:
        """The label export, when it is here."""
        return self.settings.data_dir / "labels" / "export"

    def refresh(self, name: str | None = None) -> None:
        """Bring the runs under `runs_dir` up to date before they are read: all of them, or
        the one called `name`. Here they are already where they were written."""

    def has_gold(self) -> bool:
        return self.offers_gold and read_table(self.gold_dir, "gold_labels") is not None

    def ready_rows(self) -> dict[int, str]:
        """Each calibration row, with why it can't be read yet (empty when it can)."""
        found = {}
        for row, session_id in calibration_rows().items():
            path = self.messages / f"{session_id}.parquet"
            if not path.exists():
                found[row] = "not converted yet"
                continue
            about = path.stat()
            key = (str(path), about.st_mtime_ns, about.st_size)
            if key not in _READABLE:
                try:
                    load_sessions(self.messages, [session_id])
                    _READABLE[key] = ""
                except RunError as error:
                    old = "convert it again" in str(error)
                    _READABLE[key] = "converted by an older converter" if old else "can't be read"
            found[row] = _READABLE[key]
        return found

    def when(self, moment: datetime | None) -> str:
        """A time as the pages write it: here, by this machine's clock."""
        return pages.when(moment)

    # Who is at a page

    def viewer(self, request: Request) -> Viewer:
        return self._viewer

    def token(self, request: Request) -> str:
        """What this viewer's forms carry, so another site open in the same browser can't
        start a run."""
        return self._token

    # What a run needs, and what one may cost

    def setup(self) -> dict:
        """What a run needs and whether it is here: `checks` of (state, text, how to fix it),
        with state ok, missing or optional; and whether the sessions can be converted from
        the page."""
        settings = self.settings
        checks = []
        if settings.docent_api_key:
            checks.append(("ok", "A Docent key is in your .env.", ""))
        else:
            where = settings.env_file or "the .env file in the folder that holds your worktrees"
            checks.append(
                (
                    "missing",
                    "No Docent key.",
                    f"Add a line DOCENT_API_KEY=... to {where}, then start this page again."
                    " Docent makes a key under Settings, API Keys.",
                )
            )
        rows = self.ready_rows()
        ready = sum(1 for why in rows.values() if not why)
        if rows and ready == len(rows):
            checks.append(
                ("ok", f"The {len(rows)} calibration sessions are converted and current.", "")
            )
        else:
            checks.append(
                (
                    "missing",
                    f"{ready} of {len(rows)} calibration sessions are converted by the current"
                    " converter.",
                    "The button below converts them. It downloads what it needs with the"
                    " Hugging Face token in your .env.",
                )
            )
        checks.append(versions_check())
        if self.has_gold():
            checks.append(
                ("ok", "The label export is here: a run can be scored against the raters.", "")
            )
        else:
            checks.append(
                (
                    "optional",
                    "No label export on this machine.",
                    "A run can still be made on the judge's own episodes. Scoring it, and"
                    " reading on the raters' episodes, need the export, which holds every"
                    " rater's labels: the PI makes it (uv run export-labels).",
                )
            )
        can_convert = self.convert is not None and bool(rows) and ready < len(rows)
        return {"checks": checks, "can_convert": can_convert}

    def refusal(self, input_usd: float, expected_usd: float, exact: bool = True) -> str:
        """Why a run of this cost can't be sent from here now; empty when it can.
        `input_usd` is its input at list price, `expected_usd` that plus answers as long as
        on earlier runs, and `exact` whether the tokens were counted with the tokenizer."""
        if input_usd <= self.max_usd:
            return ""
        return (
            f"This run's input alone is {pages.usd(input_usd)} at list price, over this page's"
            f" limit of {pages.usd(self.max_usd)}. Pick fewer sessions, or start the page with"
            " a higher --max-usd."
        )

    # Runs

    def start(self, plan: Plan, collection: str, viewer: Viewer) -> str:
        """Send `plan`, in the Docent collection `collection` (empty: a new one), and return
        the run's name. Here this process sends it, in the background."""
        folder = run_folder(self.settings, plan.candidate, plan.version)
        return self.jobs.start(plan, self.settings, folder, collection or None).name

    def job(self, name: str) -> Job | None:
        """What is known of the run called `name` beyond its folder: whether it is going,
        what it has said, and why it stopped."""
        return self.jobs.of(name)

    def current(self) -> Job | None:
        """The run in progress, if there is one: runs go one at a time."""
        return self.jobs.current

    def started_by(self, name: str) -> str:
        """Who started the run called `name`, where that is recorded."""
        return ""

    def files(self, name: str) -> str:
        """Where the run's files are, in a sentence, for whoever wants them."""
        return f"The run's files are in {self.runs_dir / name}."
