"""A project at a time (docs/judge-ui.md): the folders Claude Code keeps sessions in, put
together by the git repository their sessions ran in. The machine here is made up: its
folders, its repositories (as the files git keeps, written by hand: no command is run) and
its sessions."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from test_judge_own import LOG

from comprehension_analysis.judge_ui.local import (
    SCRATCH,
    LocalLogs,
    checkout_of,
)

SEEDBANK = "git@github.com:a-dev/seedbank.git"
needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git isn't installed")


class Machine:
    """A home folder with projects in it, and Claude Code's logs of sessions run in them."""

    def __init__(self, tmp_path: Path) -> None:
        self.home = tmp_path / "home"
        self.root = self.home / ".claude" / "projects"
        self.root.mkdir(parents=True)
        self.count = 0

    @property
    def logs(self) -> LocalLogs:
        return LocalLogs(self.root, self.home)

    def repo(self, path: str, origin: str = "", bare: bool = False) -> Path:
        """A git repository at `path` under the home folder, as git's files say it."""
        folder = self.home / path
        own = folder if bare else folder / ".git"
        (own / "objects").mkdir(parents=True)
        (own / "refs").mkdir()
        (own / "HEAD").write_text("ref: refs/heads/main\n")
        remote = (
            f'[remote "origin"]\n\turl = {origin}\n\tfetch = +refs/*:refs/*\n' if origin else ""
        )
        (own / "config").write_text(f"[core]\n\tbare = {str(bare).lower()}\n{remote}")
        return folder

    def tree(self, repo: Path, path: str, there: bool = True) -> Path:
        """A working tree added to `repo`, at `path` under the home folder. Not `there`: it
        was deleted by hand, and git still has it on record."""
        folder = self.home / path
        own = repo if (repo / "HEAD").is_file() else repo / ".git"
        record = own / "worktrees" / folder.name
        record.mkdir(parents=True)
        (record / "gitdir").write_text(f"{folder}/.git\n")
        (record / "commondir").write_text("../..\n")
        if there:
            folder.mkdir(parents=True)
            (folder / ".git").write_text(f"gitdir: {record}\n")
        return folder

    def session(self, ran: str | Path, words: str = "Do the thing", branch: str = "main") -> str:
        """A session that ran in `ran`, written after every one before it. Returns the key
        a page names it by: its folder under the projects folder, and its file."""
        self.count += 1
        ran = str(ran)
        session = f"{self.count:08x}-aaaa-4bbb-8ccc-{self.count:012x}"
        records = [json.loads(line) for line in LOG.decode().splitlines()]
        for record in records:
            if "sessionId" in record:
                record["sessionId"], record["cwd"], record["gitBranch"] = session, ran, branch
        records[3]["message"]["content"] = words
        if not ran:
            for record in records:
                record.pop("cwd", None)
        folder = "".join(c if c.isalnum() else "-" for c in ran) or "-nowhere"
        path = self.root / folder / f"{session}.jsonl"
        path.parent.mkdir(exist_ok=True)
        path.write_text("\n".join(json.dumps(record) for record in records) + "\n")
        os.utime(path, (self.count * 1_000, self.count * 1_000))
        return f"{folder}/{path.name}"


