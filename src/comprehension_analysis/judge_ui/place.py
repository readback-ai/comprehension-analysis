"""Where the judge pages run (docs/judge-ui.md): what they read, who is at a page, how a run
is started and what one may cost.

`Place` is your own machine: the runs in your data folder, the Docent key in your `.env`, a
run sent by this process in the background, and whoever started the page looking at it. An
app that hosts the pages gives `add_judge_routes` a place of its own, which says who is signed
in and starts runs somewhere that can hold a key.

Your own machine may also have Claude Code, signed in. A judge reached through it
(`judge_claude_code`) is asked from here under that login, and Docent is sent nothing. The
oversight map (oversight.py) is made the same way, from this machine's own sessions.

A place may also hold new sessions (pool.py): sessions outside the study's release, which a
run can read like the calibration sessions; and sessions brought in from outside SWE-chat
(own.py): an uploaded log, or what Entire.io saved in a public GitHub repo (github.py).
"""

from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path

import pandas as pd
from fastapi import Request

from comprehension_analysis import judge_claude_code
from comprehension_analysis.config import Settings
from comprehension_analysis.judge_claude_code import Login
from comprehension_analysis.judge_prompts import PROMPTS_DIR, PromptError, version_hash
from comprehension_analysis.judge_runner import (
    CANDIDATES,
    CLAUDE_CODE,
    RUNS_FOLDER,
    Plan,
    run_folder,
)
from comprehension_analysis.judge_scoring import read_table
from comprehension_analysis.judge_ui import pages
from comprehension_analysis.judge_ui.github import GitHub
from comprehension_analysis.judge_ui.local import LocalLogs
from comprehension_analysis.judge_ui.oversight import Maps
from comprehension_analysis.judge_ui.own import OwnSessions
from comprehension_analysis.judge_ui.pool import Pool, readable, run_converter
from comprehension_analysis.judge_ui.runs import Job, Jobs, calibration_ids, calibration_rows
from comprehension_analysis.judge_ui.sample import Sample

DEFAULT_MAX_USD = 50.0
LOGIN_KEPT = 60.0  # seconds an answer from Claude Code on its login is good for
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


