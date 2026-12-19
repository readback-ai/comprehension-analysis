"""Sessions brought in from outside SWE-chat (docs/judge-ui.md): a Claude Code log uploaded
as a file, or the sessions Entire.io saved in a public GitHub repo (github.py).

They are kept apart from the study's data and from the new SWE-chat sessions, under
`own-sessions/` in the data folder: each log as it came, its conversion, and the list of them.
A page calls one Uploaded session 3 or GitHub session 4, by its number on the list.

Three rules hold for every one of them:

- It stays on this machine until someone says it may be sent. A run goes through Docent, which
  keeps a copy of each session it reads, and on to the model provider. The PI's rule for
  people's own sessions (#134) is that they are never uploaded to Docent, so a session is
  listed as kept on this machine, and a run can't read it, until it is marked as one that may
  be sent. A session from a repo whose license doesn't allow passing its content on can't be
  marked.
- It is never one of the study's sessions. A log is left out when the session it holds is in
  the study's release or the rating queue, by the agent's own ID for the session, which the
  log carries: a rater may be asked to label it, and mustn't find the judge's labels on it
  here. If the queue comes to list one later, it is treated as a queue session from then on.
  The release is checked against where this machine has it. A log of your own asks Hugging
  Face for nothing: with no release here there is the rating queue to go by, and a machine
  that never downloaded the study has no rater's work on it. What a public repo holds may be
  a session of the release itself, so for a pull the release's table is fetched first when
  there is a token to fetch it with.
- Nothing is redacted on the way in. What the file or the repo holds is what is kept, and
  what is sent if sending is allowed. These are not study data (#31): collecting sessions for
  the study waits on the PI's ethics review, a license filter, redaction and a pinned snapshot.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections.abc import Callable, Collection, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import UTC, datetime
from pathlib import Path

from comprehension_analysis.claude_code import CLAUDE_CODE_FORMAT, line_values, transcript_format
from comprehension_analysis.config import Settings
from comprehension_analysis.converter import (
    _inside_git_work_tree,
    _tokenizer,
    _write_parquet,
    convert_transcript,
    rendered_size,
    session_table,
)
from comprehension_analysis.judge_ui.pool import (
    A_STUDY_SESSION_AGAIN,
    IN_THE_STUDY,
    NOT_IN_POPULATION,
    PoolError,
    _bare,
    _known,
    ask,
    readable,
    study_sessions,
    study_sessions_here,
)
from comprehension_analysis.judge_ui.runs import tool_rows
from comprehension_analysis.session_fields import session_fields

FOLDER = "own-sessions"  # in the data folder
LIST_FILE = "own-sessions.json"
# What a run's record gives as these sessions' release: they are from no SWE-chat release.
RELEASE = "own-sessions"
UPLOADED, GITHUB = "uploaded", "github"  # where a log is from
SOURCE_WORDS = {UPLOADED: "Uploaded", GITHUB: "GitHub"}  # what a page calls a session by it
PREFIXES = {UPLOADED: "up", GITHUB: "gh"}  # what a session's ID here starts with
MOST_FILES = 20  # in one upload
MOST_BYTES = 200 * 1024 * 1024  # of one log
MOST_IDS = 64  # IDs of its own one session's log may carry: one resumed often has a few
NAME = re.compile(r"[^A-Za-z0-9 ._()+=,@-]")  # what a file's name keeps, as the list shows it

NOT_A_LOG = (
    "not a Claude Code log: the page reads the JSONL files Claude Code writes, one a session"
)
TOO_LARGE = f"larger than {MOST_BYTES // (1024 * 1024)} MB"
FAILED = "the converter failed on it"
NO_ID = (
    "its log carries no ID of the session's own, so it can't be checked against the study's"
    " sessions"
)
TOO_MANY_IDS = (
    f"its log carries more than {MOST_IDS} sessions' IDs, so it isn't one session's log and"
    " can't be checked against the study's sessions"
)
KEPT_HERE = "kept on this machine"
MAY_BE_SENT = "may be sent"
NO_LICENSE_TO_PASS_ON = "its repo's license doesn't allow passing its content on"
IN_THE_QUEUE = "in the rating queue now"


class OwnError(PoolError):
    """Why sessions couldn't be brought in, or changed, in the page's words."""


@dataclass(frozen=True)
class Log:
    """A session's log as it came, with what is known of where it is from."""

    data: bytes
    source: str  # uploaded, or github
    label: str  # shown on the list: the file's name, or the repo and the checkpoint
    detail: dict = field(default_factory=dict)  # kept with the entry: what pins the log
    origin_ids: tuple[str, ...] = ()  # IDs the session goes by, beside the ones in the log
    content_hash: str = ""  # the hash Entire gives its content, where there is one
    sendable: bool = True  # whether it can ever be marked as one that may be sent


