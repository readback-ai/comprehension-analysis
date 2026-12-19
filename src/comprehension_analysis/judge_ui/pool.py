"""New sessions for the judge pages (docs/judge-ui.md): sessions of a newer SWE-chat release
that the study's release doesn't hold.

The study samples from its own release (spec §3), so no rater is asked to label these, and
the judge's labels on them are open to whoever is at the pages. They are kept apart from the
study's data: downloaded and converted under `new-sessions/<release>/` in the data folder,
beside the list of them. The list numbers them in the order they were added, and a page
calls one New session 7, never by its ID.

A session gets on the list by a draw at random from the release, by name (its session ID,
or the ID of an Entire.io checkpoint it belongs to: 12 characters, or a 26-character ULID),
or from its project's page: the release says which repository each session is of, and a
project's page lists its sessions. Each way it is converted first. It is left out when it is
in the study's release or the rating queue, when it isn't a Claude Code log, and when it is
outside the study population (no human turn that the agent answered): the readings would
have nothing to ask.

A release could hold a study session a second time under another ID: the same transcript,
saved twice. SWE-chat gives each session a hash of its content, and a session whose hash is
a study session's is left out with it. (In v2 none is: this guards releases to come.)
"""

from __future__ import annotations

import json
import os
import random
import re
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq

from comprehension_analysis.config import SWE_CHAT_REPO_ID, SWE_CHAT_REVISION, Settings
from comprehension_analysis.judge_runner import RunError, load_sessions
from comprehension_analysis.judge_ui.runs import tool_rows

# SWE-chat v2, published Oct 2, 2026: the release new sessions come from unless the page is
# started with another (`judge-ui --new-release`).
NEW_RELEASE = "df393df57195593d4227aefc31f691f01d4b81a5"
FOLDER = "new-sessions"  # in the data folder: a folder per release
LIST_FILE = "new-sessions.json"
MOST_DRAWN = 20  # in one draw
MOST_NAMED = 50  # lines in one list of IDs
# A draw goes on past sessions that are left out, this many tries for each one asked for.
TRIES_EACH = 4
COMMIT = re.compile(r"^[0-9a-f]{40}$")  # how a release is named
# Some session IDs carry the day the session started before the agent's own ID. A session is
# looked for in the study's release by the agent's ID alone, in case a release writes the
# same session's ID the other way.
DATED = re.compile(r"^\d{4}-\d{2}-\d{2}-")
# An Entire.io checkpoint's ID: twelve hex characters, or a ULID.
CHECKPOINT_ID = re.compile(r"^(?:[0-9a-f]{12}|[0-9a-hjkmnp-tv-z]{26})$", re.IGNORECASE)

DRAWN, NAMED, PROJECT = "drawn", "named", "project"
MOST_TAKEN = 20  # of a project's sessions, at a time
# SWE-chat's label for a Claude Code session (swe_chat.CLAUDE_CODE_LABEL: that module is
# only loaded where Hugging Face is asked).
CLAUDE_CODE_LABEL = "Claude Code"
NOT_CONVERTED = "not converted: not a Claude Code log, or the converter failed on it"
NOT_IN_POPULATION = "outside the study population: no human turn that the agent answered"
IN_THE_STUDY = "in the study's release, where a rater may be asked to label it"
A_STUDY_SESSION_AGAIN = (
    "the same content as a session of the study's release, which a rater may be asked to label"
)
# Whether a converted session can be read, kept while its file is unchanged: checking reads
# the whole session.
_READABLE: dict[tuple[str, int, int], str] = {}


class PoolError(ValueError):
    """Why sessions couldn't be added, in the page's words."""


class NoSuchProject(PoolError):
    """The release has no project with the number asked for."""