@lru_cache(maxsize=8)
def _rows(path: Path, mtime_ns: int) -> pd.DataFrame:
    """A converted session's messages, kept while its file is unchanged (`mtime_ns` is part
    of the key): a run's page and the session's own page read the same ones."""
    return pd.read_parquet(path)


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
    # Whether a judge reached through Claude Code can be run: only where the pages run on
    # the machine of the person whose login it is, which that place has to say.
    claude_code = False
    no_gold = "needs the label export"
    no_runs = "No runs yet. Start one, or make one with run-judge."
    locked = (
        "Of the study's sessions, only the calibration ones can be picked here: every rater has"
        " finished them. The rest come with the hosted version, which knows who has finished"
        " what."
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
    # The same, where a judge is reached through Claude Code.
    sending_direct = (
        "Sending writes each session to a file of the run's own on this machine and has Claude"
        " Code read it to the model, under the login Claude Code has here. Nothing is uploaded"
        " to Docent. What Anthropic keeps of a session, and whether it may train on it, follows"
        " that login: on a Pro, Max or Ultra plan sessions are used for training when the"
        " account's privacy setting allows it, and on a Team or Enterprise plan or an API key"
        " they aren't."
    )
    charged_direct = (
        " For a judge reached through Claude Code it is Claude Code's own figure for the same"
        " tokens at list price: a Claude plan isn't charged by the call."
    )
    interrupted_direct = (
        "This run didn't reach its end: the program running it stopped. What it had read is"
        " below. A judge reached through Claude Code has no collection to go on in: a new run"
        " asks everything again."
    )
    usage_limit = (
        "Claude Code said the login had reached a usage limit, so the calls from there on"
        " failed. Its message says when the limit resets. The readings can be sent again"
        " then, or sooner if usage credits are turned on for the account, which are charged."
    )
    interrupted = (
        "This run didn't reach its end: the program running it stopped. What it had read is"
        " below. Running it again in the same collection goes on from there: Docent returns"
        " what it already answered without a new call."
    )
    out_of_credit = (
        "The model provider refused calls: the key Docent used has run out of credit, or"
        " reached its spending limit. Add credit with the provider, then run these again in the"
        " same collection. What was answered isn't asked or paid for again."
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
        pool: Pool | None = None,
        own: OwnSessions | None = None,
        github: GitHub | None = None,
        local: LocalLogs | None = None,
        claude_code: bool = False,
        maps: Maps | None = None,
        sample: Sample | None = None,
        front: bool = False,
    ) -> None:
        # The study's pages show the calibration sessions beside the raters' labels, so they
        # read the release those were drawn from. The newer one is the pool's.
        self.settings = settings.for_validation()
        self.max_usd = max_usd
        self.jobs = jobs or Jobs()
        self.convert = convert  # converts the calibration sessions; None: not from here
        self.pool = pool  # the new sessions a run can read here; None: there are none
        self.own = own  # the sessions brought in here; None: none are
        self.github = github  # where a public repo's sessions are pulled from; None: nowhere
        self.local = local  # this machine's own Claude Code logs, to find one by; None: not here
        self.claude_code = claude_code  # whether a judge is reached through Claude Code here
        self.maps = maps  # where the oversight map is made and kept; None: not here
        self.sample = sample  # the sample project the pages come with; None: not here
        # Whether the pages open on the list of projects (front.py): on your own machine
        # they do. An app that hosts them for the study leaves it off, and has the runs first.
        self.front = front
        # Held while a run or a map is let in. Whether the other is going is looked at and
        # the start is made as one step, so two forms sent at once can't both get through.
        self.admission = threading.Lock()
        self._token = token or secrets.token_urlsafe(16)
        self._viewer = local_viewer(all_sessions)
        self._login: tuple[float, Login] | None = None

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

    def session_rows(self, session_id: str) -> pd.DataFrame | None:
        """A session's converted messages, for the words a run's page shows beside the
        judge's labels: one of the study's sessions, a new one, or one brought in. None when
        it isn't converted here."""
        folders = [self.messages]
        folders += [kept.messages for kept in (self.pool, self.own) if kept is not None]
        for folder in folders:
            path = folder / f"{session_id}.parquet"
            try:
                # A session is named by a run's own list, but a path is made of it.
                if path.parent.resolve() != folder.resolve() or not path.is_file():
                    continue
                return _rows(path, path.stat().st_mtime_ns)
            except (OSError, ValueError):
                continue  # a file that isn't what the converter writes
        return None

    def refresh(self, name: str | None = None) -> None:
        """Bring the runs under `runs_dir` up to date before they are read: all of them, or
        the one called `name`. Here they are already where they were written."""

    def has_gold(self) -> bool:
        return self.offers_gold and read_table(self.gold_dir, "gold_labels") is not None

    def study_here(self) -> bool:
        """Whether something of the study is on this machine: a Docent key, a calibration
        session converted, or the label export. Where there is none of it, the study's page
        isn't on the bar: it is still at its address."""
        if self.settings.docent_api_key or self.has_gold():
            return True
        return any(not why for why in self.ready_rows().values())

    def ready_rows(self) -> dict[int, str]:
        """Each calibration row, with why it can't be read yet (empty when it can)."""
        return {
            row: readable(self.messages, session_id)
            for row, session_id in calibration_rows().items()
        }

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

    def offers(self, candidate: str) -> bool:
        """Whether a run by this candidate can be started from here."""
        known = CANDIDATES.get(candidate)
        return known is not None and (self.claude_code or known.via != CLAUDE_CODE)

    def claude_login(self, fresh: bool = False) -> Login | None:
        """Whether Claude Code is on this machine and how it is signed in, as it says itself.
        It is asked again after a minute, or at once when `fresh`. None where no judge is
        reached through it."""
        if not self.claude_code:
            return None
        now = time.monotonic()
        if fresh or self._login is None or now - self._login[0] > LOGIN_KEPT:
            self._login = (now, judge_claude_code.login())
        return self._login[1]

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
        login = self.claude_login()
        if login is not None and not login.problem:
            checks.append(
                (
                    "ok",
                    login.words,
                    "A judge reached through Claude Code is asked under this login, and needs"
                    " no Docent key.",
                )
            )
        elif login is not None:
            checks.append(
                (
                    "optional",
                    login.problem,
                    "Only a judge reached through Claude Code needs it.",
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

    def start(
        self, plan: Plan, collection: str, viewer: Viewer, settings: Settings | None = None
    ) -> str:
        """Send `plan`, in the Docent collection `collection` (empty: a new one), and return
        the run's name. `settings` are the ones of the release the plan's sessions are from,
        when that isn't the study's. Here this process sends it, in the background."""
        folder = run_folder(self.settings, plan.candidate, plan.version)
        return self.jobs.start(plan, settings or self.settings, folder, collection or None).name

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