@dataclass(frozen=True)
class OwnEntry:
    """A session on the list, with what the pages show of it."""

    number: int
    session_id: str  # ours: made of the log's content, so the same log is the same session
    source: str
    label: str
    added: str  # when, as an ISO time
    origin_ids: tuple[str, ...]  # the agent's own IDs for the session, without a day in front
    sendable: bool  # whether it can be marked as one that may be sent
    may_send: bool  # whether it is
    allowed: str  # when it was marked, as an ISO time
    messages: int
    human_turns: int
    tokens: int | None
    month: str
    detail: dict
    removed: bool = False

    @property
    def name(self) -> str:
        """What the pages call it: Uploaded session 3."""
        return f"{SOURCE_WORDS.get(self.source, 'Own')} session {self.number}"


@dataclass
class Brought:
    """What bringing logs in did: the entries added, and what happened to each log, in the
    order they came."""

    entries: list[OwnEntry] = field(default_factory=list)
    outcomes: list[str] = field(default_factory=list)  # one a log: "Uploaded session 3"
    # Each log's session on the list, in the order the logs came: the one it was just added
    # as, the one it was on the list as already, or None where it was left out.
    listed: list[OwnEntry | None] = field(default_factory=list)

    def notes(self, each: str = "File") -> list[str]:
        """What happened to each log as a line for the page, by its place: File 2: ..."""
        return [f"{each} {place}: {what}." for place, what in enumerate(self.outcomes, 1)]


def own_ids(data: bytes, most: int = MOST_IDS) -> tuple[str, ...]:
    """The IDs the session goes by in its own log (`sessionId`), without a day in front. A
    log that was resumed holds more than one. Each line is read as the converter reads it:
    records that share a line, or padding around one, hide no ID a conversion would find.
    Every ID is given, up to one more than `most`: a log with more than `most` is left out
    (TOO_MANY_IDS), so a list that stopped early is never taken for the whole."""
    found: dict[str, None] = {}
    for line in data.splitlines():
        if not line.strip():
            continue
        for record in line_values(line.decode("utf-8", errors="replace")):
            value = record.get("sessionId") if isinstance(record, dict) else None
            if isinstance(value, str) and value:
                found[_bare(value)] = None
                if len(found) > most:
                    return tuple(found)
    return tuple(found)


def _hash(content_hash: str) -> str:
    """A content hash as it is compared: SWE-chat and Entire both write `sha256:` and the
    digest, and the digest alone says the same."""
    return str(content_hash or "").strip().lower().removeprefix("sha256:")


def clean_name(name: str) -> str:
    """A file's name as the list shows it: its last part, without anything odd."""
    last = re.split(r"[\\/]", str(name or ""))[-1]
    return NAME.sub("_", last).strip()[:120] or "a file"


