"""The oversight map made and read from the judge pages (docs/judge-ui.md). No model is asked:
the prototype is a stand-in that does what a test tells it to, or the prototype itself with
stand-ins for the `claude` and `gh` commands. The project, its sessions and the judge's
answers are made up."""

import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
import time
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from test_judge_claude_code import StandIn
from test_judge_direct import DIRECT
from test_judge_own import LOG, _client, _upload
from test_judge_runner import _full
from test_judge_ui import IDS, KEY, TOKEN, _text

from comprehension_analysis import judge_claude_code
from comprehension_analysis.config import load_settings
from comprehension_analysis.judge_claude_code import ALWAYS, Login
from comprehension_analysis.judge_ui import oversight, runs
from comprehension_analysis.judge_ui.local import LocalLogs
from comprehension_analysis.judge_ui.oversight import (
    BY_HAND,
    CODE,
    CODEBOOK,
    CUT_OFF,
    FAILED,
    MADE,
    MADE_FROM,
    MAKING,
    NOT_KEPT,
    PAGES,
    RECORD,
    SCRIPT,
    SERVED,
    STOPPED,
    MapError,
    MapJob,
    Maps,
    Wanted,
    failed_calls,
    fingerprint,
    is_answer,
    key_of,
    mark_of,
    slug_of,
)

SIGNED_IN = Login("9.9.9", "claude.ai")
KEY_OF_THE_MAPS = "the-maps-own-key"  # in the address of a map's pages
SESSION = "aaaaaaaa-1111-4222-8333-444444444444"  # the made-up session's own ID
V1 = '''"""Sums and means."""


def total(xs):
    # add them up
    return sum(xs)


def mean(xs):
    return total(xs) / len(xs)
'''
FINAL = V1.replace("return sum(xs)", "return sum(x for x in xs)")

# A stand-in for the prototype. It does what `plan.json` beside it says, keeps what it was
# started with in `asked.json`, and writes what the prototype writes: an answer a file, then
# `data.js` and the pages.
PROTOTYPE = """\
import argparse, json, os, sys, time
from pathlib import Path

here = Path(__file__).resolve().parent
plan = json.loads((here / "plan.json").read_text())
parser = argparse.ArgumentParser()
for option in ("--repo", "--ref", "--name", "--sessions", "--out"):
    parser.add_argument(option)
args = parser.parse_args()
out = Path(args.out)
(here / "asked.json").write_text(json.dumps({"args": vars(args), "env": dict(os.environ)}))
print("sessions 1 session files 1 in the snapshot 1", flush=True)
print("turn calls to make: 4 of 6", flush=True)
for number in range(plan.get("answers", 3)):
    answer = {"told": [], "evidence": [], "_meta": {"cost_usd": plan.get("cost", 0.01)}}
    (out / f"aaaaaaaa.turn.{number}.{plan.get('tag', 'a')}.json").write_text(json.dumps(answer))
for line in plan.get("says", []):
    print(line, flush=True)
if plan.get("stubborn"):  # a call that doesn't heed being asked to stop
    import subprocess
    call = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(120)"
    (here / "stubborn.pid").write_text(str(subprocess.Popen([sys.executable, "-c", call]).pid))
(out / "aaaaaaaa.turn.9.a.raw.json").write_text(plan.get("raw", "{}"))
for name, text in plan.get("replies", {}).items():  # what Claude Code printed for more calls
    (out / name).write_text(text)
time.sleep(plan.get("sleep", 0))
if plan.get("fails"):
    print(plan["fails"], file=sys.stderr)
    raise SystemExit(1)
(out / "data.js").write_text("window.PROJECT = {\\"name\\": \\"%s\\"};\\n" % args.name)
for name in ("scorecard.html", "queue.html", "reader.html"):
    (out / name).write_text("<!doctype html><title>%s</title><script src=data.js></script>" % name)
(out / "lib.js").write_text("// helpers\\n")
print("page", out / "project_map.html")
"""

# A stand-in for the GitHub command: signed in, with no pull requests.
GH = """\
import sys
args = sys.argv[1:]
if args[:2] == ["auth", "status"]:
    raise SystemExit(0)
if args[:2] == ["pr", "list"]:
    print("[]")
raise SystemExit(0)
"""


@pytest.fixture
def settings(tmp_path, monkeypatch):
    """A data folder with the calibration sessions converted, and a Docent key that no test
    here has a use for."""
    from test_judge_readings import _rows

    data = tmp_path / "data"
    messages = data / "intermediate" / "messages"
    messages.mkdir(parents=True)
    for session_id in IDS:
        _full(_rows()).to_parquet(messages / f"{session_id}.parquet", index=False)
    sample = tmp_path / "pilot_sample.csv"
    sample.write_text("session_id,role\n" + "".join(f"{sid},calibration\n" for sid in IDS))
    monkeypatch.setattr(runs, "PILOT_SAMPLE", sample)
    monkeypatch.setattr(runs, "QUEUE", tmp_path / "rating_queue.csv")  # not seeded here
    environ = {"CA_DATA_DIR": str(data), "DOCENT_API_KEY": KEY, "HF_TOKEN": "a-hub-token"}
    return load_settings(env_file=tmp_path / "no.env", environ=environ)


def _git(folder: Path, *args: str) -> str:
    command = ["git", "-C", str(folder), "-c", "user.name=T", "-c", "user.email=t@example.com"]
    return subprocess.run([*command, *args], capture_output=True, text=True, check=True).stdout


def _command(folder: Path, name: str, source: str) -> Path:
    """A stand-in command, as a program in `folder`."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(f"#!{sys.executable}\n{source}", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def _entry(kind: str, second: int, content: object, **more) -> dict:
    message = {"role": kind, "content": content}
    if kind == "assistant":
        message = {"id": f"msg_{second}", "model": "claude-opus-4-6", "type": "message", **message}
    return {
        "sessionId": SESSION,
        "version": "2.1.0",
        "cwd": "/work/tidebot",
        "gitBranch": "main",
        "userType": "external",
        "isSidechain": False,
        "type": kind,
        "timestamp": f"2026-03-01T10:00:{second:02d}.000Z",
        "uuid": f"{kind[0]}-{second}",
        "message": message,
        **more,
    }


def _session_log() -> bytes:
    """A made-up session that writes a code file, is asked about it, and changes it."""
    path = "/work/tidebot/src/calc.py"
    write = {"type": "tool_use", "id": "toolu_1", "name": "Write"}
    edit = {"type": "tool_use", "id": "toolu_2", "name": "Edit"}
    change = {"file_path": path, "old_string": "    return sum(xs)"}
    entries = [
        _entry("user", 1, "build calc with a total that sums and a mean"),
        _entry("assistant", 2, [{"type": "text", "text": "I'll write it."}]),
        _entry("assistant", 3, [{**write, "input": {"file_path": path, "content": V1}}]),
        _entry("user", 4, [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "ok"}]),
        _entry("assistant", 5, [{"type": "text", "text": "Done: total and mean."}]),
        _entry("user", 6, "why does total sum that way? a generator will break it"),
        _entry(
            "assistant",
            7,
            [{**edit, "input": {**change, "new_string": "    return sum(x for x in xs)"}}],
        ),
        _entry("user", 8, [{"type": "tool_result", "tool_use_id": "toolu_2", "content": "ok"}]),
        _entry("assistant", 9, [{"type": "text", "text": "Fixed: it takes any iterable now."}]),
        _entry("user", 10, "ok, I ran it on the table and the mean matches"),
    ]
    return "".join(json.dumps(entry) + "\n" for entry in entries).encode()


class Project:
    """A made-up project on a made-up machine: a git checkout, the folder Claude Code keeps
    its sessions in, the commands a map needs, and the prototype's stand-in."""

    def __init__(self, tmp_path: Path, settings, **plan) -> None:
        self.home = tmp_path / "home"
        self.repo = self.home / "code" / "tidebot"
        (self.repo / "src").mkdir(parents=True)
        _git(self.repo, "init", "-q", "-b", "main")
        (self.repo / "src" / "calc.py").write_text(FINAL)
        (self.repo / "src" / "notes.md").write_text("not code\n")
        (self.repo / "run.sh").write_text("#!/bin/sh\npython -m src.calc\n")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-q", "-m", "calc")
        self.projects = self.home / ".claude" / "projects"
        self.logs = self.projects / "-work-tidebot"
        self.logs.mkdir(parents=True)
        (self.logs / f"{SESSION}.jsonl").write_bytes(_session_log())
        other = self.projects / "-work-Tidebot-tools"  # the same project, in another folder
        other.mkdir()
        (other / "bbbbbbbb-1111-4222-8333-444444444444.jsonl").write_bytes(LOG)
        elsewhere = self.projects / "-work-garden"  # another project: not read
        elsewhere.mkdir()
        (elsewhere / "cccccccc-1111-4222-8333-444444444444.jsonl").write_bytes(LOG)
        self.bin = tmp_path / "bin"
        _command(self.bin, "gh", GH)
        self.script = tmp_path / "prototype" / "project_map.py"
        self.script.parent.mkdir()
        self.script.write_text(PROTOTYPE)
        self.plan(**plan)
        self.environ = {
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            "HOME": str(self.home),
            "CA_DATA_DIR": str(settings.data_dir),
            "PYTHONPATH": os.environ.get("PYTHONPATH", ""),
            # None of these may reach the program, or Claude Code under it.
            "ANTHROPIC_API_KEY": "a-key-that-would-be-billed",
            "DOCENT_API_KEY": KEY,
            "HF_TOKEN": "a-hub-token",
        }
        self.settings = settings

    def plan(self, **plan) -> None:
        (self.script.parent / "plan.json").write_text(json.dumps(plan))

    @property
    def slug(self) -> str:
        """Its map's folder: its name, the judge, and the mark of which project it is."""
        first = _git(self.repo, "rev-list", "--max-parents=0", "main").strip()
        return slug_of("tidebot", "haiku", mark_of("tidebot", f"starts at {first}"))

    @property
    def asked(self) -> dict:
        return json.loads((self.script.parent / "asked.json").read_text())

    def maps(self, **more) -> Maps:
        given = {
            "script": self.script,
            "projects": self.projects,
            "home": self.home,
            "environ": self.environ,
            "every": 0.05,
            "key": KEY_OF_THE_MAPS,
            **more,
        }
        return Maps(self.settings, **given)

    def form(self, **fields) -> dict:
        asked = {"repo": "~/code/tidebot", "name": "", "ref": "main", "model": "haiku"}
        return {"token": TOKEN, **asked, "codex": "on", **fields}


