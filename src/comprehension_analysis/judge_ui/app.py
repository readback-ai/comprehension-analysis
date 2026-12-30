"""The judge pages' web app (FastAPI). Run it with `uv run judge-ui`.

On your own machine the pages are three steps (front.py): upload sessions, analyze, read
the map.

- `/`: the question, the three steps, and the button that starts on the first; and the
  projects someone has brought this far already;
- `/upload`: the first step. The sessions Claude Code saved on this machine, a project at a
  time: a git repository each, with every folder its sessions ran in (local.py). Choosing
  one leads to its page. `POST /sessions/upload` takes a log from another machine and sends
  it to the project its session ran in, or makes a project of it;
- `/projects/<key>`: a project's page. Where there is no map yet it is the second step, the
  form that makes one: `POST .../analyze` starts it with the model picked, and
  `POST .../stop` stops it. Then it is the third, its oversight map: the scorecard, with
  `/queue` and `/reader` beside it and `/sessions` for the list of its sessions.
  `POST .../read` opens a session, and `POST .../judge` gives the ticked ones to a judge.
  For a project of uploaded sessions, `POST .../code` says where its code is (one of this
  machine's projects, or a folder), and `POST .../uncode` takes that back;
- `/demo`: the same, for the sample project (sample.py);
- `/research/sample`: research decisions, a trial: how a made-up research project the app
  comes with was directed and carried out, and with `?set=`, the list behind one of the
  page's numbers (research.py);
- `/outside`: sessions other people made public: a newer SWE-chat release's (pool.py), and
  what Entire.io saved in a public GitHub repo (github.py);
- `/sessions`: the list of the sessions brought in (own.py);
- `/results`: every oversight map and judge run;
- `/study`: what a run on the study's own sessions needs, and whether it is here.

What they lead to is the same wherever the pages run:

- `/new` and `/cost`: the form for a run, then what it would send and cost. Nothing is sent
  by either;
- `POST /runs`: send it, in the background. `/runs/<name>` shows a run while it goes and
  after: what it cost, what the judge said for each session beside the words it said it
  about, and its score against the raters when the label export is here;
- `/runs/<name>/sessions/<n>`: the run's nth session in full, each of the judge's labels
  under the message it is on (said.py);
- `/check`: what Docent's catalog says about the judge's model;
- `/maps`: the oversight map (oversight.py), the PI's prototype of how much of a project's
  code its own sessions show somebody looked at. `POST /maps/check` says what a map would
  read, `POST /maps` starts the prototype, `/maps/<name>` shows it while it goes and after,
  and `/maps/<name>/scorecard`, `/queue` and `/reader` are the three pages it wrote;
- `POST /convert`: convert the calibration sessions with the current converter;
- `POST /sessions/draw` and `POST /sessions/add` put a newer release's sessions on their
  list; `POST /sessions/upload` takes a log as a file, `POST /sessions/github` looks at a
  public repo and `POST /sessions/github/pull` fetches what Entire.io saved there.
  `/sessions/new/<n>` and `/sessions/own/<n>` show a listed session in full.

`uv run judge-ui` listens on 127.0.0.1 only. Your own sessions need no Docent key and no
Hugging Face token: a judge is asked through Claude Code, under the login it has here.
`add_judge_routes` puts the pages in another app, in a place of that app's own (place.py):
it says who is at a page, and the judge's labels on a session are shown only to someone who
may see them (docs/judge-ui.md). There, unless the place says otherwise, they are the study's
pages: `/` has what a run needs and the runs so far, and `/sessions` every way to add a
session.
"""

from __future__ import annotations

import argparse
import contextlib
import re
import secrets
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode

import pandas as pd
from fastapi import APIRouter, FastAPI, HTTPException, Query, Request
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
)
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from comprehension_analysis.config import SWE_CHAT_REVISION, Settings, load_settings
from comprehension_analysis.judge_claude_code import PLAN, SIGNED_IN, Login
from comprehension_analysis.judge_prompts import PromptError, version_hash
from comprehension_analysis.judge_readings import READINGS
from comprehension_analysis.judge_runner import (
    CANDIDATES,
    CLAUDE_CODE,
    Candidate,
    DocentBackend,
    Plan,
    RunError,
    Sizes,
    _brief,
    plan_run,
)
from comprehension_analysis.judge_scoring import (
    Gold,
    JudgeRun,
    ScoringError,
    read_table,
    report,
    score,
)
from comprehension_analysis.judge_ui import front, gaps, oversight, pages, research
from comprehension_analysis.judge_ui.github import MOST_CHECKPOINTS, GitHub, Repo, ulid_time
from comprehension_analysis.judge_ui.local import (
    MOST_LISTED,
    UPLOADS,
    WORKTREES,
    Found,
    Group,
    LocalError,
    LocalLogs,
    plain,
)
from comprehension_analysis.judge_ui.oversight import (
    Look,
    Made,
    MapError,
    MapJob,
    Maps,
    Wanted,
)
from comprehension_analysis.judge_ui.own import (
    FAILED,
    GITHUB,
    KEPT_HERE,
    MOST_BYTES,
    MOST_FILES,
    MOST_IDS,
    NO_ID,
    NOT_A_LOG,
    TOO_LARGE,
    TOO_MANY_IDS,
    UPLOADED,
    Brought,
    Log,
    OwnEntry,
    OwnError,
    OwnSessions,
    clean_name,
)
from comprehension_analysis.judge_ui.place import DEFAULT_MAX_USD, Place, Viewer, prompt_versions
from comprehension_analysis.judge_ui.pool import (
    A_STUDY_SESSION_AGAIN,
    DRAWN,
    IN_THE_STUDY,
    MOST_DRAWN,
    MOST_NAMED,
    MOST_TAKEN,
    NEEDS_CONVERTING,
    NEW_RELEASE,
    PROJECT,
    Added,
    Entry,
    NoSuchProject,
    Pool,
    PoolError,
    _bare,
    run_converter,
)
from comprehension_analysis.judge_ui.runs import (
    CUT_SHORT,
    INTERRUPTED,
    RUN_NAME,
    RUNNING,
    STATE_WORDS,
    Job,
    Jobs,
    Run,
    _time,
    calibration_ids,
    calibration_rows,
    list_runs,
    session_names,
    tool_rows,
    typical_output,
)
from comprehension_analysis.judge_ui.said import (
    READING_WORDS,
    Judged,
    Words,
    capital,
    key,
    message_anchor,
    ref_words,
    section,
)
from comprehension_analysis.judge_ui.sample import (
    FINISHED,
    NO_GIT,
    Sample,
    SampleError,
)
from comprehension_analysis.rater_tool.pages import message_part, session_summary
from comprehension_analysis.rater_tool.rating_queue import CALIBRATION

DOCENT_DASHBOARD = "https://docent.transluce.org/dashboard"
# The runner's line that says where a run's collection is, in a job's progress.
COLLECTION_LINE = re.compile(r"Docent collection (\S+):")
EPISODE_WORDS = {"own": "the judge's own", "gold": "the raters'"}
# What a run's page leaves out for someone who may not see every session's labels: which
# readings had something to ask says what the judge found.
DETAILS_HIDDEN = (
    "Not shown: which readings were sent says what the judge found, on a session whose"
    " labels are hidden from you here."
)
NOTHING_TICKED = "No session was ticked on the list. Tick the ones to read here."
OUT_OF_CREDIT = "insufficient credits"  # in a call's error, as Docent passes the provider's on
ROUTER = "openrouter/"  # how Docent's catalog names a model it reaches through OpenRouter
KEPT_NOTE = (
    "They are kept on this machine, so no run can read them yet. To run a judge on them, tick"
    " them on the list below and choose They may be sent."
)
# The same, where a judge can be reached through Claude Code.
KEPT_NOTE_DIRECT = (
    "They are kept on this machine. A judge reached through Claude Code can read them as they"
    " are: it asks Anthropic under the login Claude Code has here, and Docent is sent nothing."
    " For any other judge, tick them on the list below and choose They may be sent."
)
# The same, on the front's pages: the list is on another page, and says the rest.
KEPT_NOTE_FRONT = (
    "They are kept on this machine. A judge reached through Claude Code reads them as they"
    " are: it asks Anthropic under the login Claude Code has here, and Docent is sent nothing."
)
ONLY_DIRECT = "only a judge reached through Claude Code can read it"
NOT_MINE = (
    "tick that these sessions may be sent to Anthropic under the login Claude Code has on this"
    " machine"
)
DIRECT_NOTE = (
    "This judge was asked through Claude Code, under the login Claude Code has on this"
    " machine. The sessions this run read went to Anthropic, and Docent was sent nothing. The"
    " cost is Claude Code's own figure for the tokens at list price."
)
DIRECT_ON_A_PLAN = " A Claude plan isn't charged by the call: the run drew on the plan's usage."
DIRECT_BILLED = " The login was a key's, so each call was billed to that key's account."
# What Claude Code says when a login's usage, or its spending limit, has run out.
USAGE_LIMIT = re.compile(r"(?i)\bhit your\b.*\blimit\b|\b(?:usage|spend) limit\b")
ROUTED = (
    "This judge's model is reached through OpenRouter, which picks who serves each call. The"
    " sessions this run read went to OpenRouter and to each provider named above, as well as"
    " to Docent."
)
NEW_NOTE = (
    "New sessions are outside the study's release, so no rater is asked to label them. A run"
    " reads calibration sessions or new sessions, not both."
)
IN_THE_QUEUE = "in the rating queue now"
OWN_NOTE = (
    "Sessions you brought in yourself. A run reads them on their own, and only the ones"
    " marked, on the Add sessions page, as ones that may be sent."
)
OWN_NOTE_DIRECT = (
    " A judge reached through Claude Code can also read one kept on this machine: it asks"
    " Anthropic under Claude Code's own login, and Docent is sent nothing."
)
COLLECTION_NOTE_DIRECT = " A judge reached through Claude Code has no collection."
TOKEN_HEADER = "x-judge-token"  # what an upload carries in place of a form's token field
# A map's pages are the prototype's, and show its sessions' text with scripts of their own. So
# they are boxed in: a page of theirs runs as a site of its own (`sandbox`), which can't reach
# these pages or the token their forms carry, and it can load nothing but its own files and
# send nothing anywhere. Its address holds a key only these pages know (oversight.py).
MAP_POLICY = (
    "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline' {origin};"
    " style-src 'unsafe-inline'; img-src data:; font-src data:; base-uri 'none';"
    " form-action 'none'; frame-ancestors {origin}"
)
MAP_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}
MAP_ON_A_PLAN = (
    "On a Claude plan, this counts against your plan's usage (see /usage in Claude Code)."
    " You're charged only if usage credits are on and you go over your plan's limit."
)
MAP_BILLED = "This login is billed per token, so each call is charged to its account."
# A project's own page, where its map is made with one button.
SCRATCH_ABOUT = "Sessions that ran in folders that aren't git repositories"
MOST_CHOICES = 12  # projects the first step lists at a time: the ones worked in latest
PREVIEWED = 3  # of each, the sessions whose first words are shown
WHAT_A_MAP_IS = (
    "The analysis reads this project's code and its {sessions}, then labels each part of the"
    " code: checked by you, checked by AI only, or unchecked. This takes a few minutes for a"
    " small project."
)
# Where a project's sessions go, under its Analyze button and where its sessions are labeled.
SENDS = (
    "{what} runs through Claude Code on this computer, so {text} is sent to Anthropic under"
    " your Claude Code login. {login}"
)
YOUR_TEXT, SAMPLE_TEXT = "your session text", "the sample's made-up session text"
READS = (
    "It reads the code on the main branch, every session listed under Sessions, and any Codex"
    " threads for this project on this computer."
)
READS_SAMPLE = "It reads the sample project's code and sessions, which are all made up."
KEPT = (
    "Results are saved on this computer. Stopping loses nothing, and re-running only analyzes"
    " what changed."
)
# What the page of outside data says where a source isn't there, and of Docent's datasets.
NO_POOL = (
    "No release is named to take them from: the pages were started with an empty --new-release."
)
NO_GITHUB = "Repos aren't asked from these pages: they were started with --no-github."
DOCENT_WORDS = (
    "Docent, by Transluce, hosts collections of agent transcripts, and some of them are public.",
    "Loading one into these pages isn't built yet. What this project reads from Docent today"
    " is Transluce's own analysis of SWE-chat (uv run export-transluce): their published"
    " labels for its sessions, not the sessions.",
    "Which collections to offer here is still to be decided.",
)
# Why a session file wasn't added, as a sentence on a project's pages. The list of sessions
# brought in gives the same reasons in its own words.
WHY_NOT = {
    NOT_A_LOG: "It isn't a Claude Code session file (.jsonl).",
    TOO_LARGE: f"It's larger than {MOST_BYTES // (1024 * 1024)} MB.",
    FAILED: "It couldn't be converted.",
    NO_ID: "It has no session ID, so it can't be checked against the study's sessions.",
    TOO_MANY_IDS: f"It has more than {MOST_IDS} session IDs, so it isn't a single session.",
    IN_THE_STUDY: "It's one of the study's sessions, which a rater may still need to label.",
    A_STUDY_SESSION_AGAIN: (
        "It has the same content as one of the study's sessions, which a rater may still need"
        " to label."
    ),
}


def why_not(outcome: str) -> str:
    """Why a log was left out, as a sentence: `outcome` as the list of sessions words it."""
    reason = outcome.removeprefix("left out, ")
    return WHY_NOT.get(reason) or capital(reason).rstrip(".") + "."


A_MAP_IS_BEING_MADE = (
    "an analysis is running, and it uses Claude Code too. Wait for it to finish, or stop it"
    " on its page"
)


# What a form asks for


@dataclass(frozen=True)
class Asked:
    """A run as the form names it."""

    candidate: Candidate
    version: str
    rows: tuple[int, ...]  # calibration sessions, by their rows in the rater tool
    new: tuple[int, ...]  # or new sessions, by their numbers on the list
    own: tuple[int, ...]  # or sessions brought in, by their numbers on theirs
    episodes: str
    readings: tuple[str, ...]  # empty: all of them
    collection: str  # empty: a new one
    # Ticked where a run through Claude Code is sent: its sessions may go to Anthropic under
    # the login Claude Code has here. It isn't one of the choices, so it is asked each time.
    mine: bool = False

    @property
    def judge(self) -> str:
        return f"{self.candidate.name}/{self.version}"

    @property
    def direct(self) -> bool:
        """Whether the judge is asked from this machine, with nothing sent to Docent."""
        return self.candidate.via == CLAUDE_CODE

    def fields(self) -> list[tuple[str, str]]:
        """The same choices as a form's fields, to send again or to fill the form with."""
        return [
            ("judge", self.judge),
            *(("row", str(row)) for row in self.rows),
            *(("new", str(number)) for number in self.new),
            *(("own", str(number)) for number in self.own),
            ("episodes", self.episodes),
            *(("reading", name) for name in self.readings),
            ("collection", self.collection),
        ]


def _asked(
    params: Mapping[str, Sequence[str]],
    collections: Sequence[str],
    listed: Collection[int] = (),
    brought: Collection[int] = (),
) -> Asked:
    """Read a form. `listed` are the new sessions that can be picked, by number, and
    `brought` the sessions brought in. An error says what to change, in the page's words."""

    def one(name: str) -> str:
        values = params.get(name) or [""]
        return str(values[0]).strip()

    def picked(name: str) -> tuple[int, ...]:
        return tuple(sorted({int(value) for value in params.get(name) or []}))

    candidate_name, _, version = one("judge").partition("/")
    if candidate_name not in CANDIDATES or version not in prompt_versions(candidate_name):
        raise RunError("pick a judge and a prompt version from the list")
    try:
        rows, new, own = picked("row"), picked("new"), picked("own")
    except ValueError:
        rows = new = own = ()
    known = set(rows) <= set(calibration_rows()) and set(new) <= set(listed)
    if not known or not set(own) <= set(brought):
        rows = new = own = ()
    if not rows and not new and not own:
        raise RunError("pick at least one session")
    if rows and new:
        raise RunError(
            "pick calibration sessions or new sessions, not both: a run reads one release"
        )
    if own and (rows or new):
        raise RunError("pick sessions you brought in on their own: a run reads one kind")
    episodes = one("episodes")
    if episodes not in EPISODE_WORDS:
        raise RunError("say where the episodes come from: the judge's own, or the raters'")
    if new and episodes != "own":
        raise RunError("no rater has labeled new sessions: read them on the judge's own episodes")
    if own and episodes != "own":
        raise RunError(
            "no rater has labeled sessions you brought in: read them on the judge's own episodes"
        )
    readings = tuple(name for name in READINGS if name in set(params.get("reading") or []))
    if len(readings) == len(READINGS):
        readings = ()
    collection = one("collection")
    if collection and collection not in collections:
        raise RunError("pick a new collection, or one of an earlier run's")
    return Asked(
        CANDIDATES[candidate_name],
        version,
        rows,
        new,
        own,
        episodes,
        readings,
        collection,
        mine=one("mine") == "on",
    )


def _sessions_words(
    session_ids: Sequence[str],
    new: Mapping[str, int] | None = None,
    own: Mapping[str, str] | None = None,
) -> str:
    """A run's sessions in a few words: by calibration row, by number on the list of new
    sessions (`new`), and by name on the list of sessions brought in (`own`)."""
    queue = tool_rows()
    rows = {session_id: row for session_id, (row, joint) in queue.items() if joint}
    new, own = new or {}, own or {}
    inside = sorted(rows[session_id] for session_id in session_ids if session_id in rows)
    added = sorted(new[s] for s in session_ids if s in new and s not in queue)
    brought: dict[str, list[int]] = {}
    for session_id in session_ids:
        if session_id in own and session_id not in queue and session_id not in new:
            source, _, number = own[session_id].rpartition(" session ")
            brought.setdefault(source, []).append(int(number))
    outside = len(session_ids) - len(inside) - len(added) - sum(map(len, brought.values()))
    if not outside and not added and not brought and inside and len(inside) == len(rows):
        return f"the {len(rows)} calibration sessions"
    parts = []
    if inside:
        listed = ", ".join(str(row) for row in inside)
        parts.append(f"calibration row{'s' if len(inside) > 1 else ''} {listed}")
    if added:
        listed = ", ".join(str(number) for number in added)
        parts.append(f"new session{'s' if len(added) > 1 else ''} {listed}")
    for source, found in brought.items():
        listed = ", ".join(str(number) for number in sorted(found))
        source = source if source == "GitHub" else source.lower()  # a name keeps its capital
        parts.append(f"{source} session{'s' if len(found) > 1 else ''} {listed}")
    if outside:
        parts.append(f"{outside} session{'s' if outside > 1 else ''} outside calibration")
    return " and ".join(parts) or "no sessions"


