"""The oversight map, made and read from the judge pages (docs/judge-ui.md).

The oversight map is the PI's prototype (explore/README.md): `explore/project_map.py` lays a
project's own agent sessions over one snapshot of its code, asks a judge what each thing the
human said did about each part of that code, and writes three pages: a scorecard, a review
queue and a code reader. By hand that is a command with the checkout and an output folder,
then a web server for the folder. Here the pages do both: they check what a map would read,
start the prototype as a program of its own, show how far it is, and serve the pages it wrote.

What holds here:

- The prototype is run as it is, from its own file. Nothing of it is changed or copied, so a
  map made from the pages is the map its command makes.
- Its judge is asked through Claude Code, under the login Claude Code has on this machine: the
  sessions' text goes to Anthropic, and nothing goes to Docent. The program is given none of
  this page's keys, and Claude Code none of the account's connectors or memory
  (`judge_claude_code.environment`), so the login that is asked is the one the check named. A
  map is started by a button, by whoever is at the page.
- A map's folder holds the sessions' text and the judge's answers. It is kept in the data
  folder, outside git. Its pages are served to this machine alone, at an address only these
  pages know, and boxed in: a script in them can't reach these pages, or call out anywhere.
- The program stops when it is told to, when its calls have cost more than the pages'
  limit, and when the pages themselves stop (oversight_child.py): it is never left asking a
  model with nobody there. A call counts toward the limit when it was billed, whether or not
  an answer could be read from its reply.
- An answer about a turn, and the grouping into areas, are made from the answers about the
  code (a file's parts, a session's claims). The prototype goes on when one of those calls
  fails, and keeps what it then makes without it. Made again, the call is asked again, but
  what was made without its answer would be used as it is: the parts it now names would
  stay marked as looked at by nobody, whatever the human did. So where such a call failed
  the last time, those later answers are set aside and asked again.
- An answer is used again only for what it was made from. The prototype keeps each answer
  in a file and doesn't ask again what it has a file for, by the file's name alone: after a
  session has gone on, the name can stand for another file's parts, and the grouping into
  areas for other parts. So a map's record keeps a fingerprint of what its answers were made
  from (the session logs, the Codex threads, the snapshot's commit, the prototype with its
  codebook). Made again with all of it as it was, a map asks only what wasn't answered: a
  map that was stopped goes on from where it stopped. With any of it changed, the answers
  are set aside and everything is asked again, and the page says so before it is started.

This is for the app on your own machine. A hosted app has no checkout, no logs and no login of
yours, and isn't given this.
"""

from __future__ import annotations

import contextlib
import glob
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path

from comprehension_analysis import judge_claude_code
from comprehension_analysis.config import Settings
from comprehension_analysis.judge_claude_code import Login
from comprehension_analysis.judge_ui.local import A_LOG, FOLDER_NAME, UPLOADED

FOLDER = "oversight-maps"  # in the data folder
RECORD = "judge-pages.json"  # what the pages keep of a map, in the map's own folder
SAID = "judge-pages.log"  # what the prototype printed, each time the pages ran it
LINKS = "sessions"  # in a map's folder: links to the folders whose sessions it reads
SCRIPT = Path(__file__).resolve().parents[3] / "explore" / "project_map.py"
CHILD = "comprehension_analysis.judge_ui.oversight_child"
PARENT = "JUDGE_PAGES_PID"  # tells the program which process to stop with
# The prototype's three pages, as the pages here name them, and the files they are made of.
PAGES = {"scorecard": "Scorecard", "queue": "Review queue", "reader": "Code reader"}
SERVED = {
    "scorecard.html": "text/html; charset=utf-8",
    "queue.html": "text/html; charset=utf-8",
    "reader.html": "text/html; charset=utf-8",
    "lib.js": "text/javascript; charset=utf-8",
    "data.js": "text/javascript; charset=utf-8",
}
# The judges the prototype can ask (its MAP_MODEL), by Claude Code's own names for them.
MODELS = {"haiku": "Haiku", "sonnet": "Sonnet"}
DEFAULT_MODEL = "haiku"
DEFAULT_REF = "origin/main"
# What a project's own page asks for in place of a snapshot: the first of these the checkout
# has. A form says which one itself.
USUAL_REF = "usual"
USUAL_REFS = ("origin/main", "origin/master", "main", "master", "HEAD")
# The files the prototype maps (its CODE_EXT): a test holds the two together.
CODE = (".py", ".js", ".ts", ".tsx", ".html", ".css", ".sh", ".sql")
REF = re.compile(r"^(?!.*\.\.)[A-Za-z0-9][A-Za-z0-9._/@^~-]{0,200}$")  # a commit, by a name of it
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,80}$")
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,100}$")
LINES = 400  # of what the prototype printed, kept for the page
REPLY = ".raw.json"  # ends the name of what Claude Code printed for a call, as kept
CUT_OFF_ANSWER = ".cut-off"  # added to the name of an answer that can't be read
EARLIER_ANSWER = ".earlier"  # and to one made from other sessions, another snapshot or rules
# What a map's answers are made from, as its record keeps a fingerprint of each, with how a
# page says that one isn't what it was when the answers were made.
MADE_FROM = {
    "sessions": "the sessions aren't what they were (one has gone on, or there are more or fewer)",
    "codex": "the Codex threads aren't what they were",
    "snapshot": "the snapshot is another commit",
    "rules": "the prototype or its codebook has changed",
}
NOT_KEPT = "what they were made from wasn't kept with them"
CODEBOOK = Path("docs") / "oversight-map-codebook.md"  # beside the prototype's folder
# What the program is given of this process's environment beside what Claude Code gets: how
# the GitHub command is signed in, and where this project's data and code are.
ALSO_PASSED_ON = (
    "GH_TOKEN",
    "GITHUB_TOKEN",
    "GH_HOST",
    "GH_CONFIG_DIR",
    "CA_DATA_DIR",
    "PYTHONPATH",
    "VIRTUAL_ENV",
)
# Where a map stands.
MAKING, MADE, STOPPED, FAILED, CUT_OFF, BY_HAND = (
    "making",
    "made",
    "stopped",
    "failed",
    "cut off",
    "by hand",
)
TURN_CALLS = re.compile(r"^turn calls to make: (\d+) of (\d+)")  # the prototype's own line
# What it prints first for a call that failed. Its calls are made several at a time, and the
# ones that fail at once print into each other's lines: `print` writes its arguments one by
# one, so another call's words can land anywhere between them (FAILED turnFAILED turn,
# FAILED turnaaaaaaaa 3 ...). These words are one argument and are always written whole, so
# a line is searched for every time it holds them, whatever comes before or after. In a
# traceback the prototype's own source line holds them too, after a quote: that isn't one.
A_FAILED_CALL = re.compile(r'(?<!")FAILED (parts|claims|turn|areas)')
# The calls whose answers the others are made from: about a file's parts, a session's claims.
FIRST = ("parts", "claims")
# What Claude Code says when a login's usage, or its spending limit, has run out.
USAGE_LIMIT = re.compile(r"(?i)\bhit your\b.*\blimit\b|\b(?:usage|spend(?:ing)?) limit\b")