@pytest.fixture
def claude(tmp_path, monkeypatch) -> StandIn:
    """The stand-in for Claude Code, signed in with a plan, where the pages look for it."""
    command = StandIn(tmp_path / "bin")
    monkeypatch.setattr(judge_claude_code, "COMMAND", str(command.path))
    return command


def _pages(project: Project, **more):
    """The pages on the made-up machine: the app's client and its maps."""
    maps = more.pop("maps", None) or project.maps()
    local = LocalLogs(root=project.projects, home=project.home)
    client, jobs, _ = _client(project.settings, claude_code=True, maps=maps, local=local, **more)
    return client, maps, jobs


def _ended(maps: Maps, slug: str, seconds: float = 30.0) -> str:
    """Wait for the map being made to end, and return how it ended."""
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        state, job = maps.made(slug).state, maps.of(slug)
        if state != MAKING and maps.made(slug).finished and (job is None or job.closed):
            return state
        time.sleep(0.05)
    raise AssertionError("the map was still being made")


def _made(client, project: Project, maps: Maps, **fields) -> str:
    """Start a map from the form with its box ticked, wait for it, and return its name."""
    sent = client.post("/maps", data={**project.form(**fields), "mine": "on"})
    assert sent.status_code == 303, _text(sent)
    slug = sent.headers["location"].rsplit("/", 1)[1]
    _ended(maps, slug)
    return slug


# The page, and what a map would read


def test_the_page_offers_the_form_and_the_projects_found_here(settings, tmp_path, claude):
    project = Project(tmp_path, settings)
    client, _, _ = _pages(project)
    # The bar and the first page lead to it.
    home = _text(client.get("/"))
    assert '<a href="/maps">Oversight map</a>' in home
    assert '<a class=plain href="/maps">Oversight map</a>' in home

    page = _text(client.get("/maps"))

    assert "No maps on this computer yet." in page
    assert "This runs the PI's prototype" in page and "a rough estimate, not a measurement" in page
    assert (
        'action="/maps/check"' in page
        and "The preview doesn't call a model or send anything." in page
    )
    # The folder can be filled in from the projects with sessions here, by where they ran.
    assert '<a href="/maps?repo=%2Fwork%2Ftidebot#make" title="/work/tidebot">tidebot</a>' in page
    assert 'value="origin/main"' in page and 'value="haiku" checked> Haiku' in page
    filled = _text(client.get("/maps", params={"repo": "~/code/tidebot", "model": "sonnet"}))
    assert 'name=repo value="~/code/tidebot"' in filled and 'value="sonnet" checked' in filled
    # Looking at the page started nothing.
    assert not (project.script.parent / "asked.json").exists()


def test_a_look_says_what_a_map_would_read_and_asks_nothing(settings, tmp_path, claude):
    project = Project(tmp_path, settings)
    client, maps, _ = _pages(project, max_usd=20)
    maps.limit_usd = 20

    looked = client.post("/maps/check", data=project.form())

    page = _text(looked)
    assert looked.status_code == 200
    assert "Claude Code 9.9.9 is signed in with a Claude plan." in page
    assert "Project: tidebot, in ~/code/tidebot." in page
    # Of the three files in the snapshot, two are of the kinds the map reads.
    commit = _git(project.repo, "log", "-1", "--format=%h %ad", "--date=short").strip()
    assert f"Snapshot: main ({commit}), with 2 code files." in page
    # The sessions are the ones of the folders whose name holds the project's, in either case.
    assert "2 sessions in ~/.claude/projects" in page
    assert "-work-Tidebot-tools (1), -work-tidebot (1)." in page and "garden" not in page
    # What is left out is said with why: the made-up checkout has no remote, and the made-up
    # machine no Codex threads.
    assert (
        "Pull requests won't be read because the checkout has no GitHub remote named origin."
        in page
    )
    assert (
        "Codex threads aren't included. <span class=note>None were found on this computer.</span>"
        in page
    )
    # What starting it does is said before the button, with a box to tick.
    assert "Your session text is sent to Anthropic under the login above." in page
    assert "On a Claude plan, this counts against your plan's usage" in page
    assert "passes $20.00." in page
    assert "<input type=checkbox name=mine required> I'm allowed to send these sessions." in page
    assert '<input type=hidden name=repo value="~/code/tidebot">' in page
    # Nothing was started, and nothing was kept.
    assert not (project.script.parent / "asked.json").exists() and not maps.folder.exists()
    assert not claude.asked


def test_a_look_says_which_layers_a_map_is_made_with(settings, tmp_path, claude):
    project = Project(tmp_path, settings)
    client, maps, _ = _pages(project)
    wanted = Wanted(repo=str(project.repo), ref="main")
    # A checkout of a GitHub repo, on a machine with Codex threads and the command to read them.
    _git(project.repo, "remote", "add", "origin", "https://github.com/a-dev/tidebot.git")
    (project.home / ".codex").mkdir()
    (project.home / ".codex" / "state_5.sqlite").write_bytes(b"")
    maps._has = lambda command: True

    page = _text(client.post("/maps/check", data=project.form()))

    assert "The project's pull requests are read too." in page
    assert "Codex threads for this project are read too, if there are any." in page
    found = maps.look(wanted, SIGNED_IN)
    assert (found.name, found.codex, found.no_pull_requests) == ("tidebot", True, "")
    # The prototype is told to read them.
    assert _made(client, project, maps) == project.slug
    assert project.asked["env"]["MAP_CODEX"] == "1"

    # Without the command that reads Codex threads, or with the box unticked, they are left out.
    maps._has = lambda command: command != "zstd"
    assert maps.look(wanted, SIGNED_IN).no_codex == oversight.NO_ZSTD
    unticked = _text(client.post("/maps/check", data=project.form(codex="")))
    assert (
        "Codex threads aren't included. <span class=note>That option is turned off.</span>"
        in unticked
    )
    # With the GitHub command signed out the map can still be made, without that layer.
    _command(project.bin, "gh", "raise SystemExit(1)\n")
    found = maps.look(wanted, SIGNED_IN)
    assert found.ready and found.no_pull_requests == oversight.GH_SIGNED_OUT
    page = _text(client.post("/maps/check", data=project.form()))
    assert "Pull requests won't be read because gh isn't signed in (run gh auth login)." in page
    assert "how long each one was open and whether an AI reviewed it" in page
    # On a machine without the command the same holds: the prototype, which can't be started
    # without one, is given a `gh` that says no.
    maps._has = lambda command: command not in ("gh", "zstd")
    page = _text(client.post("/maps/check", data=project.form()))
    assert "Pull requests won't be read because the gh command isn't installed." in page
    assert _made(client, project, maps) == project.slug
    first = project.asked["env"]["PATH"].split(os.pathsep)[0]
    assert first == str(maps.folder / ".bin")
    assert subprocess.run([f"{first}/gh", "pr", "list"], capture_output=True).returncode == 1
    assert [made.slug for made in maps.listed()] == [project.slug]  # the folder is no map


def test_what_keeps_a_map_from_being_made_is_said(settings, tmp_path, claude):
    project = Project(tmp_path, settings)
    client, maps, _ = _pages(project)

    def refused(**fields) -> str:
        looked = client.post("/maps/check", data=project.form(**fields))
        assert looked.status_code == 409
        page = _text(looked)
        assert "The analysis can't run yet." in page and "Start analysis" not in page
        return page

    assert "Enter the project's folder." in refused(repo="")
    assert "Enter the full path to the project's folder, starting with / or ~." in refused(
        repo="code/tidebot"
    )
    assert "The folder ~/code/nowhere doesn't exist on this computer." in refused(
        repo="~/code/nowhere"
    )
    assert "~/code isn't a git checkout." in refused(repo="~/code")
    # A snapshot the checkout doesn't have, with the ones it has.
    assert (
        "The checkout has no branch, tag or commit named origin/main. It has main, HEAD."
        in refused(ref="origin/main")
    )
    assert "Enter the snapshot as a branch, a tag or a commit." in refused(ref="--all")
    # A name no folder of sessions goes by.
    page = refused(name="seedbank")
    assert "No Claude Code sessions found for a project named seedbank." in page
    assert "That model isn't available for the analysis." in refused(model="opus")
    # A snapshot with nothing the map reads.
    _git(project.repo, "checkout", "-q", "--orphan", "docs")
    _git(project.repo, "rm", "-rfq", ".")
    (project.repo / "README.md").write_text("words\n")
    _git(project.repo, "add", "-A")
    _git(project.repo, "commit", "-q", "-m", "docs")
    assert "The snapshot docs has no files of the types the analysis reads" in refused(ref="docs")
    # Claude Code signed out.
    claude.plan(signed_in="none")
    assert "Claude Code isn't signed in on this computer." in refused()
    # None of it started anything, and a start is refused for the same reasons.
    sent = client.post("/maps", data={**project.form(), "mine": "on"})
    assert sent.status_code == 409 and "The analysis didn't start." in _text(sent)
    assert not (project.script.parent / "asked.json").exists() and not maps.listed()


