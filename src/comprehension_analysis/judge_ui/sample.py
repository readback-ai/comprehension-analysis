"""The sample project the pages come with (docs/judge-ui.md).

Someone who opens the pages for the first time has nothing to point them at yet. So they
come with a project of their own: tidebot, a made-up tool that reads a harbour's tide gauge.
It has three commits and two sessions with a coding agent, in which a person asks for the
code, questions one part, runs the tests, and lets the rest through. Everything in it was
written for this purpose: no real project, person or session is in it.

The first time it is asked for, the sample is written into the data folder
(`sample-project/`): the code as a git checkout, and the two sessions as Claude Code would
have kept them, in a projects folder of the sample's own. Nothing is written into the
machine's own `~/.claude`. From there it is a project like any other: its sessions can be
read and given to a judge, and the oversight map can be made of it.

It also comes with a map already made (`sample_data/data.js`), so the three pages of a map
can be opened before anything is set up. `sample_data/map.json` says who answered in that
one: a model, with its name and the day, or a rule (`tests/sample_judge.py`: no model is
asked). The page that opens it says which. A test makes the map again by the rule and
compares: all of it where the rule answered, and what doesn't hang on the answers (the
snapshot, the code, the sessions, the table of levels) where a model did.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
from datetime import UTC, datetime
from pathlib import Path

from comprehension_analysis.config import Settings
from comprehension_analysis.judge_ui.local import LocalLogs

FOLDER = "sample-project"  # in the data folder
VERSION = 1  # of what is written there: a later one is written beside it
DATA = Path(__file__).resolve().parent / "sample_data"
PROJECT = "tidebot.json"  # the code, commit by commit, and the sessions
MAP = "data.js"  # the map already made of it: what the prototype wrote
ABOUT_MAP = "map.json"  # who answered in that map: a rule, or a model and when
RULE, MODEL = "rule", "model"
BUILT = "built.json"  # written last: a folder without it was cut short
# The map already made, as the maps' folder names it. It isn't a name a made map can get:
# those end in the judge and a mark of the project.
FINISHED = "sample-tidebot"
BY_RULE = (
    "This map came with the pages. The judge's answers in it were written by rule, to show"
    " the three pages: no model was asked. Make the map yourself to see what a model says."
)
BY_MODEL = (
    "This map came with the pages. The judge's answers in it are {judge}'s, asked through"
    " Claude Code on {made}. Make the map yourself to ask again: a model doesn't answer the"
    " same way twice."
)
NO_GIT = "the git command isn't on this machine"


class SampleError(Exception):
    """Why the sample project couldn't be written, in the page's words."""


def claude_folder(path: Path) -> str:
    """The folder Claude Code keeps a project's sessions in, under its projects folder: the
    project's path with a dash for everything that isn't a letter or a digit."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))