def run_converter(session_ids: Sequence[str], settings: Settings | None = None) -> tuple[bool, str]:
    """Convert sessions with the current converter, in a process of its own: from the release
    and into the data folder `settings` names, or this machine's usual ones. Returns whether
    it finished cleanly and what it printed: counts, and a session that failed by its place
    in the list, never an ID."""
    environ = None
    if settings is not None:
        environ = {
            **os.environ,
            "CA_DATA_DIR": str(settings.data_dir),
            "SWE_CHAT_REPO_ID": settings.swe_chat_repo_id,
            "SWE_CHAT_REVISION": settings.swe_chat_revision,
        }
    with tempfile.TemporaryDirectory() as scratch:
        listed = Path(scratch) / "sessions.txt"
        listed.write_text("\n".join(session_ids), encoding="utf-8")
        command = [sys.executable, "-m", "comprehension_analysis.converter", "--ids-file"]
        try:
            done = subprocess.run(
                [*command, str(listed)], capture_output=True, text=True, timeout=1800, env=environ
            )
        except subprocess.TimeoutExpired:
            return False, "The converter was stopped after 30 minutes."
    said = "\n".join(part.strip() for part in (done.stdout, done.stderr) if part.strip())
    return done.returncode == 0, said[-4000:]


# Why a run can't read a session as it is converted: converting it again may mend each.
NOT_YET_CONVERTED = "not converted yet"
OLD_CONVERTER = "converted by an older converter"
UNREADABLE = "can't be read"
NEEDS_CONVERTING = (NOT_YET_CONVERTED, OLD_CONVERTER, UNREADABLE)


def readable(messages: Path, session_id: str) -> str:
    """Why a run can't read the session converted in `messages`; empty when it can."""
    path = messages / f"{session_id}.parquet"
    if not path.exists():
        return NOT_YET_CONVERTED
    about = path.stat()
    key = (str(path), about.st_mtime_ns, about.st_size)
    if key not in _READABLE:
        try:
            load_sessions(messages, [session_id])
            _READABLE[key] = ""
        except RunError as error:
            old = "convert it again" in str(error)
            _READABLE[key] = OLD_CONVERTER if old else UNREADABLE
    return _READABLE[key]


def _bare(session_id: str) -> str:
    """The agent's own ID for the session: its ID without the day in front, if it has one."""
    return DATED.sub("", session_id)


def ask(source: Callable, settings: Settings):
    """What a source says of a release, or why it couldn't be asked."""
    if not settings.hf_token:
        raise PoolError(
            "the release is read from Hugging Face: add a line HF_TOKEN=... to your .env,"
            " from an account that has accepted the dataset's terms"
        )
    try:
        return source(settings)
    except Exception as error:  # whatever the download raises: the page says what to check
        raise PoolError(
            f"the release couldn't be read from Hugging Face ({type(error).__name__}):"
            " check the connection, and that the HF_TOKEN in your .env is from an account"
            " that has accepted the dataset's terms"
        ) from error


# What the releases hold. These ask Hugging Face, with the token in `.env`, and keep what
# they download in the data folder.


def content_hashes(settings: Settings) -> dict[str, str]:
    """The hash SWE-chat gives each session's content in `settings`' release: none for a
    session it gives none, and none at all for a release without the column."""
    from comprehension_analysis.swe_chat import fetch_sessions_parquet

    return _hashes_in(fetch_sessions_parquet(settings))


def _hashes_in(path: Path) -> dict[str, str]:
    """The same, of a release's table of sessions where it is on this machine."""
    if "content_hash" not in pq.ParquetFile(path).schema_arrow.names:
        return {}
    table = pd.read_parquet(path, columns=["session_id", "content_hash"]).dropna()
    hashes = zip(table["session_id"].astype(str), table["content_hash"].astype(str), strict=True)
    return {session_id: found for session_id, found in hashes if found}


def release_sessions_of(settings: Settings) -> dict[str, str]:
    """The sessions of `settings`' release that have a transcript, each with the hash of its
    content (empty where the release gives none)."""
    from comprehension_analysis.converter import release_sessions

    table = release_sessions(settings)
    has = table["transcript_path"].map(lambda path: isinstance(path, str) and bool(path))
    hashes = content_hashes(settings)
    return {str(s): hashes.get(str(s), "") for s in table.loc[has, "session_id"]}


def study_sessions(settings: Settings) -> tuple[set[str], set[str]]:
    """Every session of the study's release, read into `settings`' data folder: their IDs,
    and the hashes of their content."""
    from comprehension_analysis.swe_chat import fetch_sessions_parquet

    study = replace(
        settings, swe_chat_repo_id=SWE_CHAT_REPO_ID, swe_chat_revision=SWE_CHAT_REVISION
    )
    return _study_in(fetch_sessions_parquet(study))


