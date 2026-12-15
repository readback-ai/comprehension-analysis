"""The Claude Code logs on this machine, found by a project's name (docs/judge-ui.md).

Claude Code keeps a log of each session under `~/.claude/projects`, in a folder named for the
project's path with every character that isn't a letter or a digit turned into a dash.
Bringing one in meant finding that hidden folder in the file window. Here the logs are listed
for the page instead: the projects whose name holds what was typed, and each one's sessions,
newest first, with the day, the size and how the human's first words start.

Looking reads names, dates and the first lines of a log. Nothing is copied, converted or sent
until a log is brought in (own.py), and what is brought in stays on this machine unless it is
marked as one that may be sent.

This is for the app on your own machine. A hosted app has no such folder, and isn't given one.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from comprehension_analysis.judge_ui.own import MOST_BYTES, TOO_LARGE, OwnError

# A session's own log: its ID and .jsonl. A subagent's log sits in a folder below, and isn't
# a session.
LOG_NAME = re.compile(r"^[0-9a-fA-F][0-9a-fA-F-]{7,80}\.jsonl$")
# A project's folder: any name of one part that isn't hidden. Claude Code's own are letters,
# digits and dashes, and nothing here depends on that.
FOLDER_NAME = re.compile(r"^(?!\.)[^/\\\x00]{1,255}$")
WORKTREES = "/.claude/worktrees/"  # where the desktop app puts a session's own working tree
HEAD_BYTES = 512 * 1024  # how much of a log is read to say where it ran and how it starts
STARTS = 110  # characters of the human's first words shown
MOST_PROJECTS = 6  # projects shown for what was typed
MOST_LOGS = 12  # sessions shown of each
RECENT_LOGS = 4  # of each, when nothing is typed: the latest projects, at a glance


class LocalError(OwnError):
    """A log on this machine that can't be brought in, in words for the person who asked."""


@dataclass(frozen=True)
class Found:
    """A session's log, as the page lists it."""

    key: str  # what the page sends back to name it: its folder, a slash, its file
    file: str
    size: int
    changed: datetime  # when it was last written
    starts: str  # how the human's first typed words start; empty when the head has none

    @property
    def session(self) -> str:
        """The ID the session goes by in its own log: the file's name."""
        return self.file.removesuffix(".jsonl")


@dataclass(frozen=True)
class Project:
    """A project with sessions on this machine."""

    folder: str  # under the projects folder
    name: str  # the project's own folder, as it is written
    path: str  # where the project is, with the home folder as ~
    logs: tuple[Found, ...]  # the newest, first
    count: int  # how many sessions it has in all


def plain(text: str) -> str:
    """Words as they are compared: lower case, with anything that isn't a letter or a digit
    as a space. A project's folder and a typed name meet here whatever joins their parts."""
    return " ".join(re.sub(r"[^a-z0-9]+", " ", str(text).lower()).split())


def _head(path: Path) -> tuple[str, str]:
    """Where a log's session ran, and how the human's first typed words start, from the
    log's first lines. Either is empty when those lines don't say."""
    try:
        with path.open("rb") as file:
            lines = file.read(HEAD_BYTES).splitlines()
    except OSError:
        return "", ""
    cwd = starts = ""
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue  # the last line read can be cut short
        if not isinstance(record, dict):
            continue
        if not cwd and isinstance(record.get("cwd"), str):
            cwd = record["cwd"]
        if not starts:
            starts = _typed(record)
        if cwd and starts:
            break
    return cwd, starts


def _typed(record: dict) -> str:
    """The start of what the human typed, if this entry of a log is that: not a tool's
    result, a subagent's entry, or text the app wrote."""
    if record.get("type") != "user" or record.get("isMeta") or record.get("isSidechain"):
        return ""
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, list):
        texts = [b.get("text") for b in content if isinstance(b, dict) and b.get("type") == "text"]
        content = "\n".join(text for text in texts if isinstance(text, str))
    if not isinstance(content, str):
        return ""
    # A notice the app wrote ahead of the human's words, in the same entry.
    content = re.sub(r"\A(?:\s*<system-reminder>.*?</system-reminder>)+", "", content, flags=re.S)
    words = " ".join(content.split())
    if not words or words.startswith(("<", "Caveat:", "[Request interrupted")):
        return ""  # a command's wrapper, or the app's own line
    return words if len(words) <= STARTS else words[:STARTS].rstrip() + "…"


