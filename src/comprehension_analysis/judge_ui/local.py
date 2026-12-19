"""The Claude Code logs on this machine, by project (docs/judge-ui.md).

Claude Code keeps a log of each session under `~/.claude/projects`, in a folder named for the
project's path with every character that isn't a letter or a digit turned into a dash.
Bringing one in meant finding that hidden folder in the file window. Here the logs are listed
for the page instead: the projects that have sessions, the one worked in latest first, and
each project's sessions, newest first, with the day, the size and how the human's first
words start.

Looking reads names, dates and the first lines of a log. Nothing is copied, converted or sent
until a log is brought in (own.py), and what is brought in stays on this machine unless it is
marked as one that may be sent.

Claude Code has a folder for every path a session ran in, so one piece of work is spread over
many: the checkout, each working tree of it, a subfolder, a second clone. The pages show it
as one project (`groups`). A project is a git repository on this machine: every folder whose
sessions ran in a checkout or a working tree of it goes with it, and so does one that is gone
where its path says whose it was. What ran in no repository is listed together as scratch.
Which repository a folder is in is read from git's own files there. No command is run.

Logs uploaded to the pages are kept in a projects folder of the pages' own, in the data
folder (`uploads`), laid out as Claude Code's is: a folder for where the sessions ran, a file
a session. They are sorted like the rest. A session that ran in a repository this machine has
joins that project, by the same rules as a folder that is gone; the others are a project of
their own, with no code here to lay them over until someone says where it is (`place`).

This is for the app on your own machine. A hosted app has no such folder, and isn't given one.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from pathlib import Path
from typing import BinaryIO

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
MOST_LISTED = 300  # sessions listed on a project's own page: the newest
SCRATCH = "scratch"  # what the sessions that ran in no git repository are listed under
SCRATCH_NAME = "Not in a git repository"  # and what a page calls them
KEY = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")  # a project, in a page's address
JOINS = "-_. "  # what joins a project's name to the rest of a folder's, as in app-fix
SHORTEST_NAME = 3  # a shorter name isn't looked for in a path that is gone
ORIGIN = re.compile(r'^\[\s*remote\s+"origin"\s*\]$', re.I)
# What the folder of an uploaded log is named with, ahead of where its session ran. Claude Code
# writes a dash for a dot, so no folder of its own starts like this.
UPLOADED = "uploaded."
UPLOADS = "uploads"  # in the data folder: where the logs uploaded to the pages are kept
A_LOG = "[0-9a-f]*-*.jsonl"  # a session's log, as the oversight map's prototype looks for one
PLACES = "places.json"  # in the uploads folder: where the code of an upload's project is
TAIL_BYTES = 64 * 1024  # how much of a log's end is read for when its session was last written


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
    branch: str = ""  # the branch it started on, where its log says
    tree: str = ""  # which of its project's folders it ran in; empty for the checkout itself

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

    @property
    def changed(self) -> datetime | None:
        """When it was last worked in: when its newest session was last written."""
        return self.logs[0].changed if self.logs else None


@dataclass(frozen=True)
class Checkout:
    """The git repository a folder is in, as git's own files there say."""

    top: Path | None  # the working tree the folder is in; None in a repository without one
    common: Path  # the repository itself, which its working trees share
    added: bool = False  # whether that working tree is one added to the repository

    @property
    def main(self) -> Path | None:
        """The repository's first folder: the one its .git folder is in, or the one whose
        .git file points straight at it (seedbank/.git, for seedbank/.bare). None for a
        repository that is its own folder."""
        if self.common.name == ".git":
            return self.common.parent
        beside = self.common.parent / ".git"
        try:
            if beside.is_file():
                kept = re.match(r"gitdir:\s*(.+)", beside.read_text(errors="replace"))
                if kept and (beside.parent / kept.group(1).strip()).resolve() == self.common:
                    return beside.parent
        except (OSError, RuntimeError):
            pass
        return None

    @property
    def origin(self) -> str:
        """Where the repository was cloned from, the same however it is reached and whoever
        by: github.com/owner/name. Empty when it has no remote called origin."""
        try:
            lines = (self.common / "config").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        inside = False
        for line in lines.splitlines():
            line = line.strip()
            if line.startswith("["):
                inside = bool(ORIGIN.match(line))
            elif inside and (found := re.match(r"url\s*=\s*(.+)$", line, re.I)):
                where = found.group(1).strip().strip('"')
                where = re.sub(r"^[A-Za-z][A-Za-z0-9+.-]*://", "", where)
                where = re.sub(r"^[^/:@]*@", "", where)
                return re.sub(r"\.git$", "", where.rstrip("/")).replace(":", "/").lower()
        return ""

    @property
    def name(self) -> str:
        """What the project goes by: the repository's name where it was cloned from, or
        failing that the folder it is in."""
        named = self.origin.rsplit("/", 1)[-1]
        if not named and self.main is not None:
            named = self.main.name
        elif not named:
            # A repository kept without a working tree: its own folder (seedbank.git), or
            # the folder it is tucked into under a hidden name (seedbank/.bare).
            hidden = self.common.name.startswith(".")
            named = self.common.parent.name if hidden else self.common.name
        return re.sub(r"\.git$", "", named) or self.common.name

    @property
    def trees(self) -> list[Path]:
        """The working trees git has on record beside the first: one that was deleted by
        hand is still here, until git clears its record."""
        found = []
        try:
            records = sorted((self.common / "worktrees").iterdir())
        except OSError:
            return found
        for record in records:
            try:
                kept = (record / "gitdir").read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                continue
            if kept:
                found.append(Path(kept).parent)
        return found