def test_a_name_finds_its_folders_in_either_case_and_a_map_has_a_folder_of_its_own(settings):
    maps = Maps(settings, projects=Path("/h/.claude/projects"), home=Path("/h"))
    assert maps.pattern("my_Proj 2") == (
        "/h/.claude/projects/*[mM][yY]-[pP][rR][oO][jJ]-2*/[0-9a-f]*-*.jsonl"
    )
    assert key_of("my_Proj 2") == key_of("My-proj.2") == "my-proj-2"
    # A map's folder: the name as far as it reads well, the judge, and a mark of which
    # project it is. Another judge's answers are kept apart, as the prototype doesn't ask
    # again what it has.
    mark = mark_of("My Proj_2", "starts at 1f")
    assert slug_of("My Proj_2", "haiku", mark) == f"my-proj-2-haiku-{mark}" and len(mark) == 8
    assert slug_of("My Proj_2", "sonnet", mark) == f"my-proj-2-sonnet-{mark}"
    assert slug_of("--", "haiku", mark) == f"project-haiku-{mark}"
    # Names that read the same sessions are one map's. Names that only look alike once they
    # are cut to length are not, and neither are two projects of one name.
    assert mark_of("My Proj_2", "starts at 1f") == mark_of("my-proj 2", "starts at 1f")
    long = "a" * 70
    assert slug_of(long + "x", "haiku", "m") == slug_of(long + "y", "haiku", "m")
    assert mark_of(long + "x", "starts at 1f") != mark_of(long + "y", "starts at 1f")
    assert mark_of("tidebot", "starts at 1f") != mark_of("tidebot", "starts at 2e")
    assert oversight.SLUG.match(slug_of(long + " " + long, "sonnet", mark))
    # The folder as it was first named, which a map made then keeps.
    assert slug_of("My Proj_2", "haiku") == "my-proj-2-haiku"
    assert maps.short("/h/code/x") == "~/code/x" and maps.short("/elsewhere") == "/elsewhere"
    kept = ["aaaa.parts.F1.json", "aaaa.claims.json", "aaaa.turn.12.b.json", "areas.json"]
    assert all(is_answer(name) for name in kept)
    others = ["aaaa.turn.12.b.raw.json", RECORD, "data.js", "parts_prompt.md", "areas.raw.json"]
    assert not any(is_answer(name) for name in others)


def test_two_projects_dont_share_a_maps_folder_and_one_project_has_one(settings, tmp_path, claude):
    project = Project(tmp_path, settings)
    client, maps, _ = _pages(project)
    first = _made(client, project, maps)
    (maps.folder / first / "areas.json").write_text('{"areas": ["of the first project"]}')

    # Another project of the same name, in another folder: its sessions go by the same name,
    # so it would have had the first one's folder, its answers and its grouping into areas.
    other = project.home / "elsewhere" / "tidebot"
    other.mkdir(parents=True)
    _git(other, "init", "-q", "-b", "main")
    (other / "main.py").write_text("print('another project')\n")
    _git(other, "add", "-A")
    _git(other, "commit", "-q", "-m", "another project")
    second = _made(client, project, maps, repo="~/elsewhere/tidebot")

    assert second != first and re.fullmatch(r"tidebot-haiku-[0-9a-f]{8}", second)
    assert {made.slug for made in maps.listed()} == {first, second}
    kept = json.loads((maps.folder / first / RECORD).read_text())
    assert (
        kept["repo"] == "~/code/tidebot"
        and "first project" in (maps.folder / first / "areas.json").read_text()
    )
    assert not (maps.folder / second / "areas.json").exists()
    # The list tells the two apart by the folder each is of.
    listed = _text(client.get("/maps"))
    assert "<br><span class=note>~/code/tidebot</span>" in listed
    assert "<br><span class=note>~/elsewhere/tidebot</span>" in listed
    page = _text(client.get(f"/maps/{second}"))
    assert "Project folder: ~/elsewhere/tidebot. Snapshot main, analyzed with Haiku." in page
    assert json.loads((maps.folder / second / RECORD).read_text())["repo"] == "~/elsewhere/tidebot"

    # The same project from another clone of it, or by a name that reads the same sessions,
    # is the same map: what was answered isn't asked again.
    clone = project.home / "clones" / "tidebot-2"
    clone.parent.mkdir()
    subprocess.run(["git", "clone", "-q", str(project.repo), str(clone)], check=True)
    wanted = Wanted(repo=str(clone), name="tidebot", ref="main")
    assert maps.look(wanted, SIGNED_IN).slug == first
    assert maps.look(
        Wanted(repo=str(project.repo), name="Tidebot", ref="main"), SIGNED_IN
    ).slug == (first)
    assert "A map of tidebot made with this model already exists" in _text(
        client.post("/maps/check", data=project.form(repo="~/clones/tidebot-2", name="tidebot"))
    )
    # A clone cut short doesn't have the commit the history starts from: it goes by where it
    # was cloned from.
    short = project.home / "clones" / "short"
    source = f"file://{project.repo}"
    subprocess.run(["git", "clone", "-q", "--depth", "1", source, str(short)], check=True)
    found = maps.look(Wanted(repo=str(short), name="tidebot", ref="main"), SIGNED_IN)
    assert found.project == f"cloned from {str(project.repo).lower()}" and found.slug != first


def test_a_map_made_before_folders_had_the_mark_keeps_its_folder(settings, tmp_path, claude):
    project = Project(tmp_path, settings)
    client, maps, _ = _pages(project)
    old = maps.folder / "tidebot-haiku"
    old.mkdir(parents=True)
    record = {"name": "tidebot", "repo": "~/code/tidebot", "ref": "main", "model": "haiku"}
    (old / RECORD).write_text(json.dumps({**record, "state": MADE}))
    (old / "aaaaaaaa.turn.0.a.json").write_text('{"_meta": {"cost_usd": 0.5}}')

    # Made again from the same checkout, by the same name, it keeps the folder it has. Its
    # record is from before the pages kept what answers were made from, so the answer is
    # set aside, not used.
    assert _made(client, project, maps) == "tidebot-haiku"
    assert maps.of("tidebot-haiku").before == frozenset()
    assert (old / "aaaaaaaa.turn.0.a.json.earlier").read_text() == '{"_meta": {"cost_usd": 0.5}}'
    # Another checkout's map by that folder name isn't taken for this one's.
    (old / RECORD).write_text(json.dumps({**record, "repo": "~/elsewhere/tidebot"}))
    assert maps.look(Wanted(repo=str(project.repo), ref="main"), SIGNED_IN).slug == project.slug


# Making one


def test_a_map_is_made_by_the_prototype_and_its_pages_are_read_here(settings, tmp_path, claude):
    project = Project(tmp_path, settings, answers=3, cost=0.25)
    client, maps, _ = _pages(project)

    slug = _made(client, project, maps)

    assert slug == project.slug and maps.made(slug).state == MADE
    assert re.fullmatch(r"tidebot-haiku-[0-9a-f]{8}", slug)
    # The prototype was started as its own command is, on what the look found.
    asked = project.asked
    assert asked["args"] == {
        "repo": str(project.repo),
        "ref": "main",
        "name": "tidebot",
        "sessions": f"{project.projects}/*[tT][iI][dD][eE][bB][oO][tT]*/[0-9a-f]*-*.jsonl",
        "out": str(settings.data_dir / "oversight-maps" / slug),
    }
    env = asked["env"]
    assert (env["MAP_MODEL"], env["MAP_CODEX"]) == ("haiku", "0")
    assert env["JUDGE_PAGES_PID"] == str(os.getpid()) and env["HOME"] == str(project.home)
    # It runs with what a judge reached through Claude Code runs with: no key of the page's,
    # no key that would be billed in place of the login, and none of the account's extras.
    assert all(env[name] == value for name, value in ALWAYS.items())
    assert not {"ANTHROPIC_API_KEY", "DOCENT_API_KEY", "HF_TOKEN"} & set(env)
    assert "CLAUDE_CODE_MAX_OUTPUT_TOKENS" not in env
    # What the pages keep of it, in its own folder.
    record = json.loads((maps.folder / slug / RECORD).read_text())
    assert (record["name"], record["repo"], record["ref"]) == ("tidebot", "~/code/tidebot", "main")
    assert (record["state"], record["logs"], record["answers"]) == (MADE, 2, 3)
    assert record["cost_usd"] == 0.75 and record["finished"] >= record["started"]

    # Its own page: how it stands, the way to its three pages, and what the prototype said.
    page = _text(client.get(f"/maps/{slug}"))
    assert "<h1>Oversight map of tidebot</h1>" in page and ">Complete</span>" in page
    assert f'<a class=go href="/maps/{slug}/scorecard">Open the scorecard</a>' in page
    assert f'<a class=plain href="/maps/{slug}/queue">Oversight by feature</a>' in page
    assert "<b>$0.75</b><span>list price for all model calls</span>" in page
    assert (
        "<b>2</b><span>sessions read</span>" in page
        and "<b>3</b><span>answers saved</span>" in page
    )
    assert "turn calls to make: 4 of 6" in page
    assert "Do the feature areas look sensible for your project?" in page
    assert f"oversight-maps/{slug}) contains your session text" in page
    assert "The summary numbers are safe to share." in page
    # The list has it, with the way to each page.
    listed = _text(client.get("/maps"))
    assert f'<a href="/maps/{slug}">tidebot</a>' in listed and ">$0.75</td>" in listed
    assert f'<a href="/maps/{slug}/reader">Code reader</a>' in listed

    # Each of the three pages is the prototype's own, in a frame under the pages' bar. The
    # frame is boxed in, and its address holds the key of the maps.
    files = f"/maps/{slug}/files/{KEY_OF_THE_MAPS}"
    for name, words in PAGES.items():
        frame = _text(client.get(f"/maps/{slug}/{name}"))
        assert f'<iframe class=map sandbox="allow-scripts" src="{files}/{name}.html"' in frame
        assert f'<a href="/maps/{slug}/{name}" aria-current=page>{words}</a>' in frame
        assert 'class="judge-pages framed"' in frame and "Oversight map of <b>tidebot</b>" in frame
    for name, kind in SERVED.items():
        served = client.get(f"{files}/{name}")
        assert served.status_code == 200 and served.headers["content-type"] == kind
        assert served.headers["cache-control"] == "no-store"
    assert client.get(f"{files}/data.js").text.startswith("window.PROJECT")

    # Made again, it goes on in the same folder: what was answered is there already.
    project.plan(answers=5, cost=0.25)
    again = _text(client.post("/maps/check", data=project.form()))
    assert "A map of tidebot made with this model already exists" in again
    assert _made(client, project, maps) == slug
    record = json.loads((maps.folder / slug / RECORD).read_text())
    assert record["answers"] == 5 and record["cost_usd"] == 1.25
    assert maps.of(slug).answers == 2  # the ones that came back this time