NO_PROTOTYPE = (
    "The oversight map's prototype isn't in this checkout: there is no explore/project_map.py."
    " It is on the branch local-env-analysis."
)
NO_GH = "the GitHub command (gh) isn't on this machine"
# Why a map is made without the project's pull requests, and without its Codex threads.
GH_SIGNED_OUT = "the GitHub command isn't signed in (gh auth login)"
NO_GITHUB_REMOTE = "the checkout has no GitHub remote called origin"
NOT_ASKED_FOR = "As the form says."
NO_CODEX = "This machine has none."
NO_ZSTD = "Reading them needs the zstd command, which isn't on this machine."
BEING_MADE = "a map is being made: wait for it to finish, or stop it"
STILL_STOPPING = "the last map is still stopping: try again in a moment"
STOPPED_HERE = "It was stopped from this page."
HIT_A_LIMIT = (
    "Claude Code said the login had reached a usage limit, so calls failed. Its message says"
    " when the limit resets: making the map again then asks only for what is missing."
)
STOPPED_WITH_THE_PAGES = "The pages were stopped while it was being made, and it stopped with them."


class MapError(Exception):
    """Why a map can't be made, or isn't there, in the page's words."""


@dataclass(frozen=True)
class Wanted:
    """What the form asks for."""

    repo: str = ""  # the checkout's folder, as typed
    name: str = ""  # the project's name; empty: the repository's own
    ref: str = DEFAULT_REF  # the snapshot the sessions are laid over
    model: str = DEFAULT_MODEL
    codex: bool = True  # whether the project's Codex threads are read too
    # The projects folder the sessions are in; empty: this machine's own. Only the sample
    # project has another (sample.py), and no form gives one: the pages do.
    sessions: str = ""
    # The folders of the projects folder whose sessions are read, where the pages know which
    # they are (local.py puts a repository's together): those and no others. Empty: every
    # folder whose name holds the project's, which is the prototype's own rule. No form
    # gives these either.
    folders: tuple[str, ...] = ()
    local: str = ""  # the project's key among the pages, kept with the map


@dataclass(frozen=True)
class Folder:
    """A folder of the projects folder whose sessions a map would read."""

    name: str
    logs: int
    size: int


@dataclass(frozen=True)
class Made:
    """A map in the data folder, as the pages list it."""

    slug: str
    name: str
    state: str
    ready: bool  # whether its pages are there to open
    repo: str = ""  # with the home folder as ~
    ref: str = ""
    model: str = ""
    name_typed: str = ""  # what the form's name box held: empty when the name was found
    codex: bool = True
    logs: int = 0  # the sessions it read
    started: str = ""  # ISO times; empty where the pages didn't make it
    finished: str = ""
    answers: int = 0  # the judge's answers in its folder, from every time it was made
    # Claude Code's figure for them at list price, with what follows.
    cost_usd: float | None = None
    unread_usd: float = 0.0  # of it, for replies in the folder no answer could be read from
    failed: int = 0  # calls that failed the last time it was made
    why: str = ""  # why it stopped, where it did
    sample: bool = False  # whether it is of the sample project the pages come with
    note: str = ""  # what a page that opens it says first, where there is something to say
    local: str = ""  # the key of the project it was made of from that project's page


@dataclass(frozen=True)
class Look:
    """What a map would read and whether it can be made. Nothing has been asked or sent."""

    wanted: Wanted
    repo: str = ""  # the checkout, in full
    name: str = ""
    commit: str = ""  # the snapshot's commit: its short hash and its day
    code_files: int = 0
    project: str = ""  # which project it is, whatever folder it is checked out in
    pattern: str = ""  # the glob of the session logs, as the prototype is given it
    folders: tuple[Folder, ...] = ()
    codex: bool = False  # whether Codex threads are read
    no_codex: str = ""  # why not, where they aren't
    no_pull_requests: str = ""  # why the project's pull requests aren't read; empty: they are
    slug: str = ""
    made: Made | None = None  # the map of this name that is here already
    # What the map's answers would be made from: a fingerprint of each (MADE_FROM).
    made_from: tuple[tuple[str, str], ...] = ()
    answers: int = 0  # the answers in the map's folder now
    # Why those can't be used again: what has changed since they were made. Empty: they can.
    changed: tuple[str, ...] = ()
    # Of them, how many were made without the answer of a call that failed (about a file's
    # parts, or a session's claims), and are asked again with it. None where all are kept.
    later: int = 0
    problems: tuple[str, ...] = ()

    @property
    def ready(self) -> bool:
        return not self.problems

    @property
    def logs(self) -> int:
        return sum(folder.logs for folder in self.folders)

    @property
    def size(self) -> int:
        return sum(folder.size for folder in self.folders)


@dataclass
class MapJob:
    """A map this process is making, or made last: what the prototype has said, what its
    answers have cost, and how it ended."""

    slug: str
    folder: Path
    record: dict
    before: frozenset[str]  # the answers that were in the folder already
    started: datetime
    limit_usd: float | None = None
    lines: deque[str] = field(default_factory=lambda: deque(maxlen=LINES))
    state: str = MAKING
    why: str = ""
    costs: dict[str, float] = field(default_factory=dict)  # each new answer's cost, by file
    # What each reply of this time cost that no answer has been read from, by its file and
    # when it was written: a call that was billed and then failed, or one still being read.
    unread: dict[tuple[str, int], float] = field(default_factory=dict)
    # What Claude Code billed for each reply looked at this time, so that one is read once:
    # by its file, when it was written and its size (one caught half written is read again).
    billed: dict[tuple[str, int, int], float] = field(default_factory=dict)
    # The replies that were in the folder already, with when each was written: one that is
    # still as it was is of an earlier time, and isn't counted for this one.
    replies: Mapping[str, int] = field(default_factory=dict)
    failed: int = 0  # calls the prototype said failed
    failed_first: int = 0  # of them, the ones the other answers are made from (FIRST)
    turn_calls: tuple[int, int] | None = None  # how many it had to make for the turns, of all
    process: subprocess.Popen | None = None
    # What is done once the map has ended and its record is written, whoever asked for it.
    then: Callable[[MapJob], None] | None = None
    closed: bool = False  # whether the program has ended and its record is written
    # Held while what the program said, or what its answers cost, is added to or read: the
    # threads that follow the program add, and a page reads.
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @property
    def running(self) -> bool:
        return self.state == MAKING

    @property
    def said(self) -> list[str]:
        """What the program has printed, as far as it is kept."""
        with self.lock:
            return list(self.lines)

    @property
    def answers(self) -> int:
        """The answers that came back this time."""
        with self.lock:
            return len(self.costs)

    @property
    def spent(self) -> float:
        """Claude Code's figure at list price for the calls of this time: the answers, and
        the replies no answer could be read from."""
        with self.lock:
            return sum(self.costs.values()) + sum(self.unread.values())

    @property
    def turn_answers(self) -> int:
        """Of them, the ones about something the human said."""
        with self.lock:
            return sum(1 for name in self.costs if ".turn." in name)