def checkout_of(folder: Path, home: Path | None = None) -> Checkout | None:
    """The git repository `folder` is in, by the files git keeps there; None when it is in
    none. A repository at the home folder or above it isn't taken: some keep their settings
    in one there, and it would take in every folder they have."""
    for at in (folder, *folder.parents):
        if home is not None and (at == home or at in home.parents):
            return None
        dot = at / ".git"
        try:
            if dot.is_dir():
                return Checkout(at, dot.resolve())
            if dot.is_file():  # a working tree added to a repository, or a submodule
                kept = re.match(
                    r"gitdir:\s*(.+)", dot.read_text(encoding="utf-8", errors="replace")
                )
                if kept is None:
                    return None
                own = Path(kept.group(1).strip())
                own = own if own.is_absolute() else at / own
                shared = own / "commondir"
                if shared.is_file():
                    common = own / shared.read_text(encoding="utf-8", errors="replace").strip()
                    return Checkout(at, common.resolve(), added=True)
                if own.parent.name == "worktrees" and not own.exists():
                    # Its repository is gone: still one project.
                    return Checkout(at, own.parent.parent.resolve(), added=True)
                return Checkout(at, own.resolve())  # it points straight at its repository
            if (at / "HEAD").is_file() and (at / "objects").is_dir() and (at / "refs").is_dir():
                return Checkout(None, at.resolve())  # a repository with no working tree
        except (OSError, RuntimeError):  # unreadable, or links that lead in a circle
            return None
    return None


@dataclass(frozen=True)
class Member:
    """A folder of the projects folder whose sessions are a project's."""

    folder: str  # under the projects folder
    ran: str  # where its sessions ran, in full; empty when its logs don't say
    tree: str  # which of the project's folders that is, as a page says it; empty: the first
    count: int  # how many sessions it has
    changed: datetime  # when its newest was last written
    uploaded: bool = False  # whether its logs were uploaded to the pages
    placed: bool = False  # whether someone said where its code is (`LocalLogs.place`)


@dataclass(frozen=True)
class Group:
    """A project as the pages show one: a git repository on this machine, with every folder
    of the projects folder whose sessions ran in it. Or `SCRATCH`: what ran in none."""

    key: str  # in a page's address
    name: str
    path: str  # where it is, with the home folder as ~; empty for scratch
    checkout: str  # a folder of it on this machine to read its code from, in full, or empty
    members: tuple[Member, ...]  # the one worked in latest first
    # Whether it is uploaded sessions alone, of a project whose code isn't on this machine:
    # there is nothing to lay them over until someone says where it is.
    uploaded: bool = False

    @property
    def scratch(self) -> bool:
        return self.key == SCRATCH

    @property
    def placed(self) -> tuple[str, ...]:
        """Its folders of uploaded sessions that are here because someone said so."""
        return tuple(member.folder for member in self.members if member.placed)

    @property
    def count(self) -> int:
        return sum(member.count for member in self.members)

    @property
    def changed(self) -> datetime | None:
        return self.members[0].changed if self.members else None

    @property
    def folders(self) -> tuple[str, ...]:
        return tuple(member.folder for member in self.members)

    @property
    def trees(self) -> int:
        """How many folders its sessions ran in."""
        return len(self.members)