def test_a_map_isnt_started_without_the_box_ticked_or_the_pages_token(settings, tmp_path, claude):
    project = Project(tmp_path, settings)
    client, maps, _ = _pages(project)

    unticked = client.post("/maps", data=project.form())

    assert unticked.status_code == 409
    page = _text(unticked)
    assert "The analysis didn't start. Confirm that you're allowed to send these sessions" in page
    assert 'name=repo value="~/code/tidebot"' in page  # the form is as it was filled in
    for address in ("/maps", "/maps/check", "/maps/tidebot-haiku/stop"):
        fields = {**project.form(), "mine": "on", "token": "another"}
        assert client.post(address, data=fields).status_code == 403
    assert not (project.script.parent / "asked.json").exists() and not maps.listed()


def test_a_map_being_made_shows_how_far_it_is_and_can_be_stopped(settings, tmp_path, claude):
    project = Project(tmp_path, settings, answers=4, cost=0.5, sleep=60)
    client, maps, _ = _pages(project)
    sent = client.post("/maps", data={**project.form(), "mine": "on"})
    slug = sent.headers["location"].rsplit("/", 1)[1]
    job = maps.of(slug)
    until = time.monotonic() + 30
    while job.answers < 4 and time.monotonic() < until:
        time.sleep(0.05)

    status = client.get(f"/maps/{slug}/status").json()
    assert status["running"] and status["lines"][-1] == "turn calls to make: 4 of 6"
    assert status["count"] == (
        "4 model calls answered so far. Claude Code reports $2.00 at list price. 4 of 4"
        " questions about your messages are answered."
    )
    page = _text(client.get(f"/maps/{slug}"))
    assert "<b>Analysis in progress.</b>" in page and f'action="/maps/{slug}/stop"' in page
    assert "Progress so far is saved if you stop." in page and "Open the scorecard" not in page
    # While it is made no other is started, and no judge is asked through Claude Code.
    second = client.post("/maps", data={**project.form(), "mine": "on"})
    assert second.status_code == 409 and "An analysis is already running" in _text(second)
    assert _upload(client, LOG).json()["numbers"] == [1]
    run = client.post("/runs", data={"token": TOKEN, **DIRECT, "own": "1", "mine": "on"})
    assert (
        run.status_code == 409
        and "an analysis is running, and it uses Claude Code too" in _text(run)
    )

    stopped = client.post(f"/maps/{slug}/stop", data={"token": TOKEN})

    assert stopped.status_code == 303 and _ended(maps, slug) == STOPPED
    assert job.process.wait(timeout=10) != 0
    page = _text(client.get(f"/maps/{slug}"))
    assert ">Stopped</span>" in page and "You stopped it." in page
    # The answers it had are kept, and it can be made again from its page.
    assert len([path for path in (maps.folder / slug).iterdir() if is_answer(path.name)]) == 4
    assert "Preview what will be read" in page and maps.current is None
    assert not client.get(f"/maps/{slug}/status").json()["running"]


def test_stopping_a_map_ends_a_call_that_doesnt_heed_being_asked(settings, tmp_path, claude):
    """The program itself goes at once when asked to stop. A call of its own that doesn't is
    killed once the time it is given has passed, and not left to run on."""
    project = Project(tmp_path, settings, sleep=60, stubborn=True)
    client, maps, _ = _pages(project, maps=project.maps(grace=0.5))
    sent = client.post("/maps", data={**project.form(), "mine": "on"})
    slug = sent.headers["location"].rsplit("/", 1)[1]
    mark = project.script.parent / "stubborn.pid"
    until = time.monotonic() + 30
    while not (mark.exists() and mark.read_text()) and time.monotonic() < until:
        time.sleep(0.05)
    call = int(mark.read_text())
    assert not _gone(call)

    assert client.post(f"/maps/{slug}/stop", data={"token": TOKEN}).status_code == 303

    assert _ended(maps, slug) == STOPPED
    # Asked, it is still there; it is gone once it has been killed.
    until = time.monotonic() + 15
    while not _gone(call) and time.monotonic() < until:
        time.sleep(0.05)
    assert _gone(call)


def test_answers_cut_off_while_written_are_set_aside_and_asked_again(settings, tmp_path, claude):
    project = Project(tmp_path, settings, answers=2)
    client, maps, _ = _pages(project)
    slug = _made(client, project, maps)
    folder = maps.folder / slug
    # As a stop, or the machine going down, leaves a file that was being written. The
    # prototype doesn't ask again what it has a file for, and fails on one it can't read.
    (folder / "aaaaaaaa.parts.F1.json").write_text("")
    (folder / "aaaaaaaa.turn.1.a.json").write_text('{"told": [], "evid')

    assert _made(client, project, maps) == slug

    assert (folder / "aaaaaaaa.parts.F1.json.cut-off").exists()
    assert not (folder / "aaaaaaaa.parts.F1.json").exists()
    assert (folder / "aaaaaaaa.turn.1.a.json.cut-off").read_text() == '{"told": [], "evid'
    # One of the two was about a file's parts. The answer about a turn that was whole was
    # made from the parts, and nothing says it was made from these: it is asked again too.
    assert (folder / "aaaaaaaa.turn.0.a.json.earlier").exists()
    # What the stand-in writes anew counts as answers of this time: none was one before.
    job = maps.of(slug)
    assert job.before == frozenset() and job.answers == 2
    assert job.said[:2] == [
        "(app: redoing 2 answers that were cut off while being written)",
        "(app: redoing 1 answer made while an earlier call had failed)",
    ]
    assert "(app: redoing 2 answers that were cut off" in _text(client.get(f"/maps/{slug}"))

    # A turn's answer alone cut off is set aside alone: the rest were made from all there was.
    (folder / "aaaaaaaa.turn.1.a.json").write_text("")
    assert _made(client, project, maps) == slug
    job = maps.of(slug)
    assert job.before == {"aaaaaaaa.turn.0.a.json"} and job.answers == 1
    assert job.said[0].startswith("(app: redoing 1 answer that was cut off") and len(job.said) > 1
    assert "made while an earlier call had failed" not in "\n".join(job.said)


def test_what_was_made_without_a_failed_calls_answer_is_asked_again(settings, tmp_path, claude):
    """The prototype goes on when a call about a file's parts fails, and keeps what it then
    makes of the turns and the areas. Made again, that call is asked again: what was made
    without its answer is too."""
    says = ["FAILED parts aaaaaaaa F1 ValueError substring not found"]
    project = Project(tmp_path, settings, answers=3, says=says)
    client, maps, _ = _pages(project)
    wanted = Wanted(repo=str(project.repo), ref="main")
    slug = _made(client, project, maps)
    folder = maps.folder / slug
    (folder / "areas.json").write_text('{"areas": [], "_meta": {"cost_usd": 0.01}}')
    (folder / "areas.raw.json").write_text('{"total_cost_usd": 0.01}')
    (folder / "aaaaaaaa.claims.json").write_text('{"claims": [], "_meta": {"cost_usd": 0.01}}')
    made = maps.made(slug)
    assert (made.state, made.failed) == (MADE, 1)
    assert json.loads((folder / RECORD).read_text())["failed_first"] == 1
    # The page that says what a map would read says so before anything is started.
    found = maps.look(wanted, SIGNED_IN)
    assert (found.answers, found.changed, found.later) == (5, (), 4)
    check = _text(client.post("/maps/check", data=project.form()))
    assert "4 of them were made while an earlier call had failed and will be redone." in check

    project.plan(answers=3)  # this time every call goes through
    assert _made(client, project, maps) == slug

    job = maps.of(slug)
    assert job.said[0] == ("(app: redoing 4 answers made while an earlier call had failed)")
    aside = sorted(path.name for path in folder.glob("*.earlier"))
    assert aside == [
        "aaaaaaaa.turn.0.a.json.earlier",
        "aaaaaaaa.turn.1.a.json.earlier",
        "aaaaaaaa.turn.2.a.json.earlier",
        "aaaaaaaa.turn.9.a.raw.json.earlier",  # the reply kept beside a turn's answer goes along
        "areas.json.earlier",
        "areas.raw.json.earlier",
    ]
    # What was answered about the code itself is kept: only what was made from it is redone.
    assert (folder / "aaaaaaaa.claims.json").exists() and job.before == {"aaaaaaaa.claims.json"}
    assert (job.answers, job.failed_first) == (3, 0)
    # Made once more with nothing failed, everything is kept.
    assert maps.look(wanted, SIGNED_IN).later == 0
    assert _made(client, project, maps) == slug
    assert maps.of(slug).answers == 0 and len(list(folder.glob("*.earlier"))) == 6

    # A call about a turn that failed is asked again by itself: nothing was made from it.
    project.plan(answers=3, says=["FAILED turn aaaaaaaa 7 a KeyError 'told'"])
    assert _made(client, project, maps) == slug
    assert (maps.made(slug).failed, maps.of(slug).failed_first) == (1, 0)
    assert maps.look(wanted, SIGNED_IN).later == 0
    # A map from before the pages kept which calls failed says only that some did: then
    # what was made from the others is asked again, since one of those may have.
    record = json.loads((folder / RECORD).read_text())
    del record["failed_first"]
    (folder / RECORD).write_text(json.dumps(record))
    assert maps.look(wanted, SIGNED_IN).later == 3