def _study_in(path: Path) -> tuple[set[str], set[str]]:
    table = pd.read_parquet(path, columns=["session_id"])
    ids = {str(session_id) for session_id in table["session_id"]}
    return ids, set(_hashes_in(path).values())


def study_sessions_here(settings: Settings) -> tuple[set[str], set[str]] | None:
    """The same, from the study's table of sessions where this machine has it already; None
    where it doesn't. Nothing is asked of Hugging Face: a machine that has never downloaded
    the study's release has no rater's work on it to keep apart."""
    from comprehension_analysis.swe_chat import SESSIONS_FILE

    study = replace(
        settings, swe_chat_repo_id=SWE_CHAT_REPO_ID, swe_chat_revision=SWE_CHAT_REVISION
    )
    path = study.swe_chat_dir / SESSIONS_FILE
    try:
        return _study_in(path) if path.is_file() else None
    except Exception:  # a table cut short by a download that stopped: as good as not here
        return None


def checkpoint_sessions(settings: Settings) -> dict[str, list[str]]:
    """Each checkpoint's sessions in `settings`' release, by the checkpoint's own ID in
    lower case. SWE-chat's key for a checkpoint is its repository, `#`, then that ID."""
    from comprehension_analysis.converter import load_commit_links

    found: dict[str, list[str]] = defaultdict(list)
    for session_id, (checkpoints, _) in load_commit_links(settings).items():
        for key in checkpoints:
            found[str(key).rsplit("#", 1)[-1].lower()].append(session_id)
    return found


@dataclass(frozen=True)
class Told:
    """What a release's table tells of a session, for its project's page."""

    session_id: str
    project: str  # the repository as the release names it: its owner, a slash, its name
    started: datetime | None
    agent: str  # SWE-chat's label for the agent, which is noisy: shown, and decides nothing
    prompts: int | None


def release_projects_of(settings: Settings) -> list[Told]:
    """Each session of `settings`' release as its table tells of it: none for a release whose
    table names no repository."""
    from comprehension_analysis.swe_chat import fetch_sessions_parquet

    path = fetch_sessions_parquet(settings)
    names = pq.ParquetFile(path).schema_arrow.names
    if "repo_id" not in names:
        return []
    more = [name for name in ("created_at", "agent", "prompt_count") if name in names]
    table = pd.read_parquet(path, columns=["session_id", "repo_id", *more])
    told = []
    for row in table.to_dict("records"):
        project = row["repo_id"]
        if not isinstance(project, str) or not project.strip():
            continue
        started, agent, prompts = (
            _known(row, name) for name in ("created_at", "agent", "prompt_count")
        )
        told.append(
            Told(
                session_id=str(row["session_id"]),
                project=project.strip(),
                # To the microsecond: a release's times are finer than a datetime holds.
                started=None
                if started is None
                else pd.Timestamp(started).to_pydatetime(warn=False),
                agent=str(agent or ""),
                prompts=None if prompts is None else int(prompts),
            )
        )
    return told


@dataclass(frozen=True)
class Project:
    """A project of the release: a repository some of its sessions are of."""

    number: int  # its place among the release's projects, by name: what its page goes by
    name: str
    sessions: int  # that may be taken: with a transcript, and not the study's
    labelled: int  # of them, the ones SWE-chat labels Claude Code: the kind that converts
    listed: int  # of them, on the list
    first: datetime | None  # when the earliest of them started
    last: datetime | None


@dataclass(frozen=True)
class Row:
    """One of a project's sessions, as its page lists it."""

    place: int  # among the project's sessions in the release, the oldest first
    started: datetime | None
    agent: str
    prompts: int | None
    number: int | None  # on the list of new sessions, when it is there
    session_id: str = field(repr=False, default="")


@dataclass
class Taken:
    """What taking a project's sessions did: the numbers of the ones on the list now, in the
    order they were asked for, each one left out by its place with why, and what the
    converter printed."""

    numbers: list[int] = field(default_factory=list)
    left: list[tuple[int, str]] = field(default_factory=list)
    said: str = ""


@dataclass(frozen=True)
class Entry:
    """A session on the list, with what the pages show of it."""

    number: int
    session_id: str
    added: str  # when, as an ISO time
    how: str  # drawn, named, or taken from its project's page
    messages: int
    human_turns: int
    # As a judge is shown it: counted, or four characters a token where the converter's
    # tokenizer didn't load.
    tokens: int | None
    month: str  # when the session started: 2026-09
    project: int | None = None  # its project's number in the release, when taken from its page