class LocalLogs:
    """The Claude Code logs under a projects folder: by default this machine's own."""

    def __init__(self, root: Path | None = None, home: Path | None = None) -> None:
        self.home = home or Path.home()
        self.root = root or self.home / ".claude" / "projects"

    @property
    def here(self) -> bool:
        """Whether there is such a folder to look in."""
        return self.root.is_dir()

    @property
    def where(self) -> str:
        """The folder, as the page names it."""
        return self._short(str(self.root))

    def _short(self, path: str) -> str:
        home = str(self.home)
        return "~" + path[len(home) :] if path == home or path.startswith(home + "/") else path

    def _inside(self, path: Path) -> bool:
        """Whether a folder or a log of the projects folder is really in it. A link that
        leads out of it isn't: what it points at is not listed, and none of it is read."""
        if not path.is_symlink():
            return True
        try:
            return path.resolve().is_relative_to(self.root.resolve())
        except OSError:
            return False

    def _logs(self, folder: Path) -> list[tuple[float, int, Path]]:
        """A project's session logs, the newest first: when written, how large, where."""
        found = []
        try:
            entries = list(folder.iterdir())
        except OSError:
            return []
        for entry in entries:
            if not LOG_NAME.match(entry.name):
                continue
            try:
                about = entry.stat()
            except OSError:
                continue
            if entry.is_file() and about.st_size and self._inside(entry):
                found.append((about.st_mtime, about.st_size, entry))
        return sorted(found, key=lambda item: item[0], reverse=True)

    def find(self, typed: str = "") -> tuple[list[Project], int]:
        """The projects whose folder holds every word typed, the one worked in latest first,
        each with its newest sessions; and how many more projects match than are given. With
        nothing typed: the projects worked in latest."""
        words = plain(typed).split()
        try:
            folders = [
                folder
                for folder in self.root.iterdir()
                if folder.is_dir() and FOLDER_NAME.match(folder.name) and self._inside(folder)
            ]
        except OSError:
            return [], 0
        matching = []
        for folder in folders:
            name = plain(folder.name)
            if all(word in name for word in words):
                logs = self._logs(folder)
                if logs:
                    matching.append((logs[0][0], folder, logs))
        matching.sort(key=lambda item: item[0], reverse=True)
        shown = RECENT_LOGS if not words else MOST_LOGS
        projects = []
        for _, folder, logs in matching[:MOST_PROJECTS]:
            listed, where = [], ""
            for written, size, path in logs[:shown]:
                cwd, starts = _head(path)
                where = where or cwd
                listed.append(
                    Found(
                        f"{folder.name}/{path.name}",
                        path.name,
                        size,
                        datetime.fromtimestamp(written, UTC),
                        starts,
                    )
                )
            name, place = self._named(folder.name, where)
            projects.append(Project(folder.name, name, place, tuple(listed), len(logs)))
        return projects, max(0, len(matching) - MOST_PROJECTS)

    def _named(self, folder: str, cwd: str) -> tuple[str, str]:
        """What to call a project, and where it is: from where its sessions ran, which the
        folder's name only hints at. A session the desktop app gave a working tree of its
        own belongs to the project the tree is under."""
        if not cwd:
            return folder.strip("-") or folder, ""
        base, _, tree = cwd.partition(WORKTREES)
        name = Path(base).name or base
        return (f"{name} (working tree {tree})" if tree else name), self._short(cwd)

    def check(self, key: str) -> Path:
        """Where the log is that the page was given `key` for, if it is one `read` hands
        over. A key is a folder and a file of the projects folder and nothing else: no way
        up or out of it is followed. Nothing of the log is read."""
        folder, _, file = str(key).partition("/")
        if not FOLDER_NAME.match(folder) or not LOG_NAME.match(file):
            raise LocalError("that isn't one of the logs listed")
        path = self.root / folder / file
        try:
            inside = path.resolve().is_relative_to(self.root.resolve())
            if not inside or not path.is_file():
                raise LocalError("that log isn't there any more")
            if path.stat().st_size > MOST_BYTES:
                raise LocalError(TOO_LARGE)
        except OSError as error:
            raise LocalError("that log couldn't be read") from error
        return path

    def read(self, key: str) -> tuple[str, bytes]:
        """A log by the key the page was given for it: the file's name, and what it holds."""
        path = self.check(key)
        try:
            return path.name, path.read_bytes()
        except OSError as error:
            raise LocalError("that log couldn't be read") from error