def test_answers_are_used_again_only_for_what_they_were_made_from(settings, tmp_path, claude):
    project = Project(tmp_path, settings, answers=3)
    client, maps, _ = _pages(project)
    wanted = Wanted(repo=str(project.repo), ref="main")
    slug = _made(client, project, maps)
    folder = maps.folder / slug
    answers = {f"aaaaaaaa.turn.{number}.a.json" for number in range(3)}

    def look():
        found = maps.look(wanted, SIGNED_IN)
        return found.answers, found.changed

    def again(**plan) -> str:
        project.plan(**plan)
        assert _made(client, project, maps) == slug
        return maps.of(slug).said[0]

    def set_aside() -> set[str]:
        """The answers set aside. The replies kept beside them go along (the stand-in
        leaves one), and aren't answers."""
        names = {path.name.removesuffix(".earlier") for path in folder.glob("*.earlier")}
        assert names - answers <= {"aaaaaaaa.turn.9.a.raw.json"}
        return names & answers

    # The record keeps a fingerprint of each thing the answers were made from.
    made_from = json.loads((folder / RECORD).read_text())["made_from"]
    assert list(made_from) == list(MADE_FROM) and made_from["codex"] == ""
    assert made_from["snapshot"] == _git(project.repo, "rev-parse", "main").strip()
    assert all(re.fullmatch(r"[0-9a-f]{64}", made_from[key]) for key in ("sessions", "rules"))
    # With all of it as it was, the answers are used: a map that was stopped goes on from
    # where it stopped, and the page says so before it is started.
    assert look() == (3, ())
    page = _text(client.post("/maps/check", data=project.form()))
    assert "The analysis will reuse its 3 saved answers and only ask the model for what's" in page
    again(answers=0)
    assert maps.of(slug).before == answers and not set_aside()

    # A session goes on. The prototype would use the answers as they are, by their files'
    # names: the page says they are set aside, and they are, before it is started.
    log = project.logs / f"{SESSION}.jsonl"
    more = json.dumps(_entry("user", 11, "and round the mean to two places")) + "\n"
    log.write_bytes(log.read_bytes() + more.encode())
    assert look() == (3, (MADE_FROM["sessions"],))
    page = _text(client.post("/maps/check", data=project.form()))
    assert (
        "Since then, the sessions have changed (one continued, or some were added or removed)."
        in page
    )
    assert "so its 3 saved answers will be discarded and everything re-analyzed." in page
    said = again(answers=1)
    job = maps.of(slug)
    assert (job.before, job.answers) == (frozenset(), 1) and set_aside() == answers
    assert said == (
        "(app: discarded 3 saved answers from different inputs, so everything is"
        f" re-analyzed: {MADE_FROM['sessions']})"
    )
    assert "from different inputs, so everything is re-analyzed" in _text(
        client.get(f"/maps/{slug}")
    )
    # The record now says what the new answer was made from.
    assert look() == (1, ())

    # So with one session more, another snapshot, and the prototype's own files.
    def one_more_session() -> None:
        (project.logs / "dddddddd-1111-4222-8333-444444444444.jsonl").write_bytes(LOG)

    def another_snapshot() -> None:
        (project.repo / "src" / "calc.py").write_text(FINAL + "\n# rounded\n")
        _git(project.repo, "commit", "-q", "-am", "rounding")

    def the_prototype() -> None:
        project.script.write_text(PROTOTYPE + "# its prompt says something else now\n")

    def its_codebook() -> None:
        codebook = project.script.parent.parent / CODEBOOK
        codebook.parent.mkdir(exist_ok=True)
        codebook.write_text("# Oversight map codebook\n\nSupport: what holds the behaviour up.\n")

    for change, key in (
        (one_more_session, "sessions"),
        (another_snapshot, "snapshot"),
        (the_prototype, "rules"),
        (its_codebook, "rules"),
    ):
        change()
        assert look() == (1, (MADE_FROM[key],)), key
        assert MADE_FROM[key] in again(answers=1), key
        assert look() == (1, ()), key
    # What isn't the map's input changes nothing: another project's session, a file of the
    # checkout that isn't committed, the prototype's plan beside it.
    (project.projects / "-work-garden" / "eeeeeeee-1111-4222-8333-444444444444.jsonl").write_bytes(
        LOG
    )
    (project.repo / "notes.txt").write_text("not committed\n")
    project.plan(answers=2)
    assert look() == (1, ())
    # Two things at once are both said.
    one_more = project.logs / "ffffffff-1111-4222-8333-444444444444.jsonl"
    one_more.write_bytes(LOG)
    _git(project.repo, "commit", "-q", "--allow-empty", "-m", "nothing")
    assert look() == (1, (MADE_FROM["sessions"], MADE_FROM["snapshot"]))
    page = _text(client.post("/maps/check", data=project.form()))
    assert f"{MADE_FROM['sessions']} and {MADE_FROM['snapshot']}." in page.replace("&#x27;", "'")
    assert "so its 1 saved answer will be discarded" in page
    again(answers=1)

    # A record that doesn't say what the answers were made from vouches for none of them.
    record = json.loads((folder / RECORD).read_text())
    del record["made_from"]
    (folder / RECORD).write_text(json.dumps(record))
    assert look() == (1, (NOT_KEPT,))
    page = _text(client.post("/maps/check", data=project.form()))
    assert "because there is no record of the inputs they were based on" in page
    assert NOT_KEPT in again(answers=1) and look() == (1, ())
    # And a folder with no answers has nothing to set aside, whatever its record says.
    for path in folder.glob("aaaaaaaa.turn.*.json"):
        path.unlink()
    assert look() == (0, ())


def test_the_codex_threads_a_map_reads_are_part_of_what_its_answers_are_made_from(
    settings, tmp_path, claude
):
    project = Project(tmp_path, settings, answers=1)
    client, maps, _ = _pages(project)
    wanted = Wanted(repo=str(project.repo), ref="main")
    # A machine with Codex threads and the command that reads them: one thread of this
    # project, kept packed as Codex keeps an older one, and one of another project.
    codex = project.home / ".codex"
    (codex / "sessions").mkdir(parents=True)
    ours, others = codex / "sessions" / "rollout-1.jsonl", codex / "sessions" / "rollout-2.jsonl"
    Path(f"{ours}.zst").write_bytes(b"a packed thread")
    others.write_bytes(b"another project's thread")
    listed = sqlite3.connect(codex / "state_5.sqlite")
    listed.execute("create table threads (rollout_path text, cwd text, created_at integer)")
    rows = [(str(ours), "/work/tidebot", 1), (str(others), "/work/garden", 2)]
    listed.executemany("insert into threads values (?, ?, ?)", rows)
    listed.commit()
    listed.close()
    maps._has = lambda command: True

    slug = _made(client, project, maps)
    made_from = json.loads((maps.folder / slug / RECORD).read_text())["made_from"]

    assert made_from["codex"] == fingerprint([Path(f"{ours}.zst")])
    assert maps.look(wanted, SIGNED_IN).changed == ()
    # The project's thread goes on: the answers aren't for it any more. Another project's
    # thread changes nothing.
    others.write_bytes(b"another project's thread, longer")
    assert maps.look(wanted, SIGNED_IN).changed == ()
    Path(f"{ours}.zst").write_bytes(b"a packed thread, longer")
    assert maps.look(wanted, SIGNED_IN).changed == (MADE_FROM["codex"],)
    # Left out, as with the form's box unticked, they aren't part of it: the answers were
    # made with them, so they don't fit a map without them either.
    without = maps.look(replace(wanted, codex=False), SIGNED_IN)
    assert dict(without.made_from)["codex"] == "" and without.changed == (MADE_FROM["codex"],)
    # A list that can't be read is a machine with no thread of the project.
    (codex / "state_5.sqlite").write_bytes(b"not a database")
    assert dict(maps.look(wanted, SIGNED_IN).made_from)["codex"] == fingerprint([])


def test_a_fingerprint_is_of_names_and_of_what_files_hold(tmp_path):
    one, two = tmp_path / "one.jsonl", tmp_path / "two.jsonl"
    one.write_bytes(b"first")
    two.write_bytes(b"second")
    both = fingerprint([one, two])

    assert both == fingerprint([two, one]) and re.fullmatch(r"[0-9a-f]{64}", both)
    assert fingerprint([one]) != both != fingerprint([])
    two.write_bytes(b"second, and more")
    assert fingerprint([one, two]) != both
    # The same bytes under another name are another file, and so is one that has gone.
    two.write_bytes(b"second")
    renamed = two.rename(tmp_path / "three.jsonl")
    assert fingerprint([one, renamed]) != both
    assert fingerprint([one, tmp_path / "two.jsonl"]) != both


def test_a_map_stops_by_itself_when_its_answers_pass_the_limit(settings, tmp_path, claude):
    project = Project(tmp_path, settings, answers=6, cost=0.5, sleep=60)
    client, maps, _ = _pages(project, maps=project.maps(limit_usd=2.0))

    slug = _made(client, project, maps)

    made = maps.made(slug)
    assert made.state == STOPPED and made.cost_usd > 2.0
    assert made.why.startswith("It stopped automatically when its calls reached $")
    assert made.why.endswith(" at list price, over the $2.00 limit.")
    assert "over the $2.00 limit." in _text(client.get(f"/maps/{slug}"))