@dataclass
class Added:
    """What an addition did: the entries it added, what it left out and why (by line or by
    count, never by ID), and what the converter printed."""

    entries: list[Entry] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    said: str = ""


def _numbers(entries: Sequence[Entry]) -> str:
    """Entries by name: New session 7, or New sessions 7, 8 and 9."""
    listed = [str(entry.number) for entry in entries]
    if len(listed) == 1:
        return f"New session {listed[0]}"
    return f"New sessions {', '.join(listed[:-1])} and {listed[-1]}"


class Pool:
    """The list of new sessions on this machine, and how sessions get on it."""

    can_add = True  # whether sessions are added from the pages here
    adding = (
        "Adding downloads each session from Hugging Face with the token in your .env and"
        " converts it. The first time, the release's tables are downloaded too, which takes a"
        " few minutes. Nothing goes to Docent or to a model until a run is started."
    )

    def __init__(
        self,
        settings: Settings,
        revision: str = NEW_RELEASE,
        *,
        convert: Callable[[Sequence[str], Settings], tuple[bool, str]] = run_converter,
        release: Callable[[Settings], Mapping[str, str]] = release_sessions_of,
        study: Callable[[Settings], tuple[Collection[str], Collection[str]]] = study_sessions,
        checkpoints: Callable[[Settings], Mapping[str, Sequence[str]]] = checkpoint_sessions,
        projects: Callable[[Settings], Sequence[Told]] = release_projects_of,
    ) -> None:
        if not COMMIT.match(revision):
            raise PoolError("a release is named by its commit on Hugging Face: 40 hex characters")
        # The release's own settings: its downloads and conversions go under its own folder.
        self.settings = replace(
            settings,
            data_dir=settings.data_dir / FOLDER / revision[:8],
            swe_chat_revision=revision,
        )
        self._main = settings
        self._convert, self._release_of, self._study_of = convert, release, study
        self._checkpoints_of, self._projects_of = checkpoints, projects
        self._busy = threading.Lock()
        self._read: tuple[tuple[int, int], list[Entry]] | None = None
        self._release: dict[str, str] | None = None
        self._told: dict[str, list[Told]] | None = None
        self._study: tuple[frozenset[str], frozenset[str]] | None = None

    @property
    def revision(self) -> str:
        return self.settings.swe_chat_revision

    @property
    def folder(self) -> Path:
        """Where the release's downloads, its converted sessions and the list are."""
        return self.settings.data_dir

    @property
    def messages(self) -> Path:
        """The converted new sessions."""
        return self.settings.intermediate_dir / "messages"

    @property
    def where(self) -> str:
        """Where the new sessions are kept, in a sentence."""
        return f"They are kept in {self.folder}."

    # The list

    def entries(self) -> list[Entry]:
        """The sessions on the list, in the order they were added."""
        path = self.folder / LIST_FILE
        try:
            about = path.stat()
        except OSError:
            return []
        key = (about.st_mtime_ns, about.st_size)
        if self._read is None or self._read[0] != key:
            names = [known.name for known in fields(Entry)]
            listed = self._record().get("sessions") or []
            try:
                found = [Entry(**{name: row.get(name) for name in names}) for row in listed]
            except (AttributeError, TypeError):
                found = []
            self._read = (key, [entry for entry in found if isinstance(entry.number, int)])
        return list(self._read[1])

    def numbers(self) -> dict[str, int]:
        """Each listed session's number."""
        return {entry.session_id: entry.number for entry in self.entries()}

    def ready(self) -> dict[int, str]:
        """Each listed session, with why a run can't read it yet (empty when it can)."""
        return {entry.number: readable(self.messages, entry.session_id) for entry in self.entries()}

    def _record(self, to_add: bool = False) -> dict:
        """The list's file as it stands. Before adding to it (`to_add`), a file that can't be
        read is an error: writing would replace the list it holds."""
        path = self.folder / LIST_FILE
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            record = None
        if isinstance(record, dict):
            return record
        if to_add:
            raise PoolError(f"the list of new sessions can't be read: look at {path}")
        return {}

    def _write(self, record: dict) -> None:
        path = self.folder / LIST_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        scratch = path.with_suffix(".writing")
        scratch.write_text(json.dumps(record, indent=1), encoding="utf-8")
        scratch.replace(path)

    # Adding to it

    def draw(self, count: int, seed: int | None = None) -> Added:
        """Add `count` sessions drawn at random from the release's sessions that may be
        taken. A drawn session that is left out is replaced by the next of the draw."""
        if not 1 <= count <= MOST_DRAWN:
            raise PoolError(f"draw between 1 and {MOST_DRAWN} sessions at a time")
        with self._one_at_a_time():
            self._record(to_add=True)
            listed = self.numbers()
            taken = self._taken()
            open_ = sorted(s for s in self._sessions() if not taken(s) and s not in listed)
            if not open_:
                raise PoolError("no session of the release is left to draw")
            seed = random.SystemRandom().randrange(1_000_000) if seed is None else seed
            order = random.Random(seed).sample(open_, len(open_))
            done, left, tried, said = Added(), Counter(), 0, []
            most = min(len(order), count * TRIES_EACH)
            while len(done.entries) < count and tried < most:
                batch = order[tried : tried + min(count - len(done.entries), most - tried)]
                tried += len(batch)
                outcome, printed = self._convert_and_list(batch, DRAWN)
                said.append(printed)
                for result in outcome.values():
                    if isinstance(result, Entry):
                        done.entries.append(result)
                    else:
                        left[result] += 1
            done.said = "\n\n".join(part for part in said if part)
            done.notes.append(
                f"Drawn with seed {seed} from the {len(open_):,} sessions of the release that"
                " are outside the study's release and weren't on the list."
            )
            done.notes += [f"{number:,} drawn and left out: {why}." for why, number in left.items()]
            if len(done.entries) < count:
                done.notes.append(
                    f"{len(done.entries)} of the {count} asked for were added: the draw stopped"
                    f" after {tried} tries."
                )
            record = self._record(to_add=True)
            record.setdefault("draws", []).append(
                {
                    "at": datetime.now(UTC).isoformat(timespec="seconds"),
                    "seed": seed,
                    "asked": count,
                    "open": len(open_),
                    "tried": tried,
                    "added": [entry.number for entry in done.entries],
                }
            )
            self._write(record)
            return done

    def name(self, text: str) -> Added:
        """Add the sessions `text` names, one to a line: a session ID of the release, or a
        checkpoint ID, which names each session of that checkpoint."""
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if not lines:
            raise PoolError("write at least one session ID or checkpoint ID")
        if len(lines) > MOST_NAMED:
            raise PoolError(f"at most {MOST_NAMED} lines at a time")
        with self._one_at_a_time():
            self._record(to_add=True)
            release = self._sessions()
            listed, taken = self.numbers(), self._taken()
            checkpoints: Mapping[str, Sequence[str]] | None = None
            done = Added()
            said: list[tuple[int, str]] = []  # what happened to each line, by its place
            wanted: dict[str, int] = {}  # each session to convert, and the line that named it
            for place, line in enumerate(lines, 1):
                if line in release:
                    named = [line]
                elif CHECKPOINT_ID.match(line):
                    if checkpoints is None:
                        checkpoints = ask(self._checkpoints_of, self.settings)
                    named = [s for s in checkpoints.get(line.lower(), []) if s in release]
                    if not named:
                        said.append((place, "no checkpoint of the release has this ID"))
                else:
                    named = []
                    said.append(
                        (
                            place,
                            "the release has no session with this ID and a transcript, and it"
                            " isn't a checkpoint ID",
                        )
                    )
                for session_id in named:
                    if why := taken(session_id):
                        said.append((place, f"left out, {why}"))
                    elif session_id in listed:
                        said.append((place, f"already New session {listed[session_id]}"))
                    else:
                        wanted.setdefault(session_id, place)
            if wanted:
                outcome, done.said = self._convert_and_list(list(wanted), NAMED)
                for place in sorted(set(wanted.values())):
                    results = [outcome[s] for s, line in wanted.items() if line == place]
                    added = [result for result in results if isinstance(result, Entry)]
                    done.entries += added
                    if added:
                        said.append((place, _numbers(added)))
                    for why, number in Counter(r for r in results if isinstance(r, str)).items():
                        several = f"{number} sessions " if len(results) > 1 else ""
                        said.append((place, f"{several}left out, {why}"))
            said.sort(key=lambda line: line[0])
            done.notes = [f"Line {place}: {what}." for place, what in said]
            return done

    # By project

    def projects(self) -> list[Project]:
        """The release's projects that have a session to take, by name."""
        listed, taken = self.numbers(), self._taken()
        found = []
        for number, (name, sessions) in enumerate(self._by_project().items(), 1):
            open_ = [told for told in sessions if not taken(told.session_id)]
            if not open_:
                continue
            starts = sorted(told.started for told in open_ if told.started is not None)
            found.append(
                Project(
                    number=number,
                    name=name,
                    sessions=len(open_),
                    labelled=sum(told.agent == CLAUDE_CODE_LABEL for told in open_),
                    listed=sum(told.session_id in listed for told in open_),
                    first=starts[0] if starts else None,
                    last=starts[-1] if starts else None,
                )
            )
        return found

    def project(self, number: int) -> tuple[Project, list[Row], int]:
        """A project by its number: its sessions that may be taken, the newest first, and how
        many more it has that never are (the study's). None of the release has that number:
        a PoolError."""
        name, sessions = self._project_at(number)
        listed, taken = self.numbers(), self._taken()
        rows = [
            Row(
                place=place,
                started=told.started,
                agent=told.agent,
                prompts=told.prompts,
                number=listed.get(told.session_id),
                session_id=told.session_id,
            )
            for place, told in enumerate(sessions, 1)
            if not taken(told.session_id)
        ]
        starts = sorted(row.started for row in rows if row.started is not None)
        about = Project(
            number=number,
            name=name,
            sessions=len(rows),
            labelled=sum(row.agent == CLAUDE_CODE_LABEL for row in rows),
            listed=sum(row.number is not None for row in rows),
            first=starts[0] if starts else None,
            last=starts[-1] if starts else None,
        )
        return about, rows[::-1], len(sessions) - len(rows)

    def take(self, number: int, places: Sequence[int]) -> Taken:
        """Put a project's sessions on the list, by their places on its page. One that is on
        the list already keeps its number, and nothing is converted for it."""
        places = list(dict.fromkeys(places))
        if not places:
            raise PoolError("tick at least one session")
        if len(places) > MOST_TAKEN:
            raise PoolError(f"at most {MOST_TAKEN} sessions at a time")
        with self._one_at_a_time():
            self._record(to_add=True)
            _, sessions = self._project_at(number)
            if not all(1 <= place <= len(sessions) for place in places):
                raise PoolError("that isn't one of this project's sessions")
            listed, taken = self.numbers(), self._taken()
            asked = {place: sessions[place - 1].session_id for place in places}
            done = Taken()
            wanted = [
                session_id
                for session_id in asked.values()
                if session_id not in listed and not taken(session_id)
            ]
            outcome: dict[str, Entry | str] = {}
            if wanted:
                outcome, done.said = self._convert_and_list(wanted, PROJECT, number)
            for place, session_id in asked.items():
                result = outcome.get(session_id)
                if why := taken(session_id):
                    done.left.append((place, why))
                elif session_id in listed:
                    done.numbers.append(listed[session_id])
                elif isinstance(result, Entry):
                    done.numbers.append(result.number)
                else:
                    done.left.append((place, str(result or NOT_CONVERTED)))
            return done

    def _by_project(self) -> dict[str, list[Told]]:
        """The release's sessions that have a transcript, by project in the order of the
        projects' names, each project's oldest first. A release is fixed, so it is asked
        once: a project's number and a session's place stay what they are."""
        if self._told is None:
            release = self._sessions()
            found: dict[str, list[Told]] = defaultdict(list)
            for told in ask(self._projects_of, self.settings):
                if told.session_id in release:
                    found[told.project].append(told)
            for sessions in found.values():
                sessions.sort(key=lambda told: (_moment(told.started), told.session_id))
            names = sorted(found, key=lambda name: (name.lower(), name))
            self._told = {name: found[name] for name in names}
        return self._told

    def _project_at(self, number: int) -> tuple[str, list[Told]]:
        projects = list(self._by_project().items())
        if not 1 <= number <= len(projects):
            raise NoSuchProject("the release has no project with that number")
        return projects[number - 1]

    def convert_again(self) -> tuple[bool, str]:
        """Convert every listed session with the current converter."""
        with self._one_at_a_time():
            session_ids = [entry.session_id for entry in self.entries()]
            if not session_ids:
                return True, "No sessions on the list."
            ok, said = self._convert(session_ids, self.settings)
            return ok, self.settings.redact(said)

    @contextmanager
    def _one_at_a_time(self) -> Iterator[None]:
        if not self._busy.acquire(blocking=False):
            raise PoolError("sessions are being added: wait for that to finish")
        try:
            yield
        finally:
            self._busy.release()

    def _sessions(self) -> list[str]:
        """The release's sessions. A release is fixed, so it is asked once."""
        if self._release is None:
            self._release = dict(ask(self._release_of, self.settings))
        return self._release

    def _taken(self) -> Callable[[str], str]:
        """Says why a session is never added, or nothing when it may be: it is one of the
        study's release or one the rating queue lists, or its content is a study session's.
        Without the study's release to check against, nothing is added."""
        release = self._sessions()
        if self._study is None:
            ids, hashes = ask(self._study_of, self._main)
            self._study = (
                frozenset(_bare(session_id) for session_id in ids),
                frozenset(found for found in hashes if found),
            )
        ids, hashes = self._study
        ids = ids | {_bare(session_id) for session_id in tool_rows()}
        # A study session's content as this release holds it, too: its hash can differ from
        # the one in the study's release.
        hashes = hashes | {found for s, found in release.items() if found and _bare(s) in ids}

        def why(session_id: str) -> str:
            if _bare(session_id) in ids:
                return IN_THE_STUDY
            return A_STUDY_SESSION_AGAIN if release.get(session_id) in hashes else ""

        return why

    def _convert_and_list(
        self, session_ids: Sequence[str], how: str, project: int | None = None
    ) -> tuple[dict[str, Entry | str], str]:
        """Convert the sessions and list the ones that can be read on. Returns each session's
        entry, or why it was left out, and what the converter printed. `project`: the number
        of the project whose page they were taken from."""
        started = time.time()
        _, said = self._convert(session_ids, self.settings)
        record = self._record(to_add=True)
        listed = [row for row in record.get("sessions") or [] if isinstance(row, dict)]
        number = max((int(row.get("number") or 0) for row in listed), default=0)
        now = datetime.now(UTC).isoformat(timespec="seconds")
        outcome: dict[str, Entry | str] = {}
        for session_id in session_ids:
            found = self._converted(session_id, started)
            if found is None:
                outcome[session_id] = NOT_CONVERTED
            elif not _known(found, "in_population"):
                outcome[session_id] = NOT_IN_POPULATION
            else:
                number += 1
                tokens = _known(found, "rendered_tokens")
                if tokens is None and _known(found, "rendered_chars") is not None:
                    tokens = int(found["rendered_chars"]) // 4
                began = _known(found, "started_at")
                entry = Entry(
                    number=number,
                    session_id=session_id,
                    added=now,
                    how=how,
                    messages=int(_known(found, "messages") or 0),
                    human_turns=int(_known(found, "human_turns") or 0),
                    tokens=None if tokens is None else int(tokens),
                    month="" if began is None else f"{began:%Y-%m}",
                    project=project,
                )
                outcome[session_id] = entry
                listed.append(asdict(entry))
        self._write({**record, "release": self.revision, "sessions": listed})
        return outcome, self.settings.redact(said)

    def _converted(self, session_id: str, since: float) -> dict | None:
        """The session's fields as the converter wrote them since `since`, or None when it
        wrote none: an older file isn't this conversion's."""
        about = self.settings.intermediate_dir / "sessions" / f"{session_id}.parquet"
        try:
            messages = self.messages / f"{session_id}.parquet"
            if min(about.stat().st_mtime, messages.stat().st_mtime) < since - 2:
                return None
            return pd.read_parquet(about).iloc[0].to_dict()
        except Exception:  # a file that isn't there, or isn't what the converter writes
            return None


def _moment(when: datetime | None) -> float:
    """A time to sort by, whether or not it says its zone: none sorts first."""
    if when is None:
        return float("-inf")
    return (when if when.tzinfo else when.replace(tzinfo=UTC)).timestamp()


def _known(fields: Mapping, name: str):
    """A session field's value, or None when it isn't there or isn't set."""
    value = fields.get(name)
    return None if value is None or pd.isna(value) else value