class Sample:
    """The sample project in a data folder: where it is, and how it gets there."""

    def __init__(self, settings: Settings, *, git: str = "git") -> None:
        self.folder = settings.data_dir / FOLDER / f"v{VERSION}"
        self._git = git
        self._lock = threading.Lock()
        self._about: dict | None = None

    @property
    def about(self) -> dict:
        """What the sample holds, as it ships."""
        if self._about is None:
            self._about = json.loads((DATA / PROJECT).read_text(encoding="utf-8"))
        return self._about

    @property
    def name(self) -> str:
        return str(self.about["name"])

    @property
    def words(self) -> str:
        """What the project is, in a sentence."""
        return str(self.about["about"])

    @property
    def branch(self) -> str:
        return str(self.about["branch"])

    @property
    def repo(self) -> Path:
        """The checkout."""
        return self.folder / self.name

    @property
    def projects(self) -> Path:
        """The sample's own projects folder, laid out as Claude Code's is."""
        return self.folder / "claude-projects"

    @property
    def project(self) -> str:
        """The sample's folder under its projects folder."""
        return claude_folder(self.repo)

    @property
    def logs(self) -> LocalLogs:
        """The sample's sessions, as this machine's own are listed."""
        return LocalLogs(self.projects, self.folder)

    @property
    def has_git(self) -> bool:
        """Whether the checkout has its history: without git it is files alone."""
        return (self.repo / ".git").exists()

    def finished(self) -> Path | None:
        """The map already made of the sample, as it ships; None where it doesn't."""
        path = DATA / MAP
        return path if path.is_file() else None

    def map_about(self) -> dict:
        """Who answered in the map that ships: `answers` is a model, with the `judge`'s
        name and the day it was `made`, or the rule. A file that doesn't say is the rule's:
        a model is never named without its file."""
        try:
            about = json.loads((DATA / ABOUT_MAP).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            about = None
        if isinstance(about, dict) and about.get("answers") == MODEL and about.get("judge"):
            return about
        return {"answers": RULE}

    @property
    def map_note(self) -> str:
        """What a page says of the map that ships, where it opens it."""
        about = self.map_about()
        if about["answers"] == RULE:
            return BY_RULE
        made = str(about.get("made") or "an earlier day")
        return BY_MODEL.format(judge=about["judge"], made=made)

    @property
    def map_by(self) -> str:
        """The same in a few words, for a tag."""
        about = self.map_about()
        return (
            "answers written by rule"
            if about["answers"] == RULE
            else f"answers by {about['judge']}"
        )

    def ensure(self) -> None:
        """Write the sample into the data folder, unless it is there. It is built beside
        where it goes and moved there whole, so a start that was cut short leaves nothing
        that looks finished."""
        with self._lock:
            if (self.folder / BUILT).is_file():
                return
            scratch = self.folder.with_name(f"{self.folder.name}.building-{os.getpid()}")
            try:
                if scratch.exists():
                    shutil.rmtree(scratch)
                scratch.mkdir(parents=True)
                self._write(scratch)
                if self.folder.exists():  # one cut short before it was marked
                    shutil.rmtree(self.folder)
                scratch.replace(self.folder)
            except OSError as error:
                shutil.rmtree(scratch, ignore_errors=True)
                raise SampleError(f"the sample project couldn't be written: {error}") from error

    def _write(self, scratch: Path) -> None:
        about = self.about
        repo = scratch / self.name
        repo.mkdir()
        git = shutil.which(self._git)
        if git:
            self._run(git, repo, "init", "-q")
            self._run(git, repo, "symbolic-ref", "HEAD", f"refs/heads/{self.branch}")
        for commit in about["commits"]:
            for name, content in commit["files"].items():
                path = repo / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")
            if git:
                self._run(git, repo, "add", "-A")
                self._run(git, repo, "commit", "-q", "-m", commit["message"], when=commit["when"])
        # The sessions name the files where they will be: in the folder this one is moved to.
        folder = scratch / self.projects.name / self.project
        folder.mkdir(parents=True)
        for session in about["sessions"]:
            entries = _entries(session, str(self.repo), self.branch)
            path = folder / f"{session['id']}.jsonl"
            path.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
            last = datetime.fromisoformat(entries[-1]["timestamp"].replace("Z", "+00:00"))
            os.utime(path, (last.timestamp(), last.timestamp()))
        built = {"version": VERSION, "git": bool(git), "built": datetime.now(UTC).isoformat()}
        (scratch / BUILT).write_text(json.dumps(built), encoding="utf-8")

    def _run(self, git: str, repo: Path, *args: str, when: str = "") -> None:
        """A git command in the checkout, as the sample's made-up author and with none of
        this machine's own git settings: the same commits come out everywhere."""
        author = self.about["author"]
        env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(repo.parent),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_AUTHOR_NAME": author["name"],
            "GIT_AUTHOR_EMAIL": author["email"],
            "GIT_COMMITTER_NAME": author["name"],
            "GIT_COMMITTER_EMAIL": author["email"],
            "LC_ALL": "C",
        }
        if when:
            env.update(GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when)
        settings = ["-c", "commit.gpgsign=false", "-c", "core.autocrlf=false"]
        settings += ["-c", "core.hooksPath=", "-c", "init.templateDir="]
        try:
            subprocess.run(
                [git, "-C", str(repo), *settings, *args],
                check=True,
                capture_output=True,
                env=env,
                stdin=subprocess.DEVNULL,
                timeout=60,
            )
        except (OSError, subprocess.SubprocessError) as error:
            said = getattr(error, "stderr", b"") or b""
            words = said.decode("utf-8", errors="replace").strip()[-300:]
            raise OSError(f"git {args[0]} failed ({words or type(error).__name__})") from error


def _entries(session: dict, repo: str, branch: str) -> list[dict]:
    """A session's log, line by line, as Claude Code writes one: what the human typed, what
    the agent said, and each tool call with its result."""
    entries, second, tool = [], 0, 0

    def entry(kind: str, content: object) -> dict:
        message: dict = {"role": kind, "content": content}
        if kind == "assistant":
            message = {
                "id": f"msg_{second}",
                "model": "claude-opus-4-6",
                "type": "message",
                **message,
            }
        minute, sec = divmod(second, 60)
        return {
            "sessionId": session["id"],
            "version": "2.1.0",
            "cwd": repo,
            "gitBranch": branch,
            "userType": "external",
            "isSidechain": False,
            "type": kind,
            "timestamp": f"{session['day']}T10:{minute:02d}:{sec:02d}.000Z",
            "uuid": f"{kind[0]}-{second}",
            "message": message,
        }

    for what, said in session["steps"]:
        second += 20
        if what == "H":
            entries.append(entry("user", said))
        elif what == "A":
            entries.append(entry("assistant", [{"type": "text", "text": said}]))
        else:
            tool += 1
            given = {
                key: value.replace("{repo}", repo) if isinstance(value, str) else value
                for key, value in said.items()
            }
            call = {"type": "tool_use", "id": f"toolu_{tool}", "name": what, "input": given}
            entries.append(entry("assistant", [call]))
            second += 1
            result = [{"type": "tool_result", "tool_use_id": f"toolu_{tool}", "content": "ok"}]
            entries.append(entry("user", result))
            second -= 1
    return entries