def test_a_call_that_was_billed_counts_when_no_answer_could_be_read_from_it(
    settings, tmp_path, claude
):
    def billed(usd: float) -> str:
        """What Claude Code prints for a call it billed, with a reply the prototype can't read."""
        return json.dumps({"result": "not in the shape asked for", "total_cost_usd": usd})

    replies = {
        "aaaaaaaa.turn.7.a.raw.json": billed(1.5),  # billed, and no answer was read from it
        "aaaaaaaa.parts.F2.raw.json": billed(1.0),
        "aaaaaaaa.turn.0.a.raw.json": billed(9.0),  # its answer is there, and stands for it
        "aaaaaaaa.claims.raw.json": "Execution error",  # a call that never reached the model
        "notes.raw.json": billed(9.0),  # no reply to a question of the judge's
    }
    project = Project(tmp_path, settings, answers=2, cost=0.01, replies=replies, sleep=60)
    client, maps, _ = _pages(project, maps=project.maps(limit_usd=2.0))

    slug = _made(client, project, maps)

    # Two cents of answers, and $2.50 of replies nothing could be read from: over the limit.
    made = maps.made(slug)
    assert made.state == STOPPED and made.why == (
        "It stopped automatically when its calls reached $2.52 at list price, over the $2.00 limit."
    )
    assert (made.answers, made.cost_usd, made.unread_usd) == (2, 2.52, 2.5)
    page = _text(client.get(f"/maps/{slug}"))
    assert "including $2.50 for replies that couldn't be read" in page
    # Made again with nothing new billed, it isn't stopped for what the earlier time cost:
    # those replies are as they were. The folder's figure still holds them.
    project.plan(answers=2, cost=0.01)
    assert _made(client, project, maps) == slug
    made, job = maps.made(slug), maps.of(slug)
    assert made.state == MADE and (job.spent, job.unread) == (0.0, {})
    assert (made.cost_usd, made.unread_usd) == (2.52, 2.5)
    # A reply written again was billed again, and counts for this time. One whose answer
    # has come since isn't a reply nobody could read any more.
    answer = {"told": [], "evidence": [], "_meta": {"cost_usd": 0.3}}
    (maps.folder / slug / "aaaaaaaa.parts.F2.json").write_text(json.dumps(answer))
    project.plan(answers=2, cost=0.01, replies={"aaaaaaaa.turn.7.a.raw.json": billed(0.25)})
    assert _made(client, project, maps) == slug
    made, job = maps.made(slug), maps.of(slug)
    assert made.state == MADE and job.spent == 0.25 and len(job.unread) == 1
    assert (made.answers, made.cost_usd, made.unread_usd) == (3, 0.57, 0.25)
    # A map whose every reply was read says nothing of it.
    assert "replies that couldn't be read" not in _text(
        _pages(Project(tmp_path / "other", settings))[0].get("/maps")
    )


def test_a_call_is_counted_once_however_the_looks_fall(settings, tmp_path, monkeypatch):
    """The looks at a map being made, one by one: the prototype keeps a reply, reads it,
    keeps the answer and takes the reply away, and for a turn it may ask twice."""

    def reply(usd: float, result: str = "{}") -> str:
        return json.dumps({"result": result, "total_cost_usd": usd})

    def write(name: str, text: str, at: int) -> Path:
        """A file as written at second `at`, whatever the clock says."""
        path = tmp_path / name
        path.write_text(text)
        os.utime(path, ns=(at * 10**9, at * 10**9))
        return path

    def answer(name: str, usd: float) -> None:
        (tmp_path / name).write_text(json.dumps({"told": [], "_meta": {"cost_usd": usd}}))

    old = write("s.turn.1.a.raw.json", reply(4.0), at=100)  # of an earlier time, unread
    maps = Maps(settings)
    job = MapJob(
        slug="s",
        folder=tmp_path,
        record={},
        before=frozenset(),
        started=datetime.now(UTC),
        replies={old.name: old.stat().st_mtime_ns},
    )

    def spent() -> float:
        maps._count(job)
        return round(job.spent, 4)

    assert spent() == 0.0  # the earlier time's reply isn't of this one
    # A reply is there before its answer: the call is counted from the reply, and then
    # from the answer alone.
    turn = write("s.turn.2.a.raw.json", reply(0.5), at=200)
    assert spent() == 0.5
    assert spent() == 0.5  # looked at again, it is the same call
    answer("s.turn.2.a.json", 0.5)
    assert spent() == 0.5  # both files there for a moment
    turn.unlink()
    assert spent() == 0.5
    # The prototype asks twice for a turn: the reply is written again. When the second
    # can't be read, both calls were billed and neither left an answer.
    write("s.turn.3.a.raw.json", reply(0.25), at=300)
    assert spent() == 0.75
    twice = write("s.turn.3.a.raw.json", reply(0.5, "prose"), at=301)
    assert spent() == 1.25
    # When the second is read, the answer's figure is for both calls.
    write("s.turn.4.a.raw.json", reply(0.1), at=400)
    assert spent() == 1.35
    write("s.turn.4.a.raw.json", reply(0.2), at=401).unlink()
    answer("s.turn.4.a.json", 0.3)
    assert spent() == 1.55
    # A second call that was refused bills nothing, and doesn't take the first away.
    write("s.turn.5.a.raw.json", reply(0.05), at=500)
    write("s.turn.5.a.raw.json", "You have hit your limit", at=501)
    assert spent() == 1.55  # the first was never seen: what was written over can't be known
    write("s.turn.6.a.raw.json", reply(0.05), at=600)
    assert spent() == 1.6
    write("s.turn.6.a.raw.json", "You have hit your limit", at=601)
    assert spent() == 1.6
    # A reply caught half written is read again once it is whole, the time being the same.
    write("s.parts.F1.raw.json", reply(0.4)[:20], at=700)
    assert spent() == 1.6
    write("s.parts.F1.raw.json", reply(0.4), at=700)
    assert spent() == 2.0
    # The earlier time's reply is written again: asked again, billed again.
    write(old.name, reply(1.0), at=800)
    assert spent() == 3.0
    # And each reply was read once.
    assert twice.name in {name for name, _ in job.unread}
    reads = []
    real = oversight.reply_cost
    monkeypatch.setattr(oversight, "reply_cost", lambda path: reads.append(path.name) or real(path))
    assert spent() == 3.0 and reads == []


def test_a_map_that_fails_says_why_and_what_failed(settings, tmp_path, claude):
    # The prototype makes its calls several at a time, and the ones that fail at once print
    # into each other's lines: each is counted, whichever line it ended up on and whatever
    # of another's words came right after it.
    says = [
        "FAILED turn aaaaaaaa 3 a ValueError substring not found",
        "FAILED parts aaaaaaaa F1 x",
        "FAILED turnFAILED claims aaaaaaaa 5 b ValueError substring not found",
        " aaaaaaaa KeyError 'claims'",
        "FAILED turn aaaaaaaaFAILED turnaaaaaaaa 2 a ValueError substring not found",
        " 7 b ValueError substring not found",
    ]
    limit = json.dumps({"is_error": True, "result": "You've hit your session limit · resets 3pm"})
    project = Project(tmp_path, settings, says=says, raw=limit, fails="KeyError: 'result'")
    client, maps, _ = _pages(project)

    slug = _made(client, project, maps)

    made = maps.made(slug)
    assert (made.state, made.failed, made.ready) == (FAILED, 6, False)
    # Two of the six were calls the other answers are made from: about parts, and claims.
    assert json.loads((maps.folder / slug / RECORD).read_text())["failed_first"] == 2
    assert failed_calls(says[2]) == ["turn", "claims"] and failed_calls(says[3]) == []
    assert failed_calls(says[4]) == ["turn", "turn"] and failed_calls(says[5]) == []
    assert failed_calls("FAILED turn FAILED areas x") == ["turn", "areas"]
    # Another call's words can come right after, with no space: its session, or its error.
    assert failed_calls("FAILED partsF1 FAILED turnsubstring not found") == ["parts", "turn"]
    # Its own source line, as a traceback shows it, isn't a call that failed.
    source = '    print("FAILED turn", prefix, n, tag, type(e).__name__, str(e)[:160])'
    for line in ("turn calls to make: 4 of 8", source, "FAILED", "FAILED to turn", ""):
        assert failed_calls(line) == [], line
    assert made.why == (
        "It stopped with an error: KeyError: 'result'. Claude Code reported that your login"
        " reached a usage limit, so calls failed. Its message says when the limit resets."
        " Re-running after that only asks for what's missing."
    )
    page = _text(client.get(f"/maps/{slug}"))
    assert ">Failed</span>" in page and "KeyError: 'result'" in page
    assert "6 calls to the model failed last time" in page
    assert "Open the scorecard" not in page
    assert client.get(f"/maps/{slug}/scorecard").status_code == 404
    assert client.get(f"/maps/{slug}/files/{KEY_OF_THE_MAPS}/data.js").status_code == 404
    # What it said is read from its folder by pages started later.
    later, _, _ = _pages(project)
    assert "FAILED turn aaaaaaaa 3 a ValueError" in _text(later.get(f"/maps/{slug}"))


def test_a_run_in_progress_keeps_a_map_from_being_started(settings, tmp_path, claude):
    project = Project(tmp_path, settings)
    client, maps, jobs = _pages(project)
    jobs._job = runs.Job("a-run", tmp_path / "a-run")  # a run that hasn't ended

    sent = client.post("/maps", data={**project.form(), "mine": "on"})

    assert sent.status_code == 409 and "A run is in progress" in _text(sent)
    assert not maps.listed()


def test_a_run_and_a_map_are_let_in_one_at_a_time(settings, tmp_path, claude, monkeypatch):
    """Whether the other is going is looked at where the start is made, and not before the
    checks that take a while: a form sent while those are made doesn't get through beside it."""
    project = Project(tmp_path, settings, sleep=60)
    client, maps, jobs = _pages(project)
    look = maps.look

    def look_while_a_run_gets_in(wanted, login):
        found = look(wanted, login)
        jobs._job = runs.Job("a-run", tmp_path / "a-run")
        return found

    maps.look = look_while_a_run_gets_in
    sent = client.post("/maps", data={**project.form(), "mine": "on"})
    assert sent.status_code == 409 and "A run is in progress" in _text(sent)
    assert not maps.listed()

    # The other way round: a map gets in while a run's login is being checked.
    maps.look, jobs._job = look, None
    assert _upload(client, LOG).json()["numbers"] == [1]
    login = judge_claude_code.login

    def login_while_a_map_gets_in(*args, **kwargs):
        if maps.current is None:
            maps.start(look(Wanted(repo=str(project.repo), ref="main"), SIGNED_IN))
        return login(*args, **kwargs)

    monkeypatch.setattr(judge_claude_code, "login", login_while_a_map_gets_in)
    run = client.post("/runs", data={"token": TOKEN, **DIRECT, "own": "1", "mine": "on"})
    assert (
        run.status_code == 409
        and "an analysis is running, and it uses Claude Code too" in _text(run)
    )
    assert jobs.current is None and maps.current is not None
    maps.stop(maps.current.slug)
    _ended(maps, project.slug)