def key_of(name: str) -> str:
    """What of a project's name decides the sessions a map reads: its letters and digits,
    in lower case, with a dash for anything else. It is what `Maps.pattern` looks for, so two
    names with one key read the same sessions."""
    return "".join(c.lower() if c.isascii() and c.isalnum() else "-" for c in name)


def mark_of(name: str, project: str) -> str:
    """A short mark of which project a map is of: its name's key, whole, and the project's
    own identity (`Maps._identity`). Two projects whose names read alike, or are the same,
    don't get one folder between them."""
    return hashlib.sha256(f"{key_of(name)}\n{project}".encode()).hexdigest()[:8]


def slug_of(name: str, model: str, mark: str = "") -> str:
    """A map's folder: the project's name as far as it reads well, the judge, and the mark of
    which project it is. Another judge's answers are another map's, and so are another
    project's: the prototype keeps what was answered, the grouping into areas too, and
    doesn't ask it again. Without a mark it is the folder as it was first named."""
    plain = re.sub(r"-+", "-", key_of(name)).strip("-")
    if not mark:
        return f"{plain[:60].strip('-') or 'project'}-{model}"
    return f"{plain[:48].strip('-') or 'project'}-{model}-{mark}"


def is_answer(name: str) -> bool:
    """Whether a file of a map's folder is one of the judge's answers, as the prototype keeps
    them: of a file's parts, a session's claims, a turn, or the areas."""
    if not name.endswith(".json") or name.endswith(".raw.json") or name == RECORD:
        return False
    return (
        name == "areas.json"
        or name.endswith(".claims.json")
        or ".parts." in name
        or (".turn." in name)
    )


def failed_calls(line: str) -> list[str]:
    """The calls a line of the prototype's output says failed, each by its kind (parts,
    claims, turn, areas), however many printed into the line: none for any other line."""
    return A_FAILED_CALL.findall(line)


def is_later(name: str) -> bool:
    """Whether an answer is one made from other answers: what a turn did about the parts and
    the claims, or the grouping of the parts into areas."""
    return is_answer(name) and (name == "areas.json" or ".turn." in name)


def cost_of(path: Path) -> float | None:
    """What Claude Code said an answer cost. None while the file is still being written."""
    try:
        meta = json.loads(path.read_text(encoding="utf-8")).get("_meta")
    except (OSError, ValueError, AttributeError):
        return None
    cost = meta.get("cost_usd") if isinstance(meta, dict) else None
    return float(cost) if isinstance(cost, int | float) and not isinstance(cost, bool) else 0.0


def tally(folder: Path) -> tuple[int, float]:
    """The answers in a map's folder, and Claude Code's figure for all of them."""
    costs = [cost_of(path) for path in _answers(folder)]
    return len(costs), sum(cost or 0.0 for cost in costs)


def _files(folder: Path) -> dict[str, Path]:
    """The files in a map's folder at one look, by name."""
    try:
        return {entry.name: entry for entry in folder.iterdir() if entry.is_file()}
    except OSError:
        return {}


def _answers(folder: Path) -> list[Path]:
    try:
        return [entry for entry in folder.iterdir() if is_answer(entry.name) and entry.is_file()]
    except OSError:
        return []


def answer_of(reply: str) -> str:
    """The answer the prototype reads from a reply it kept (`X.raw.json`): `X.json`. Empty
    for a file that isn't a reply to one of the judge's questions."""
    if not reply.endswith(REPLY):
        return ""
    answer = reply.removesuffix(REPLY) + ".json"
    return answer if is_answer(answer) else ""


def _replies(folder: Path) -> dict[str, int]:
    """The replies in a map's folder, each with when it was written."""
    found = {}
    with contextlib.suppress(OSError):
        for entry in folder.iterdir():
            if answer_of(entry.name):
                with contextlib.suppress(OSError):
                    found[entry.name] = entry.stat().st_mtime_ns
    return found


def reply_cost(path: Path) -> float:
    """What Claude Code billed for a call, by the reply the prototype kept of it. Nothing
    where the reply doesn't say: a call that never reached the model."""
    try:
        cost = json.loads(path.read_text(encoding="utf-8")).get("total_cost_usd")
    except (OSError, ValueError, AttributeError):
        return 0.0
    return float(cost) if isinstance(cost, int | float) and not isinstance(cost, bool) else 0.0


def _unread(files: Mapping[str, Path]) -> list[Path]:
    """Of the files in a map's folder, the replies that no answer was read from. The
    prototype keeps what Claude Code printed for a call before it reads it. A reply it can't
    read (cut short, or not in the shape asked for) leaves no answer: the prototype says the
    call failed and goes on, and the call was billed all the same."""
    return [
        entry for name, entry in files.items() if answer_of(name) and answer_of(name) not in files
    ]