def _named(candidate: object) -> str:
    """A candidate's name as a page writes it: with what it is here for, when it isn't one
    of the spec's candidates for the judge."""
    known = CANDIDATES.get(str(candidate))
    return f"{candidate} ({known.note})" if known and known.note else str(candidate)


def _new_words(entry: Entry | OwnEntry) -> str:
    """A new session, or one brought in, as the form lists it: by name, with its size."""
    size = f"{entry.messages:,} messages"
    if entry.tokens:
        size += f", {entry.tokens:,} tokens"
    name = entry.name if isinstance(entry, OwnEntry) else f"New session {entry.number}"
    return f"{name}: {size}"


def score_report(run: Run, place: Place) -> tuple[str, str]:
    """The run's score against the label export, as `score-judge` reports it, or why there is
    none: one of the two is empty."""

    def rows_of(session_id: str) -> pd.DataFrame | None:
        path = place.messages / f"{session_id}.parquet"
        return pd.read_parquet(path) if path.exists() else None

    if read_table(place.gold_dir, "gold_labels") is None:
        return "", (
            "There is no label export on this machine, so the run can't be scored here. The PI"
            " makes the export (uv run export-labels): it holds every rater's labels."
        )
    try:
        gold = Gold.read(place.gold_dir)
        calibration = set(calibration_ids())
        result = score(
            gold,
            JudgeRun.read_from(run.folder),
            rows_of,
            samples={CALIBRATION} if set(run.session_ids) <= calibration else None,
            own_episodes=run.about.get("episodes") == "own",
        )
    except ScoringError as error:
        return "", str(error)
    except Exception as error:  # a run cut short can hold tables the scorer can't read
        return "", f"this run couldn't be scored: {_brief(error) or type(error).__name__}"
    return report(result), ""


def likely_output(sizes: Sizes, candidate: Candidate, typical: float | None) -> float | None:
    """What a run's answers would cost if each were as long as on the candidate's earlier
    runs (`typical` tokens a call), or None when there are none to go by."""
    if not typical:
        return None
    return len(sizes.calls) * typical * candidate.output_usd / 1_000_000


# The routes


@dataclass(frozen=True)
class Shown:
    """The project a page is about: one of this machine's, or the sample the pages come
    with."""

    address: str  # among these pages
    name: str
    logs: LocalLogs  # the projects folder its sessions are in
    folders: tuple[str, ...]  # the folders there that are its
    count: int  # how many sessions it has
    changed: datetime | None  # when it was last worked in
    path: str = ""  # where it is, with the home folder as ~
    checkout: str = ""  # a folder of it to read its code from; empty when there is none
    key: str = ""  # its key among this machine's projects; empty for the sample
    sample: Sample | None = None
    group: Group | None = None

    @property
    def scratch(self) -> bool:
        """Whether it is what ran in no repository: sessions, and no code to lay them over."""
        return self.group is not None and self.group.scratch

    @property
    def uploaded(self) -> bool:
        """Whether it is uploaded sessions alone, whose project's code isn't on this machine
        as far as anyone has said."""
        return self.group is not None and self.group.uploaded