# Reading one


def test_a_maps_pages_are_boxed_in_and_given_to_these_pages_alone(settings, tmp_path, claude):
    project = Project(tmp_path, settings)
    client, maps, _ = _pages(project)
    slug = _made(client, project, maps)
    files = f"/maps/{slug}/files/{KEY_OF_THE_MAPS}"

    # A map's page runs as a site of its own, which can't reach these pages or the token of
    # their forms. It loads its own files and nothing else, and sends nothing anywhere.
    served = client.get(f"{files}/scorecard.html")
    policy = served.headers["content-security-policy"]
    assert policy.startswith("sandbox allow-scripts; default-src 'none';")
    assert "allow-same-origin" not in policy and "connect-src" not in policy
    assert "script-src 'unsafe-inline' http://testserver;" in policy
    assert policy.endswith("form-action 'none'; frame-ancestors http://testserver")
    assert served.headers["referrer-policy"] == "no-referrer"
    assert served.headers["x-content-type-options"] == "nosniff"
    assert TOKEN not in served.text and TOKEN not in _text(client.get(f"/maps/{slug}/scorecard"))
    # Without the key in its address nothing is given: a page of another site can't know it.
    assert maps.key == KEY_OF_THE_MAPS != TOKEN
    first, second = project.maps(key=None).key, project.maps(key=None).key
    assert first != second and len(first) >= 20  # made anew each time the pages start
    for address in (
        f"/maps/{slug}/files/data.js",
        f"/maps/{slug}/files/another-key/data.js",
        f"/maps/{slug}/files/{TOKEN}/data.js",
        f"/maps/{slug}/files//data.js",
    ):
        assert client.get(address).status_code == 404
    # Only the prototype's five files are served, and only from a map's own folder.
    folder = maps.folder / slug
    for name in (RECORD, "judge-pages.log", "aaaaaaaa.turn.0.a.json"):
        assert (folder / name).is_file()
        assert client.get(f"{files}/{name}").status_code == 404
    assert client.get(f"{files}/project_map.html").status_code == 404
    assert client.get(f"{files}/..%2F{slug}%2Fdata.js").status_code == 404
    assert (
        client.get(f"/maps/..%2F..%2Fintermediate/files/{KEY_OF_THE_MAPS}/data.js").status_code
        == 404
    )
    assert client.get("/maps/no-such-map").status_code == 404
    assert client.get(f"/maps/{slug}/settings").status_code == 404
    with pytest.raises(MapError):
        maps.file("../" + slug, "data.js")
    # A file that leads out of the folder isn't followed.
    secret = tmp_path / "secret.js"
    secret.write_text("window.SECRET = 1;")
    (folder / "lib.js").unlink()
    (folder / "lib.js").symlink_to(secret)
    assert client.get(f"{files}/lib.js").status_code == 404


def test_a_map_the_prototypes_own_command_wrote_is_listed_and_one_cut_off_says_so(
    settings, tmp_path, claude
):
    project = Project(tmp_path, settings)
    client, maps, _ = _pages(project)
    by_hand = maps.folder / "by-hand"
    by_hand.mkdir(parents=True)
    for name in SERVED:
        (by_hand / name).write_text("made by the command")
    (maps.folder / "half").mkdir()  # no pages and no record: not a map
    (maps.folder / "Not A Map").mkdir()
    cut = maps.folder / "cut-haiku"
    cut.mkdir()
    record = {"name": "cut", "state": MAKING, "started": "2026-12-01T10:00:00+00:00"}
    (cut / RECORD).write_text(json.dumps(record))

    assert [(made.slug, made.state, made.ready) for made in maps.listed()] == [
        ("by-hand", BY_HAND, True),
        ("cut-haiku", CUT_OFF, False),
    ]
    listed = _text(client.get("/maps"))
    assert "Run from the command line" in listed and '<a href="/maps/by-hand/scorecard">' in listed
    assert client.get("/maps/by-hand/reader").status_code == 200
    assert "Open the scorecard" in _text(client.get("/maps/by-hand"))
    page = _text(client.get("/maps/cut-haiku"))
    assert ">Interrupted</span>" in page
    assert "The app was closed while it was running." in page


def test_the_pages_without_the_oversight_map(settings, tmp_path, claude):
    project = Project(tmp_path, settings)
    for without in ({"maps": False}, {"claude_code": False}):
        local = LocalLogs(root=project.projects, home=project.home)
        client, _, _ = _client(settings, **{"claude_code": True, "local": local, **without})
        assert "Oversight map" not in _text(client.get("/"))
        assert client.get("/maps").status_code == 404
        assert client.post("/maps/check", data=project.form()).status_code == 404
    # A checkout without the prototype says so in place of the form.
    client, maps, _ = _pages(project, maps=project.maps(script=tmp_path / "none.py"))
    page = _text(client.get("/maps"))
    assert "This checkout doesn't include the oversight map code" in page
    assert 'action="/maps/check"' not in page
    with pytest.raises(MapError):
        maps.start(maps.look(Wanted(repo=str(project.repo), ref="main"), SIGNED_IN))


# The program


def _gone(pid: int) -> bool:
    """Whether a process has ended: also one that nothing has collected yet."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    state = Path(f"/proc/{pid}/stat")
    return state.exists() and state.read_text().rsplit(")", 1)[-1].split()[0] == "Z"


def test_the_program_stops_with_the_pages(tmp_path):
    """When what started it goes away without stopping it, the program ends itself, and the
    call it had going with it: also one that wouldn't heed being asked to stop."""
    script, mark = tmp_path / "long.py", tmp_path / "started"
    script.write_text(
        "import subprocess, sys, time\n"
        "deaf = 'import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN);'\n"
        "deaf += ' time.sleep(120)'\n"
        "call = subprocess.Popen([sys.executable, '-c', deaf])\n"
        f"open({str(mark)!r}, 'w').write(str(call.pid))\n"
        "time.sleep(120)\n"
    )
    # The pages' part: start the program as they do, then go away once it is under way.
    pages = (
        "import os, subprocess, sys, time\n"
        "env = {**os.environ, 'JUDGE_PAGES_PID': str(os.getpid())}\n"
        "command = [sys.executable, '-m', 'comprehension_analysis.judge_ui.oversight_child']\n"
        f"command.append({str(script)!r})\n"
        "program = subprocess.Popen(command, env=env, start_new_session=True)\n"
        f"while not os.path.exists({str(mark)!r}) or not open({str(mark)!r}).read():\n"
        "    time.sleep(0.05)\n"
        "print(program.pid)\n"
    )
    started = subprocess.run(
        [sys.executable, "-c", pages], capture_output=True, text=True, timeout=60, check=True
    )
    program, call = int(started.stdout), int(mark.read_text())

    until = time.monotonic() + 30
    while time.monotonic() < until and not (_gone(program) and _gone(call)):
        time.sleep(0.1)
    assert _gone(program) and _gone(call)

    # Started for pages that are already gone, it doesn't begin.
    mark.unlink()
    env = {**os.environ, "JUDGE_PAGES_PID": str(os.getpid() + 1)}  # not the one starting it
    command = [sys.executable, "-m", "comprehension_analysis.judge_ui.oversight_child"]
    late = subprocess.Popen([*command, str(script)], env=env, start_new_session=True)
    assert late.wait(timeout=30) != 0 and not mark.exists()


def test_the_pages_keep_to_the_prototypes_own_names():
    """What the pages take from the prototype, held to the prototype's own files: a change
    there shows here."""
    source = SCRIPT.read_text()
    kinds = re.search(r"^CODE_EXT = (\(.*\))$", source, re.M).group(1)
    assert tuple(json.loads(kinds.replace("(", "[").replace(")", "]"))) == CODE
    for option in ("--repo", "--ref", "--name", "--sessions", "--out"):
        assert f'ap.add_argument("{option}"' in source
    assert 'os.environ.get("MAP_MODEL", "haiku")' in source
    assert 'os.environ.get("MAP_CODEX", "1")' in source
    assert 'print("turn calls to make:", ' in source and oversight.TURN_CALLS.match(
        "turn calls to make: 12 of 40"
    )
    for kind in ("parts", "claims", "turn", "areas"):
        assert f'print("FAILED {kind}"' in source
        assert oversight.A_FAILED_CALL.match(f"FAILED {kind} aaaaaaaa x")
    assert '(OUT / "data.js").write_text(' in source
    pages = {path.name for path in (SCRIPT.parent / "pages").iterdir()}
    assert pages == set(SERVED) - {"data.js"}
    # The pages load their own files and nothing else, and keep nothing in the browser: all
    # that the box they are served in lets them do.
    for path in (SCRIPT.parent / "pages").iterdir():
        text = path.read_text()
        assert "http://" not in text and "https://" not in text, path.name
        asks_more = r"localStorage|sessionStorage|document\.cookie|\bfetch\(|XMLHttpRequest|<form\b"
        assert not re.search(asks_more, text), path.name
    assert {f"{name}.html" for name in PAGES} == {name for name in SERVED if name.endswith("html")}