def fingerprint(paths: Iterable[Path]) -> str:
    """One fingerprint of some files: of each one's name and of all it holds, whatever order
    they come in. A file that can't be read counts as one that holds nothing."""
    whole = hashlib.sha256()
    for path in sorted(paths, key=lambda path: (path.name, str(path))):
        held = hashlib.sha256()
        with contextlib.suppress(OSError), open(path, "rb") as file:
            for block in iter(lambda: file.read(1 << 20), b""):
                held.update(block)
        whole.update(f"{path.name}\0{held.hexdigest()}\n".encode())
    return whole.hexdigest()


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Maps:
    """The oversight maps in the data folder, and the way one is made."""

    def __init__(
        self,
        settings: Settings,
        *,
        script: Path | None = None,
        projects: Path | None = None,
        uploads: Path | None = None,
        home: Path | None = None,
        environ: Mapping[str, str] | None = None,
        limit_usd: float | None = None,
        python: str | None = None,
        cwd: Path | None = None,
        every: float = 2.0,
        key: str | None = None,
        grace: float = 5.0,
    ) -> None:
        self.settings = settings
        self.script = script or SCRIPT
        self.home = home or Path.home()
        self.projects = projects or self.home / ".claude" / "projects"
        # Where the logs uploaded to the pages are kept, laid out like the projects folder
        # (local.py): a project's map reads its uploaded sessions from there.
        self.uploads = uploads
        self.environ = os.environ if environ is None else environ
        self.limit_usd = limit_usd  # where a map stops by itself; None: nowhere
        self.python = python or sys.executable
        self.cwd = cwd  # where the program runs; None: where the pages do
        self.every = every  # seconds between looks at what a map being made has cost
        self.grace = grace  # seconds a stopped program's calls have to end by themselves
        # What a map's pages are asked for by, in their address: another site's page, which
        # can't know it, can't load them. It isn't the token the pages' forms carry.
        self.key = key or secrets.token_urlsafe(16)
        self._lock = threading.Lock()
        self._writing = threading.Lock()  # a map's record is written by one thread at a time
        self._job: MapJob | None = None

    # What is here

    @property
    def folder(self) -> Path:
        """Where the maps are kept, a folder each."""
        return self.settings.data_dir / FOLDER

    @property
    def here(self) -> bool:
        """Whether the prototype is in this checkout."""
        return self.script.is_file()

    def short(self, path: str | Path) -> str:
        """A path as the pages write it, with the home folder as ~."""
        path, home = str(path), str(self.home)
        return "~" + path[len(home) :] if path == home or path.startswith(home + "/") else path

    @property
    def current(self) -> MapJob | None:
        """The map being made, if one is: they are made one at a time."""
        job = self._job
        return job if job is not None and job.running else None

    def of(self, slug: str) -> MapJob | None:
        """This process's job for a map: the one being made, or the last one it made."""
        job = self._job
        return job if job is not None and job.slug == slug else None

    def listed(self) -> list[Made]:
        """The maps in the data folder, the latest first."""
        try:
            folders = [entry for entry in self.folder.iterdir() if entry.is_dir()]
        except OSError:
            return []
        found = [made for folder in folders if (made := self._made(folder)) is not None]
        return sorted(found, key=lambda made: made.started or made.finished, reverse=True)

    def made(self, slug: str) -> Made:
        """The map called `slug`."""
        found = self._made(self.folder / slug) if SLUG.match(slug or "") else None
        if found is None:
            raise MapError("there is no such map on this machine")
        return found

    def _made(self, folder: Path) -> Made | None:
        if not SLUG.match(folder.name) or folder.is_symlink() or not folder.is_dir():
            return None
        ready = all((folder / name).is_file() for name in SERVED)
        try:
            record = json.loads((folder / RECORD).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            record = None
        if not isinstance(record, dict):
            if not ready:
                return None
            # A map the prototype's own command wrote here: its pages can still be opened.
            written = datetime.fromtimestamp((folder / "data.js").stat().st_mtime, UTC)
            return Made(
                folder.name,
                folder.name,
                BY_HAND,
                True,
                finished=written.isoformat(timespec="seconds"),
            )
        state, why = str(record.get("state") or MADE), str(record.get("why") or "")
        job = self.of(folder.name)
        if job is not None:  # this process made it last, and knows how that stands
            state, why = job.state, job.why
        elif state == MAKING:
            # Its record was left saying so: the program stops when the pages do.
            state, why = CUT_OFF, STOPPED_WITH_THE_PAGES
        cost = record.get("cost_usd")
        return Made(
            slug=folder.name,
            name=str(record.get("name") or folder.name),
            state=state,
            ready=ready,
            repo=str(record.get("repo") or ""),
            ref=str(record.get("ref") or ""),
            model=str(record.get("model") or ""),
            name_typed=str(record.get("name_typed") or ""),
            codex=bool(record.get("codex", True)),
            logs=int(record.get("logs") or 0),
            started=str(record.get("started") or ""),
            finished=str(record.get("finished") or ""),
            answers=int(record.get("answers") or 0),
            cost_usd=float(cost) if isinstance(cost, int | float) else None,
            unread_usd=float(record.get("unread_usd") or 0.0),
            failed=job.failed if job is not None else int(record.get("failed") or 0),
            why=why,
            sample=bool(record.get("sample")),
            note=str(record.get("note") or ""),
            local=str(record.get("local") or ""),
        )

    def shelve(self, slug: str, data: Path, record: Mapping) -> bool:
        """Put a map that was made elsewhere among the maps here, under `slug`: what the
        prototype wrote for it (`data`, its data.js), the prototype's own pages as this
        checkout has them, and `record`, what the pages say of it. Done again, it brings the
        pages up to date. False where the prototype's pages aren't in this checkout."""
        source = self.script.parent / "pages"
        names = [name for name in SERVED if name != "data.js"]
        if not SLUG.match(slug) or not all((source / name).is_file() for name in names):
            return False
        folder = self.folder / slug
        with self._writing:
            folder.mkdir(parents=True, exist_ok=True)
            for name, path in [*((name, source / name) for name in names), ("data.js", data)]:
                held = path.read_bytes()
                kept = folder / name
                if not kept.is_file() or kept.read_bytes() != held:
                    kept.write_bytes(held)
            written = json.dumps({"state": MADE, **record}, indent=1)
            kept = folder / RECORD
            if not kept.is_file() or kept.read_text(encoding="utf-8") != written:
                kept.write_text(written, encoding="utf-8")
        return True

    def file(self, slug: str, name: str) -> tuple[Path, str]:
        """One of a map's pages, or a file one of them loads: where it is, and what it is
        served as. Only the prototype's own five names are, and only from a map's folder."""
        kind = SERVED.get(name)
        if kind is None or not SLUG.match(slug or ""):
            raise MapError("there is no such page")
        folder = self.folder / slug
        path = folder / name
        try:
            inside = path.resolve().parent == folder.resolve() and not folder.is_symlink()
        except OSError:
            inside = False
        if not inside or not path.is_file():
            raise MapError("that map has no such page yet")
        return path, kind

    def said(self, slug: str) -> list[str]:
        """What the prototype printed the last time the pages made this map."""
        job = self.of(slug)
        if job is not None:
            return job.said
        if not SLUG.match(slug or ""):
            return []
        try:
            kept = (self.folder / slug / SAID).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        last = kept.rsplit("\n--- ", 1)[-1].splitlines()[1:]  # after the last run's heading
        return last[-LINES:]

    # What a map would read

    def _run(self, command: list[str], seconds: float = 30) -> tuple[int, str]:
        """A command's exit code and what it printed; -1 when it couldn't be run."""
        try:
            done = subprocess.run(
                command,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=seconds,
                env=self._environment({"GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0"}),
                stdin=subprocess.DEVNULL,
            )
        except (OSError, subprocess.TimeoutExpired):
            return -1, ""
        return done.returncode, done.stdout.strip()

    def _has(self, command: str) -> bool:
        return shutil.which(command, path=self.environ.get("PATH")) is not None

    def _environment(self, more: Mapping[str, str] | None = None) -> dict[str, str]:
        """What the program, and the commands it starts, run with: what a judge reached
        through Claude Code is given, and what the GitHub command and this project's own
        settings go by. No key of this page's, and nothing that names another login."""
        kept = judge_claude_code.environment(self.environ)
        kept.pop("CLAUDE_CODE_MAX_OUTPUT_TOKENS", None)  # the prototype's calls keep their own
        for name in ALSO_PASSED_ON:
            if self.environ.get(name):
                kept[name] = self.environ[name]
        return {**kept, **(more or {})}

    def pattern(self, name: str, projects: str | Path = "") -> str:
        """The glob of the sessions of a project called `name`: the logs in every folder of
        the projects folder whose name holds it, in either case. Claude Code names a folder
        for the path its session ran in, with a dash for what isn't a letter or a digit.
        `projects` is the projects folder, where it isn't this machine's own."""
        held = "".join(f"[{c}{c.upper()}]" if c.isalpha() else c for c in key_of(name))
        return f"{glob.escape(str(projects or self.projects))}/*{held}*/{A_LOG}"

    def _logs(self, wanted: Wanted, name: str) -> tuple[str, list[str]]:
        """The session logs a map of `wanted` reads, and the pattern that takes them in:
        the logs of the folders it names, or of every folder whose name holds the
        project's. With folders named there is no pattern yet: `start` links them."""
        if not wanted.folders:
            pattern = self.pattern(name, wanted.sessions)
            return pattern, sorted(glob.glob(pattern))
        logs = []
        for folder in wanted.folders:
            if FOLDER_NAME.match(folder):
                logs += glob.glob(f"{glob.escape(str(self._at(wanted, folder)))}/{A_LOG}")
        return "", sorted(logs)

    def _at(self, wanted: Wanted, folder: str) -> Path:
        """Where a folder of sessions a map reads is: among the uploads when it is named
        as one of theirs, in the projects folder otherwise."""
        if self.uploads is not None and folder.startswith(UPLOADED) and not wanted.sessions:
            return self.uploads / folder
        return Path(wanted.sessions or self.projects) / folder

    def _link(self, folder: Path, wanted: Wanted) -> str:
        """Link the folders a map reads into the map's own folder, and return the pattern
        that takes in their logs and no others. The prototype is given one pattern, and the
        folders of a project have no name in common."""
        links = folder / LINKS
        try:
            links.mkdir(exist_ok=True)
            for entry in list(links.iterdir()):  # the last time's
                if not entry.is_symlink():
                    raise MapError(f"{self.short(entry)} isn't a link the pages made")
                entry.unlink()
            for place, name in enumerate(wanted.folders, 1):
                if FOLDER_NAME.match(name):
                    (links / f"{place:03d}-{name}"[:200]).symlink_to(self._at(wanted, name), True)
        except OSError as error:
            raise MapError(f"the project's sessions couldn't be linked: {error}") from error
        return f"{glob.escape(str(links))}/*/{A_LOG}"

    def look(self, wanted: Wanted, login: Login | None) -> Look:
        """Check what a map of `wanted` would read. Commands are asked what is here (git,
        gh), and `login` is what Claude Code said of itself. No model is asked."""
        problems: list[str] = []
        if not self.here:
            problems.append(NO_PROTOTYPE)
        if wanted.model not in MODELS:
            problems.append("That judge isn't one the map can ask.")
        if login is None:
            problems.append("Claude Code isn't used here, and the map's judge is asked through it.")
        elif login.problem:
            problems.append(login.problem)
        no_pull_requests = ""
        if not self._has("gh"):
            no_pull_requests = NO_GH
        elif self._run(["gh", "auth", "status"])[0] != 0:
            no_pull_requests = GH_SIGNED_OUT

        found = Look(wanted, no_pull_requests=no_pull_requests)
        repo, problem = self._checkout(wanted.repo)
        if repo is None:
            return replace(found, problems=(*problems, problem))
        git = ["git", "-C", str(repo)]
        remote = self._run([*git, "remote", "get-url", "origin"])[1]
        if not no_pull_requests and "github.com" not in remote:
            found = replace(found, no_pull_requests=NO_GITHUB_REMOTE)
        # The prototype's own rule for a name: the repository's on its remote, else the folder's.
        name = wanted.name.strip() or re.sub(r"\.git$", "", remote.rsplit("/", 1)[-1]) or repo.name
        if not NAME.match(name):
            problems.append(
                "The project's name can hold letters, digits, spaces, dots and dashes. Type one"
                " in the name box."
            )
            return replace(found, repo=str(repo), problems=tuple(problems))
        found = replace(found, repo=str(repo), name=name)
        commit, files = self._snapshot(git, wanted.ref, problems)
        project = self._identity(git, wanted.ref, repo, remote) if commit else ""
        slug = self._slug(name, wanted.model, project, repo)
        found = replace(found, project=project, slug=slug)
        pattern, logs = self._logs(wanted, name)
        folders = self._folders(logs)
        if not folders and wanted.folders:
            problems.append("This project has no Claude Code session on this machine any more.")
        elif not folders:
            problems.append(
                f"No Claude Code session of a project called {name} is on this machine:"
                f" {self.short(wanted.sessions or self.projects)} has no folder whose name"
                " holds it. Type the name its folders go by in the name box."
            )
        no_codex = (
            NOT_ASKED_FOR
            if not wanted.codex
            else NO_CODEX
            if not (self.home / ".codex" / "state_5.sqlite").is_file()
            else ""
            if self._has("zstd")
            else NO_ZSTD
        )
        current = self.current
        if current is not None:
            problems.append(BEING_MADE.capitalize() + ".")
        with contextlib.suppress(MapError):
            found = replace(found, made=self.made(slug))
        if commit:
            made_from = self._made_from(git, wanted.ref, logs, name, codex=not no_codex)
            kept = _answers(self.folder / slug)
            answers = len(kept)
            changed = self._changed(self.folder / slug, made_from) if answers else ()
            later = 0
            if not changed and self._first_failed(self.folder / slug, kept):
                later = sum(is_later(path.name) for path in kept)
            found = replace(
                found,
                made_from=tuple(made_from.items()),
                answers=answers,
                changed=changed,
                later=later,
            )
        return replace(
            found,
            commit=commit,
            code_files=files,
            pattern=pattern,
            folders=tuple(folders),
            codex=not no_codex,
            no_codex=no_codex,
            problems=tuple(problems),
        )

    def usual_ref(self, folder: str) -> str:
        """The snapshot a map of the checkout in `folder` is made of when nobody says: the
        main branch as its remote has it, or failing that as the checkout does."""
        repo = self._checkout(folder)[0]
        if repo is not None:
            git = ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet"]
            for ref in USUAL_REFS:
                if self._run([*git, f"{ref}^{{commit}}"])[0] == 0:
                    return ref
        return DEFAULT_REF

    def checkout(self, folder: str) -> str:
        """Why a map can't be made of a folder: it isn't there, or isn't a git checkout.
        Empty when it can be looked at further."""
        return self._checkout(folder)[1]

    def _checkout(self, typed: str) -> tuple[Path | None, str]:
        """The folder that was typed, if it is a git checkout on this machine; or why not."""
        typed = typed.strip()
        if not typed:
            return None, "Type the folder the project is in."
        if typed == "~" or typed.startswith("~/"):
            typed = str(self.home) + typed[1:]
        path = Path(typed)
        if not path.is_absolute():
            return None, "Give the project's folder in full, from / or from ~."
        try:
            path = path.resolve()
            there = path.is_dir()
        except OSError:
            there = False
        if not there:
            return None, f"There is no folder {self.short(path)} on this machine."
        if self._run(["git", "-C", str(path), "rev-parse", "--git-dir"])[0] != 0:
            return None, (
                f"{self.short(path)} isn't a git checkout. The map lays the sessions over a"
                " snapshot of the code, which it reads from git."
            )
        return path, ""

    def _snapshot(self, git: list[str], ref: str, problems: list[str]) -> tuple[str, int]:
        """The snapshot's commit, in a few words, and how many of its files the map reads."""
        if not REF.match(ref):
            problems.append("The snapshot is a branch, a tag or a commit, by its name.")
            return "", 0
        if self._run([*git, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"])[0] != 0:
            others = [
                other
                for other in ("origin/main", "origin/master", "main", "master", "HEAD")
                if other != ref
                and self._run([*git, "rev-parse", "--verify", "--quiet", f"{other}^{{commit}}"])[0]
                == 0
            ]
            there = f" It has {', '.join(others)}." if others else ""
            problems.append(f"The checkout has no snapshot called {ref}.{there}")
            return "", 0
        commit = self._run([*git, "log", "-1", "--format=%h %ad", "--date=short", ref])[1]
        listed = self._run([*git, "ls-tree", "-r", "--name-only", ref], seconds=120)[1]
        files = sum(1 for path in listed.splitlines() if path.endswith(CODE))
        if not files:
            kinds = ", ".join(CODE)
            problems.append(f"The snapshot {ref} has no file of the kinds the map reads ({kinds}).")
        return commit, files

    def _identity(self, git: list[str], ref: str, repo: Path, remote: str) -> str:
        """Which project the checkout is of, the same from every clone and working tree of
        it: the commit its snapshot's history starts from. A clone cut short has no such
        commit, and goes by where it was cloned from, or failing that by its folder."""
        if self._run([*git, "rev-parse", "--is-shallow-repository"])[1] != "true":
            first = self._run([*git, "rev-list", "--max-parents=0", ref], seconds=120)[1].split()
            if first:
                return f"starts at {min(first)}"
        where = re.sub(r"^[A-Za-z][A-Za-z0-9+.-]*://", "", remote)  # however it is reached,
        where = re.sub(r"^[^/:@]*@", "", where)  # and whoever by
        where = re.sub(r"\.git$", "", where).replace(":", "/").lower()
        return f"cloned from {where}" if where else f"in {repo}"

    def _slug(self, name: str, model: str, project: str, repo: Path) -> str:
        """The map's folder. A map made before folders carried the project's mark keeps the
        folder it has, when its record says it is of this checkout and this name: its
        answers aren't left behind."""
        first = self.folder / slug_of(name, model)
        try:
            record = json.loads((first / RECORD).read_text(encoding="utf-8"))
            same = record.get("repo") == self.short(repo)
            if same and key_of(str(record.get("name") or "")) == key_of(name):
                return first.name
        except (OSError, ValueError, AttributeError):
            pass
        return slug_of(name, model, mark_of(name, project))

    def _made_from(
        self, git: list[str], ref: str, logs: Sequence[str], name: str, codex: bool
    ) -> dict[str, str]:
        """What a map's answers are made from, each as a fingerprint (MADE_FROM): the session
        logs it reads, the project's Codex threads where they are read, the snapshot's
        commit, and the prototype's own files with its codebook."""
        commit = self._run([*git, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"])[1]
        rules = [*self.script.parent.glob("*.py"), self.script.parent.parent / CODEBOOK]
        return {
            "sessions": fingerprint(Path(path) for path in logs),
            "codex": fingerprint(self._codex_threads(name)) if codex else "",
            "snapshot": commit.strip(),
            "rules": fingerprint(path for path in rules if path.is_file()),
        }

    def _codex_threads(self, name: str) -> list[Path]:
        """The Codex threads the prototype reads for a project of this name, by its own rule
        (`codex_threads` there): the ones Codex's list has as started in a folder whose path
        holds the name."""
        listed = self.home / ".codex" / "state_5.sqlite"
        try:
            base = sqlite3.connect(f"{listed.as_uri()}?mode=ro", uri=True)
            try:
                rows = base.execute(
                    "select rollout_path from threads where cwd like ?", (f"%{name}%",)
                ).fetchall()
            finally:
                base.close()
        except (sqlite3.Error, ValueError):
            return []
        found = []
        for (kept,) in rows:
            for path in (Path(str(kept)), Path(f"{kept}.zst")):
                if path.is_file():
                    found.append(path)
                    break
        return found

    @staticmethod
    def _changed(folder: Path, made_from: Mapping[str, str]) -> tuple[str, ...]:
        """Why the answers in a map's folder can't be used again for a map made from
        `made_from`: which of it isn't what the folder's record says they were made from.
        Empty when all of it is. A folder whose record doesn't say (a map from before the
        pages kept it, or one the prototype's own command wrote) has answers nobody can
        vouch for."""
        try:
            was = json.loads((folder / RECORD).read_text(encoding="utf-8")).get("made_from")
        except (OSError, ValueError, AttributeError):
            was = None
        if not isinstance(was, dict) or not was:
            return (NOT_KEPT,)
        return tuple(why for key, why in MADE_FROM.items() if was.get(key) != made_from.get(key))

    @staticmethod
    def _first_failed(folder: Path, answers: Sequence[Path]) -> bool:
        """Whether an answer the others are made from is missing from a map's folder: a call
        about a file's parts or a session's claims failed the last time it was made, as its
        record says, or its answer is there and can't be read (cut off while it was
        written). A record from before the pages kept which calls failed says only that some
        did: then it is taken that one of these may have."""
        if any(not is_later(path.name) and cost_of(path) is None for path in answers):
            return True
        try:
            record = json.loads((folder / RECORD).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        if not isinstance(record, dict):
            return False
        first = record.get("failed_first")
        return bool(first if isinstance(first, int) else record.get("failed"))

    def _folders(self, logs: Sequence[str]) -> list[Folder]:
        """The folders those logs are in, with how many each has and how large."""
        found: dict[str, list[int]] = {}
        for path in logs:
            try:
                size = os.path.getsize(path)
            except OSError:
                continue
            count = found.setdefault(os.path.basename(os.path.dirname(path)), [0, 0])
            count[0] += 1
            count[1] += size
        return [Folder(name, logs, size) for name, (logs, size) in found.items()]

    # Making one

    def start(self, look: Look, then: Callable[[MapJob], None] | None = None) -> MapJob:
        """Start the prototype on what `look` found, as a program of its own. Refused while
        another map is being made, and when the look found a problem. `then` is called with
        the job once the map has ended, however it ended."""
        if not look.ready:
            raise MapError(look.problems[0])
        with self._lock:
            if self.current is not None:
                raise MapError(BEING_MADE)
            if self._job is not None and not self._job.closed:
                raise MapError(STILL_STOPPING)
            folder = self.folder / look.slug
            try:
                folder.mkdir(parents=True, exist_ok=True)
            except OSError as error:
                raise MapError(f"the map's folder couldn't be made: {error}") from error
            started = datetime.now(UTC)
            pattern = self._link(folder, look.wanted) if look.wanted.folders else look.pattern
            record = {
                "name": look.name,
                "name_typed": look.wanted.name.strip(),
                "repo": self.short(look.repo),
                "project": look.project,
                "ref": look.wanted.ref,
                "model": look.wanted.model,
                "codex": look.codex,
                "sessions": self.short(pattern),
                "local": look.wanted.local,
                "logs": look.logs,
                "started": started.isoformat(timespec="seconds"),
                "finished": "",
                "state": MAKING,
                "why": "",
                "failed": 0,
                "sample": bool(look.wanted.sessions),
                "made_from": dict(look.made_from),
            }
            earlier = self._set_aside(folder, everything=True) if look.changed else 0
            if look.changed and _answers(folder):
                raise MapError(
                    "the answers in the map's folder were made from other input, and couldn't"
                    " be set aside"
                )
            # Looked at here, before anything is renamed: the look may be a moment old.
            again = not look.changed and self._first_failed(folder, _answers(folder))
            cut_off = self._set_aside(folder)
            later = self._set_aside(folder, later=True) if again else 0
            job = MapJob(
                slug=look.slug,
                folder=folder,
                record=record,
                before=frozenset(path.name for path in _answers(folder)),
                started=started,
                limit_usd=self.limit_usd,
                replies=_replies(folder),
                then=then,
            )
            if earlier:
                files = "1 answer was" if earlier == 1 else f"{earlier:,} answers were"
                job.lines.append(
                    f"(the pages: {files} made from other input and set aside, so everything"
                    f" is asked again: {'; '.join(look.changed)})"
                )
            if cut_off:
                files = "1 answer was" if cut_off == 1 else f"{cut_off:,} answers were"
                job.lines.append(
                    f"(the pages: {files} cut off while being written, and set aside to be"
                    " asked again)"
                )
            if later:
                files = "1 answer was" if later == 1 else f"{later:,} answers were"
                job.lines.append(
                    f"(the pages: {files} made while a call about the code had failed, without"
                    " what it would have said, and set aside to be asked again)"
                )
            self._write(job)
            command = [
                self.python,
                "-m",
                CHILD,
                str(self.script),
                "--repo",
                look.repo,
                "--ref",
                look.wanted.ref,
                "--name",
                look.name,
                "--sessions",
                pattern,
                "--out",
                str(folder),
            ]
            more = {
                "MAP_MODEL": look.wanted.model,
                "MAP_CODEX": "1" if look.codex else "0",
                "PYTHONUNBUFFERED": "1",
                PARENT: str(os.getpid()),
            }
            try:
                if not self._has("gh"):
                    path = self.environ.get("PATH", "")
                    more["PATH"] = f"{self._no_gh()}{os.pathsep}{path}"
                job.process = subprocess.Popen(
                    command,
                    cwd=self.cwd,
                    env=self._environment(more),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    start_new_session=True,  # a group of its own, to be stopped as one
                )
            except OSError as error:
                job.state, job.why = FAILED, f"The program couldn't be started: {error}."
                job.closed = True
                self._write(job, finished=True)
                raise MapError(job.why) from error
            self._job = job
        threading.Thread(
            target=self._read, args=(job,), name=f"map-{job.slug}", daemon=True
        ).start()
        threading.Thread(
            target=self._watch, args=(job,), name=f"map-cost-{job.slug}", daemon=True
        ).start()
        return job

    def _no_gh(self) -> Path:
        """A folder holding a `gh` that says no, for a machine without the command. The
        prototype asks `gh` for the project's pull requests and can't be started without
        one; told no, it makes the map without that layer."""
        folder = self.folder / ".bin"
        folder.mkdir(parents=True, exist_ok=True)
        stand_in = folder / "gh"
        stand_in.write_text(
            "#!/bin/sh\n# Stands in for the GitHub command on a machine without it"
            " (judge_ui/oversight.py).\nexit 1\n",
            encoding="utf-8",
        )
        stand_in.chmod(0o755)
        return folder

    @staticmethod
    def _set_aside(folder: Path, everything: bool = False, later: bool = False) -> int:
        """Rename the answers in a map's folder that can't be read, and say how many. An
        answer is cut off when the program is stopped, or the machine is, while it is being
        written. The prototype doesn't ask again what it has a file for, and would fail on
        that file each time it is run: set aside, the question is asked again.

        With `everything`, every answer is set aside: they were made from other sessions,
        another snapshot or other rules, and the prototype would use them as they are. With
        `later`, the ones made from other answers are (`is_later`): one of those others was
        missing when they were made. One that can't be renamed is removed: an answer left in
        place would be used."""
        if not everything and not later:
            cut_off = [path for path in _answers(folder) if cost_of(path) is None]
            for path in cut_off:
                with contextlib.suppress(OSError):
                    path.replace(path.with_name(path.name + CUT_OFF_ANSWER))
            return len(cut_off)
        earlier = [path for path in _answers(folder) if everything or is_later(path.name)]
        for path in earlier:
            try:
                path.replace(path.with_name(path.name + EARLIER_ANSWER))
            except OSError:
                with contextlib.suppress(OSError):
                    path.unlink()
        # The replies kept beside them go along: they are of the earlier calls, and one left
        # without its answer would count as a call of the map whose reply couldn't be read.
        with contextlib.suppress(OSError):
            for entry in list(folder.iterdir()):
                answer = answer_of(entry.name)
                if answer and (everything or is_later(answer)) and entry.is_file():
                    with contextlib.suppress(OSError):
                        entry.replace(entry.with_name(entry.name + EARLIER_ANSWER))
        return len(earlier)

    def stop(self, slug: str, why: str = STOPPED_HERE) -> bool:
        """Stop the map being made, with every call it has going. The answers it has are
        kept: making it again asks only for the rest."""
        with self._lock:
            job = self.of(slug)
            if job is None or not job.running:
                return False
            job.state, job.why = STOPPED, why
        self._write(job)
        self._end(job)
        return True

    def _end(self, job: MapJob) -> None:
        """Stop the program's whole group: itself, and each call to Claude Code it started.
        They are asked to stop, and what is left of the group after `grace` seconds is
        killed. The program itself goes at once when asked, so it is the group that is
        watched: a call that doesn't heed the asking isn't left to run on."""
        process = job.process
        if process is None:
            return
        group = process.pid  # the program leads a group of its own (start_new_session)

        def send(what: int) -> bool:
            """Signal the group. False when nothing is left of it."""
            try:
                if hasattr(os, "killpg"):
                    os.killpg(group, what)
                elif process.poll() is not None:  # no groups here: the program alone
                    return False
                elif what:
                    process.send_signal(what)
            except OSError:  # nothing left of it, or nothing of ours
                return False
            return True

        if not send(signal.SIGTERM):
            return

        def make_sure() -> None:
            until = time.monotonic() + self.grace
            while send(0):  # asks nothing of the group: only whether it is there
                if time.monotonic() >= until:
                    send(getattr(signal, "SIGKILL", signal.SIGTERM))
                    return
                time.sleep(0.1)

        threading.Thread(target=make_sure, name=f"map-stop-{job.slug}", daemon=True).start()

    def _read(self, job: MapJob) -> None:
        """Take down what the program prints until it ends, then record how it ended."""
        process = job.process
        assert process is not None and process.stdout is not None
        try:
            with (job.folder / SAID).open("a", encoding="utf-8") as kept:
                kept.write(f"\n--- {job.record['started']}\n")
                for line in process.stdout:
                    line = line.rstrip("\n")
                    with job.lock:
                        job.lines.append(line)
                    kept.write(line + "\n")
                    kept.flush()
                    if failed := failed_calls(line):
                        job.failed += len(failed)
                        job.failed_first += sum(kind in FIRST for kind in failed)
                    elif calls := TURN_CALLS.match(line):
                        job.turn_calls = (int(calls.group(1)), int(calls.group(2)))
        except (OSError, ValueError):
            pass  # the folder went away, or the program's output was shut under it
        code = process.wait()
        self._count(job)
        with self._lock:
            if job.state == MAKING:
                if code == 0 and (job.folder / "data.js").is_file():
                    job.state = MADE
                else:
                    job.state = FAILED
                    last = next((line.strip() for line in reversed(job.said) if line.strip()), "")
                    job.why = (
                        f"The prototype stopped with an error: {last.rstrip('.')}."
                        if last
                        else "The prototype stopped without making the map."
                    )
            if job.failed and self._hit_a_limit(job):
                job.why = f"{job.why} {HIT_A_LIMIT}".strip()
        self._write(job, finished=True)
        job.closed = True
        if job.then is not None:
            with contextlib.suppress(Exception):  # what follows a map never undoes it
                job.then(job)

    def _hit_a_limit(self, job: MapJob) -> bool:
        """Whether a call that failed this time was refused for the login's usage limit:
        Claude Code's own words for it are in what it printed, which the prototype keeps."""
        since = job.started.timestamp() - 1
        try:
            kept = [
                entry
                for entry in job.folder.iterdir()
                if entry.name.endswith(".raw.json") and entry.stat().st_mtime >= since
            ]
        except OSError:
            return False
        for path in sorted(kept, key=lambda entry: entry.stat().st_mtime, reverse=True)[:40]:
            try:
                if USAGE_LIMIT.search(path.read_text(encoding="utf-8", errors="replace")[:4000]):
                    return True
            except OSError:
                continue
        return False

    def _watch(self, job: MapJob) -> None:
        """While the map is being made, count what its answers have cost, and stop it when
        that passes the limit."""
        process = job.process
        assert process is not None
        while process.poll() is None:
            time.sleep(self.every)
            self._count(job)
            if job.limit_usd is not None and job.spent > job.limit_usd and job.running:
                self.stop(
                    job.slug,
                    f"It was stopped by the pages: its calls had come to ${job.spent:,.2f} at"
                    f" list price, over the limit of ${job.limit_usd:,.2f}.",
                )

    def _count(self, job: MapJob) -> None:
        """Take in, from one look at the folder, the answers that have come back since the
        last one and the replies of this time that no answer has been read from. A reply is
        counted while it has no answer: once its answer is there, the answer's own figure
        stands for the call, so nothing is counted twice."""
        files = _files(job.folder)
        costs: dict[str, float] = {}
        for name, path in files.items():
            if is_answer(name) and name not in job.before and name not in job.costs:
                cost = cost_of(path)
                if cost is not None:
                    costs[name] = cost
        billed: dict[tuple[str, int, int], float] = {}
        unread: dict[tuple[str, int], float] = {}
        still = set()  # the replies of this time that have no answer yet
        for path in _unread(files):
            with contextlib.suppress(OSError):
                stat = path.stat()
                written = stat.st_mtime_ns
                if job.replies.get(path.name) == written:
                    continue  # as it was when this time started: of an earlier one
                still.add(path.name)
                seen = (path.name, written, stat.st_size)
                cost = job.billed.get(seen)
                if cost is None:
                    cost = billed[seen] = reply_cost(path)
                if cost:  # one that bills nothing is no call that was paid for
                    unread[(path.name, written)] = cost
        with job.lock:
            job.costs.update(costs)
            job.billed.update(billed)
            # A reply written again was billed again: each writing of it is kept, for as
            # long as no answer has been read from the last.
            kept = {key: cost for key, cost in job.unread.items() if key[0] in still}
            job.unread = {**kept, **unread}

    def _write(self, job: MapJob, finished: bool = False) -> None:
        """Keep the map's record in its folder."""
        record = job.record
        record.update(
            state=job.state, why=job.why, failed=job.failed, failed_first=job.failed_first
        )
        if finished:
            answers, cost = tally(job.folder)
            unread = sum(reply_cost(path) for path in _unread(_files(job.folder)))
            record.update(
                finished=_now(),
                answers=answers,
                cost_usd=round(cost + unread, 4),
                unread_usd=round(unread, 4),
            )
        path = job.folder / RECORD
        with self._writing, contextlib.suppress(OSError):  # no folder: nothing to keep it in
            scratch = path.with_suffix(".json.part")
            scratch.write_text(json.dumps(record, indent=1), encoding="utf-8")
            scratch.replace(path)