class OwnSessions:
    """The list of sessions brought in on this machine, and how they get on it."""

    can_add = True  # whether sessions are brought in from the pages here

    def __init__(
        self,
        settings: Settings,
        *,
        study: Callable[[Settings], tuple[Collection[str], Collection[str]]] = study_sessions,
        study_here: Callable[
            [Settings], tuple[Collection[str], Collection[str]] | None
        ] = study_sessions_here,
        tokenizer: Callable[[], object] = _tokenizer,
    ) -> None:
        self.settings = replace(
            settings, data_dir=settings.data_dir / FOLDER, swe_chat_revision=RELEASE
        )
        self._main = settings
        # The study's release, to keep its sessions off the list: `study_here` reads what
        # this machine has of it and asks nobody, `study` fetches it from Hugging Face.
        self._study_of, self._study_here, self._tokenizer = study, study_here, tokenizer
        self._busy = threading.Lock()
        self._read: tuple[tuple[int, int], list[OwnEntry]] | None = None
        self._study: tuple[frozenset[str], frozenset[str]] | None = None

    @property
    def folder(self) -> Path:
        """Where the logs, their conversions and the list are."""
        return self.settings.data_dir

    @property
    def messages(self) -> Path:
        """The converted sessions."""
        return self.settings.intermediate_dir / "messages"

    @property
    def logs(self) -> Path:
        """Each session's log as it came."""
        return self.folder / "logs"

    @property
    def where(self) -> str:
        return f"They are kept in {self.folder}."

    # The list

    def entries(self) -> list[OwnEntry]:
        """The sessions on the list, in the order they were brought in."""
        path = self.folder / LIST_FILE
        try:
            about = path.stat()
        except OSError:
            return []
        key = (about.st_mtime_ns, about.st_size)
        if self._read is None or self._read[0] != key:
            self._read = (key, [entry for entry in self._listed() if not entry.removed])
        return list(self._read[1])

    def _listed(self, to_change: bool = False) -> list[OwnEntry]:
        """Every entry the list's file holds, the removed ones too. Before changing it
        (`to_change`), a file that can't be read is an error: writing would replace it."""
        path = self.folder / LIST_FILE
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            rows = record["sessions"]
            names = [known.name for known in fields(OwnEntry)]
            found = []
            for row in rows:
                values = {name: row.get(name) for name in names}
                values["origin_ids"] = tuple(values["origin_ids"] or ())
                values["detail"] = dict(values["detail"] or {})
                values["removed"] = bool(values["removed"])
                found.append(OwnEntry(**values))
            return [entry for entry in found if isinstance(entry.number, int)]
        except FileNotFoundError:
            return []
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            if to_change:
                raise OwnError(f"the list of own sessions can't be read: look at {path}") from error
            return []

    def _write(self, entries: Sequence[OwnEntry]) -> None:
        path = self.folder / LIST_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        scratch = path.with_suffix(".writing")
        record = {"sessions": [asdict(entry) for entry in entries]}
        scratch.write_text(json.dumps(record, indent=1), encoding="utf-8")
        scratch.replace(path)

    def numbers(self) -> dict[str, int]:
        """Each listed session's number."""
        return {entry.session_id: entry.number for entry in self.entries()}

    def names(self) -> dict[str, str]:
        """Each listed session's name on the pages."""
        return {entry.session_id: entry.name for entry in self.entries()}

    def entry(self, number: int) -> OwnEntry | None:
        return next((entry for entry in self.entries() if entry.number == number), None)

    def in_queue(self, entry: OwnEntry) -> bool:
        """Whether the rating queue lists the session the entry holds, by the agent's own
        ID for it: a rater may be labeling it."""
        queued = {_bare(session_id) for session_id in tool_rows()}
        return bool(queued & {entry.session_id, *entry.origin_ids})

    def open_to_all(self, session_id: str) -> bool:
        """Whether the judge's labels on the session are shown to whoever is at the pages:
        it is on the list, and no rater is asked to label it."""
        found = next((e for e in self.entries() if e.session_id == session_id), None)
        return found is not None and not self.in_queue(found)

    def ready(self, direct: bool = False) -> dict[int, str]:
        """Each listed session, with why a run can't read it (empty when it can). `direct`
        is for a run that asks the model from this machine and sends Docent nothing: it can
        read a session kept here, when the session is one that could be marked. One whose
        license doesn't let it be passed on stays where it is."""
        found = {}
        for entry in self.entries():
            why = readable(self.messages, entry.session_id)
            if not why and self.in_queue(entry):
                why = IN_THE_QUEUE
            if not why and not entry.may_send and not (direct and entry.sendable):
                why = KEPT_HERE
            found[entry.number] = why
        return found

    # Bringing sessions in

    def add(self, logs: Sequence[Log], may_send: bool = False) -> Brought:
        """Convert each log and list the ones a run could read on. `may_send` marks them as
        ones that may be sent to Docent and the model provider, where they can be."""
        if not logs:
            raise OwnError("there is no log to bring in")
        with self._one_at_a_time():
            self._check_folder()
            listed = self._listed(to_change=True)
            # Only what comes from outside this machine has the release fetched for it.
            taken = self._taken(fetch=any(log.source != UPLOADED for log in logs))
            encoding = self._tokenizer()
            number = max((entry.number for entry in listed), default=0)
            by_id = {entry.session_id: entry for entry in listed if not entry.removed}
            now = datetime.now(UTC).isoformat(timespec="seconds")
            done = Brought()
            for log in logs:
                done.listed.append(None)
                if len(log.data) > MOST_BYTES:
                    done.outcomes.append(f"left out, {TOO_LARGE}")
                    continue
                digest = hashlib.sha256(log.data).hexdigest()
                session_id = f"{PREFIXES.get(log.source, 'own')}-{digest[:24]}"
                if session_id in by_id:
                    done.outcomes.append(f"already {by_id[session_id].name}")
                    done.listed[-1] = by_id[session_id]
                    continue
                carried = own_ids(log.data)
                if len(carried) > MOST_IDS:
                    done.outcomes.append(f"left out, {TOO_MANY_IDS}")
                    continue
                origin = tuple(dict.fromkeys([*carried, *map(_bare, log.origin_ids)]))
                if why := taken(origin, log.content_hash):
                    done.outcomes.append(f"left out, {why}")
                    continue
                found = self._keep(session_id, log.data, encoding, known=bool(origin))
                if isinstance(found, str):
                    done.outcomes.append(f"left out, {found}")
                    continue
                number += 1
                tokens = _known(found, "rendered_tokens")
                if tokens is None and _known(found, "rendered_chars") is not None:
                    tokens = int(found["rendered_chars"]) // 4
                began = _known(found, "started_at")
                sent = bool(may_send and log.sendable)
                entry = OwnEntry(
                    number=number,
                    session_id=session_id,
                    source=log.source,
                    label=log.label,
                    added=now,
                    origin_ids=origin,
                    sendable=log.sendable,
                    may_send=sent,
                    allowed=now if sent else "",
                    messages=int(_known(found, "messages") or 0),
                    human_turns=int(_known(found, "human_turns") or 0),
                    tokens=None if tokens is None else int(tokens),
                    month="" if began is None else f"{began:%Y-%m}",
                    detail={**log.detail, "sha256": digest, "bytes": len(log.data)},
                )
                listed.append(entry)
                by_id[session_id] = entry
                done.entries.append(entry)
                done.listed[-1] = entry
                self._write(listed)  # as each is kept: a batch cut short keeps what it did
                kept = f" ({MAY_BE_SENT})" if sent else f" ({KEPT_HERE})"
                if may_send and not log.sendable:
                    kept = f" ({KEPT_HERE}: {NO_LICENSE_TO_PASS_ON})"
                done.outcomes.append(f"{entry.name}{kept}")
            return done

    def _keep(
        self, session_id: str, data: bytes, encoding: object, known: bool = True
    ) -> dict | str:
        """Keep a new log and convert it. Returns the session's fields, or why it isn't
        listed: then nothing of it is kept. `known` says whether the session has an ID to
        be checked against the study's by."""
        path = self.logs / f"{session_id}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        found: dict | str = FAILED
        try:
            found = self._convert(session_id, encoding, known)
        finally:  # also when the conversion is cut short: a log that isn't listed isn't kept
            if isinstance(found, str):
                path.unlink(missing_ok=True)
        return found

    def _convert(self, session_id: str, encoding: object, known: bool = True) -> dict | str:
        """Convert the session's kept log, as the converter does a release's. Returns the
        session's fields, or why it can't be read on: then no conversion is written."""
        from comprehension_analysis.docent_runs import add_session_metadata, agent_run

        path = self.logs / f"{session_id}.jsonl"
        try:
            if transcript_format(path) != CLAUDE_CODE_FORMAT:
                return NOT_A_LOG
            if not known:  # a Claude Code log, but nothing says whose session it is
                return NO_ID
            frame, skipped = convert_transcript(path)
            run = agent_run(session_id, frame, RELEASE)
            found = session_fields(session_id, frame, skipped, None, rendered_size(run, encoding))
            add_session_metadata(run, found)
            if not found["in_population"]:
                return NOT_IN_POPULATION
            _write_parquet(
                (frame, self.messages / f"{session_id}.parquet"),
                (
                    session_table(found),
                    self.settings.intermediate_dir / "sessions" / f"{session_id}.parquet",
                ),
            )
        except Exception as error:  # a log the converter can't read: the page says so
            return f"{FAILED} ({type(error).__name__})"
        return found

    def _taken(self, fetch: bool = False) -> Callable[[Sequence[str], str], str]:
        """Says why a session is never listed, or nothing when it may be: by one of its own
        IDs it is a session of the study's release or of the rating queue, or its content is
        a study session's. The release is the one this machine has. `fetch`: where it has
        none and there is a Hugging Face token, the release's table is downloaded first, as
        for what a public repo holds. With no release to go by, the rating queue is checked
        alone: bringing a session in never waits on Hugging Face."""
        if self._study is None:
            found = self._study_here(self._main)
            if found is None and fetch and self._main.hf_token:
                try:
                    found = ask(self._study_of, self._main)
                except PoolError:
                    found = None  # not to be had now: the queue is still checked
            if found is not None:  # kept once it is known; looked for again until then
                self._study = (
                    frozenset(_bare(session_id) for session_id in found[0]),
                    frozenset(_hash(one) for one in found[1] if _hash(one)),
                )
        ids, hashes = self._study or (frozenset(), frozenset())
        ids = ids | {_bare(session_id) for session_id in tool_rows()}

        def why(origin_ids: Sequence[str], content_hash: str) -> str:
            if ids & set(origin_ids):
                return IN_THE_STUDY
            return A_STUDY_SESSION_AGAIN if _hash(content_hash) in hashes else ""

        return why

    def _check_folder(self) -> None:
        folder = self.folder.resolve()
        if _inside_git_work_tree(folder):
            raise OwnError(
                f"sessions aren't kept in {folder}: it is inside a git working tree. Set"
                " CA_DATA_DIR to a folder outside every repository"
            )

    # Changing the list

    def allow(self, numbers: Collection[int], yes: bool) -> list[str]:
        """Mark the numbered sessions as ones that may be sent, or as kept on this machine.
        Returns what was done to each, in the page's words."""
        with self._one_at_a_time():
            listed = self._listed(to_change=True)
            now = datetime.now(UTC).isoformat(timespec="seconds")
            notes, changed = [], []
            for entry in listed:
                if entry.removed or entry.number not in numbers:
                    changed.append(entry)
                elif yes and not entry.sendable:
                    notes.append(f"{entry.name} stays on this machine: {NO_LICENSE_TO_PASS_ON}.")
                    changed.append(entry)
                else:
                    notes.append(f"{entry.name}: {MAY_BE_SENT if yes else KEPT_HERE}.")
                    changed.append(replace(entry, may_send=yes, allowed=now if yes else ""))
            if not notes:
                raise OwnError("tick at least one session on the list")
            self._write(changed)
            return notes

    def remove(self, numbers: Collection[int]) -> list[str]:
        """Take the numbered sessions off this machine: the log, its conversion and its
        line on the list. Its number isn't given to another session."""
        with self._one_at_a_time():
            listed = self._listed(to_change=True)
            notes, changed = [], []
            for entry in listed:
                if entry.removed or entry.number not in numbers:
                    changed.append(entry)
                    continue
                for path in (
                    self.logs / f"{entry.session_id}.jsonl",
                    self.messages / f"{entry.session_id}.parquet",
                    self.settings.intermediate_dir / "sessions" / f"{entry.session_id}.parquet",
                ):
                    path.unlink(missing_ok=True)
                notes.append(f"{entry.name} was removed from this machine.")
                changed.append(
                    replace(entry, removed=True, label="", origin_ids=(), detail={}, may_send=False)
                )
            if not notes:
                raise OwnError("tick at least one session on the list")
            self._write(changed)
            return notes

    def convert_again(self) -> tuple[bool, str]:
        """Convert every listed session's log with the current converter. One that can no
        longer be converted keeps its log and the conversion it had."""
        with self._one_at_a_time():
            encoding = self._tokenizer()
            results = [self._convert(entry.session_id, encoding) for entry in self.entries()]
            failed = sum(1 for found in results if isinstance(found, str))
            said = f"Converted {len(results) - failed:,} sessions."
            if failed:
                said += f" {failed:,} couldn't be converted: what they had is as it was."
            return not failed, said

    @contextmanager
    def _one_at_a_time(self) -> Iterator[None]:
        if not self._busy.acquire(blocking=False):
            raise OwnError("sessions are being brought in: wait for that to finish")
        try:
            yield
        finally:
            self._busy.release()
