"""A project at a time (docs/judge-ui.md): the folders Claude Code keeps sessions in, put
together by the git repository their sessions ran in, and the logs uploaded to the pages
sorted in with them. The machine here is made up: its folders, its repositories (as the files
git keeps, written by hand: no command is run) and its sessions."""

import json
import os
import re
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
from test_judge_own import LOG

from comprehension_analysis.judge_ui.local import (
    SCRATCH,
    LocalError,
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
        self.uploads = tmp_path / "uploads"  # where the pages keep what is uploaded to them
        self.count = 0

    @property
    def logs(self) -> LocalLogs:
        return LocalLogs(self.root, self.home, self.uploads)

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
        ("Not in a git repository", 4, 4),
    ]
    project, other, scratch = groups
    assert project.path == "~/code/seedbank" and project.checkout == str(seedbank)
    assert project.key.startswith("seedbank-") and project.key != other.key
    assert (scratch.key, scratch.scratch, scratch.checkout) == (SCRATCH, True, "")
    assert not project.scratch and other.path == "~/code/kiln-log"
    # Which of the project's folders each is, as a page says it, the newest first.
    assert [member.tree for member in project.members] == [
        "",
        "~/tmp/seedbank-try (folder no longer exists)",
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
        ("Not in a git repository", 1),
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


# Logs uploaded to the pages


def _a_log(ran: str, session: str, words: str = "Do the thing", more: int = 0) -> bytes:
    """A Claude Code log of a session that ran in `ran`, somewhere else: as uploaded. `more`
    lines are written after it, as a session that went on would have."""
    records = [json.loads(line) for line in LOG.decode().splitlines()]
    for record in records:
        if "sessionId" in record:
            record["sessionId"], record["cwd"], record["gitBranch"] = session, ran, "main"
            record["timestamp"] = "2026-03-04T09:30:00.000Z"
        if not ran:
            record.pop("cwd", None)
    records[3]["message"]["content"] = words
    records += [records[-1]] * more
    return ("\n".join(json.dumps(record) for record in records) + "\n").encode()


def test_uploaded_sessions_are_sorted_into_projects_like_the_machines_own(tmp_path):
    machine = Machine(tmp_path)
    seedbank = machine.repo("code/seedbank", SEEDBANK)
    own = machine.session(seedbank, "Plant the first row")
    machine.session(machine.repo("code/kiln-log"), "Log the firing")
    logs = machine.logs
    ids = [f"{n}eeeeeee-aaaa-4bbb-8ccc-00000000000{n}" for n in range(1, 7)]

    # One that ran in a folder this machine has is that repository's. So is one that ran
    # somewhere else in a folder of its name, as a folder that is gone would be.
    here = logs.keep(f"{ids[0]}.jsonl", _a_log(str(seedbank), ids[0], "Weed the first row"))
    named = logs.keep("from a teammate.jsonl", _a_log("/Users/ana/src/seedbank", ids[1], "Sow"))
    # One of a project this machine doesn't have is a project of its own, and so is one that
    # doesn't say where it ran.
    away = logs.keep("x.jsonl", _a_log("/Users/ana/work/harbor-buoy", ids[2], "Moor the buoy"))
    nowhere = logs.keep("y.txt", _a_log("", ids[3], "No folder at all"))

    # Each is kept among the uploads in a folder named for where it ran, as Claude Code names
    # one, in a file named for its session: by the file's name, or else by the log itself.
    folder = "uploaded." + "".join(c if c.isalnum() else "-" for c in str(seedbank))
    assert (here.key, here.already) == (f"{folder}/{ids[0]}.jsonl", False)
    assert named.key == f"uploaded.-Users-ana-src-seedbank/{ids[1]}.jsonl"
    assert away.key == f"uploaded.-Users-ana-work-harbor-buoy/{ids[2]}.jsonl"
    assert nowhere.key == f"uploaded.sessions/{ids[3]}.jsonl"
    assert all((machine.uploads / kept.key).is_file() for kept in (here, named, away, nowhere))
    assert not list(machine.root.glob("uploaded*")) and len(list(machine.root.iterdir())) == 2
    # It is listed by when its session was last written, not by when it was uploaded.
    written = datetime.fromtimestamp((machine.uploads / away.key).stat().st_mtime, UTC)
    assert f"{written:%Y-%m-%d %H:%M}" == "2026-03-04 09:30"

    groups = {group.name: group for group in logs.groups()}

    assert sorted(groups) == ["Uploaded sessions", "harbor-buoy", "kiln-log", "seedbank"]
    project = groups["seedbank"]
    assert (project.count, project.uploaded, project.checkout) == (3, False, str(seedbank))
    assert sorted(member.tree for member in project.members) == ["", "uploaded", "uploaded"]
    assert [member.uploaded for member in project.members].count(True) == 2 and not project.placed
    buoy, loose = groups["harbor-buoy"], groups["Uploaded sessions"]
    assert (buoy.uploaded, buoy.checkout, buoy.path, buoy.count) == (True, "", "", 1)
    assert buoy.key.startswith("harbor-buoy-") and loose.key.startswith("uploaded-sessions-")
    assert (loose.uploaded, loose.scratch, loose.count) == (True, False, 1)
    assert logs.group(buoy.key) == buoy
    # Its sessions are listed with the rest, each to read by its key, and say they were uploaded.
    sessions = logs.sessions(project)
    starts = [found.starts for found in sessions]
    assert starts == ["Sow", "Weed the first row", "Plant the first row"]
    assert [found.tree for found in sessions] == ["uploaded", "uploaded", ""]
    sown = _a_log("/Users/ana/src/seedbank", ids[1], "Sow")
    assert logs.read(named.key) == (f"{ids[1]}.jsonl", sown)
    assert logs.check(own).parent.parent == machine.root

    # A session this machine has already is left where it is: nothing is kept.
    again = logs.spot(own.split("/")[1], _a_log(str(seedbank), "whatever", "Plant the first row"))
    assert (again.key, again.already) == (own, True)
    assert logs.keep(own.split("/")[1], b"anything") == again
    # Uploaded again, a session is one session: the longer copy of its log is the one kept.
    longer = _a_log("/Users/ana/work/harbor-buoy", ids[2], "Moor the buoy", more=3)
    assert logs.keep("x.jsonl", longer).key == away.key
    assert (machine.uploads / away.key).read_bytes() == longer
    logs.keep("x.jsonl", _a_log("/Users/ana/work/harbor-buoy", ids[2], "Moor the buoy"))
    assert (machine.uploads / away.key).read_bytes() == longer
    assert logs.group(buoy.key).count == 1
    # A log that names no session goes by what it holds, in a name a map can read.
    bare = b'{"type": "user", "cwd": "/somewhere/else", "message": {"content": "hello"}}\n'
    kept = logs.keep("notes.txt", bare)
    assert re.fullmatch(r"uploaded\.-somewhere-else/[0-9a-f]{8}-[0-9a-f]{16}\.jsonl", kept.key)
    # Nothing is left behind while one is written, and only the uploads' folder is written to.
    assert not [path for path in machine.uploads.rglob("*") if path.name.startswith(".")]

    # A session uploaded from two places it ran in is one session of its project.
    twice = _a_log("/Users/bo/code/seedbank", ids[1], "Sow")
    assert logs.keep("again.jsonl", twice).key == f"uploaded.-Users-bo-code-seedbank/{ids[1]}.jsonl"
    project = logs.group(project.key)
    assert (project.count, len(logs.sessions(project))) == (4, 3)
    # A folder of the machine's own that is named like an upload's isn't taken for one: what
    # a page asks for by such a name is looked for among the uploads and nowhere else.
    before = [(group.name, group.count, group.folders) for group in logs.groups()]
    odd = machine.root / "uploaded.-Users-ana-work-harbor-buoy"
    odd.mkdir()
    (odd / f"{ids[4]}.jsonl").write_bytes(_a_log(str(seedbank), ids[4], "Not an upload"))
    assert [(group.name, group.count, group.folders) for group in logs.groups()] == before
    assert "Not an upload" not in [s.starts for g in logs.groups() for s in logs.sessions(g)]
    with pytest.raises(LocalError, match="no longer exists"):
        logs.read(f"{odd.name}/{ids[4]}.jsonl")

    # Without somewhere to keep them, none is taken.
    with pytest.raises(LocalError, match="uploads aren't available here"):
        LocalLogs(machine.root, machine.home).keep("x.jsonl", longer)


def test_someone_says_where_the_code_of_uploaded_sessions_is(tmp_path):
    machine = Machine(tmp_path)
    home = machine.home
    machine.session(machine.repo("code/seedbank", SEEDBANK))
    buoy = machine.repo("code/buoy", "git@github.com:harborlight/harbor-buoy.git")  # no session
    (home / "notes").mkdir()
    logs = machine.logs
    session = "7eeeeeee-aaaa-4bbb-8ccc-000000000007"
    kept = logs.keep("x.jsonl", _a_log("/Users/ana/work/harbor-buoy", session, "Moor the buoy"))
    folder = kept.key.split("/")[0]
    (loose,) = [group for group in logs.groups() if group.uploaded]

    # Said, its sessions are that repository's from then on, wherever they ran.
    logs.place(loose.folders, "~/code/buoy")

    project = next(group for group in logs.groups() if group.name == "harbor-buoy")
    assert (project.uploaded, project.checkout, project.path) == (False, str(buoy), "~/code/buoy")
    assert (project.count, project.placed) == (1, (folder,))
    assert [(member.tree, member.placed) for member in project.members] == [("uploaded", True)]
    assert project.key != loose.key and logs.group(loose.key) is None
    assert json.loads((machine.uploads / "places.json").read_text()) == {folder: str(buoy)}
    # A folder inside the repository says the same, and a full path is taken as it is.
    (buoy / "src").mkdir()
    logs.place([folder], str(buoy / "src"))
    assert next(g for g in logs.groups() if g.name == "harbor-buoy").checkout == str(buoy)
    # Taken back, they are a project of their own again.
    logs.place([folder])
    assert [group.key for group in logs.groups() if group.uploaded] == [loose.key]
    assert json.loads((machine.uploads / "places.json").read_text()) == {}

    # What isn't a folder of a repository on this machine is refused, and so is saying it of
    # anything but uploaded sessions. Nothing is changed by either.
    for where, why in (
        ("code/buoy", "enter the folder's full path"),
        ("~/code/nothing-here", "isn't a folder on this computer"),
        ("~/notes", "isn't in a git repository"),
        (str(home), "isn't in a git repository"),
    ):
        with pytest.raises(LocalError, match=why):
            logs.place([folder], where)
    seedbank = next(group for group in logs.groups() if group.name == "seedbank")
    for other in (seedbank.folders[0], "uploaded./x", "../uploaded.x"):
        with pytest.raises(LocalError, match="isn't an uploaded project"):
            logs.place([other], "~/code/buoy")
    assert [group.key for group in logs.groups() if group.uploaded] == [loose.key]
    # A file that says something else of where the code is says nothing.
    (machine.uploads / "places.json").write_text('["not", "a", "record"]')
    assert [group.key for group in logs.groups() if group.uploaded] == [loose.key]

    # Removed, an upload's folder is gone with every log in it, and with what was said of
    # where its code is. Nothing of the machine's own is removed that way.
    logs.place([folder], "~/code/buoy")
    other = logs.keep(
        "y.jsonl", _a_log("/Users/ana/work/harbor-buoy", session[::-1][:8] + session[8:])
    )
    assert next(g for g in logs.groups() if g.name == "harbor-buoy").count == 2
    with pytest.raises(LocalError, match="isn't an uploaded project"):
        logs.forget([folder, seedbank.folders[0]])
    assert (machine.uploads / kept.key).is_file()
    assert logs.forget([folder]) == 2
    assert not (machine.uploads / folder).exists() and not (machine.uploads / other.key).exists()
    assert [group.name for group in logs.groups()] == ["seedbank"]
    assert json.loads((machine.uploads / "places.json").read_text()) == {}
    assert logs.forget([folder]) == 0  # and again: there is nothing left of it
    assert len(list(machine.root.rglob("*.jsonl"))) == 1