def _whose(
    ran: str, places: dict[str, list[tuple[Path, str]]], names: dict[str, str]
) -> tuple[str, str | None]:
    """Which repository a folder that is gone was of, as far as its path says, and which of
    its folders it was, as a page says it. It is a working tree git has on record, a folder
    under one that is known, or a folder named for the project (app-fix, for app): then
    nothing says which of its folders, and that is None. The longest fit is taken. Without
    one, the repository is empty."""
    at = Path(ran.partition(WORKTREES)[0])
    above = {at, *at.parents}  # itself and every folder it was in, to look each one up once
    under = [
        (len(top.parts), same, top, label)
        for same, known in places.items()
        for top, label in known
        if top in above
    ]
    if under:
        _, same, top, label = max(under, key=lambda fit: fit[:2])
        below = at.relative_to(top).as_posix()
        below = "" if below == "." else below
        return same, f"{label}/{below}" if label and below else label or below
    parts = [part.lower() for part in at.parts]
    named = []
    for same, name in names.items():
        name = name.lower()
        if len(name) >= SHORTEST_NAME and any(
            part == name or (part.startswith(name) and part[len(name)] in JOINS) for part in parts
        ):
            named.append((len(name), same))
    return (max(named)[1], None) if named else ("", "")


def _tree(found: Checkout, at: Path) -> str:
    """Which of a repository's folders `at` is, as a page says it: nothing for its first
    working tree, the folder below it, or the working tree that was added."""
    top = found.top
    try:
        if top is None:  # a repository with no working tree: the folder of it the session ran in
            below = at.resolve().relative_to(found.common).as_posix()
            return "" if below == "." else below
        below = at.resolve().relative_to(top.resolve()).as_posix()
    except (OSError, ValueError, RuntimeError):
        below = "."
    if top is None:
        return ""
    below = "" if below == "." else below
    if not found.added:
        return below
    return f"working tree {top.name}" + (f"/{below}" if below else "")


def _key(name: str, same: str) -> str:
    """A project's key in a page's address: its name as an address takes it, and a mark of
    which repository it is, so that two of one name are two."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-") or "project"
    return f"{slug}-{hashlib.sha256(same.encode()).hexdigest()[:8]}"


def plain(text: str) -> str:
    """Words as they are compared: lower case, with anything that isn't a letter or a digit
    as a space. A project's folder and a typed name meet here whatever joins their parts."""
    return " ".join(re.sub(r"[^a-z0-9]+", " ", str(text).lower()).split())


def _head(path: Path) -> tuple[str, str]:
    """Where a log's session ran, and how the human's first typed words start, from the
    log's first lines. Either is empty when those lines don't say."""
    return _about(path)[:2]


def _about(path: Path) -> tuple[str, str, str]:
    """The same, and the branch the session started on."""
    try:
        with path.open("rb") as file:
            return _about_of(file)
    except OSError:
        return "", "", ""


def _about_of(file: BinaryIO) -> tuple[str, str, str]:
    """Where a log's session ran, how the human's first typed words start, and the branch it
    started on, from the first lines of the log as `file` holds it."""
    cwd = starts = branch = ""
    left = HEAD_BYTES
    try:
        # A line at a time, and no further than it takes: a project's page asks this of
        # every session it lists.
        while left > 0 and not (cwd and starts):
            line = file.readline(left)
            if not line:
                break
            left -= len(line)
            try:
                record = json.loads(line)
            except ValueError:
                continue  # the last line read can be cut short
            if not isinstance(record, dict):
                continue
            if not cwd and isinstance(record.get("cwd"), str):
                cwd = record["cwd"]
                told = record.get("gitBranch")
                branch = told if isinstance(told, str) and told != "HEAD" else ""
            if not starts:
                starts = _typed(record)
    except OSError:
        pass
    return cwd, starts, branch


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


@dataclass(frozen=True)
class Kept:
    """What became of a log uploaded to the pages."""

    key: str  # what a project's page names it by: its folder, a slash, its file
    already: bool = False  # whether it was one of this machine's own already: nothing was kept