def test_a_repositorys_folders_are_one_project_and_the_rest_is_scratch(tmp_path):
    machine = Machine(tmp_path)
    home = machine.home
    seedbank = machine.repo("code/seedbank", SEEDBANK)
    machine.session(seedbank, "Plant the first row")
    machine.session(seedbank / "web", "Style the seed table")  # a folder below it
    (seedbank / "web").mkdir()
    frost = machine.tree(seedbank, "trees/seedbank-frost")  # a working tree added to it
    machine.session(frost, "Add the frost map", branch="frost-map")
    machine.session(f"{seedbank}/.claude/worktrees/keen-tree", "Tidy up")  # the app's, cleared
    # A second clone, reached another way and written in another case: the same repository.
    copy = machine.repo("copies/seedbank-two", "https://github.com/A-Dev/seedbank")
    machine.session(copy, "Try the other sowing order")
    old = machine.tree(seedbank, "trees/old-one", there=False)  # deleted by hand
    machine.session(old, "Count the seedlings")
    machine.session(home / "tmp" / "seedbank-try", "A quick try")  # gone, and named for it
    kiln = machine.repo("code/kiln-log")  # cloned from nowhere: it goes by its folder
    machine.session(kiln, "Log the firing")
    (home / "notes").mkdir()
    machine.session(home / "notes", "Write up the week")  # there, and in no repository
    # A folder that is there and in no repository is nobody's, whatever it is called: only
    # one that is gone is placed by its name.
    (home / "seedbank-notes").mkdir()
    machine.session(home / "seedbank-notes", "Notes on the seed bank")
    machine.session(home / "gone" / "whatever", "Something else")  # gone, and nobody's
    machine.session("", "No folder at all")  # a log that doesn't say where it ran
    newest = machine.session(seedbank, "Plant the second row")

    groups = machine.logs.groups()

    assert [(group.name, group.count, group.trees) for group in groups] == [
        ("seedbank", 8, 7),
        ("kiln-log", 1, 1),
        ("Scratch", 4, 4),
    ]
    project, other, scratch = groups
    assert project.path == "~/code/seedbank" and project.checkout == str(seedbank)
    assert project.key.startswith("seedbank-") and project.key != other.key
    assert (scratch.key, scratch.scratch, scratch.checkout) == (SCRATCH, True, "")
    assert not project.scratch and other.path == "~/code/kiln-log"
    # Which of the project's folders each is, as a page says it, the newest first.
    assert [member.tree for member in project.members] == [
        "",
        "~/tmp/seedbank-try, which is gone",
        "working tree old-one",
        "",  # the second clone is a checkout too
        "working tree keen-tree",
        "working tree seedbank-frost",
        "web",
    ]
    assert [member.tree for member in scratch.members] == [
        "-nowhere",
        "~/gone/whatever",
        "~/seedbank-notes",
        "~/notes",
    ]
    # A project's sessions come from all of its folders, the newest first.
    sessions = machine.logs.sessions(project)
    assert len(sessions) == 8 and sessions[0].key == newest
    assert [found.starts for found in sessions[:3]] == [
        "Plant the second row",
        "A quick try",
        "Count the seedlings",
    ]
    frosty = next(found for found in sessions if found.starts == "Add the frost map")
    assert (frosty.branch, frosty.tree) == ("frost-map", "working tree seedbank-frost")
    assert len(machine.logs.sessions(project, most=2)) == 2
    # A project is found again by its key, and by nothing else.
    assert machine.logs.group(project.key) == project
    assert machine.logs.group(SCRATCH) == scratch
    for key in ("seedbank", "no-such-project", "..", "", project.key.upper(), f"{project.key}/x"):
        assert machine.logs.group(key) is None, key


def test_two_repositories_of_one_name_are_two_projects(tmp_path):
    machine = Machine(tmp_path)
    machine.session(machine.repo("mine/rota", "git@github.com:choir/rota.git"))
    machine.session(machine.repo("theirs/rota", "git@github.com:someone-else/rota.git"))
    machine.session(machine.repo("old/rota"))  # and one cloned from nowhere

    groups = machine.logs.groups()

    assert [group.name for group in groups] == ["rota", "rota", "rota"]
    assert len({group.key for group in groups}) == 3
    assert [group.path for group in groups] == ["~/old/rota", "~/theirs/rota", "~/mine/rota"]
    # A folder that is gone and named for them goes with one of them, not with all.
    machine.session(machine.home / "tmp" / "rota-fix")
    assert sorted(group.count for group in machine.logs.groups()) == [1, 1, 2]


def test_a_repository_without_a_working_tree_and_one_at_home_are_read_right(tmp_path):
    machine = Machine(tmp_path)
    home = machine.home
    # A repository kept bare, with its working trees beside it: one project, read from a tree.
    bare = machine.repo(
        "work/tide-gauge", "https://example.org/harborlight/tide-gauge.git", bare=True
    )
    main = machine.tree(bare, "work/tide-gauge/main")
    machine.session(main, "Read the gauge")
    machine.session(machine.tree(bare, "work/tide-gauge/fix"), "Fix the reading")
    machine.session(bare, "Look around")  # and a session in the repository's own folder
    # Some keep their settings in a repository at the home folder: it isn't a project, and
    # doesn't take in what is under it.
    (home / ".git").mkdir()
    (home / ".git" / "config").write_text("")
    (home / "notes").mkdir()
    machine.session(home / "notes")
    machine.session(home)

    # A folder inside the repository's own that is no working tree of it: the same project.
    (bare / "notes").mkdir()
    machine.session(bare / "notes", "Note the datum")
    # The other way some keep one: the repository tucked into a folder under a hidden name,
    # its working trees beside it, and nowhere it was cloned from. It goes by that folder.
    rota = machine.repo("work/rota/.bare", bare=True)
    (rota.parent / ".git").write_text("gitdir: ./.bare\n")
    machine.session(machine.tree(rota, "work/rota/main"), "Draw up the rota")
    machine.session(rota.parent, "Look at the rota")

    other, project, scratch = machine.logs.groups()

    assert (project.name, project.count, project.trees) == ("tide-gauge", 4, 4)
    assert project.checkout in (str(main), str(machine.home / "work/tide-gauge/fix"))
    assert [member.tree for member in project.members] == [
        "notes",
        "",
        "working tree fix",
        "working tree main",
    ]
    assert (other.name, other.count, other.path) == ("rota", 2, "~/work/rota")
    assert [member.tree for member in other.members] == ["", "working tree main"]
    assert (scratch.key, scratch.count) == (SCRATCH, 2)
    assert checkout_of(home / "notes", home) is None
    assert checkout_of(home / "notes").top == home  # git itself would say so