def add_judge_routes(app: FastAPI, place: Place, *, prefix: str = "") -> None:
    """Add the judge pages to `app` under `prefix`, in `place`: where they read runs and
    sessions, who is at a page, and how a run is started (place.py)."""
    settings = place.settings
    site = pages.Site(
        prefix,
        tuple(place.links),
        new_sessions=place.pool is not None or place.own is not None,
        maps=place.maps is not None,
        front=place.front,
        sample=place.front and place.sample is not None,
        local=place.front and place.local is not None,
        outside=place.front and (place.pool is not None or place.own is not None),
        study=place.front and place.study_here(),
    )
    router = APIRouter(prefix=prefix)

    def runs() -> list[Run]:
        place.refresh()
        return list_runs(place.runs_dir)

    def numbers() -> dict[str, int]:
        """Each new session's number on the list."""
        return place.pool.numbers() if place.pool is not None else {}

    def own_names() -> dict[str, str]:
        """Each session brought in, by its name on its list."""
        return place.own.names() if place.own is not None else {}

    def own_title() -> str:
        """What the pages call the list of sessions brought in: by the ways there are here."""
        return pages.OWN_TITLE if place.github is None else pages.OWN_TITLE_WITH_GITHUB

    def named(session_ids: Sequence[str]) -> dict[str, str]:
        """What the pages call each of the sessions."""
        return session_names(session_ids, numbers(), own_names())

    def words(session_ids: Sequence[str]) -> str:
        """The sessions in a few words."""
        return _sessions_words(session_ids, numbers(), own_names())

    def at(request: Request) -> Viewer:
        """Who is at the page. The judge's labels on a new session, or on one brought in,
        are open to anyone at the pages, since no rater is asked to label it: unless the
        rating queue has come to list it, when it is a queue session like any other."""
        viewer = place.viewer(request)
        if place.pool is None and place.own is None:
            return viewer

        def sees(session_id: str) -> bool:
            if viewer.sees(session_id):
                return True
            if session_id in numbers() and session_id not in tool_rows():
                return True
            return place.own is not None and place.own.open_to_all(session_id)

        return replace(viewer, sees=sees)

    def whole(collection: str, viewer: Viewer, runs: Sequence[Run]) -> bool:
        """Whether the viewer may see the judge's labels on every session known to be in a
        Docent collection: those of every run made in it. Docent shows every answer a
        collection holds, so the way to one goes with the labels on all of them."""
        return all(
            viewer.sees(session_id)
            for run in runs
            if str(run.about.get("collection_id") or "") == collection
            for session_id in run.session_ids
        )

    def collections(runs: Sequence[Run], viewer: Viewer) -> dict[str, str]:
        """Earlier runs' Docent collections that the viewer may see whole, each with words
        for the newest run in it."""
        found: dict[str, str] = {}
        for run in runs:
            collection = str(run.about.get("collection_id") or "")
            if collection and collection not in found and whole(collection, viewer, runs):
                found[collection] = (
                    f"The collection of the {place.when(run.started)} run"
                    f" ({run.about.get('candidate')} {run.about.get('prompt_version')},"
                    f" {words(run.session_ids)})"
                )
        return found

    def row_of(run: Run) -> dict:
        job = place.job(run.name)
        state = run.state(running=bool(job and job.running))
        totals = run.totals()
        failed, not_sent = (0, 0) if state == RUNNING else run.unread()
        counts = ((failed, "failed"), (not_sent, "not sent"))
        missing = ", ".join(f"{count:,} {what}" for count, what in counts if count)
        return {
            "name": run.name,
            "started": place.when(run.started),
            "judge": f"{run.about.get('candidate')}, prompts {run.about.get('prompt_version')}",
            "sessions": capital(words(run.session_ids)),
            "episodes": EPISODE_WORDS.get(str(run.about.get("episodes")), ""),
            "calls": int(totals["calls"]),
            "read": int(totals["read"]),
            "planned": run.planned,
            "cost_usd": totals["cost_usd"],
            "state": state,
            "state_words": STATE_WORDS[state],
            # Of the readings the run was to make, a reading of one session counting as one.
            "state_more": f"Of its {run.planned:,} readings: {missing}" if missing else "",
        }

    def need_runner(viewer: Viewer) -> None:
        if not viewer.may_run:
            raise HTTPException(403, "Starting a run isn't open to you here.")

    def choices(params: Mapping[str, Sequence[str]], runs: Sequence[Run], viewer: Viewer) -> dict:
        """What the form offers, and what is picked: `params` when it names anything, the
        usual run otherwise."""
        judges = [
            (f"{name}/{version}", f"{_named(name)}, prompts {version}")
            for name in CANDIDATES
            if place.offers(name)
            for version in prompt_versions(name)
        ]
        rows = place.ready_rows()
        gold = place.has_gold()
        known = collections(runs, viewer)
        usual = next(iter(known), "") if place.reuses_collection else ""
        new = None
        if place.pool is not None:
            ready, queued = place.pool.ready(), tool_rows()
            new = [
                (
                    entry.number,
                    _new_words(entry),
                    ready.get(entry.number) or (IN_THE_QUEUE if entry.session_id in queued else ""),
                )
                for entry in place.pool.entries()
            ]
        own = None
        if place.own is not None:
            ready = place.own.ready()
            # One kept on this machine can still be ticked where a judge reached through
            # Claude Code could read it: the form doesn't know yet which judge is picked.
            direct = place.own.ready(direct=True) if place.claude_code else ready
            own = []
            for entry in place.own.entries():
                why = ready.get(entry.number, "")
                open_ = bool(why) and not direct.get(entry.number, "")
                note = f"{why}: {ONLY_DIRECT}" if open_ else ""
                own.append((entry.number, _new_words(entry), "" if open_ else why, note))
        # Nothing is ticked until the person ticks it: a run costs money, and which sessions it
        # reads is theirs to say.
        picked_own = {int(number) for number in params.get("own") or [] if str(number).isdigit()}
        picked_new = {int(number) for number in params.get("new") or [] if str(number).isdigit()}
        picked_rows = {int(row) for row in params.get("row") or [] if str(row).isdigit()}
        picked_readings = set(params.get("reading") or []) & set(READINGS)
        episodes = (params.get("episodes") or ["own"])[0]
        return {
            "judges": judges,
            "rows": [(row, f"Row {row} (calibration)", why) for row, why in rows.items()],
            "new": new,
            "new_note": NEW_NOTE,
            "own": own,
            "own_title": own_title(),
            "own_note": OWN_NOTE + (OWN_NOTE_DIRECT if place.claude_code else ""),
            "episodes": [
                ("own", "The judge's own", ""),
                ("gold", "The raters' agreed ones", "" if gold else place.no_gold),
            ],
            "readings": [(name, READING_WORDS.get(name, name)) for name in READINGS],
            "collections": [("", "A new collection"), *known.items()],
            "collection_note": place.collection_note
            + (COLLECTION_NOTE_DIRECT if place.claude_code else ""),
            "locked": place.locked,
            "picked": {
                "judge": (params.get("judge") or [judges[0][0] if judges else ""])[0],
                "rows": picked_rows,
                "new": picked_new,
                "own": picked_own,
                "episodes": episodes if episodes == "own" or gold else "own",
                "readings": picked_readings or set(READINGS),
                "collection": (params.get("collection") or [usual])[0],
            },
        }

    def listed() -> dict[int, str]:
        """The new sessions that can be picked, by number."""
        if place.pool is None:
            return {}
        return {entry.number: entry.session_id for entry in place.pool.entries()}

    def brought() -> dict[int, OwnEntry]:
        """The sessions brought in that can be picked, by number."""
        if place.own is None:
            return {}
        return {entry.number: entry for entry in place.own.entries()}

    def planned(asked: Asked) -> tuple[Plan, Settings]:
        """The run a form asks for, loaded, and the settings of the release its sessions are
        from: the study's, the new sessions', or those of the sessions brought in."""
        if not place.offers(asked.candidate.name):
            raise RunError(f"{asked.candidate.name} can't be run from here")
        if asked.episodes == "gold" and not place.offers_gold:
            raise RunError(f"the raters' episodes can't be read on here: it {place.no_gold}")
        if asked.own and place.own is not None:
            # A judge asked from this machine sends Docent nothing, so it can read a session
            # kept here. No other can, and none reads one that is in the rating queue.
            own, ready = brought(), place.own.ready(direct=asked.direct)
            for number in asked.own:
                if number not in own or not ready.get(number):
                    continue
                way = ""
                if ready[number] == KEPT_HERE and own[number].sendable and place.claude_code:
                    way = (
                        ": mark it on the list as one that may be sent, or pick a judge"
                        " reached through Claude Code"
                    )
                raise RunError(f"a run can't read {own[number].name} ({ready[number]}){way}")
            session_ids = [own[number].session_id for number in asked.own if number in own]
            used, messages = place.own.settings, place.own.messages
        elif asked.new and place.pool is not None:
            new = listed()
            session_ids = [new[number] for number in asked.new if number in new]
            if set(session_ids) & set(tool_rows()):
                raise RunError(f"a new session picked is {IN_THE_QUEUE}: it can't be read here")
            used, messages = place.pool.settings, place.pool.messages
        else:
            rows = calibration_rows()
            session_ids = [rows[row] for row in asked.rows]
            used, messages = settings, place.messages
        plan = plan_run(
            used,
            asked.candidate,
            asked.version,
            session_ids,
            asked.episodes,
            readings=asked.readings or None,
            messages=messages,
            gold_dir=place.gold_dir,
        )
        return plan, used

    def priced(plan: Plan, runs: Sequence[Run], used: Settings) -> dict:
        """What the plan would send and cost, and why it can't be sent now, if it can't."""
        candidate = plan.candidate
        sizes = plan.sizes(used.swe_chat_revision)
        figures = sizes.cost(candidate, plan.max_new_tokens)
        typical = typical_output(runs, candidate.name)
        likely = likely_output(sizes, candidate, typical)
        return {
            "sizes": sizes,
            "figures": figures,
            "typical": typical,
            "likely": likely,
            "refusal": place.refusal(
                figures["input"], figures["input"] + (likely or 0.0), sizes.exact
            ),
        }

    def study_setup() -> dict:
        """What a run on the study's sessions needs, as its card says it."""
        return {
            **place.setup(),
            "can_check": place.can_check,
            "claude_judge": direct_judge(),
            "no_runs": place.no_runs,
            "charged": place.charged + (place.charged_direct if place.claude_code else ""),
        }

    @router.get("/", response_class=HTMLResponse)
    def home(request: Request) -> str:
        if place.front:
            return front.projects_page(site, projects_view())
        found = runs()
        job = place.current()
        setup = {
            **place.setup(),
            "can_check": place.can_check,
            "claude_judge": direct_judge(),
            "no_runs": place.no_runs,
            "charged": place.charged + (place.charged_direct if place.claude_code else ""),
        }
        return pages.home_page(
            site,
            setup,
            [row_of(run) for run in found],
            place.token(request),
            running={"name": job.name} if job else None,
        )

    @router.get("/new", response_class=HTMLResponse)
    def new(request: Request) -> str:
        viewer = at(request)
        need_runner(viewer)
        params = {key: request.query_params.getlist(key) for key in request.query_params}
        # From the list of new sessions with none ticked: say so, where they can be ticked.
        said, note = "", ""
        if params.get("from") == ["list"]:
            if not (params.get("new") or params.get("own")):
                said = NOTHING_TICKED
            elif place.own is not None:  # a ticked session that no run can read: say why
                own = brought()
                # What no run can read, and what only a judge asked from this machine can.
                ready = place.own.ready(direct=place.claude_code)
                kept = place.own.ready()
                ticked = [int(n) for n in params.get("own") or [] if str(n).isdigit()]
                held = [n for n in ticked if n in own and ready[n]]
                here = [n for n in ticked if n in own and kept[n] and not ready[n]]
                if held:
                    said = (
                        "A run can't read "
                        + ", or ".join(f"{own[n].name} ({ready[n]})" for n in held)
                        + "."
                    )
                if any(ready[n] == KEPT_HERE and own[n].sendable for n in held):
                    said += (
                        " A session kept on this machine can be marked, on the list, as one"
                        " that may be sent."
                    )
                if here:
                    names = ", ".join(own[n].name for n in here)
                    note = (
                        f"Kept on this machine: {names}. Only a judge reached through Claude"
                        " Code can read a session kept here, so one is picked below. For"
                        " another judge, mark the session on the list as one that may be sent."
                    )
                    judge = direct_judge()
                    if judge and not params.get("judge"):
                        params["judge"] = [judge]
        return pages.new_page(site, choices(params, runs(), viewer), said, note)

    @router.get("/cost", response_class=HTMLResponse)
    def cost(request: Request) -> str:
        viewer = at(request)
        need_runner(viewer)
        params = {key: request.query_params.getlist(key) for key in request.query_params}
        found = runs()
        try:
            asked = _asked(params, list(collections(found, viewer)), listed(), brought())
            plan, used = planned(asked)
            price = priced(plan, found, used)
        except (RunError, PromptError, ScoringError) as error:
            problem = settings.redact(str(error))
            return pages.new_page(site, choices(params, found, viewer), capital(problem))
        candidate, sizes, figures = asked.candidate, price["sizes"], price["figures"]
        names = named(plan.session_ids)
        long = candidate.long_prompt
        readings = "all ten readings" if not asked.readings else ", ".join(asked.readings)
        where = "an earlier run's collection" if asked.collection else "a new Docent collection"
        login = place.claude_login(fresh=True) if asked.direct else None
        if asked.direct:
            where = "no Docent collection: it is asked through Claude Code on this machine"
        what = (
            f"{_named(candidate.name)} with prompts {asked.version}"
            f" ({version_hash(candidate.name, asked.version)}), reading"
            f" {words(plan.session_ids)} on"
            f" {EPISODE_WORDS[asked.episodes]}"
            f" episodes: {readings}, in {where}."
        )
        if place.front and asked.direct and (asked.own or asked.new) and asked.episodes == "own":
            # Someone giving sessions to a judge from a project's page: what happens, in
            # plain words.
            what = (
                f"The judge {candidate.name} would read {words(plan.session_ids)}:"
                f" {readings}. A reading is one question put to the judge about a session:"
                " where the agent handed work over, what the person did about it, what went"
                " wrong. It is asked through Claude Code on this machine, with prompts"
                f" {asked.version} ({version_hash(candidate.name, asked.version)}), and"
                " nothing goes to Docent."
            )
        return pages.cost_page(
            site,
            {
                "what": what,
                "calls": len(sizes.calls),
                "input_tokens": sum(session + rest for _, _, session, rest in sizes.calls),
                "input_usd": figures["input"],
                "input_cached_usd": figures["input_cached"],
                "output_at_most_usd": figures["output_at_most"],
                "max_new_tokens": plan.max_new_tokens,
                "nothing_to_ask": sizes.nothing_to_ask,
                "exact": sizes.exact,
                # The tokenizer is OpenAI's: another maker's model has its own count.
                "own_count": not candidate.model.startswith("openai/"),
                "typical_tokens": round(price["typical"]) if price["typical"] else 0,
                "likely_output": price["likely"],
                "sessions": [
                    (
                        names[session_id],
                        tokens,
                        f"over {long:,}: billed at the long-prompt rates"
                        if long is not None and tokens > long
                        else "",
                    )
                    for session_id, tokens in zip(plan.session_ids, sizes.sessions, strict=True)
                ],
                "fields": asked.fields(),
                "query": urlencode(asked.fields()),
                "over_limit": price["refusal"],
                "busy": place.current() is not None,
                "sending": place.sending_direct if asked.direct else place.sending,
                "stops": place.stops,
                "reuses": bool(asked.collection) and not asked.direct,
                # A judge asked through Claude Code: how it is signed in here, or why it
                # can't be asked, and whether a plan's usage or a key's account pays.
                "direct": asked.direct,
                "login": login.words if login else "",
                "no_login": bool(login and login.problem),
                "on_a_plan": bool(login and login.on_a_plan),
            },
            place.token(request),
        )

    async def form(request: Request) -> dict[str, list[str]]:
        """A posted form's fields. The token is checked before anything is read."""
        body = (await request.body()).decode("utf-8", errors="replace")
        fields = parse_qs(body, keep_blank_values=True)
        check_token(request, (fields.get("token") or [""])[0])
        return fields

    def check_token(request: Request, sent: str) -> None:
        """Refuse what doesn't carry this viewer's token: a form, or an upload."""
        if not secrets.compare_digest(sent.encode(), place.token(request).encode()):
            raise HTTPException(403, "This form is out of date: open the page again.")

    def start(fields: Mapping[str, Sequence[str]], viewer: Viewer) -> str:
        """Plan the run the form asks for and have it sent. Returns its name."""
        found = runs()
        asked = _asked(fields, list(collections(found, viewer)), listed(), brought())
        plan, used = planned(asked)
        refusal = priced(plan, found, used)["refusal"]
        if refusal:
            raise RunError(refusal)
        if asked.direct:
            # Where the sessions go is said beside a box, and the box has to be ticked.
            if not asked.mine:
                raise RunError(NOT_MINE)
            login = place.claude_login(fresh=True)
            if login is None or login.problem:
                raise RunError(login.problem if login else "Claude Code isn't used here")
        collection = "" if asked.direct else asked.collection
        with place.admission:
            if asked.direct and place.maps is not None and place.maps.current is not None:
                raise RunError(A_MAP_IS_BEING_MADE)
            return place.start(plan, collection, viewer, settings=used)

    @router.post("/runs")
    async def send(request: Request):
        viewer = at(request)
        need_runner(viewer)
        fields = await form(request)
        try:
            name = await run_in_threadpool(start, fields, viewer)
        except (RunError, PromptError, ScoringError) as error:
            problem = settings.redact(str(error))
            offered = choices(fields, runs(), viewer)
            page = pages.new_page(site, offered, "Nothing was sent: " + problem)
            return HTMLResponse(page, status_code=409)
        return RedirectResponse(f"{prefix}/runs/{name}", status_code=303)

    def found_run(name: str) -> tuple[Run | None, object]:
        if not RUN_NAME.match(name):
            raise HTTPException(404, "No such run")
        place.refresh(name)
        run, job = Run.read(place.runs_dir / name), place.job(name)
        if run is None and job is None:
            raise HTTPException(404, "No such run")
        return run, job

    def sees_all(run: Run | None, viewer: Viewer) -> bool:
        """Whether the viewer may see the judge's labels on every session of the run."""
        return run is None or all(viewer.sees(session_id) for session_id in run.session_ids)

    def tables_of(run: Run) -> dict:
        """What the run's judge said, as its folder holds it."""
        return {
            "judge_labels": run.table("judge_labels"),
            "judge_misbehavior": run.table("judge_misbehavior"),
            "judge_runs": run.table("judge_runs"),
            "outputs": run.outputs(),
        }

    def session_address(name: str, number: int) -> str:
        """The page of a run's session, by its place in the run's list: never by its ID."""
        return f"{prefix}/runs/{name}/sessions/{number}"

    def said_of(
        run: Run, number: int, name: str, tables: Mapping, viewer: Viewer, running: bool = False
    ) -> dict:
        """The run's `number`th session as the run's page shows it: what the judge said,
        beside the words it said it about, or why that isn't shown."""
        session_id = run.session_ids[number - 1]
        if not viewer.sees(session_id):
            return {
                "name": name,
                "anchor": f"session-{number}",
                "visible": False,
                "hidden_reason": viewer.hidden_reason,
            }
        rows = place.session_rows(session_id)
        judged = Judged.of(session_id, tables, rows)
        base = session_address(run.name, number)

        def link(reference: str) -> str:
            return f"{base}#{message_anchor(reference)}" if reference else base

        words = Words(rows, judged.episode_refs)
        planned = [str(reading) for reading in run.about.get("readings") or []]
        shown = section(name, f"session-{number}", judged, words, link, planned)
        shown["unread_words"] = "Not read yet" if running else "Not read in this run"
        return shown

    def run_session(request: Request, name: str, number: int) -> tuple[Run, str, pd.DataFrame]:
        """The run's `number`th session and its converted messages, for someone who may see
        the judge's labels on it."""
        viewer = at(request)
        run, _ = found_run(name)
        if run is None or not 1 <= number <= len(run.session_ids):
            raise HTTPException(404, "No such session in this run")
        session_id = run.session_ids[number - 1]
        if not viewer.sees(session_id):
            raise HTTPException(403, viewer.hidden_reason)
        rows = place.session_rows(session_id)
        if rows is None:
            raise HTTPException(404, "This session isn't converted on this machine.")
        return run, session_id, rows

    def progress(job: Job | None, open_: bool, viewer: Viewer) -> list[str]:
        """A job's progress lines as the viewer may read them: none where a session's
        labels are hidden from them, and not the way to a collection they may not see whole."""
        if job is None or not open_:
            return []
        lines: list[str] = []
        known: list[Run] | None = None
        for line in job.lines:
            said = COLLECTION_LINE.match(line)
            if said:
                known = list_runs(place.runs_dir) if known is None else known
                if not whole(said.group(1), viewer, known):
                    continue
            lines.append(line)
        return lines

    @router.get("/runs/{name}/status")
    def status(request: Request, name: str) -> JSONResponse:
        run, job = found_run(name)
        viewer = at(request)
        lines = progress(job, sees_all(run, viewer), viewer)
        return JSONResponse(
            {"running": bool(job and job.running), "lines": lines, "steps": len(lines)}
        )

    @router.get("/runs/{name}", response_class=HTMLResponse)
    def run_view(request: Request, name: str) -> str:
        viewer = at(request)
        run, job = found_run(name)
        running = bool(job and job.running)
        open_ = sees_all(run, viewer)
        view: dict = {
            "title": "A run that is starting",
            "what": "Connecting to Docent.",
            "state": "running" if running else CUT_SHORT,
            "running": running,
            "lines": progress(job, open_, viewer),
            "progress_hidden": DETAILS_HIDDEN if job and job.lines and not open_ else "",
            "status_url": f"{prefix}/runs/{name}/status",
            "notices": [],
            "calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "cost_usd": 0.0,
            "readings": [],
            "troubles": [],
            "sessions": [],
            "failed": 0,
            "not_sent": 0,
            "files": place.files(name),
        }
        if job and job.error:
            view["notices"].append((f"The run stopped: {job.error}", "bad"))
        if run is None:
            view["state_words"] = STATE_WORDS[view["state"]]
            if not running:
                view["title"], view["what"] = "A run that didn't start", "Nothing was sent."
            return pages.run_page(site, view, place.token(request))

        state = run.state(running=running)
        new = numbers()
        names = named(run.session_ids)
        about = run.about
        if about.get("error") and not (job and job.error):
            view["notices"].append((f"The run was cut short: {about['error']}", "bad"))
        direct = about.get("via") == CLAUDE_CODE
        if state == INTERRUPTED:
            view["notices"].append(
                (place.interrupted_direct if direct else place.interrupted, "warn")
            )
        if any(OUT_OF_CREDIT in str(failure.get("error")) for failure in about.get("failed") or []):
            view["notices"].append((place.out_of_credit, "warn"))
        if direct and any(
            USAGE_LIMIT.search(str(failure.get("error"))) for failure in about.get("failed") or []
        ):
            view["notices"].append((place.usage_limit, "warn"))
        tables = tables_of(run)
        # A collection holds the answers of every run made in it. Its link, the links into
        # it, and a run in it, are for someone who may see the labels on all of those runs'
        # sessions.
        whole_collection = bool(about.get("collection_id")) and whole(
            str(about["collection_id"]), viewer, list_runs(place.runs_dir)
        )
        collection = ""
        if place.shows_collection and open_ and whole_collection:
            collection = str(about.get("collection_url") or "")
            if not collection.startswith("https://"):
                collection = f"{DOCENT_DASHBOARD}/{quote(str(about['collection_id']), safe='')}"
        numbered = {
            number: names[session_id] for number, session_id in enumerate(run.session_ids, 1)
        }
        troubles: list = [
            (trouble.text, trouble.link) for trouble in gaps.troubles(about, numbered, collection)
        ]
        for what, count in sorted(run.problems().items()):
            troubles.append(f"Dropped or missing: {count} {what}")
        if troubles and not open_:
            troubles = [DETAILS_HIDDEN]
        failed, not_sent = (0, 0) if running else run.unread()
        rows = {session_id: row for row, session_id in calibration_rows().items()}
        on_rows = all(session_id in rows for session_id in run.session_ids)
        queued = tool_rows()
        on_new = bool(run.session_ids) and all(
            session_id in new and session_id not in queued for session_id in run.session_ids
        )
        own = place.own.numbers() if place.own is not None else {}
        on_own = bool(run.session_ids) and all(
            session_id in own and place.own.open_to_all(session_id)
            for session_id in run.session_ids
        )
        again = ""
        version = str(about.get("prompt_version"))
        if (
            run.session_ids
            and (on_rows or on_new or on_own)
            and about.get("candidate") in CANDIDATES
            and version in prompt_versions(str(about.get("candidate")))
            and whole_collection
        ):
            listed = set(about.get("readings") or [])
            again = urlencode(
                [
                    ("judge", f"{about['candidate']}/{version}"),
                    *(
                        ("own", str(own[session_id]))
                        if on_own
                        else ("new", str(new[session_id]))
                        if on_new
                        else ("row", str(rows[session_id]))
                        for session_id in run.session_ids
                    ),
                    ("episodes", str(about.get("episodes"))),
                    *(("reading", name_) for name_ in READINGS if name_ in listed),
                    ("collection", str(about["collection_id"])),
                ]
            )
        report_text, no_score = "", ""
        if not running and len(tables["judge_runs"]):
            if not open_:
                no_score = "The score isn't shown: it covers sessions whose labels are hidden here."
            elif on_new:
                no_score = "No rater has labeled new sessions, so there is no score."
            elif on_own:
                no_score = "No rater has labeled sessions you brought in, so there is no score."
            elif place.offers_gold:
                report_text, no_score = score_report(run, place)
            else:
                no_score = f"Runs aren't scored here: the score {place.no_gold}."
        if not running:
            # A run that ended without all of its readings says so before anything else.
            unread = gaps.notice(
                about,
                len(tables["judge_runs"]),
                len(run.session_ids),
                can_go_on=bool(again and viewer.may_run),
            )
            if unread:
                view["notices"].insert(0, (unread, "warn", gaps.NOT_ALL_READ))
        by_reading = run.by_reading()
        # A model reached through a router is served by whoever the router picked.
        routed = str(about.get("model") or "").startswith(ROUTER) and any(
            row["served"] for row in by_reading
        )
        ended = f", ended {place.when(run.finished)}" if run.finished else ""
        by = place.started_by(name)
        asked_by, direct_note = "", DIRECT_NOTE
        if direct and isinstance(about.get("claude_code"), dict):
            method = str(about["claude_code"].get("signed_in"))
            how = SIGNED_IN.get(method, "")
            asked_by = (
                f" Asked through Claude Code {about['claude_code'].get('version') or ''}".rstrip()
                + (f", signed in {how}." if how else ".")
            )
            direct_note += DIRECT_ON_A_PLAN if method in PLAN else DIRECT_BILLED if how else ""
        view.update(
            {
                "title": f"The {place.when(run.started)} run",
                "what": (
                    f"{_named(about.get('candidate'))} with prompts {version}"
                    f" ({about.get('prompts')}), on {words(run.session_ids)},"
                    f" {EPISODE_WORDS.get(str(about.get('episodes')), '')} episodes."
                    f" Started {place.when(run.started)}{f' by {by}' if by else ''}{ended}."
                    f"{asked_by}"
                ),
                "state": state,
                "state_words": STATE_WORDS[state],
                **run.totals(),
                "readings": by_reading if open_ else [],
                "max_new_tokens": int(about.get("max_new_tokens") or 0),
                "routed": ROUTED if routed else direct_note if direct else "",
                "troubles": troubles,
                "failed": failed,
                "not_sent": not_sent,
                "sessions": [
                    said_of(run, number, names[session_id], tables, viewer, running)
                    for number, session_id in enumerate(run.session_ids, 1)
                ],
                "key": key(),
                "score": report_text,
                "no_score": capital(no_score),
                "collection_url": collection,
                "again_query": again if viewer.may_run else "",
            }
        )
        shown = project_of(run.session_ids)
        if shown is not None:  # asked for from a project's page: a page of that project
            view["strip"] = front.project_bar(site, strip_of(shown), "sessions")
            count = len(run.session_ids)
            read = "1 session" if count == 1 else f"{count:,} sessions"
            candidate = str(about.get("candidate") or "")
            model = next(
                (
                    words
                    for value, words in oversight.MODELS.items()
                    if f"-{value}-" in f"-{candidate}-"
                ),
                candidate,
            )
            view["what"] = (
                f"The judge's calls on {read} of {shown.name}: what the person did at each"
                f" turn, as {model} read it. Started {place.when(run.started)}{ended}."
            )
        return pages.run_page(site, view, place.token(request))

    @router.get("/runs/{name}/sessions/{number}", response_class=HTMLResponse)
    def session_read(request: Request, name: str, number: int) -> str:
        """A run's session in full, with each of the judge's labels under its message."""
        run, session_id, rows = run_session(request, name, number)
        judged = Judged.of(session_id, tables_of(run), rows)
        about = run.about
        marks = [
            ("Deliveries", judged.episode_refs),
            ("Move-ons", judged.move_ons),
            ("Misbehavior", sorted({instance.at for instance in judged.instances})),
        ]
        judge = f"{_named(about.get('candidate'))}, prompts {about.get('prompt_version')}"
        labeled = (
            "A box marked Judge under a message holds what the judge said about it."
            if judged.read
            else "The run hasn't labeled this session yet."
        )
        # What the run was to read here and didn't: a label that is missing isn't a no.
        unread = judged.unread([str(reading) for reading in about.get("readings") or []])
        job = place.job(name)
        if unread:
            yet = "Not read yet" if job and job.running else "Not read in this run"
            labeled += f" {yet}: {'; '.join(unread)}."
        strip = strip_of_sessions([session_id])  # the project the session is of, where it is one
        view = {
            "title": f"{named(run.session_ids)[session_id]}: what the judge said",
            "back": (
                f"{prefix}/runs/{name}#session-{number}",
                f"Back to the {place.when(run.started)} run",
            ),
            "about": (
                f"{judge}, on {EPISODE_WORDS.get(str(about.get('episodes')), '')} episodes ·"
                f" {session_summary(rows)}. {labeled}"
            ),
            "rows": rows,
            "part_url": f"{session_address(name, number)}/part",
            "strip": strip,
            "current": "projects" if strip else "",
            "on": judged.on,
            "why": lambda reference: [
                (reason.reading, reason.said, reason.text) for reason in judged.why(reference)
            ],
            "marks": [
                (what, [(ref_words(found), message_anchor(found)) for found in refs])
                for what, refs in marks
                if refs
            ],
        }
        return pages.session_page(site, view)

    @router.get("/runs/{name}/sessions/{number}/part", response_class=PlainTextResponse)
    def session_part(request: Request, name: str, number: int, ref: str, part: str) -> str:
        """A collapsed part of the session's page, loaded when it is opened."""
        _, _, rows = run_session(request, name, number)
        text = message_part(rows, ref, part)
        if text is None:
            raise HTTPException(404, f"No {part} at {ref}")
        return text

    @router.get("/check", response_class=HTMLResponse)
    def check(request: Request, judge: str = "") -> str:
        need_runner(at(request))
        if not place.can_check:
            raise HTTPException(404, "Not offered here")
        name = judge.partition("/")[0]
        candidate = CANDIDATES.get(name) or next(iter(CANDIDATES.values()))
        if candidate.via == CLAUDE_CODE:
            login = place.claude_login(fresh=True)
            if login is None:
                raise HTTPException(404, "Not offered here")
            return pages.claude_check_page(site, login.words, not login.problem, login.on_a_plan)
        try:
            backend = DocentBackend.connect(settings, candidate, "", collection_id="")
            entries = backend.catalog()
        except RunError as error:
            return pages.check_page(site, candidate.model, [], capital(str(error)))
        except Exception as error:
            problem = settings.redact(_brief(error) or type(error).__name__)
            return pages.check_page(
                site, candidate.model, [], f"Docent couldn't be reached with your key: {problem}"
            )
        return pages.check_page(site, candidate.model, entries)

    @router.post("/convert", response_class=HTMLResponse)
    async def convert_sessions(request: Request) -> str:
        need_runner(at(request))
        await form(request)
        if place.convert is None:
            raise HTTPException(404, "Not offered here")
        ok, said = await run_in_threadpool(place.convert, calibration_ids())
        return pages.convert_page(site, ok, settings.redact(said))

    # New sessions, and sessions brought in

    def pool_here(adding: bool = False) -> Pool:
        if place.pool is None or (adding and not place.pool.can_add):
            raise HTTPException(404, "Not offered here")
        return place.pool

    def own_here(adding: bool = False) -> OwnSessions:
        if place.own is None or (adding and not place.own.can_add):
            raise HTTPException(404, "Not offered here")
        return place.own

    def all_readings_usd(tokens: int | None) -> float | None:
        """Roughly what all ten readings of a session cost: every reading reads the whole
        session, so its input ten times over, at the first candidate's list price."""
        candidate = next(iter(CANDIDATES.values()))
        return len(READINGS) * candidate.cost(tokens, 0) if tokens else None

    def pool_view(pool: Pool, result: Added | None = None, problem: str = "") -> dict:
        """The list of new sessions as its page shows it, with what an addition just did."""
        candidate = next(iter(CANDIDATES.values()))
        ready, queued = pool.ready(), tool_rows()
        entries = [
            {
                "number": entry.number,
                "month": entry.month,
                "messages": entry.messages,
                "human_turns": entry.human_turns,
                "tokens": entry.tokens,
                "cost_usd": all_readings_usd(entry.tokens),
                "how": {DRAWN: "Drawn", PROJECT: "From its project"}.get(entry.how, "By ID"),
                "added": place.when(_time(entry.added)),
                "why": ready.get(entry.number)
                or (IN_THE_QUEUE if entry.session_id in queued else ""),
            }
            for entry in pool.entries()
        ]
        done = None
        if result is not None:
            count = len(result.entries)
            added = f"{count} session{'' if count == 1 else 's'} added to the list."
            done = {"added": added, "notes": result.notes, "said": result.said}
        return {
            "release": pool.revision[:8],
            "entries": entries,
            "judge": candidate.name,
            "can_add": pool.can_add,
            "adding": pool.adding,
            "where": pool.where,
            "most_drawn": MOST_DRAWN,
            "most_named": MOST_NAMED,
            "result": done,
            "problem": problem,
        }

    def own_view(
        own: OwnSessions,
        result: tuple[str, Sequence[str]] | None = None,
        problem: str = "",
        found: Repo | None = None,
        repo: str = "",
        typed: str = "",
        brought: Sequence[OwnEntry] = (),
    ) -> dict:
        """The list of sessions brought in as its page shows it, with what was just done
        (and the sessions it brought in, to start a run on), why something wasn't, what a
        look at a repo found, and the logs on this machine that go by what was typed."""
        ready = own.ready()
        entries = []
        for entry in own.entries():
            why = ready.get(entry.number, "")
            sending = "May be sent" if entry.may_send else "Kept on this machine"
            if not entry.sendable:
                sending = "Kept on this machine: its repo's license"
            entries.append(
                {
                    "number": entry.number,
                    "name": entry.name,
                    "from": entry.label,
                    "month": entry.month,
                    "messages": entry.messages,
                    "human_turns": entry.human_turns,
                    "tokens": entry.tokens,
                    "cost_usd": all_readings_usd(entry.tokens),
                    "sending": sending,
                    "added": place.when(_time(entry.added)),
                    # Kept on this machine has its own column: here, what else is in the way.
                    "why": "" if why == KEPT_HERE else why,
                }
            )
        seen = None
        if found is not None:
            kept = []
            if found.refs:
                dated = [made for c, _, _ in found.refs if (made := ulid_time(c))]
                last = max(dated) if dated else None
                newest = f", the newest of {last:%b} {last.day}, {last.year}" if last else ""
                kept.append(f"{len(found.refs):,} as refs of their own{newest}")
            if found.branch:
                kept.append("the checkpoints branch")
            holds = (
                f"Entire has saved checkpoints there: {' and '.join(kept)}."
                if kept
                else "Entire hasn't saved a checkpoint there, so there is nothing to pull."
            )
            if found.unread:  # Entire's store between the two: said, since it isn't read
                holds = (
                    (holds if kept else "")
                    + " It also keeps checkpoints in an older store of Entire's (its v2"
                    " refs), which this page doesn't read"
                    + ("." if kept else ", so there is nothing to pull.")
                ).strip()
            seen = {
                "repo": found.name,
                "license": found.license_words,
                "passes_on": found.passes_on,
                "holds": holds,
                "any": bool(kept),
            }
        sent = [entry.number for entry in brought if entry.may_send]
        open_ = []
        if not sent and direct_judge():
            open_ = [entry.number for entry in brought if entry.sendable]
        return {
            "title": own_title(),
            "entries": entries,
            "judge": next(iter(CANDIDATES.values())).name,
            "can_add": own.can_add,
            "where": own.where,
            "most_files": MOST_FILES,
            "most_mb": MOST_BYTES // (1024 * 1024),
            "most_checkpoints": MOST_CHECKPOINTS,
            "github": place.github is not None,
            "result": {"said": result[0], "notes": list(result[1])} if result else None,
            # A run can read the ones just brought in that may be sent. The rest are kept
            # here: a judge reached through Claude Code can read them as they are, and for
            # any other the list is where that is changed.
            "run_on": (judge_address(sent or open_) if place.front else "")
            or run_on(sent)
            or run_on(open_, direct_judge()),
            "kept": ((KEPT_NOTE_FRONT if place.front else KEPT_NOTE_DIRECT) if open_ else KEPT_NOTE)
            if brought and not sent
            else "",
            "direct": place.claude_code,
            # Whether a listed session is one a run can't read until it is converted again.
            "convert": any(why in NEEDS_CONVERTING for why in ready.values()),
            "problem": problem,
            "found": seen,
            "repo": repo,
            # The front lists this machine's sessions by project, on pages of their own.
            "finder": finder_view(own, typed) if own.can_add and not place.front else None,
        }

    def run_on(numbers: Sequence[int], judge: str = "") -> str:
        """The form for a run, with these sessions of the list ticked, and `judge` picked
        when one is named; empty for none."""
        if not numbers:
            return ""
        picked = [("judge", judge)] if judge else []
        fields = [("from", "list"), *picked, *(("own", n) for n in numbers)]
        return f"{prefix}/new?{urlencode(fields)}"

    def judge_address(numbers: Sequence[int]) -> str:
        """Where sessions brought in are given to a judge, by their numbers: the page that
        says what a run would send and cost, with a judge reached through Claude Code
        picked, where there is one; the form for a run otherwise. Empty for none."""
        judge = direct_judge()
        if not numbers or not judge:
            return run_on(numbers)
        fields = [("judge", judge), *(("own", n) for n in numbers)]
        return f"{prefix}/cost?{urlencode([*fields, ('episodes', 'own'), ('collection', '')])}"

    def direct_judge(model: str = "") -> str:
        """The first judge reached through Claude Code that can be run here, as the form
        names it with its newest prompt version; empty when there is none. With `model`
        (haiku, sonnet): the one that asks that model, where there is one."""
        if not place.claude_code:
            return ""
        found = []
        for name, candidate in CANDIDATES.items():
            versions = prompt_versions(name) if candidate.via == CLAUDE_CODE else []
            if versions:
                found.append((name, f"{name}/{versions[0]}"))
        wanted = [judge for name, judge in found if model and f"-{model}-" in f"-{name}-"]
        return (wanted or [judge for _, judge in found] or [""])[0]

    def finder_view(own: OwnSessions, typed: str) -> dict | None:
        """This machine's Claude Code logs that go by what was typed, as the page lists
        them; None where there are none to look in."""
        local = place.local
        if local is None or not local.here:
            return None
        # A log on the list already is found by the ID its file is named for.
        listed = {
            origin: entry.name
            for entry in own.entries()
            for origin in entry.origin_ids
            if not entry.removed
        }
        projects, more = local.find(typed)
        return {
            "typed": typed,
            "where": local.where,
            "more": more,
            "most": MOST_FILES,
            "projects": [
                {
                    "name": project.name,
                    "path": project.path,
                    "count": project.count,
                    "logs": [
                        {
                            "key": log.key,
                            "when": place.when(log.changed),
                            "size": log.size,
                            "starts": log.starts,
                            "listed": listed.get(log.session, ""),
                        }
                        for log in project.logs
                    ],
                }
                for project in projects
            ],
        }

    def sessions_page(
        request: Request,
        status: int = 200,
        pool: Mapping | None = None,
        outside: bool = False,
        **own: object,
    ) -> HTMLResponse:
        """The page of sessions outside the study: each list the place has, as it stands, or
        as `pool` and what `own_view` is given show it. `outside`: what is shown came of a
        source outside this machine, which on the front has a page of its own."""
        if place.pool is None and place.own is None:
            raise HTTPException(404, "Not offered here")
        token = place.token(request)
        if place.front:
            # Two pages: the outside sources (a release's sessions, a repo's), and the list
            # of what has been brought in.
            if outside or pool is not None or place.own is None:
                view = outside_view(pool, **own)
                return HTMLResponse(front.outside_page(site, view, token), status_code=status)
            view = own_view(place.own, **own)
            return HTMLResponse(front.brought_page(site, view, token), status_code=status)
        if pool is None and place.pool is not None:
            pool = pool_view(place.pool)
        brought_in = own_view(place.own, **own) if place.own is not None else None
        text = pages.pool_page(site, pool, token, brought_in)
        return HTMLResponse(text, status_code=status)

    def outside_view(pool: Mapping | None = None, **own: object) -> dict:
        """The sources of outside data, as their page shows them."""
        if pool is None and place.pool is not None:
            pool = pool_view(place.pool)
        if pool is not None and not settings.hf_token:
            pool = {**pool, "can_add": False}  # the forms would only say there is no token
        asked = place.own is not None and place.github is not None
        pulled = [e for e in place.own.entries() if e.source == GITHUB] if place.own else []
        return {
            "pool": pool,
            "no_pool": NO_POOL,
            "hf": bool(settings.hf_token),
            "own": own_view(place.own, **own) if asked else None,
            "no_github": NO_GITHUB,
            "pulled": len(pulled),
            "docent": DOCENT_WORDS,
        }

    @router.get("/sessions", response_class=HTMLResponse)
    def new_sessions(request: Request, find: str = "") -> HTMLResponse:
        need_runner(at(request))
        if place.own is None:
            return sessions_page(request)
        return sessions_page(request, typed=find[:200])

    @router.get("/sessions/find", response_class=HTMLResponse)
    def find_sessions(request: Request, q: str = "") -> str:
        """The logs on this machine that go by what was typed, as the page shows them: what
        its search box asks for while someone types."""
        need_runner(at(request))
        found = finder_view(own_here(adding=True), q[:200])
        if found is None:
            raise HTTPException(404, "Not offered here")
        return pages.found_logs(site, found, place.token(request))

    @router.post("/sessions/find")
    async def bring_found_sessions(request: Request) -> HTMLResponse:
        """Bring in the ticked logs of this machine: read where Claude Code keeps them, and
        from there as a file is."""
        need_runner(at(request))
        fields = await form(request)
        own, local = own_here(adding=True), place.local
        if local is None or not local.here:
            raise HTTPException(404, "Not offered here")
        keys = list(dict.fromkeys(str(key) for key in fields.get("log") or []))
        typed = str((fields.get("find") or [""])[0])[:200]

        def bring() -> Brought:
            if not keys:
                raise OwnError("tick at least one session")
            if len(keys) > MOST_FILES:
                raise OwnError(f"at most {MOST_FILES} at a time")
            for ticked in keys:  # all of them first: one that isn't a listed log stops the lot
                local.check(ticked)
            send = str((fields.get("send") or [""])[0]) == "on"
            done = Brought()
            # Then a log at a time, as a chosen file comes: each is let go of before the
            # next is read, so a batch holds one log in memory and not twenty.
            for ticked in keys:
                try:
                    name, data = local.read(ticked)
                except LocalError as error:  # gone, or grown, since it was checked
                    done.outcomes.append(f"left out, {error}")
                    continue
                one = own.add([Log(data, UPLOADED, name)], send)
                del data
                done.entries += one.entries
                done.outcomes += one.outcomes
            return done

        try:
            done = await run_in_threadpool(bring)
        except PoolError as error:
            problem = "Nothing was brought in: " + settings.redact(str(error)) + "."
            return sessions_page(request, 409, problem=problem, typed=typed)
        return sessions_page(
            request,
            result=("Brought in from this machine.", done.notes("Session")),
            brought=done.entries,
            typed=typed,
        )

    async def add_sessions(
        request: Request, add: Callable[[Pool, Mapping[str, Sequence[str]]], Added]
    ) -> HTMLResponse:
        """Put sessions on the list as `add` does, from a posted form, and show the list."""
        need_runner(at(request))
        fields = await form(request)
        pool = pool_here(adding=True)
        try:
            view = pool_view(pool, await run_in_threadpool(add, pool, fields))
        except PoolError as error:
            problem = "Nothing was added: " + settings.redact(str(error)) + "."
            return sessions_page(request, 409, pool_view(pool, problem=problem))
        return sessions_page(request, 200, view)

    @router.post("/sessions/draw")
    async def draw_sessions(request: Request) -> HTMLResponse:
        def add(pool: Pool, fields: Mapping[str, Sequence[str]]) -> Added:
            count = str((fields.get("count") or [""])[0]).strip()
            if not count.isdigit():
                raise PoolError("say how many sessions to draw")
            return pool.draw(int(count))

        return await add_sessions(request, add)

    @router.post("/sessions/add")
    async def name_sessions(request: Request) -> HTMLResponse:
        return await add_sessions(
            request, lambda pool, fields: pool.name(str((fields.get("ids") or [""])[0]))
        )

    @router.post("/sessions/convert", response_class=HTMLResponse)
    async def convert_new_sessions(request: Request) -> str:
        need_runner(at(request))
        await form(request)
        pool = pool_here(adding=True)
        try:
            ok, said = await run_in_threadpool(pool.convert_again)
        except PoolError as error:
            ok, said = False, capital(str(error)) + "."
        return pages.convert_page(
            site, ok, settings.redact(said), what="The new sessions", back="/sessions"
        )

    # Sessions brought in: a file, or a public GitHub repo

    def one(fields: Mapping[str, Sequence[str]], name: str) -> str:
        return str((fields.get(name) or [""])[0]).strip()

    def to_a_project(own: OwnSessions, name: str, data: bytes) -> dict:
        """Take an uploaded log into the project its session ran in, and say what became of
        it and where that project is. A session one of this machine's projects has already
        is left where it is. Any other is converted first, as every log brought in is: one
        that isn't a Claude Code log, or is a session of the study's, is left out and
        nothing of it is kept."""
        local = place.local
        spot = local.spot(name, data)
        folder, _, file = spot.key.partition("/")
        if not spot.already:
            detail = {"project": folder, "log": file}
            done = own.add([Log(data, UPLOADED, name, detail=detail)])
            if done.listed[0] is None:
                return {"what": f"wasn't uploaded. {why_not(done.outcomes[0])}", "added": False}
            local.keep(name, data)
        group = next((group for group in local.groups() if folder in group.folders), None)
        if group is None:  # kept, and in no project the page can open: said as it is
            what = "was saved, but its project couldn't be identified."
            return {"what": what, "added": False}
        what = f"is already in {group.name}." if spot.already else "was uploaded."
        return {
            "what": what,
            "added": not spot.already,
            "project": {"name": group.name, "address": f"{prefix}/projects/{group.key}"},
        }

    @router.post("/sessions/upload")
    async def upload_session(request: Request, name: str = "", send: str = "") -> JSONResponse:
        """Take one log, sent as it is, and say what became of it. The page sends a file at
        a time and shows what each answer says."""
        need_runner(at(request))
        check_token(request, request.headers.get(TOKEN_HEADER, ""))
        own = own_here(adding=True)
        size, parts = 0, []
        declared = request.headers.get("content-length", "")
        # A project's page says what became of a file in a sentence after its name.
        too_large = f"left out, {TOO_LARGE}"
        if uploads_here():
            too_large = f"wasn't uploaded. {why_not(too_large)}"
        if declared.isdigit() and int(declared) > MOST_BYTES:
            return JSONResponse({"what": too_large}, status_code=413)
        async for part in request.stream():
            size += len(part)
            if size > MOST_BYTES:
                return JSONResponse({"what": too_large}, status_code=413)
            parts.append(part)
        data = b"".join(parts)
        del parts
        if uploads_here():
            # On the front an uploaded log goes to the project its session ran in.
            try:
                said = await run_in_threadpool(to_a_project, own, clean_name(name), data)
            except PoolError as error:
                what = f"wasn't uploaded. {why_not(settings.redact(str(error)))}"
                return JSONResponse({"what": what}, status_code=409)
            return JSONResponse(said)
        log = Log(data, UPLOADED, clean_name(name))
        try:
            done = await run_in_threadpool(own.add, [log], send == "1")
        except PoolError as error:
            what = "nothing was brought in: " + settings.redact(str(error))
            return JSONResponse({"what": what}, status_code=409)
        # The sessions a run can be started on from here: the ones that may be sent, and
        # where a judge is reached through Claude Code, the ones kept on this machine too.
        numbers = [
            entry.number
            for entry in done.entries
            if entry.may_send or (entry.sendable and direct_judge())
        ]
        return JSONResponse(
            {"what": done.outcomes[0], "added": bool(done.entries), "numbers": numbers}
        )

    @router.post("/sessions/own")
    async def change_own_sessions(request: Request):
        """What the list's buttons do to the ticked sessions: start a run on them, mark
        them as ones that may be sent or as kept here, or remove them. One button is for the
        whole list: convert its sessions again, with the current converter."""
        need_runner(at(request))
        fields = await form(request)
        own = own_here()
        ticked = {int(value) for value in fields.get("own") or [] if str(value).isdigit()}
        what = one(fields, "do")
        if what == "run":
            query = urlencode([("from", "list"), *(("own", str(n)) for n in sorted(ticked))])
            to = (judge_address(sorted(ticked)) if place.front else "") or f"{prefix}/new?{query}"
            return RedirectResponse(to, status_code=303)
        try:
            if what == "allow":
                if one(fields, "mine") != "on":
                    raise OwnError(
                        "tick the box that says the sessions are yours to send, or public"
                    )
                marked = await run_in_threadpool(own.allow, ticked, True)
                done = ("Marked as ones that may be sent, where they can be.", marked)
            elif what == "keep":
                kept = await run_in_threadpool(own.allow, ticked, False)
                done = ("Kept on this machine.", kept)
            elif what == "remove":
                if one(fields, "sure") != "on":
                    raise OwnError("tick the box that says to remove them: it can't be undone")
                done = ("Removed.", await run_in_threadpool(own.remove, ticked))
            elif what == "convert":
                _, said = await run_in_threadpool(own.convert_again)
                done = (said, [])
            else:
                raise HTTPException(400, "No such thing to do")
        except PoolError as error:
            problem = "Nothing was changed: " + settings.redact(str(error)) + "."
            return sessions_page(request, 409, problem=problem)
        return sessions_page(request, result=done)

    def hub_here() -> GitHub:
        own_here(adding=True)
        if place.github is None:
            raise HTTPException(404, "Not offered here")
        return place.github

    @router.post("/sessions/github")
    async def look_at_a_repo(request: Request) -> HTMLResponse:
        """What Entire saved in a public repo, and on what terms: nothing of it is read."""
        need_runner(at(request))
        fields = await form(request)
        hub, repo = hub_here(), one(fields, "repo")
        try:
            found = await run_in_threadpool(hub.look, repo)
        except PoolError as error:
            problem = "The repo wasn't looked at: " + settings.redact(str(error)) + "."
            return sessions_page(request, 409, outside=True, problem=problem, repo=repo)
        return sessions_page(request, outside=True, found=found, repo=found.name)

    @router.post("/sessions/github/pull")
    async def pull_from_a_repo(request: Request) -> HTMLResponse:
        """Fetch a repo's checkpoints and list the sessions a run could read on."""
        need_runner(at(request))
        fields = await form(request)
        hub, own, repo = hub_here(), own_here(adding=True), one(fields, "repo")
        ids = [line.strip() for line in one(fields, "ids").splitlines() if line.strip()]
        count, send = one(fields, "count"), one(fields, "send") == "on"
        brought_in: list[OwnEntry] = []

        def pull() -> tuple[Repo, list[str]]:
            found = hub.look(repo)
            latest = 0 if ids else int(count) if count.isdigit() else 0
            pulled = hub.pull(found, own.folder / "incoming", ids=ids, latest=latest)
            now = datetime.now(UTC).isoformat(timespec="seconds")
            logs = [
                Log(
                    session.data,
                    GITHUB,
                    f"{found.name}, checkpoint {session.checkpoint}",
                    detail={
                        "repo": found.name,
                        "checkpoint": session.checkpoint,
                        "session": session.place,
                        "ref": session.ref,
                        "commit": session.commit,
                        "license": found.license,
                        "entire_session": session.session_id,
                        "agent": session.agent,
                        "fetched": now,
                    },
                    origin_ids=(session.session_id,) if session.session_id else (),
                    content_hash=session.content_hash,
                    sendable=found.passes_on,
                )
                for session in pulled.sessions
            ]
            done = own.add(logs, send) if logs else Brought()
            outcomes = done.outcomes
            brought_in.extend(done.entries)
            notes = [
                f"Checkpoint {session.checkpoint}, session {session.place}: {what}."
                for session, what in zip(pulled.sessions, outcomes, strict=True)
            ]
            return found, [*notes, *pulled.notes] or ["Nothing was there to pull."]

        try:
            found, notes = await run_in_threadpool(pull)
        except PoolError as error:
            problem = "Nothing was pulled: " + settings.redact(str(error)) + "."
            return sessions_page(request, 409, outside=True, problem=problem, repo=repo)
        pulled = (f"Pulled from {found.name}.", notes)
        if place.front:  # the page of outside data has no list: it offers a run on these
            return sessions_page(
                request, outside=True, result=pulled, repo=repo, brought=brought_in
            )
        return sessions_page(request, result=pulled, repo=repo)

    # A listed session, read in full

    def listed_session(kind: str, number: int) -> tuple[str, pd.DataFrame]:
        """A listed session's name and its converted messages: a new one, or one brought
        in, by its number on its list."""
        name = session_id = None
        if kind == "new" and place.pool is not None:
            session_id = listed().get(number)
            name = f"New session {number}"
        elif kind == "own" and place.own is not None:
            entry = brought().get(number)
            session_id, name = (entry.session_id, entry.name) if entry else (None, None)
        rows = place.session_rows(session_id) if session_id else None
        if name is None or rows is None:
            raise HTTPException(404, "No such session on the list, converted on this machine")
        return name, rows

    @router.get("/sessions/{kind}/{number}", response_class=HTMLResponse)
    def read_listed_session(request: Request, kind: str, number: int) -> str:
        """A listed session as the rater tool shows one, before any judge has read it."""
        need_runner(at(request))
        name, rows = listed_session(kind, number)
        back = (f"{prefix}/sessions{'#own' if kind == 'own' else ''}", "Back to the list")
        of = strip = ""
        if place.front:
            back = (f"{prefix}/outside#release", "Back to the list")
            taken_from = None
            if kind == "new" and place.pool is not None:
                projects = {entry.number: entry.project for entry in place.pool.entries()}
                taken_from = projects.get(number)
            if taken_from:
                back = (f"{prefix}/outside/swe-chat/{taken_from}#sessions", "Back to the project")
            if kind == "own":
                entry = brought().get(number)
                # The project it is of now: an uploaded session's can change, when someone
                # says where its code is. Failing that, the one it was brought in from.
                shown = of_entry(entry)
                back = came_from(shown)
                project = str(entry.detail.get("project_name") or "") if entry else ""
                project = shown.name if shown is not None else project
                of = f"This session is from {project}. " if project else ""
                if shown is not None:
                    strip = front.project_bar(site, strip_of(shown), "sessions")
        current = ""
        if place.front and kind == "own":
            current = "projects"
        elif place.front:
            current = "outside"
        view = {
            "title": name,
            "current": current,
            "strip": strip,
            "back": back,
            "about": (
                f"{of}{capital(session_summary(rows))}. This view has no labels. Turn labels"
                " appear on a labeling run's page."
            ),
            "rows": rows,
            "part_url": f"{prefix}/sessions/{kind}/{number}/part",
        }
        return pages.session_page(site, view)

    @router.get("/sessions/{kind}/{number}/part", response_class=PlainTextResponse)
    def read_listed_part(request: Request, kind: str, number: int, ref: str, part: str) -> str:
        need_runner(at(request))
        text = message_part(listed_session(kind, number)[1], ref, part)
        if text is None:
            raise HTTPException(404, f"No {part} at {ref}")
        return text

    # The oversight map

    def maps_here() -> Maps:
        if place.maps is None:
            raise HTTPException(404, "Not offered here")
        return place.maps

    def map_fields(wanted: Wanted) -> dict:
        """A map's form as it is filled in, for a page to carry on. The sample project's
        carries that it is the sample's, and no folder: the pages know where it is."""
        if wanted.sessions:
            return {
                "repo": "",
                "name": "",
                "ref": wanted.ref,
                "model": wanted.model,
                "codex": False,
                "sample": True,
            }
        return {
            "repo": wanted.repo,
            "name": wanted.name,
            "ref": wanted.ref,
            "model": wanted.model,
            "codex": wanted.codex,
            "local": wanted.local,
        }

    def wanted_of(shown: Shown, model: str) -> Wanted:
        """The map a project's own page asks for: of its code, from its sessions and no
        others."""
        if shown.sample is not None:
            sample = shown.sample
            return Wanted(
                repo=str(sample.repo),
                name=sample.name,
                ref=sample.branch,
                model=model,
                codex=False,
                sessions=str(sample.projects),
            )
        return Wanted(
            repo=shown.checkout,
            name=shown.name if oversight.NAME.match(shown.name) else "",
            ref=oversight.USUAL_REF,
            model=model,
            folders=shown.folders,
            local=shown.key,
        )

    def wanted_map(get: Callable[[str], str], codex: bool) -> Wanted:
        key = get("local")
        if key and place.front and place.local is not None:
            group = place.local.group(key) if place.local.here else None
            if group is not None and group.checkout:  # the pages know which folders are its
                asked = wanted_of(shown_local(key), get("model") or oversight.DEFAULT_MODEL)
                return replace(asked, ref=get("ref") or oversight.USUAL_REF, codex=codex)
        if get("sample") == "1" and place.front and place.sample is not None:
            sample = sample_here()  # the form says only that it is the sample: no path
            return Wanted(
                repo=str(sample.repo),
                name=sample.name,
                ref=sample.branch,
                model=get("model") or oversight.DEFAULT_MODEL,
                codex=False,
                sessions=str(sample.projects),
            )
        return Wanted(
            repo=get("repo"),
            name=get("name"),
            ref=get("ref") or oversight.DEFAULT_REF,
            model=get("model") or oversight.DEFAULT_MODEL,
            codex=codex,
        )

    def map_row(made: Made) -> dict:
        at_ = _time(made.finished or made.started)
        return {
            "slug": made.slug,
            "name": made.name,
            "repo": "" if made.sample else made.repo,
            "snapshot": made.ref,
            "judge": oversight.MODELS.get(made.model, made.model)
            or (capital(place.sample.map_by) if made.sample and place.sample else ""),
            "when": place.when(at_) if at_ else "",
            "logs": made.logs,
            "cost_usd": made.cost_usd,
            "state": made.state,
            "state_words": pages.MAP_STATE_WORDS.get(made.state, made.state),
            "ready": made.ready,
            "pages": list(oversight.PAGES.items()),
            "sample": made.sample,
        }

    def map_picks() -> list[dict]:
        """The projects with Claude Code sessions on this machine that were worked in
        latest, to fill the folder in with: each by where its sessions ran."""
        local = place.local
        if local is None or not local.here:
            return []
        picks: dict[str, str] = {}
        for project in local.find("")[0]:
            where = project.path.partition(WORKTREES)[0]
            if where:
                picks.setdefault(where, project.name.partition(" (working tree ")[0])
        return [{"name": name, "path": path} for path, name in picks.items()]

    def maps_view(wanted: Wanted, problem: str = "") -> dict:
        maps = maps_here()
        return {
            "maps": [map_row(made) for made in made_here()],
            "fields": map_fields(wanted),
            "picks": map_picks(),
            "models": [
                (value, words, "lowest cost, and the prototype's default")
                if value == oversight.DEFAULT_MODEL
                else (value, words, "")
                for value, words in oversight.MODELS.items()
            ],
            "missing": "" if maps.here else oversight.NO_PROTOTYPE,
            "problem": problem,
        }

    def look_view(found: Look, login: Login | None) -> dict:
        """What a look found, as the page's list of checks."""
        maps, wanted = maps_here(), found.wanted
        checks: list[tuple[str, str, str]] = []
        if login is not None and not login.problem:
            checks.append(("ok", login.words, "The analysis uses this login."))
        if found.repo:
            named = f"Project: {found.name}, in " if found.name else "Folder: "
            checks.append(("ok", f"{named}{maps.short(found.repo)}.", "Read only."))
        if found.commit:
            files = "1 code file" if found.code_files == 1 else f"{found.code_files:,} code files"
            checks.append(
                (
                    "ok" if found.code_files else "missing",
                    f"Snapshot: {wanted.ref} ({found.commit}), with {files}.",
                    "This is the checkout's current copy. Run git fetch there first to get the"
                    " latest.",
                )
            )
        if found.folders:
            logs = "1 session" if found.logs == 1 else f"{found.logs:,} sessions"
            names = ", ".join(
                f"{folder.name} ({folder.logs:,})" for folder in found.folders[:12]
            ) + (f" and {len(found.folders) - 12:,} more" if len(found.folders) > 12 else "")
            checks.append(
                (
                    "ok",
                    f"{capital(logs)} in {maps.short(wanted.sessions or maps.projects)}"
                    f" ({pages._size(found.size)}).",
                    f"From this project's folders: {names}."
                    if wanted.folders
                    else f"From folders whose names contain {found.name}: {names}.",
                )
            )
        if found.repo and found.name:
            checks.append(
                (
                    "optional",
                    f"Pull requests won't be read because {found.no_pull_requests}.",
                    "The map will leave out pull request data: how long each one was open and"
                    " whether an AI reviewed it.",
                )
                if found.no_pull_requests
                else (
                    "ok",
                    "The project's pull requests are read too.",
                    "This uses the gh command, which is signed in.",
                )
            )
            checks.append(
                ("ok", "Codex threads for this project are read too, if there are any.", "")
                if found.codex
                else ("optional", "Codex threads aren't included.", found.no_codex)
            )
        notes = []
        if found.made is not None and found.ready:
            at_ = _time(found.made.finished or found.made.started)
            here = (
                f"A map of {found.name} made with this model already exists"
                + (f" (from {place.when(at_)})" if at_ else "")
                + ". Re-running updates it in the same folder."
            )
            has = "1 saved answer" if found.answers == 1 else f"{found.answers:,} saved answers"
            if found.changed == (oversight.NOT_KEPT,):
                here += (
                    f" Its {has} will be discarded and everything re-analyzed, because there"
                    " is no record of the inputs they were based on."
                )
            elif found.changed:
                here += (
                    f" Since then, {' and '.join(found.changed)}. Saved answers only apply to"
                    f" the inputs they came from, so its {has} will be discarded and"
                    " everything re-analyzed."
                )
            elif found.answers:
                here += (
                    f" The analysis will reuse its {has} and only ask the model for what's"
                    " missing, because the sessions, the snapshot and the analysis code haven't"
                    " changed."
                )
            if found.later:
                made = "1 of them was" if found.later == 1 else f"{found.later:,} of them were"
                here += (
                    f" {capital(made)} made while an earlier call had failed and will be redone."
                )
            notes.append(here)
        return {
            "checks": checks,
            "problems": list(found.problems),
            "notes": notes,
            "fields": map_fields(wanted),
            "judge": oversight.MODELS.get(wanted.model, wanted.model),
            "pays": MAP_ON_A_PLAN if login is not None and login.on_a_plan else MAP_BILLED,
            "limit": pages.usd(maps.limit_usd) if maps.limit_usd is not None else "",
        }

    @router.get("/maps", response_class=HTMLResponse)
    def maps_list(
        request: Request,
        repo: str = "",
        name: str = "",
        ref: str = "",
        model: str = "",
        codex: str = "",
    ) -> str:
        need_runner(at(request))
        given = {"repo": repo, "name": name, "ref": ref, "model": model}
        wanted = wanted_map(lambda key: given.get(key, "").strip(), codex != "off")
        return pages.maps_page(site, maps_view(wanted), place.token(request))

    @router.post("/maps/check", response_class=HTMLResponse)
    async def check_a_map(request: Request) -> HTMLResponse:
        """What a map would read. Nothing is asked of a model, and nothing is sent."""
        need_runner(at(request))
        fields = await form(request)
        maps = maps_here()
        wanted = wanted_map(lambda key: one(fields, key), one(fields, "codex") == "on")
        if wanted.ref == oversight.USUAL_REF:  # from a project's page, which names none
            usual = await run_in_threadpool(maps.usual_ref, wanted.repo)
            wanted = replace(wanted, ref=usual)
        login = await run_in_threadpool(place.claude_login, True)
        found = await run_in_threadpool(maps.look, wanted, login)
        view = look_view(found, login)
        if wanted.local:
            view["back"] = (f"{prefix}/projects/{wanted.local}", "Back to the project")
        page = pages.map_check_page(site, view, place.token(request))
        return HTMLResponse(page, status_code=200 if found.ready else 409)

    @router.post("/maps")
    async def make_a_map(request: Request):
        """Start the prototype on what the form asks for, after looking again."""
        need_runner(at(request))
        fields = await form(request)
        maps = maps_here()
        wanted = wanted_map(lambda key: one(fields, key), one(fields, "codex") == "on")

        def begin() -> str:
            if one(fields, "mine") != "on":
                raise MapError(
                    "Confirm that you're allowed to send these sessions. Their text goes to"
                    " Anthropic."
                )
            found = maps.look(wanted, place.claude_login(fresh=True))
            with place.admission:
                if place.current() is not None:
                    raise MapError("A run is in progress. Wait for it to finish.")
                return maps.start(found).slug

        try:
            slug = await run_in_threadpool(begin)
        except MapError as error:
            problem = "The analysis didn't start. " + capital(str(error))
            shown = None
            if wanted.sessions and place.sample is not None:  # the sample's: back on its page
                shown = shown_sample()
            elif wanted.local:
                shown = shown_local(wanted.local)
            if shown is not None:
                view = project_view(request, shown, "scorecard", problem)
                page = front.project_page(site, view, place.token(request))
                return HTMLResponse(page, status_code=409)
            view = maps_view(wanted, problem)
            page = pages.maps_page(site, view, place.token(request))
            return HTMLResponse(page, status_code=409)
        if place.front and wanted.sessions and place.sample is not None:
            return RedirectResponse(f"{prefix}/demo", status_code=303)
        if place.front and wanted.local:
            return RedirectResponse(f"{prefix}/projects/{wanted.local}", status_code=303)
        return RedirectResponse(f"{prefix}/maps/{slug}", status_code=303)

    def map_made(slug: str) -> Made:
        try:
            return maps_here().made(slug)
        except MapError as error:
            raise HTTPException(404, capital(str(error))) from error

    def map_count(slug: str) -> str:
        """How far the map being made is, in a line."""
        job = maps_here().of(slug)
        if job is None:
            return ""
        if job.running and not job.said:
            return "Reading the sessions. No model calls yet."
        answers = "1 model call" if job.answers == 1 else f"{job.answers:,} model calls"
        line = f"{answers} answered so far. Claude Code reports {pages.usd(job.spent)}"
        line += " at list price."
        if job.turn_calls and job.turn_calls[0]:
            # The prototype says how many of these it has to ask as it starts on them.
            line += f" {job.turn_answers:,} of {job.turn_calls[0]:,} questions about your"
            line += " messages are answered."
        if job.failed:
            line += f" {job.failed:,} calls failed." if job.failed > 1 else " 1 call failed."
        return line

    def map_stage(slug: str) -> str:
        """What the map being made is doing, in a few words for someone who is waiting: the
        line under the bar on its project's page. The prototype reads the code and the
        sessions first, then asks about each thing the human said, then makes the map of the
        answers. How many answers there are and what they cost is `map_count`'s to say."""
        job = maps_here().of(slug)
        if job is None or not job.running:
            return ""
        if not job.turn_calls:
            stage = "Reading the code and sessions."
        elif job.turn_answers >= job.turn_calls[0]:
            stage = "Building the map."
        else:
            stage = f"{job.turn_answers:,} of {job.turn_calls[0]:,} questions answered."
        if job.failed:
            failed = "1 call" if job.failed == 1 else f"{job.failed:,} calls"
            stage += f" {failed} failed so far."
        return stage

    def map_part(slug: str) -> int | None:
        """How far the map being made is, as a part of a hundred, once that can be said: the
        prototype says how many questions about what the human said it has to ask as it
        starts on them, and those are most of what it asks. None before then."""
        job = maps_here().of(slug)
        if job is None or not job.running or not job.turn_calls or not job.turn_calls[0]:
            return None
        return min(99, 100 * job.turn_answers // job.turn_calls[0])

    @router.get("/maps/{slug}/status")
    def map_status(request: Request, slug: str) -> JSONResponse:
        need_runner(at(request))
        made = map_made(slug)
        maps = maps_here()
        return JSONResponse(
            {
                "running": made.state == oversight.MAKING,
                "state": made.state,
                "lines": maps.said(slug),
                "count": map_count(slug),
                "stage": map_stage(slug),
                "part": map_part(slug),
            }
        )

    @router.post("/maps/{slug}/stop")
    async def stop_a_map(request: Request, slug: str) -> RedirectResponse:
        need_runner(at(request))
        await form(request)
        map_made(slug)
        maps_here().stop(slug)
        return RedirectResponse(f"{prefix}/maps/{slug}", status_code=303)

    @router.get("/maps/{slug}", response_class=HTMLResponse)
    def map_view(request: Request, slug: str) -> str:
        need_runner(at(request))
        made, maps = map_made(slug), maps_here()
        started, finished = _time(made.started), _time(made.finished)
        judge = oversight.MODELS.get(made.model, made.model)
        about = ", ".join(
            part
            for part in (
                f"Snapshot {made.ref}" if made.ref else "",
                f"analyzed with {judge}" if judge else "",
            )
            if part
        )
        times = ""
        if made.state == oversight.BY_HAND and finished:
            times = f"Written {place.when(finished)}."
        elif started:
            times = f"Started {place.when(started)}"
            if finished and made.state != oversight.MAKING:
                times += f", finished {place.when(finished)}"
            times += "."
        where = f"Project folder: {made.repo}." if made.repo else ""
        if made.sample:
            where = "Sample project included with the app."
        what = " ".join(
            part for part in (where, f"{capital(about)}." if about else "", times) if part
        )
        figures = []
        if made.state != oversight.MAKING and made.started:
            if made.cost_usd is not None:
                label = "list price for all model calls"
                if made.unread_usd:  # calls that were billed and left no answer
                    label = (
                        f"list price, including {pages.usd(made.unread_usd)} for replies that"
                        " couldn't be read"
                    )
                figures.append((pages.usd(made.cost_usd), label))
            figures.append((f"{made.logs:,}", "sessions read"))
            figures.append((f"{made.answers:,}", "answers saved"))
        fields, back = None, None
        local = place.local if place.front and place.local is not None else None
        if made.sample and place.front and place.sample is not None:
            back = (f"{prefix}/demo", made.name)
        elif made.local and local is not None and local.here and local.group(made.local):
            back = (f"{prefix}/projects/{made.local}", made.name)
        if made.sample:
            sample = place.sample
            if made.slug != FINISHED and sample is not None and sample.has_git:
                model = made.model or oversight.DEFAULT_MODEL
                again = Wanted(ref=sample.branch, model=model, sessions=str(sample.projects))
                fields = map_fields(again)
        elif made.repo and back is None:  # a project's own page is where it is made again
            fields = map_fields(
                Wanted(made.repo, made.name_typed, made.ref, made.model, made.codex)
            )
        view = {
            "slug": made.slug,
            "note": made.note,
            "title": f"{pages.MAPS} of {made.name}",
            "state": made.state,
            "state_words": pages.MAP_STATE_WORDS.get(made.state, made.state),
            "what": what,
            "why": made.why,
            "ready": made.ready,
            "running": made.state == oversight.MAKING,
            "pages": list(oversight.PAGES.items()),
            "lines": maps.said(slug),
            "count": map_count(slug),
            "failed": made.failed if made.state != oversight.MAKING else 0,
            "figures": figures,
            "fields": fields,
            "back": back,
            "where": (
                f"This map's folder is {maps.short(maps.folder / made.slug)}. Its sessions are"
                " made up, so nothing in it is private."
                if made.sample
                else f"This map's folder ({maps.short(maps.folder / made.slug)}) contains your"
                f" session text and the model's output. {pages.MAP_PRIVATE}"
            ),
        }
        return pages.map_page(site, view, place.token(request))

    @router.get("/maps/{slug}/files/{key}/{name}")
    def map_file(request: Request, slug: str, key: str, name: str) -> FileResponse:
        """One of a map's pages as the prototype wrote it, or a file one of them loads: for
        whoever has the key these pages put in its address."""
        maps = maps_here()
        if not secrets.compare_digest(key.encode(), maps.key.encode()):
            raise HTTPException(404, "There is no such page.")
        try:
            path, kind = maps.file(slug, name)
        except MapError as error:
            raise HTTPException(404, capital(str(error))) from error
        origin = f"{request.url.scheme}://{request.url.netloc}"
        policy = MAP_POLICY.format(origin=origin)
        headers = {**MAP_HEADERS, "Content-Security-Policy": policy}
        return FileResponse(path, media_type=kind, headers=headers)

    @router.get("/maps/{slug}/{page}", response_class=HTMLResponse)
    def map_frame(request: Request, slug: str, page: str) -> str:
        """One of a map's three pages, in a frame under the pages' bar."""
        need_runner(at(request))
        made = map_made(slug)
        if page not in oversight.PAGES or not made.ready:
            raise HTTPException(404, "That map has no such page yet.")
        view = {
            "slug": made.slug,
            "name": made.name,
            "page": page,
            "pages": list(oversight.PAGES.items()),
            "key": maps_here().key,
            "sample": made.sample,
            "note": made.note,
            # The map the sample came with: who answered in it.
            "by": place.sample.map_by if made.slug == FINISHED and place.sample else "",
        }
        return pages.map_frame_page(site, view)

    # The front: the list of projects, a project's page, the study's page, and the results

    def front_here() -> None:
        if not place.front:
            raise HTTPException(404, "Not offered here")

    def uploads_here() -> bool:
        """Whether a log uploaded here goes to a project: the front's pages, on a machine
        whose projects they list, with somewhere to keep it."""
        return place.front and place.local is not None and place.local.uploads is not None

    def local_here() -> LocalLogs:
        front_here()
        if place.local is None:
            raise HTTPException(404, "Not offered here")
        return place.local

    def sample_here() -> Sample:
        """The sample project, written into the data folder if it isn't there yet."""
        front_here()
        if place.sample is None:
            raise HTTPException(404, "Not offered here")
        try:
            place.sample.ensure()
        except SampleError as error:
            raise HTTPException(500, capital(str(error)) + ".") from error
        return place.sample

    def shelved(sample: Sample) -> Made | None:
        """The map the sample comes with, among the maps here; None where it can't be
        shown: no maps are, or the prototype's pages aren't in this checkout."""
        data = sample.finished()
        if place.maps is None or data is None:
            return None
        record = {"name": sample.name, "sample": True, "note": sample.map_note}
        try:
            return place.maps.made(FINISHED) if place.maps.shelve(FINISHED, data, record) else None
        except (OSError, MapError):
            return None

    def made_here() -> list[Made]:
        """The maps made on this machine: not the one the sample project came with."""
        maps = place.maps
        return [m for m in maps.listed() if m.slug != FINISHED] if maps is not None else []

    def going() -> dict:
        """What is going on now, for a page to say: the run in progress, the map being made."""
        job = place.current()
        making = place.maps.current if place.maps is not None else None
        named = None
        if making is not None:
            record = making.record
            address = f"{prefix}/maps/{making.slug}"
            if record.get("sample"):
                address = f"{prefix}/demo"
            elif record.get("local"):
                address = f"{prefix}/projects/{record['local']}"
            named = (address, str(record.get("name") or making.slug))
        return {"running": job.name if job else "", "making": named}

    def shown_sample() -> Shown:
        """The sample project, as a project the pages show."""
        sample = sample_here()
        project = sample.logs.project(sample.project)
        return Shown(
            address=f"{prefix}/demo",
            name=sample.name,
            logs=sample.logs,
            folders=(sample.project,),
            count=project.count if project is not None else 0,
            changed=project.changed if project is not None else None,
            checkout=str(sample.repo) if sample.has_git else "",
            sample=sample,
        )

    def shown_group(local: LocalLogs, group: Group) -> Shown:
        return Shown(
            address=f"{prefix}/projects/{group.key}",
            name=group.name,
            logs=local,
            folders=group.folders,
            count=group.count,
            changed=group.changed,
            path=group.path,
            checkout=group.checkout,
            key=group.key,
            group=group,
        )

    def shown_local(key: str) -> Shown:
        """One of this machine's projects, by its key; 404 when there is no such one."""
        local = local_here()
        group = local.group(key) if local.here else None
        if group is None:
            raise HTTPException(404, "That project doesn't exist on this computer")
        return shown_group(local, group)

    def sessions_of(shown: Shown, most: int = MOST_LISTED) -> list[Found]:
        """A project's sessions, the newest first."""
        if shown.group is not None:
            return shown.logs.sessions(shown.group, most)
        project = shown.logs.project(shown.folders[0], most)
        return list(project.logs) if project is not None else []

    def maps_of(shown: Shown, listed: Sequence[Made] | None = None) -> list[Made]:
        """The maps made of a project: the one being made first, then the latest. The
        sample's own come before the one it came with."""
        maps = place.maps
        if maps is None or shown.scratch or shown.uploaded:
            return []
        listed = maps.listed() if listed is None else listed
        if shown.sample is not None:
            found = [made for made in listed if made.sample and made.slug != FINISHED]
            shelf = shelved(shown.sample)
            if shelf is not None and shelf.ready:
                found.append(shelf)
        else:
            # A map from before the pages kept which project it was of goes by its folder.
            members = shown.group.members if shown.group is not None else ()
            folders = {shown.checkout, *(member.ran.partition(WORKTREES)[0] for member in members)}
            was = set()
            for folder in folders - {""}:
                with contextlib.suppress(OSError):
                    was.add(maps.short(Path(folder).resolve()))
            found = [
                made
                for made in listed
                if not made.sample
                and (made.local == shown.key or (not made.local and made.repo in was))
            ]
        return sorted(found, key=lambda made: made.state != oversight.MAKING)

    def strip_of(shown: Shown, found: Sequence[Made] | None = None) -> dict:
        """A project's strip under the bar: its name, and its pages side by side. Oversight by
        feature and the code reader are a map's own pages, so they are there once it has one.
        `found`: the project's maps, where the caller has them already."""
        to = shown.address
        if shown.scratch:
            tabs = [("sessions", "Sessions", to, shown.count)]
        else:
            found = maps_of(shown) if found is None else found
            its = []
            if any(made.ready for made in found):
                its = [
                    ("queue", oversight.BY_FEATURE, f"{to}/queue", None),
                    ("reader", oversight.PAGES["reader"], f"{to}/reader", None),
                ]
            tabs = [
                ("scorecard", pages.MAPS, to, None),
                *its,
                ("sessions", "Sessions", f"{to}/sessions", shown.count),
            ]
        tag = "Sample project" if shown.sample is not None else "Uploaded" if shown.uploaded else ""
        # A page's title has its whole name where the strip has a shorter one.
        titles = {"queue": oversight.PAGES["queue"]}
        return {"name": shown.name, "tag": tag, "tabs": tabs, "titles": titles}

    def of_entry(entry: OwnEntry | None, groups: Sequence[Group] | None = None) -> Shown | None:
        """The project a session brought in came from, where it is one the pages show.
        `groups`: this machine's projects, where the caller has them already."""
        detail = entry.detail if entry is not None else {}
        if not place.front:
            return None
        try:
            if detail.get("sample") and place.sample is not None:
                return shown_sample()
            local = place.local
            key, folder = str(detail.get("local") or ""), str(detail.get("project") or "")
            if local is None or not local.here or not (key or folder):
                return None
            groups = local.groups() if groups is None else groups
            group = next((group for group in groups if group.key == key), None)
            # One brought in before the pages put a repository's folders together.
            group = group or next((group for group in groups if folder in group.folders), None)
            return shown_group(local, group) if group is not None else None
        except HTTPException:
            return None

    def project_of(session_ids: Sequence[str]) -> Shown | None:
        """The project some sessions are of, by their IDs: the ones a run read. None unless
        they were all brought in from one project's page."""
        if not place.front or place.own is None or not session_ids:
            return None
        brought_in = {entry.session_id: entry for entry in place.own.entries()}
        return shown_for([brought_in.get(session_id) for session_id in session_ids])

    def shown_for(entries: Sequence[OwnEntry | None]) -> Shown | None:
        if not place.front or any(entry is None for entry in entries):
            return None
        local = place.local
        groups = local.groups() if local is not None and local.here else []  # looked up once
        found = {}
        for entry in entries:
            shown = of_entry(entry, groups)
            if shown is None:  # one that is no project's: the page is no one project's
                return None
            found[shown.address] = shown
        return next(iter(found.values())) if len(found) == 1 else None

    def strip_of_sessions(session_ids: Sequence[str]) -> str:
        """The strip of the project some sessions are of, for a page about them: with it the
        project's map is one step away. Empty unless they are all one project's."""
        shown = project_of(session_ids)
        return front.project_bar(site, strip_of(shown), "sessions") if shown is not None else ""

    def came_from(shown: Shown | None) -> tuple[str, str]:
        """The way back from a session brought in, on the front: to the sessions of the
        project it is of, where it is of one, and to the list otherwise."""
        if shown is None:
            return f"{prefix}/sessions", "Back to the sessions brought in"
        to = shown.address if shown.scratch else f"{shown.address}/sessions"
        return to, "Back to sessions"

    def a_day(moment: datetime | None) -> str:
        """The day something was last worked in, by this machine's clock: Dec 16, with the
        year when it isn't this one."""
        if moment is None:
            return ""
        here = moment.astimezone()
        year = "" if here.year == datetime.now().astimezone().year else f", {here.year}"
        return f"{here:%b} {here.day}{year}"

    def project_rows() -> list[tuple[Group, dict]]:
        """This machine's projects, each with what a list says of it: its page's address,
        its name, a tag and a note where one is needed, how many sessions it has, the day of
        the last, and where its map stands (None: it has none)."""
        local = place.local
        listed = place.maps.listed() if place.maps is not None else []
        groups = local.groups() if local is not None and local.here else []
        named = Counter(group.name.lower() for group in groups)
        rows = []
        for group in groups:
            shown = shown_group(local, group)
            found = maps_of(shown, listed)
            stands = None
            if found and found[0].state == oversight.MAKING:
                stands = ("running", "Analyzing")
            elif found:
                stands = ("ready", "Map ready") if found[0].ready else ("part", "Incomplete")
            note = ""
            if group.scratch:
                note = SCRATCH_ABOUT
            elif named[group.name.lower()] > 1:  # two of one name: where each is
                note = group.path
            rows.append(
                (
                    group,
                    {
                        "address": shown.address,
                        "name": group.name,
                        "tag": "Uploaded" if group.uploaded else "",
                        "note": note,
                        "count": group.count,
                        "when": a_day(group.changed),
                        "map": stands,
                    },
                )
            )
        return rows

    def sample_address() -> str:
        if place.sample is None:
            return ""
        with contextlib.suppress(HTTPException):
            return shown_sample().address
        return ""

    def research_address() -> str:
        """Where the sample's research decisions are: on the pages as your own computer has
        them, which is where they are a trial."""
        return f"{prefix}/research/sample" if place.front else ""

    def projects_view() -> dict:
        """The first page: the three steps, the way into the first of them, and the projects
        someone has already brought this far: the ones with a map, and the ones uploaded."""
        rows = project_rows()
        local = place.local
        takes = place.own is not None and place.own.can_add
        return {
            **going(),
            "projects": [row for group, row in rows if row["map"] or group.uploaded],
            # What Claude Code saved here: not what was uploaded, wherever that was put.
            "found": sum(
                member.count for group, _ in rows for member in group.members if not member.uploaded
            ),
            "choose": f"{prefix}/upload" if local is not None else "",
            "upload": bool(local is not None and takes and uploads_here()),
            "sample": sample_address(),
            "research": research_address(),
            "outside": site.outside,
            "study": site.study,
        }

    def choose_view(typed: str = "") -> dict:
        """The first step's page: the sessions Claude Code has saved on this machine, a
        project at a time, each with its newest few as its files' first words show them; and
        the way to bring a file from somewhere else."""
        local = local_here()
        rows = project_rows()
        words = plain(typed).split()
        picks, scratch = [], None

        def with_files(group: Group, row: dict) -> dict:
            newest = local.sessions(group, PREVIEWED)
            files = [{"when": place.when(log.changed), "starts": log.starts} for log in newest]
            return {**row, "files": files}

        for group, row in rows:
            if group.scratch:
                scratch = with_files(group, row) if not words else None
            elif all(word in plain(group.name) for word in words):
                picks.append((group, row))
        shown = [with_files(group, row) for group, row in picks[:MOST_CHOICES]]
        login = place.claude_login()
        takes = place.own is not None and place.own.can_add
        return {
            **going(),
            "projects": shown,
            "more": len(picks) - len(shown),
            "scratch": scratch,
            "typed": typed,
            "where": local.where,
            "login": login.problem if login is not None and place.maps is not None else "",
            "upload": {"most_files": MOST_FILES} if takes and uploads_here() else None,
            "sample": sample_address(),
            "outside": site.outside,
            "study": site.study,
        }

    def map_shown(shown: Shown, made: Made, maps: Maps) -> dict:
        """A project's map, as its page shows it."""
        at_ = _time(made.finished or made.started)
        judge = oversight.MODELS.get(made.model, made.model)
        note = about = ""
        if made.slug == FINISHED and shown.sample is not None:
            by = f"Sample map, {shown.sample.map_by}"
            about = shown.sample.map_note
        else:
            by = f"Analyzed {a_day(at_)} with {judge}" if at_ else f"Analyzed with {judge}"
            if made.logs:
                read = "1 session" if made.logs == 1 else f"{made.logs:,} sessions"
                about = f"Read {read} on {place.when(at_)}." if at_ else f"Read {read}."
            if made.state not in (oversight.MADE, oversight.BY_HAND, oversight.MAKING):
                note = "From the last complete analysis."
            elif at_ is not None and shown.changed is not None and shown.changed > at_:
                note = "This project has newer sessions. Analyze again to include them."
        return {
            "slug": made.slug,
            "state": made.state,
            "state_words": pages.MAP_STATE_WORDS.get(made.state, made.state),
            "ready": made.ready,
            "running": made.state == oversight.MAKING,
            "by": by,
            "about": about,
            "note": note,
            "why": made.why,
            "failed": made.failed if made.state != oversight.MAKING else 0,
            "count": map_count(made.slug),
            "stage": map_stage(made.slug),
            "part": map_part(made.slug),
            "lines": maps.said(made.slug) if made.state == oversight.MAKING else [],
            "key": maps.key,
        }

    def project_view(
        request: Request,
        shown: Shown,
        tab: str = "scorecard",
        problem: str = "",
        result: tuple[str, Sequence[str]] | None = None,
        go_on: str = "",
        picked: str = "",
        typed: str = "",
    ) -> dict:
        """A project's page: its map, or the way to make it, and its sessions. `picked` is
        the map asked for by name, where the project has more than one; `typed` is the
        folder just given for its code, where that wasn't one."""
        sample, maps = shown.sample, place.maps
        if shown.scratch:
            tab = "sessions"
        found = maps_of(shown)
        if tab in ("queue", "reader") and not any(made.ready for made in found):
            tab = "scorecard"  # a map's own pages, and there is no map: the way to make one
        made = next((m for m in found if m.slug == picked), None) or (found[0] if found else None)
        login = place.claude_login()
        cannot = ""
        if maps is None:
            cannot = "Oversight maps aren't available in this setup."
        elif not maps.here:
            cannot = oversight.NO_PROTOTYPE
        elif sample is not None and not sample.has_git:
            cannot = f"The sample can't be analyzed here because {NO_GIT}."
        elif shown.uploaded:
            cannot = "This project's code wasn't found on this computer."
        elif not shown.checkout:
            cannot = "None of this project's folders are on this computer anymore."
        elif login is None:
            cannot = "The analysis runs through Claude Code, which isn't set up here."
        elif login.problem:
            cannot = login.problem
        sessions = "1 session" if shown.count == 1 else f"{shown.count:,} sessions"
        notices = []
        said = followed.get(shown.address) or {}
        if said.get("pending") and made is not None and made.state == oversight.MAKING:
            notices.append(("Turn labeling starts when the map is done.", ""))
        elif said.get("problem"):
            notices.append((said["problem"], "warn"))
        elif said.get("run"):
            notices.append((f"Turn labels for {said['sessions']} are under Sessions.", ""))
        added = request.query_params.get("up", "")
        if added.isdigit() and 0 < int(added) <= MOST_FILES:  # just uploaded, as its page says
            count = "1 session" if added == "1" else f"{int(added)} sessions"
            them = "it" if added == "1" else "them"
            again = f" Analyze again to include {them} in the map." if made is not None else ""
            notices.append((f"Uploaded {count}.{again}", ""))
        text = SAMPLE_TEXT if sample is not None else YOUR_TEXT
        signed_in = login.words if login is not None else ""
        view = {
            **strip_of(shown, found),
            "address": shown.address,
            "tab": tab,
            "scratch": shown.scratch,
            "no_code": shown.uploaded,
            "typed": typed,
            # The projects whose code is on this machine: one of them may be the code an
            # uploaded project's sessions are about, and is picked with a press.
            "known": [
                (group.key, group.name)
                for group in (shown.logs.groups() if shown.uploaded else [])
                if group.checkout
            ][:MOST_CHOICES],
            "count": shown.count,
            "map": map_shown(shown, made, maps) if made is not None and maps is not None else None,
            "others": [
                (
                    f"{shown.address}?map={other.slug}",
                    "Sample map"
                    if other.slug == FINISHED
                    else f"{oversight.MODELS.get(other.model, other.model)} map",
                )
                for other in found
                if made is not None and other.slug != made.slug
            ],
            "can": not cannot,
            "cannot": cannot,
            "models": list(oversight.MODELS.items()),
            "model": made.model
            if made is not None and made.model in oversight.MODELS
            else oversight.DEFAULT_MODEL,
            "most": MOST_FILES,
            "calls": bool(direct_judge()) and place.own is not None and place.own.can_add,
            "on_a_plan": bool(login is not None and login.on_a_plan),
            "what": WHAT_A_MAP_IS.format(sessions=sessions),
            "sends": SENDS.format(what="The analysis", text=text, login=signed_in),
            "sends_labels": SENDS.format(what="Labeling", text=text, login=signed_in),
            "details": [],
            "notices": notices,
            "problem": problem,
            "result": result,
            "go_on": go_on,
        }
        if not cannot and maps is not None and login is not None:
            limit = (
                f" The analysis stops automatically at {pages.usd(maps.limit_usd)}."
                if maps.limit_usd is not None
                else ""
            )
            pays = MAP_ON_A_PLAN if login.on_a_plan else MAP_BILLED
            reads = READS_SAMPLE if sample is not None else READS
            view["details"] = [reads, f"{pays}{limit}", KEPT]
            fields = pages._map_fields(map_fields(wanted_of(shown, view["model"])))
            token = pages._token(place.token(request))
            view["check"] = (
                f'<form method=post action="{prefix}/maps/check">{token}{fields}'
                "<button class=link>Preview what will be read</button></form>"
            )
        if tab != "sessions":
            return view

        # Its sessions. A session's log goes on being written, and each copy brought in is a
        # session on the list. The latest copy is the one a run's link goes by; it is the
        # one to read only while the log is as long as it was then.
        viewer = at(request)
        listed: dict[str, OwnEntry] = {}
        for entry in place.own.entries() if place.own is not None else []:
            for origin in entry.origin_ids:
                listed[origin] = entry
        ran = runs()
        last: dict[str, Run] = {}
        for run in ran:  # the newest first: the run that read a session last
            for session_id in run.session_ids:
                last.setdefault(session_id, run)
        rows, theirs = [], set()
        for log in sessions_of(shown):
            entry = listed.get(_bare(log.session))
            read_by, as_it_is = None, False
            if entry is not None:
                theirs.add(entry.session_id)
                as_it_is = entry.detail.get("bytes") == log.size
                run = last.get(entry.session_id)
                if run is not None and viewer.sees(entry.session_id):
                    read_by = (run.name, place.when(run.started))
            rows.append(
                {
                    "key": log.key,
                    "when": place.when(log.changed),
                    "where": ", ".join(
                        part
                        for part in (log.tree, f"branch {log.branch}" if log.branch else "")
                        if part
                    ),
                    "starts": log.starts,
                    "number": entry.number if entry is not None and as_it_is else None,
                    "run": read_by,
                }
            )
        can_judge = place.own is not None and place.own.can_add
        placed = shown.group.members if shown.group is not None else ()
        view.update(
            logs=rows,
            runs=[row_of(run) for run in ran if theirs & set(run.session_ids)],
            judge=can_judge,
            direct=bool(direct_judge()),
            no_judge="" if can_judge else "Sessions can't be opened or labeled here.",
            # The uploaded sessions that are here because someone said this is their code,
            # and all that were uploaded: those can be removed from the pages.
            placed=sum(member.count for member in placed if member.placed),
            uploaded=sum(member.count for member in placed if member.uploaded),
        )
        return view

    def bring_from(shown: Shown, keys: Sequence[str]) -> tuple[list[int], list[tuple[str, str]]]:
        """Bring a project's logs in, by the keys its page lists them under. Returns the
        numbers they have on the list of sessions brought in, and a line for each that isn't
        on it, with why. A log that is there already is found, not copied again."""
        own = own_here(adding=True)
        logs = shown.logs
        when = {}
        for ticked in keys:  # all of them first: one that isn't this project's stops the lot
            if ticked.partition("/")[0] not in shown.folders:
                raise LocalError("that session isn't part of this project")
            path = logs.check(ticked)
            with contextlib.suppress(OSError):
                when[ticked] = place.when(datetime.fromtimestamp(path.stat().st_mtime, UTC))
        numbers, left = [], []
        for ticked in keys:
            folder = ticked.partition("/")[0]
            detail = {"sample": True} if shown.sample is not None else {"project": folder}
            detail["project_name"] = shown.name
            if shown.key:
                detail["local"] = shown.key
            try:
                file, data = logs.read(ticked)
            except LocalError as error:  # gone, or grown, since it was checked
                left.append((when.get(ticked, ""), why_not(str(error))))
                continue
            # On the list it goes by its project and when it was last written, as on the
            # project's page: its file's name is kept with it.
            label = f"{shown.name}, as of {when.get(ticked, 'earlier')}"
            done = own.add([Log(data, UPLOADED, label, detail={**detail, "log": file})])
            del data
            entry = done.listed[0]
            if entry is None:
                left.append((when.get(ticked, ""), why_not(done.outcomes[0])))
            else:
                numbers.append(entry.number)
        return numbers, left

    def project_response(request: Request, shown: Shown, tab: str, status: int = 200, **more):
        view = project_view(request, shown, tab, **more)
        page = front.project_page(site, view, place.token(request))
        return HTMLResponse(page, status_code=status)

    async def read_from(request: Request, shown: Shown):
        """Open one of a project's sessions to read: it is brought in first, if it isn't."""
        need_runner(at(request))
        fields = await form(request)
        asked = one(fields, "read")
        try:
            numbers, left = await run_in_threadpool(bring_from, shown, [asked])
            problem = "" if numbers else f"That session can't be opened. {left[0][1]}"
        except PoolError as error:
            problem = "The session wasn't opened. " + capital(settings.redact(str(error))) + "."
        if problem:
            return project_response(request, shown, "sessions", 409, problem=problem)
        return RedirectResponse(f"{prefix}/sessions/own/{numbers[0]}", status_code=303)

    async def judge_from(request: Request, shown: Shown):
        """Give a project's ticked sessions to a judge: they are brought in, and the page
        that says what a run on them would send and cost is next. Nothing is sent by this."""
        need_runner(at(request))
        fields = await form(request)
        keys = list(dict.fromkeys(str(ticked) for ticked in fields.get("log") or []))

        def bring() -> tuple[list[int], list[tuple[str, str]]]:
            if not keys:
                raise OwnError("select at least one session")
            if len(keys) > MOST_FILES:
                raise OwnError(f"select up to {MOST_FILES} sessions at a time")
            return bring_from(shown, keys)

        viewer = at(request)
        model = one(fields, "model")
        # One press sends them, where a judge is asked through Claude Code on this machine.
        # Whoever asks to see first what that would send and cost gets that page instead.
        direct = bool(direct_judge()) and one(fields, "first") != "1"
        try:
            numbers, left = await run_in_threadpool(bring)
        except PoolError as error:
            problem = "Labeling didn't start. " + capital(settings.redact(str(error))) + "."
            return project_response(request, shown, "sessions", 409, problem=problem)
        if left:  # some can't be read: say which, and offer to go on with the rest
            count = len(numbers)
            said = (
                "None of the selected sessions can be labeled."
                if not count
                else f"{count} of the {len(keys)} selected sessions can be labeled."
            )
            return project_response(
                request,
                shown,
                "sessions",
                200 if count else 409,
                result=(
                    said,
                    [f"Session from {when}: {why}" if when else why for when, why in left],
                ),
                go_on=judge_address(numbers),
            )
        if not direct:
            return RedirectResponse(judge_address(numbers), status_code=303)
        asked = {
            "judge": [direct_judge(model)],
            "own": [str(number) for number in numbers],
            "episodes": ["own"],
            "collection": [""],
            "mine": ["on"],  # asked for on the project's page, which says where they go
        }
        try:
            name = await run_in_threadpool(start, asked, viewer)
        except (RunError, PromptError, ScoringError) as error:
            problem = "Labeling didn't start. " + capital(settings.redact(str(error))) + "."
            return project_response(request, shown, "sessions", 409, problem=problem)
        return RedirectResponse(f"{prefix}/runs/{name}", status_code=303)

    # What came of the judge's calls asked for along with a project's map, by the project's
    # address: that they wait for the map, the run they are, or why there is none.
    followed: dict[str, dict] = {}

    def calls_after(shown: Shown, model: str, viewer: Viewer) -> Callable[[MapJob], None]:
        """What is done when the project's map has ended, where the judge's calls were asked
        for too: its newest sessions are brought in and given to the judge that asks the
        same model through Claude Code."""

        def then(job: MapJob) -> None:
            said = followed.setdefault(shown.address, {})
            said.pop("pending", None)
            if job.state != oversight.MADE:
                said["problem"] = "Turn labeling didn't start because the analysis didn't finish."
                return
            try:
                keys = [found.key for found in sessions_of(shown, MOST_FILES)]
                numbers, left = bring_from(shown, keys)
                if not numbers and left:  # the first one's reason stands for the rest
                    when, why = left[0]
                    first = f"Session from {when}: {why}" if when else why
                    raise RunError(f"none of the project's sessions could be opened. {first}")
                if not numbers:
                    raise RunError("the project has no sessions to label")
                asked = {
                    "judge": [direct_judge(model)],
                    "own": [str(number) for number in numbers],
                    "episodes": ["own"],
                    "collection": [""],
                    "mine": ["on"],  # asked for on the project's page, which says where they go
                }
                name = start(asked, viewer)
                count = len(numbers)
                if shown.count > count:
                    read = f"the {count:,} most recent of {shown.count:,} sessions"
                else:
                    read = "1 session" if count == 1 else f"{count:,} sessions"
                said.update(run=name, sessions=read)
            except (PoolError, RunError, PromptError, ScoringError, MapError, OSError) as error:
                why = capital(settings.redact(str(error))).rstrip(".")
                said["problem"] = f"Turn labeling didn't start. {why}."

        return then

    async def analyze(request: Request, shown: Shown):
        """Make the project's map, with the model picked: the one step its page asks for.
        What it would read is looked at again here, and what keeps it from being made is
        said on the page."""
        viewer = at(request)
        need_runner(viewer)
        fields = await form(request)
        maps = maps_here()
        model = one(fields, "model") or oversight.DEFAULT_MODEL
        calls = one(fields, "calls") == "on" and bool(direct_judge())

        def begin() -> str:
            if shown.scratch or not shown.checkout:
                raise MapError("this project's code isn't on this computer")
            wanted = wanted_of(shown, model)
            if wanted.ref == oversight.USUAL_REF:
                wanted = replace(wanted, ref=maps.usual_ref(wanted.repo))
            found = maps.look(wanted, place.claude_login(fresh=True))
            if not found.ready:
                raise MapError(" ".join(found.problems))
            with place.admission:
                if place.current() is not None:
                    raise MapError("Turn labeling is running. Wait for it to finish.")
                then = calls_after(shown, model, viewer) if calls else None
                slug = maps.start(found, then).slug
            followed[shown.address] = {"pending": True} if calls else {}
            return slug

        try:
            await run_in_threadpool(begin)
        except MapError as error:
            problem = "The analysis didn't start. " + capital(str(error))
            return project_response(request, shown, "scorecard", 409, problem=problem)
        return RedirectResponse(shown.address, status_code=303)

    async def stop_analyzing(request: Request, shown: Shown):
        need_runner(at(request))
        await form(request)
        maps = maps_here()
        for made in maps_of(shown):
            if made.state == oversight.MAKING:
                maps.stop(made.slug)
        return RedirectResponse(shown.address, status_code=303)

    async def code_of(request: Request, shown: Shown, take_out: bool = False):
        """Say where the code of a project of uploaded sessions is: a folder of a git
        repository on this machine. Its sessions are that repository's from then on, so the
        page that is next is that project's. `take_out`: the other way, for the uploaded
        sessions that are in a project because someone said so."""
        need_runner(at(request))
        fields = await form(request)
        local = local_here()
        folders = shown.group.placed if take_out else shown.folders
        typed = "" if take_out else one(fields, "folder")[:1000]
        where = typed
        try:
            if not take_out and not shown.uploaded:
                raise LocalError("this project's code is already on this computer")
            picked = "" if take_out else one(fields, "project")
            if picked:  # one of this machine's projects, picked from the page's list of them
                other = local.group(picked)
                if other is None or not other.checkout:
                    raise LocalError("that project has no code on this computer")
                where = other.checkout
            if not take_out and not where:
                raise LocalError("choose a project or enter a folder")
            if not folders:
                raise LocalError("this project has no linked sessions")
            await run_in_threadpool(local.place, folders, where)
        except LocalError as error:
            problem = capital(settings.redact(str(error))) + "."
            tab = "sessions" if take_out else "scorecard"
            return project_response(request, shown, tab, 409, problem=problem, typed=typed)
        # Where those sessions are now: the project that has their folder.
        now = next((g for g in local.groups() if folders[0] in g.folders), None)
        to = f"{prefix}/projects/{now.key}" if now is not None else f"{prefix}/"
        return RedirectResponse(to, status_code=303)

    async def forget_uploads(request: Request, shown: Shown):
        """Remove a project's uploaded sessions from these pages: the logs as they were
        uploaded, and the copies that were converted. The page asks for a tick first: there
        is no getting them back but by uploading them again."""
        need_runner(at(request))
        fields = await form(request)
        local = local_here()
        members = shown.group.members if shown.group is not None else ()
        folders = [member.folder for member in members if member.uploaded]

        def remove() -> int:
            if not folders:
                raise LocalError("this project has no uploaded sessions")
            if one(fields, "sure") != "on":
                raise LocalError("check the box to confirm. Removed sessions can't be recovered")
            own = place.own
            theirs = [
                entry.number
                for entry in (own.entries() if own is not None else [])
                if entry.detail.get("project") in folders
            ]
            if theirs:
                own.remove(theirs)
            return local.forget(folders)

        try:
            await run_in_threadpool(remove)
        except PoolError as error:
            problem = "Nothing was removed. " + capital(settings.redact(str(error))) + "."
            return project_response(request, shown, "sessions", 409, problem=problem)
        # The project is still there if it has sessions of the machine's own.
        still = local.group(shown.key) if shown.key else None
        to = f"{prefix}/projects/{still.key}/sessions" if still is not None else f"{prefix}/"
        return RedirectResponse(to, status_code=303)

    def a_tab(tab: str) -> str:
        if tab not in ("queue", "reader", "sessions"):
            raise HTTPException(404, "That project page doesn't exist")
        return tab

    @router.get("/projects", response_class=HTMLResponse)
    def list_projects(request: Request) -> str:
        need_runner(at(request))
        local_here()
        return front.projects_page(site, projects_view())

    @router.get("/upload", response_class=HTMLResponse)
    def choose_sessions(request: Request, q: str = "") -> str:
        """The first step: the sessions on this machine to choose from, and the way to
        bring a file from somewhere else."""
        need_runner(at(request))
        return front.choose_page(site, choose_view(q[:200]), place.token(request))

    @router.get("/projects/{key}", response_class=HTMLResponse)
    def one_project(request: Request, key: str, picked: str = Query("", alias="map")):
        need_runner(at(request))
        return project_response(request, shown_local(key), "scorecard", picked=picked)

    @router.get("/projects/{key}/{tab}", response_class=HTMLResponse)
    def a_projects_page(request: Request, key: str, tab: str, picked: str = Query("", alias="map")):
        need_runner(at(request))
        return project_response(request, shown_local(key), a_tab(tab), picked=picked)

    @router.post("/projects/{key}/analyze")
    async def analyze_a_project(request: Request, key: str):
        return await analyze(request, shown_local(key))

    @router.post("/projects/{key}/stop")
    async def stop_analyzing_a_project(request: Request, key: str):
        return await stop_analyzing(request, shown_local(key))

    @router.post("/projects/{key}/code")
    async def say_where_a_projects_code_is(request: Request, key: str):
        return await code_of(request, shown_local(key))

    @router.post("/projects/{key}/uncode")
    async def take_uploaded_sessions_out(request: Request, key: str):
        return await code_of(request, shown_local(key), take_out=True)

    @router.post("/projects/{key}/forget")
    async def remove_a_projects_uploaded_sessions(request: Request, key: str):
        return await forget_uploads(request, shown_local(key))

    @router.post("/projects/{key}/read")
    async def read_a_projects_session(request: Request, key: str):
        return await read_from(request, shown_local(key))

    @router.post("/projects/{key}/judge")
    async def judge_a_projects_sessions(request: Request, key: str):
        return await judge_from(request, shown_local(key))

    @router.get("/demo", response_class=HTMLResponse)
    def demo(request: Request, picked: str = Query("", alias="map")):
        need_runner(at(request))
        return project_response(request, shown_sample(), "scorecard", picked=picked)

    @router.get("/demo/{tab}", response_class=HTMLResponse)
    def a_page_of_the_demo(request: Request, tab: str, picked: str = Query("", alias="map")):
        need_runner(at(request))
        return project_response(request, shown_sample(), a_tab(tab), picked=picked)

    @router.post("/demo/analyze")
    async def analyze_the_sample(request: Request):
        return await analyze(request, shown_sample())

    @router.post("/demo/stop")
    async def stop_analyzing_the_sample(request: Request):
        return await stop_analyzing(request, shown_sample())

    @router.post("/demo/read")
    async def read_a_sample_session(request: Request):
        return await read_from(request, shown_sample())

    @router.post("/demo/judge")
    async def judge_the_samples_sessions(request: Request):
        return await judge_from(request, shown_sample())

    @router.get("/research/sample", response_class=HTMLResponse)
    def research_sample(
        number: str = Query("", alias="set"), kind: str = "", origin: str = "", show: str = ""
    ) -> str:
        """The research decisions of the made-up research project the app comes with: no
        session of anyone's is read for it, and nothing is sent anywhere. `set` asks for the
        list behind one of the page's numbers, of one `kind` of decision or one `origin`
        only, and `show` for the rows it doesn't count, or all of them."""
        front_here()
        where = {"address": research_address(), "sample": True}
        if not number:
            return front.research_page(site, {**research.overview(research.load()), **where})
        listed = research.listing(research.load(), number, kind, origin, show)
        if listed is None:
            raise HTTPException(404, "No such list")
        return front.research_list_page(site, {**listed, **where})

    @router.get("/outside", response_class=HTMLResponse)
    def outside_data(request: Request) -> HTMLResponse:
        front_here()
        need_runner(at(request))
        return sessions_page(request, outside=True)

    # SWE-chat by project: the repositories of the release, and one's sessions

    def day(moment: datetime | None) -> str:
        """The day a session started, as the release says it: Sep 14, 2026."""
        return "unknown" if moment is None else f"{moment:%b} {moment.day}, {moment.year}"

    def month(moment: datetime | None) -> str:
        return "" if moment is None else f"{moment:%b %Y}"

    def judge_new_address(numbers: Sequence[int]) -> str:
        """Where new sessions are given to a judge, by their numbers on the list. On a
        machine with no Docent key and a judge reached through Claude Code, the page that
        says what a run by that judge would send and cost; otherwise the form for a run,
        where the judge is picked."""
        ticked = [("new", number) for number in numbers]
        judge = direct_judge()
        if judge and not settings.docent_api_key:
            fields = [("judge", judge), *ticked, ("episodes", "own"), ("collection", "")]
            return f"{prefix}/cost?{urlencode(fields)}"
        return f"{prefix}/new?{urlencode([('from', 'list'), *ticked])}"

    def release_projects_page(request: Request, typed: str) -> HTMLResponse:
        pool = pool_here()
        view: dict = {"release": pool.revision[:8], "typed": typed, "projects": []}
        try:
            found = pool.projects()
        except PoolError as error:
            view["problem"] = (
                "The release's projects can't be listed: " + settings.redact(str(error)) + "."
            )
            return HTMLResponse(front.swe_chat_page(site, view), status_code=409)
        words = plain(typed).split()
        # The one with the most sessions of the kind that converts first.
        order = sorted(found, key=lambda one: (-one.labelled, -one.sessions, one.name.lower()))
        for project in order:
            if all(word in plain(project.name) for word in words):
                view["projects"].append(
                    {
                        "address": f"{prefix}/outside/swe-chat/{project.number}",
                        "name": project.name,
                        "words": plain(project.name),
                        "count": project.sessions,
                        "labelled": project.labelled,
                        "listed": project.listed,
                        "first": month(project.first),
                        "last": month(project.last),
                    }
                )
        return HTMLResponse(front.swe_chat_page(site, view))

    def release_project_page(
        request: Request,
        number: int,
        status: int = 200,
        problem: str = "",
        result: tuple[str, Sequence[str]] | None = None,
        go_on: str = "",
    ) -> HTMLResponse:
        """A project of the release: its sessions, with what was just done about them."""
        pool = pool_here()
        try:
            about, rows, held = pool.project(number)
        except NoSuchProject as error:
            raise HTTPException(404, "The release has no project with that number") from error
        except PoolError as error:
            view = {
                "release": pool.revision[:8],
                "problem": "The project can't be listed: " + settings.redact(str(error)) + ".",
            }
            return HTMLResponse(front.swe_chat_page(site, view), status_code=409)
        viewer = at(request)
        last: dict[str, Run] = {}
        for run in runs():  # the newest first: the run that read a session last
            for session_id in run.session_ids:
                last.setdefault(session_id, run)
        shown = []
        for row in rows[:MOST_LISTED]:
            run = last.get(row.session_id) if row.number is not None else None
            sees = run is not None and viewer.sees(row.session_id)
            shown.append(
                {
                    "place": row.place,
                    "when": day(row.started),
                    "agent": row.agent,
                    "prompts": row.prompts,
                    "number": row.number,
                    "run": (run.name, place.when(run.started)) if sees else None,
                }
            )
        view = {
            "release": pool.revision[:8],
            "name": about.name,
            "address": f"{prefix}/outside/swe-chat/{number}",
            "rows": shown,
            "count": len(rows),
            "labelled": about.labelled,
            "held": held,
            "first": month(about.first),
            "last": month(about.last),
            "most": MOST_TAKEN,
            "can_add": pool.can_add and bool(settings.hf_token),
            "problem": problem,
            "result": result,
            "go_on": go_on,
        }
        page = front.swe_chat_project_page(site, view, place.token(request))
        return HTMLResponse(page, status_code=status)

    def places_of(values: Sequence[str]) -> list[int]:
        """The places a form names, as numbers: none of them when one isn't a number."""
        if not all(str(value).isdigit() for value in values):
            raise PoolError("that isn't one of this project's sessions")
        return [int(value) for value in dict.fromkeys(values)]

    @router.get("/outside/swe-chat", response_class=HTMLResponse)
    def release_projects(request: Request, q: str = "") -> HTMLResponse:
        front_here()
        need_runner(at(request))
        return release_projects_page(request, q[:200])

    @router.get("/outside/swe-chat/{number}", response_class=HTMLResponse)
    def release_project(request: Request, number: int) -> HTMLResponse:
        front_here()
        need_runner(at(request))
        return release_project_page(request, number)

    @router.post("/outside/swe-chat/{number}/read")
    async def read_a_release_session(request: Request, number: int):
        """Open one of a project's sessions to read: it is downloaded and converted first,
        if it isn't on the list yet."""
        front_here()
        need_runner(at(request))
        fields = await form(request)
        pool = pool_here(adding=True)
        try:
            asked = places_of([one(fields, "read")])
            taken = await run_in_threadpool(pool.take, number, asked)
            problem = ""
            if not taken.numbers:
                problem = f"That session can't be read here: {taken.left[0][1]}."
        except NoSuchProject as error:
            raise HTTPException(404, "The release has no project with that number") from error
        except PoolError as error:
            problem = "The session wasn't opened: " + settings.redact(str(error)) + "."
        if problem:
            return await run_in_threadpool(release_project_page, request, number, 409, problem)
        return RedirectResponse(f"{prefix}/sessions/new/{taken.numbers[0]}", status_code=303)

    @router.post("/outside/swe-chat/{number}/judge")
    async def judge_a_release_projects_sessions(request: Request, number: int):
        """Give a project's ticked sessions to a judge: the ones not on the list yet are
        downloaded and converted, and the page that says what a run would send and cost is
        next. Nothing goes to a model by this."""
        front_here()
        need_runner(at(request))
        fields = await form(request)
        pool = pool_here(adding=True)

        def take():
            ticked = places_of([str(value) for value in fields.get("session") or []])
            taken = pool.take(number, ticked)
            started = {row.place: row.started for row in pool.project(number)[1]}
            return ticked, taken, started

        try:
            ticked, taken, started = await run_in_threadpool(take)
        except NoSuchProject as error:
            raise HTTPException(404, "The release has no project with that number") from error
        except PoolError as error:
            problem = "Nothing was given to a judge: " + settings.redact(str(error)) + "."
            return await run_in_threadpool(release_project_page, request, number, 409, problem)
        if taken.left:  # some can't be read: say which, and offer to go on with the rest
            count = len(taken.numbers)
            said = (
                "None of the ticked sessions can be given to a judge."
                if not count
                else f"{count} of the {len(ticked)} ticked sessions can be given to a judge."
            )
            lines = [
                f"The session of {day(started[where])}: {why}."
                if where in started
                else f"A session: {why}."
                for where, why in taken.left
            ]
            return await run_in_threadpool(
                release_project_page,
                request,
                number,
                200 if count else 409,
                "",
                (said, lines),
                judge_new_address(taken.numbers) if count else "",
            )
        return RedirectResponse(judge_new_address(taken.numbers), status_code=303)

    @router.get("/study", response_class=HTMLResponse)
    def the_study(request: Request) -> str:
        front_here()
        job = place.current()
        token = place.token(request)
        return front.study_page(site, study_setup(), token, job.name if job else "")

    @router.get("/results", response_class=HTMLResponse)
    def results(request: Request) -> str:
        front_here()
        view = {
            **going(),
            "maps": [map_row(made) for made in made_here()] if place.maps is not None else None,
            "runs": [row_of(run) for run in runs()],
            "no_runs": front.no_runs_words(site.sample),
            "charged": place.charged + (place.charged_direct if place.claude_code else ""),
        }
        return front.results_page(site, view)

    app.include_router(router)


def create_app(
    settings: Settings,
    *,
    all_sessions: bool = False,
    max_usd: float = DEFAULT_MAX_USD,
    hosts: Sequence[str] = ("127.0.0.1", "localhost"),
    token: str | None = None,
    jobs: Jobs | None = None,
    convert: Callable[[Sequence[str]], tuple[bool, str]] = run_converter,
    new_release: str | None = NEW_RELEASE,
    pool: Pool | None = None,
    own: OwnSessions | bool = True,
    github: GitHub | None = None,
    local: LocalLogs | bool = True,
    claude_code: bool = True,
    maps: Maps | bool = True,
    sample: Sample | bool = True,
    front: bool = True,
) -> FastAPI:
    """The app for your own machine: the judge pages at the root, for whoever runs it.
    `new_release` is the SWE-chat release new sessions come from, by its commit; None, or the
    study's own release, leaves new sessions out. `own` is the list of sessions brought in
    (False: none are). `github` is where public repos are asked for the sessions Entire saved
    in them; without it only a file can be brought in. `local` is this machine's Claude Code
    logs, which the page finds a session in by its project's name (False: it doesn't look).
    `claude_code` says whether a judge reached through Claude Code can be run: it is asked
    under the login Claude Code has on this machine (False: only the judges Docent reaches).
    `maps` is where the oversight map is made and kept (False: not here): its judge is asked
    through Claude Code too, so there is none without that. `sample` is the sample project
    the pages come with, for their demo (False: none). `front`: the pages open on the list
    of projects (front.py); without it they are the study's pages, the runs first, as an
    app that hosts them has them."""
    app = FastAPI(title=pages.FRONT if front else "Judge runs", docs_url=None, redoc_url=None)
    # Only this machine's own address is answered, so a page on another site can't reach the
    # app by pointing a name of its own at 127.0.0.1.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(hosts))
    if pool is None and new_release and new_release != SWE_CHAT_REVISION:
        pool = Pool(settings, new_release)
    uploads = settings.data_dir / UPLOADS  # the logs uploaded to the pages (local.py)
    place = Place(
        settings,
        all_sessions=all_sessions,
        max_usd=max_usd,
        token=token,
        jobs=jobs,
        convert=convert,
        pool=pool,
        own=(OwnSessions(settings) if own is True else own) or None,
        github=github if own else None,
        local=((LocalLogs(uploads=uploads) if local is True else local) or None) if own else None,
        claude_code=claude_code,
        maps=(
            (Maps(settings, limit_usd=max_usd, uploads=uploads) if maps is True else maps) or None
        )
        if claude_code
        else None,
        sample=((Sample(settings) if sample is True else sample) or None) if own else None,
        front=front,
    )
    add_judge_routes(app, place)
    return app


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Comprehension analysis in a browser. Upload a project's sessions,"
        " analyze them, and see how much of the agent-written code you checked. Also includes"
        " a sample map, public datasets and the study's judge runs."
    )
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument(
        "--all-sessions",
        action="store_true",
        help="show the judge's labels on sessions outside the calibration set too: only for"
        " someone who isn't rating those sessions",
    )
    parser.add_argument(
        "--max-usd",
        type=float,
        default=DEFAULT_MAX_USD,
        help="refuse to send a run whose input costs more than this at list price",
    )
    parser.add_argument(
        "--new-release",
        default=NEW_RELEASE,
        metavar="COMMIT",
        help="the SWE-chat release new sessions are taken from, by its commit on Hugging Face"
        " (default: v2, of October 2026); an empty value leaves new sessions out",
    )
    parser.add_argument(
        "--no-github",
        action="store_true",
        help="don't offer pulling the sessions Entire.io saved in a public GitHub repo, on"
        " the page of public datasets",
    )
    parser.add_argument("--github", action="store_true", help=argparse.SUPPRESS)  # the default now
    args = parser.parse_args()

    import uvicorn

    try:
        app = create_app(
            load_settings(),
            all_sessions=args.all_sessions,
            max_usd=args.max_usd,
            new_release=args.new_release or None,
            github=None if args.no_github else GitHub(),
        )
    except PoolError as error:
        parser.error(str(error))
    print(f"{pages.FRONT}: http://127.0.0.1:{args.port}/  (Ctrl-C to stop)")
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