class LocalLogs:
    """The Claude Code logs under a projects folder: by default this machine's own. With
    `uploads`, the logs uploaded to the pages too, from the folder they are kept in."""

    def __init__(
        self, root: Path | None = None, home: Path | None = None, uploads: Path | None = None
    ) -> None:
        self.home = home or Path.home()
        self.root = root or self.home / ".claude" / "projects"
        self.uploads = uploads

    @property
    def here(self) -> bool:
        """Whether there is such a folder to look in."""
        return self.root.is_dir() or (self.uploads is not None and self.uploads.is_dir())

    @property
    def where(self) -> str:
        """The folder, as the page names it."""
        return self._short(str(self.root))

    def _short(self, path: str) -> str:
        home = str(self.home)
        return "~" + path[len(home) :] if path == home or path.startswith(home + "/") else path

    def _inside(self, path: Path, root: Path | None = None) -> bool:
        """Whether a folder or a log of the projects folder is really in it. A link that
        leads out of it isn't: what it points at is not listed, and none of it is read."""
        if not path.is_symlink():
            return True
        try:
            return path.resolve().is_relative_to((root or self.root).resolve())
        except OSError:
            return False

    def _at(self, folder: str) -> Path:
        """Where a folder of sessions is: among the uploads when it is named as one of
        theirs, in the projects folder otherwise."""
        if self.uploads is not None and folder.startswith(UPLOADED):
            return self.uploads / folder
        return self.root / folder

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
            if entry.is_file() and about.st_size and self._inside(entry, folder.parent):
                found.append((about.st_mtime, about.st_size, entry))
        return sorted(found, key=lambda item: item[0], reverse=True)

    def _folders(self, uploads: bool = False) -> list[Path]:
        """The folders of the projects folder that are a project's own. With `uploads`, the
        folders of uploaded logs too: those are told apart by their names alone, so a folder
        named like one of them counts only where the uploads are kept."""
        found = []
        for root, theirs in ((self.root, False), (self.uploads, True)):
            if root is None or (theirs and not uploads):
                continue
            try:
                entries = list(root.iterdir())
            except OSError:
                continue
            found += [
                folder
                for folder in entries
                if folder.is_dir()
                and FOLDER_NAME.match(folder.name)
                and folder.name.startswith(UPLOADED) == theirs
                and self._inside(folder, root)
            ]
        return found

    def _listed(self, folder: Path, logs: list[tuple[float, int, Path]], shown: int) -> Project:
        """A project as the page lists it: named for where its sessions ran, with its newest
        `shown` sessions."""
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
        return Project(folder.name, name, place, tuple(listed), len(logs))

    def projects(self) -> list[Project]:
        """Every project with sessions here, the one worked in latest first. Each comes with
        its newest session alone: that says what to call it, where it is and when it was
        last worked in."""
        found = []
        for folder in self._folders():
            logs = self._logs(folder)
            if logs:
                found.append((logs[0][0], folder, logs))
        found.sort(key=lambda item: item[0], reverse=True)
        return [self._listed(folder, logs, 1) for _, folder, logs in found]

    def project(self, folder: str, most: int = MOST_LISTED) -> Project | None:
        """One project by its folder under the projects folder, with its sessions, the
        newest first, up to `most`; None when there is no such project. The folder is one
        part of a path and nothing else: no way up or out of the projects folder."""
        if not FOLDER_NAME.match(str(folder)):
            return None
        path = self.root / str(folder)
        try:
            inside = path.is_dir() and path.resolve().parent == self.root.resolve()
        except OSError:
            inside = False
        if not inside or not self._inside(path):
            return None
        logs = self._logs(path)
        return self._listed(path, logs, most) if logs else None

    def where_ran(self, folder: str) -> str:
        """Where a project's sessions ran, in full, as its newest log says; empty when it
        doesn't. A session the desktop app gave a working tree of its own ran under the
        project the tree belongs to."""
        if not FOLDER_NAME.match(str(folder)):
            return ""
        for _, _, path in self._logs(self.root / str(folder))[:3]:
            cwd = _head(path)[0]
            if cwd:
                return cwd.partition(WORKTREES)[0]
        return ""

    def find(self, typed: str = "") -> tuple[list[Project], int]:
        """The projects whose folder holds every word typed, the one worked in latest first,
        each with its newest sessions; and how many more projects match than are given. With
        nothing typed: the projects worked in latest."""
        words = plain(typed).split()
        folders = self._folders()
        matching = []
        for folder in folders:
            name = plain(folder.name)
            if all(word in name for word in words):
                logs = self._logs(folder)
                if logs:
                    matching.append((logs[0][0], folder, logs))
        matching.sort(key=lambda item: item[0], reverse=True)
        shown = RECENT_LOGS if not words else MOST_LOGS
        projects = [
            self._listed(folder, logs, shown) for _, folder, logs in matching[:MOST_PROJECTS]
        ]
        return projects, max(0, len(matching) - MOST_PROJECTS)

    # A project at a time: the folders of one git repository together

    def groups(self) -> list[Group]:
        """Every project with sessions here, the one worked in latest first, and after them
        what ran in no repository. Each folder's newest log says where its sessions ran;
        git's files there say which repository that is. An uploaded log's folder is sorted
        by where someone said its code is, when someone has."""
        said = self._placed()
        folders = []
        for folder in self._folders(uploads=True):
            logs = self._logs(folder)
            if not logs:
                continue
            ran = next((cwd for cwd in (_head(path)[0] for _, _, path in logs[:3]) if cwd), "")
            written = datetime.fromtimestamp(logs[0][0], UTC)
            up = folder.name.startswith(UPLOADED)
            folders.append((written, folder.name, len(logs), ran, up, said.get(folder.name, "")))
        folders.sort(key=lambda found: (found[0], found[1]), reverse=True)

        # By what makes a repository the same one: each folder git keeps it in on this
        # machine (two clones of one remote are two), the one worked in latest first.
        repos: dict[str, list[Checkout]] = {}
        origins: dict[Path, str] = {}  # read once for each
        members: dict[str, list[Member]] = {}
        # The working trees sessions ran in, newest first, each with what a page calls it.
        tops: dict[str, list[tuple[Path, str]]] = {}
        seen: set[Path] = set()
        left = []  # the folders no repository was found for, with whether they are there
        for written, name, count, ran, up, where in folders:
            base, _, tree = (where or ran).partition(WORKTREES)
            at = Path(where or ran) if where or ran else None
            if at is not None and not at.is_dir() and tree and Path(base).is_dir():
                at = Path(base)  # the app's own working tree, cleared away: its project's
            there = at is not None and at.is_dir()
            found = checkout_of(at, self.home) if at is not None and there else None
            if found is None:
                left.append((written, name, count, ran, there, up))
                continue
            if found.common not in origins:
                origins[found.common] = found.origin
            same = origins[found.common] or str(found.common)
            kept = repos.setdefault(same, [])
            if all(found.common != other.common for other in kept):
                kept.append(found)
            label = f"working tree {tree}" if tree and str(at) == base else _tree(found, at)
            if up:
                label = "uploaded"
            members.setdefault(same, []).append(
                Member(name, ran, label, count, written, up, bool(where))
            )
            if found.top is not None and found.top not in seen:
                seen.add(found.top)
                tops.setdefault(same, []).append((found.top, _tree(found, found.top)))

        names = {same: kept[0].name for same, kept in repos.items()}
        # Where each repository's folders are, or were: its first working tree, the ones git
        # has on record, and the ones sessions ran in.
        places = {
            same: [
                *((found.main, "") for found in kept if found.main is not None),
                *((tree, f"working tree {tree.name}") for found in kept for tree in found.trees),
                *tops.get(same, []),
            ]
            for same, kept in repos.items()
        }
        scratch, loose = [], []
        for written, name, count, ran, there, up in left:
            same, label = ("", "") if there or not ran else _whose(ran, places, names)
            if same and up:
                members[same].append(Member(name, ran, "uploaded", count, written, True))
            elif same:
                tree = ran.partition(WORKTREES)[2]
                if tree:
                    label = f"working tree {tree}"
                elif label is None:  # by its name alone
                    label = f"{self._short(ran)} (folder no longer exists)"
                members[same].append(Member(name, ran, label, count, written))
            elif up:  # of a project whose code isn't here: one of its own, until it is
                loose.append(Member(name, ran, "", count, written, True))
            else:
                scratch.append(Member(name, ran, self._short(ran) or name, count, written))

        groups = []
        for same, kept in repos.items():
            mains = (found.main for found in kept if found.main is not None)
            first = next((main for main in mains if main.is_dir()), None)
            # Its code is read from its first folder, or from a working tree sessions ran in.
            # One that is its own folder, with no first working tree, is shown as that.
            read = first or next((top for top, _ in tops.get(same, [])), None) or kept[0].common
            listed = sorted(members[same], key=lambda m: (m.changed, m.folder), reverse=True)
            groups.append(
                Group(
                    _key(names[same], same),
                    names[same],
                    self._short(str(first or kept[0].common)),
                    str(read),
                    tuple(listed),
                )
            )
        for member in loose:
            ran = member.ran.partition(WORKTREES)[0]
            name = (Path(ran).name if ran else "") or "Uploaded sessions"
            key = _key(name, member.folder)
            groups.append(Group(key, name, "", "", (member,), uploaded=True))
        groups.sort(key=lambda group: (group.changed, group.key), reverse=True)
        if scratch:
            groups.append(Group(SCRATCH, SCRATCH_NAME, "", "", tuple(scratch)))
        return groups

    def group(self, key: str) -> Group | None:
        """One project by its key in a page's address; None when there is no such one."""
        if not KEY.match(str(key)):
            return None
        return next((group for group in self.groups() if group.key == key), None)

    def sessions(self, group: Group, most: int = MOST_LISTED) -> list[Found]:
        """A project's sessions from all of its folders, the newest first, up to `most`."""
        logs, seen = [], set()
        for member in group.members:
            for written, size, path in self._logs(self._at(member.folder)):
                if path.name not in seen:  # a session uploaded twice, from two places, is one
                    seen.add(path.name)
                    logs.append((written, size, path, member))
        logs.sort(key=lambda log: (log[0], log[2].name), reverse=True)
        listed = []
        for written, size, path, member in logs[:most]:
            _, starts, branch = _about(path)
            listed.append(
                Found(
                    f"{member.folder}/{path.name}",
                    path.name,
                    size,
                    datetime.fromtimestamp(written, UTC),
                    starts,
                    branch,
                    member.tree,
                )
            )
        return listed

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
            raise LocalError("that session isn't in the list")
        path = self._at(folder) / file
        try:
            inside = path.resolve().is_relative_to(self._at(folder).parent.resolve())
            if not inside or not path.is_file():
                raise LocalError("that session's file no longer exists")
            if path.stat().st_size > MOST_BYTES:
                raise LocalError(TOO_LARGE)
        except OSError as error:
            raise LocalError("that session's file couldn't be read") from error
        return path

    def read(self, key: str) -> tuple[str, bytes]:
        """A log by the key the page was given for it: the file's name, and what it holds."""
        path = self.check(key)
        try:
            return path.name, path.read_bytes()
        except OSError as error:
            raise LocalError("that session's file couldn't be read") from error

    # Logs uploaded to the pages

    def spot(self, name: str, data: bytes) -> Kept:
        """Where an uploaded log belongs: the session of this machine's own it is already,
        or the place among the uploads it would be kept at, in a folder named for where its
        session ran, as Claude Code names one. `name` is what the file was called. Nothing
        is written."""
        if self.uploads is None:
            raise LocalError("uploads aren't available here")
        file = self._file_name(name, data, hashlib.sha256(data).hexdigest())
        for folder in self._folders():
            if (folder / file).is_file():
                return Kept(f"{folder.name}/{file}", already=True)
        ran = _about_of(io.BytesIO(data))[0]
        folder = UPLOADED + (re.sub(r"[^A-Za-z0-9]", "-", ran)[:180] if ran else "sessions")
        return Kept(f"{folder}/{file}")

    def keep(self, name: str, data: bytes) -> Kept:
        """Keep an uploaded log where `spot` says: from there it is listed, read and laid
        over code like any other. A session this machine's own projects folder has already
        is left where it is, and nothing is kept. Whether the log is one a page can read is
        for whoever calls this to have checked (own.py converts it)."""
        spot = self.spot(name, data)
        if spot.already:
            return spot
        path = self.uploads / spot.key
        scratch = path.with_name(f".{path.name}.writing")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            # A log goes on being written: of two copies of a session, the longer is kept.
            if not path.is_file() or path.stat().st_size < len(data):
                scratch.write_bytes(data)
                written = _last_written(data)
                if written is not None:
                    os.utime(scratch, (written, written))
                scratch.replace(path)
        except OSError as error:
            raise LocalError("the uploaded file couldn't be saved") from error
        finally:
            with contextlib.suppress(OSError):
                scratch.unlink()
        return spot

    def _file_name(self, name: str, data: bytes, digest: str) -> str:
        """What an uploaded log's file is called here: for its session's own ID, as Claude
        Code names one, which the file's name says or failing that the log's last line that
        has one. A log with neither goes by its content."""
        last = re.split(r"[\\/]", str(name or ""))[-1].lower()
        if LOG_NAME.match(last) and fnmatchcase(last, A_LOG):
            return last
        for line in reversed(data[-TAIL_BYTES:].splitlines()):
            try:
                told = json.loads(line).get("sessionId")
            except (ValueError, AttributeError):
                continue
            named = f"{told}.jsonl".lower() if isinstance(told, str) else ""
            if LOG_NAME.match(named) and fnmatchcase(named, A_LOG):
                return named
        return f"{digest[:8]}-{digest[8:24]}.jsonl"

    def _placed(self) -> dict[str, str]:
        """Where the code is of each folder of uploads someone has said it of."""
        if self.uploads is None:
            return {}
        try:
            record = json.loads((self.uploads / PLACES).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(record, dict):
            return {}
        return {str(k): v for k, v in record.items() if isinstance(v, str) and v}

    def place(self, folders: Sequence[str], where: str = "") -> None:
        """Say where the code is that some folders of uploads are about: a folder on this
        machine that is in a git repository. From then on their sessions are that project's.
        With no `where`, that is taken back."""
        if self.uploads is None:
            raise LocalError("uploads aren't available here")
        at = ""
        if where.strip():
            typed = where.strip()
            if typed == "~" or typed.startswith("~/"):
                typed = str(self.home) + typed[1:]
            path = Path(typed)
            if not path.is_absolute():
                raise LocalError("enter the folder's full path, starting with / or ~")
            if not path.is_dir():
                raise LocalError(f"{self._short(str(path))} isn't a folder on this computer")
            if checkout_of(path, self.home) is None:
                raise LocalError(f"{self._short(str(path))} isn't in a git repository")
            at = str(path)
        said = self._placed()
        for folder in folders:
            if not (folder.startswith(UPLOADED) and FOLDER_NAME.match(folder)):
                raise LocalError("that isn't an uploaded project")
            if at:
                said[folder] = at
            else:
                said.pop(folder, None)
        try:
            self._write_placed(said)
        except OSError as error:
            raise LocalError("the code location couldn't be saved") from error

    def forget(self, folders: Sequence[str]) -> int:
        """Remove folders of uploaded sessions from the uploads: every log in them, and what
        was said of where their code is. The files they were uploaded from are somewhere
        else, and aren't touched. Returns how many sessions that was."""
        if self.uploads is None:
            raise LocalError("uploads aren't available here")
        for folder in folders:
            if not (folder.startswith(UPLOADED) and FOLDER_NAME.match(folder)):
                raise LocalError("that isn't an uploaded project")
        gone = 0
        try:
            for folder in folders:
                at = self.uploads / folder
                if at.is_symlink() or not at.is_dir():
                    continue
                for _, _, path in self._logs(at):
                    path.unlink()
                    gone += 1
                with contextlib.suppress(OSError):  # something else is in it: left as it is
                    at.rmdir()
            said = self._placed()
            if any(folder in said for folder in folders):
                self._write_placed({k: v for k, v in said.items() if k not in folders})
        except OSError as error:
            raise LocalError("the uploaded sessions couldn't be removed") from error
        return gone

    def _write_placed(self, said: dict[str, str]) -> None:
        self.uploads.mkdir(parents=True, exist_ok=True)
        scratch = self.uploads / (PLACES + ".writing")
        scratch.write_text(json.dumps(said, indent=1), encoding="utf-8")
        scratch.replace(self.uploads / PLACES)


def _last_written(data: bytes) -> float | None:
    """When a log's session was last written, as its last line with a time says; None when
    none does, or the time is yet to come."""
    for line in reversed(data[-TAIL_BYTES:].splitlines()):
        try:
            told = json.loads(line).get("timestamp")
            moment = datetime.fromisoformat(told.replace("Z", "+00:00"))
        except (ValueError, AttributeError, TypeError):
            continue
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        return moment.timestamp() if moment <= datetime.now(UTC) else None
    return None