def test_a_machine_with_no_sessions_has_no_projects(tmp_path):
    machine = Machine(tmp_path)
    assert machine.logs.groups() == [] and machine.logs.group(SCRATCH) is None
    machine.repo("code/empty")  # a repository nobody ran a session in isn't listed
    assert machine.logs.groups() == []
    assert LocalLogs(tmp_path / "nowhere", machine.home).groups() == []


def test_a_broken_working_tree_and_a_submodule_are_told_apart(tmp_path):
    machine = Machine(tmp_path)
    home = machine.home
    outer = machine.repo("code/outer", "git@github.com:kiln/kiln-log.git")
    machine.session(outer)
    # A submodule has a repository of its own, kept inside the outer one's.
    inner = outer / "vendor" / "glaze"
    inner.mkdir(parents=True)
    kept = outer / ".git" / "modules" / "glaze"
    kept.mkdir(parents=True)
    (kept / "config").write_text('[remote "origin"]\n  url = https://example.org/kiln/glaze.git\n')
    (inner / ".git").write_text(f"gitdir: {os.path.relpath(kept, inner)}\n")
    machine.session(inner, "Mix the glaze")
    # A working tree whose repository is gone still knows which one it was of.
    lost = home / "trees" / "lost"
    lost.mkdir(parents=True)
    (lost / ".git").write_text(f"gitdir: {home}/code/vanished/.git/worktrees/lost\n")
    machine.session(lost)
    other = home / "trees" / "lost-too"
    other.mkdir()
    (other / ".git").write_text(f"gitdir: {home}/code/vanished/.git/worktrees/lost-too\n")
    machine.session(other)
    (home / "odd").mkdir()
    (home / "odd" / ".git").write_text("not what git writes\n")
    machine.session(home / "odd")

    groups = machine.logs.groups()

    assert [(group.name, group.count) for group in groups] == [
        ("vanished", 2),
        ("glaze", 1),
        ("kiln-log", 1),
        ("Scratch", 1),
    ]


@needs_git
def test_the_files_git_itself_writes_are_read_as_the_ones_made_up_here(tmp_path):
    """The same, with git: a checkout, a working tree added to it and one deleted by hand, a
    second clone, and a repository kept bare with its working trees. Nothing here asks git
    anything but to make them."""
    machine = Machine(tmp_path)
    home = machine.home

    def git(*args: str, at: Path | None = None) -> None:
        where = ["-C", str(at)] if at else []
        named = [
            "-c",
            "user.name=T",
            "-c",
            "user.email=t@example.com",
            "-c",
            "init.defaultBranch=main",
        ]
        subprocess.run(["git", *where, *named, *args], check=True, capture_output=True)

    seedbank = home / "code" / "seedbank"
    seedbank.mkdir(parents=True)
    git("init", "-q", at=seedbank)
    (seedbank / "rows.py").write_text("ROWS = 3\n")
    git("add", "-A", at=seedbank)
    git("commit", "-q", "-m", "rows", at=seedbank)
    git("remote", "add", "origin", SEEDBANK, at=seedbank)
    frost, old = home / "trees" / "seedbank-frost", home / "trees" / "old-one"
    git("worktree", "add", "-q", "-b", "frost", str(frost), at=seedbank)
    git("worktree", "add", "-q", "-b", "old", str(old), at=seedbank)
    shutil.rmtree(old)  # deleted by hand: git has it on record until it clears up
    (seedbank / "web").mkdir()
    copy = home / "copies" / "seedbank-two"
    git("clone", "-q", str(seedbank), str(copy))
    git("remote", "set-url", "origin", "https://github.com/a-dev/seedbank", at=copy)
    bare = home / "work" / "kiln-log.git"
    git("clone", "-q", "--bare", str(seedbank), str(bare))
    git("remote", "remove", "origin", at=bare)
    fired = home / "work" / "kiln-fired"
    git("worktree", "add", "-q", "-b", "fired", str(fired), at=bare)
    for ran in (seedbank, seedbank / "web", frost, old, copy, bare, fired):
        machine.session(ran)

    project, other = machine.logs.groups()

    assert (project.name, project.count, project.path) == ("kiln-log", 2, "~/work/kiln-log.git")
    assert [member.tree for member in project.members] == ["working tree kiln-fired", ""]
    assert project.checkout == str(fired)
    # Two clones of one remote are one project, read from the one worked in latest. What git
    # has on record of either is known: the working tree deleted by hand was the first one's.
    assert (other.name, other.count, other.checkout) == ("seedbank", 5, str(copy))
    assert [member.tree for member in other.members] == [
        "",  # the second clone is a checkout too
        "working tree old-one",
        "working tree seedbank-frost",
        "web",
        "",
    ]