def test_the_prototypes_own_failed_calls_are_counted_as_billed(settings, tmp_path, claude):
    """With the prototype's own file: Claude Code bills a call and prints a reply the
    prototype can't read. The prototype keeps the reply, says the call failed and goes on."""
    project = Project(tmp_path, settings)

    def said(result: str, usd: float) -> str:
        return json.dumps({"result": result, "total_cost_usd": usd, "usage": {}})

    part = {"what": "sums the values and takes their mean", "lines": [[1, 9]], "role": "behaviour"}
    areas = {"areas": [{"name": "Sums", "about": "x", "parts": ["S1.F1.1"]}]}
    claude.plan(
        answers=[
            {"when": "<human_turn>", "raw": said("I would rather answer in prose.", 0.05)},
            {
                "when": "<code>",
                "raw": said(json.dumps({"kind": "core_logic", "parts": [part]}), 0.01),
            },
            {"when": "[A ", "raw": said(json.dumps({"claims": []}), 0.01)},
        ],
        **{"else": {"raw": said(json.dumps(areas), 0.01)}},
    )
    (project.projects / "-work-Tidebot-tools").rename(project.projects / "-work-other")
    client, maps, _ = _pages(project, maps=project.maps(script=SCRIPT, cwd=tmp_path))

    slug = _made(client, project, maps)

    # Eight calls on what the human said were billed five cents each and left no answer.
    # They are in the map's figure, beside the two answers that could be read.
    made = maps.made(slug)
    assert made.state == MADE, (made.why, maps.said(slug)[-12:])
    assert (made.failed, made.answers) == (8, 2)
    assert (made.cost_usd, made.unread_usd) == (pytest.approx(0.42), pytest.approx(0.40))
    assert maps.of(slug).spent == pytest.approx(0.42)
    page = _text(client.get(f"/maps/{slug}"))
    assert "including $0.40 for replies that couldn't be read" in page
    assert "8 calls to the model failed last time" in page


def test_with_the_prototypes_own_file_a_call_that_failed_is_made_good(settings, tmp_path, claude):
    """With the prototype's own file. The call about the one code file comes back as prose:
    the prototype says it failed, goes on, and groups what parts it has into areas, which is
    none. Made again, the call is answered. The grouping made without its parts is asked
    again with them: used as it was, the part would be in no area."""
    project = Project(tmp_path, settings)

    def said(answer: dict | str) -> str:
        result = answer if isinstance(answer, str) else json.dumps(answer)
        return json.dumps({"result": result, "total_cost_usd": 0.01, "usage": {}})

    part = {"what": "sums the values and takes their mean", "lines": [[1, 9]], "role": "behaviour"}
    saw = {"id": "S1.F1.1", "kind": "questioned", "basis": "own_reading", "why": "asked why"}
    rest = [
        {"when": "<human_turn>", "raw": said({"told": ["S1.F1.1"], "evidence": [saw]})},
        {"when": "[A ", "raw": said({"claims": []})},
        # The areas, by the parts the question lists: with none listed, none are grouped.
        {
            "when": "S1.F1.1 | ",
            "raw": said({"areas": [{"name": "Sums", "about": "x", "parts": ["S1.F1.1"]}]}),
        },
    ]
    nothing = {"raw": said({"areas": []})}
    prose = {"when": "<code>", "raw": said("I would rather answer in prose.")}
    claude.plan(answers=[prose, *rest], **{"else": nothing})
    (project.projects / "-work-Tidebot-tools").rename(project.projects / "-work-other")
    client, maps, _ = _pages(project, maps=project.maps(script=SCRIPT, cwd=tmp_path))

    slug = _made(client, project, maps)

    made = maps.made(slug)
    assert made.state == MADE, (made.why, maps.said(slug)[-12:])
    assert (made.failed, made.answers) == (1, 1) and maps.of(slug).failed_first == 1
    assert "FAILED parts aaaaaaaa F1 ValueError substring not found" in maps.said(slug)
    assert "  areas: [('Not grouped', 0)]" in maps.said(slug)
    files = f"/maps/{slug}/files/{KEY_OF_THE_MAPS}"
    assert "sums the values and takes their mean" not in client.get(f"{files}/data.js").text

    answered = {"when": "<code>", "raw": said({"kind": "core_logic", "parts": [part]})}
    claude.plan(answers=[answered, *rest], **{"else": nothing})
    assert _made(client, project, maps) == slug

    made = maps.made(slug)
    assert made.state == MADE, (made.why, maps.said(slug)[-12:])
    assert (made.failed, maps.of(slug).failed_first) == (0, 0)
    assert maps.said(slug)[0] == ("(app: redoing 1 answer made while an earlier call had failed)")
    # The part is in its area, and what the human did about it is counted.
    assert "  areas: [('Sums', 1), ('Not grouped', 0)]" in maps.said(slug)
    assert "  turns with a credit: 3 | turns with an own-reading credit: 3" in maps.said(slug)
    assert "sums the values and takes their mean" in client.get(f"{files}/data.js").text
    assert (maps.folder / slug / "areas.json.earlier").exists()


def test_the_prototype_itself_makes_a_map_the_pages_serve(settings, tmp_path, claude):
    """The whole way with the prototype's own file. Claude Code is the stand-in, answering each
    of the prototype's four questions with a made-up answer in the shape it asks for."""
    project = Project(tmp_path, settings)

    def said(answer: dict) -> str:
        """An answer as `claude -p --output-format json` prints one."""
        return json.dumps({"result": json.dumps(answer), "total_cost_usd": 0.01, "usage": {}})

    part = {"what": "sums the values and takes their mean", "lines": [[1, 9]], "role": "behaviour"}
    saw = {"id": "S1.F1.1", "kind": "questioned", "basis": "own_reading", "why": "asked why"}
    claude.plan(
        answers=[
            {"when": "<human_turn>", "raw": said({"told": ["S1.F1.1"], "evidence": [saw]})},
            {"when": "<code>", "raw": said({"kind": "core_logic", "parts": [part]})},
            {"when": "[A ", "raw": said({"claims": []})},
        ],
        **{
            "else": {"raw": said({"areas": [{"name": "Sums", "about": "x", "parts": ["S1.F1.1"]}]})}
        },
    )
    # Only the session that wrote code in the project is read.
    (project.projects / "-work-Tidebot-tools").rename(project.projects / "-work-other")
    maps = project.maps(script=SCRIPT, cwd=tmp_path)
    client, maps, _ = _pages(project, maps=maps)

    slug = _made(client, project, maps)

    made = maps.made(slug)
    assert made.state == MADE, (made.why, maps.said(slug)[-12:])
    assert (made.logs, made.failed, made.ready) == (1, 0, True)
    # One answer on the file's parts, two on each thing the human said and on the session's
    # end, and one on the areas: each through Claude Code, with none of the page's keys.
    assert made.answers == 10 and made.cost_usd == pytest.approx(0.10)
    calls = [asked for asked in claude.asked if "--system-prompt-file" in asked["args"]]
    assert len(calls) == 10 and {
        call["args"][call["args"].index("--model") + 1] for call in calls
    } == {"haiku"}
    assert all(call["cwd"] == str(maps.folder / slug) for call in calls)
    assert not any(
        {"DOCENT_API_KEY", "HF_TOKEN", "ANTHROPIC_API_KEY"} & set(c["env"]) for c in calls
    )
    assert all(call["env"]["ENABLE_CLAUDEAI_MCP_SERVERS"] == "false" for call in calls)
    # What the prototype wrote is what the pages serve.
    files = f"/maps/{slug}/files/{KEY_OF_THE_MAPS}"
    data = client.get(f"{files}/data.js").text
    assert data.startswith("window.PROJECT = ") and '"name": "tidebot"' in data
    assert "sums the values and takes their mean" in data and "src/calc.py" in data
    assert "Checked by you" in client.get(f"{files}/lib.js").text
    assert "<title>" in client.get(f"{files}/scorecard.html").text
    page = _text(client.get(f"/maps/{slug}"))
    assert "inspected by the human" in page and "Open the scorecard" in page

    # Made again, on a machine without the GitHub command: nothing is asked twice, and the
    # prototype makes the map with the `gh` it is given, which says no.
    maps._has = lambda command: command != "gh"
    assert _made(client, project, maps) == slug
    made = maps.made(slug)
    assert made.state == MADE, (made.why, maps.said(slug)[-12:])
    assert (made.answers, maps.of(slug).answers) == (10, 0)
    assert len([asked for asked in claude.asked if "--system-prompt-file" in asked["args"]]) == 10
    assert "turn calls to make: 0 of 8" in maps.said(slug)

    # With an answer cut off while it was written, the prototype by itself would fail on that
    # file every time. Set aside by the pages, that one question is asked again.
    cut = sorted((maps.folder / slug).glob("aaaaaaaa.turn.*.a.json"))[0]
    cut.write_text("")
    assert _made(client, project, maps) == slug
    made = maps.made(slug)
    assert made.state == MADE, (made.why, maps.said(slug)[-12:])
    assert (made.answers, maps.of(slug).answers) == (10, 1)
    assert len([asked for asked in claude.asked if "--system-prompt-file" in asked["args"]]) == 11
    assert json.loads(cut.read_text())["evidence"] and cut.with_name(cut.name + ".cut-off").exists()

    # The session goes on. By its files' names the prototype would use every answer it has,
    # the grouping into areas too, for a session that isn't the one they were made from. The
    # pages set them aside first, so all of it is asked again, the new turn with the rest.
    log = project.logs / f"{SESSION}.jsonl"
    more = json.dumps(_entry("user", 11, "why is the mean taken that way?")) + "\n"
    log.write_bytes(log.read_bytes() + more.encode())
    assert _made(client, project, maps) == slug
    made = maps.made(slug)
    assert made.state == MADE, (made.why, maps.said(slug)[-12:])
    assert "turn calls to make: 10 of 10" in maps.said(slug)
    assert (made.answers, maps.of(slug).answers) == (12, 12)
    assert len([asked for asked in claude.asked if "--system-prompt-file" in asked["args"]]) == 23
    earlier = [
        path.name.removesuffix(".earlier") for path in (maps.folder / slug).glob("*.earlier")
    ]
    assert sum(is_answer(name) for name in earlier) == 10
    assert [name for name in earlier if not is_answer(name)] == ["areas.raw.json"]
    assert "why is the mean taken that way?" in client.get(f"{files}/data.js").text
