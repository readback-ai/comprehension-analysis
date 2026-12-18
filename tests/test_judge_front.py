"""The pages as your own machine has them (docs/judge-ui.md): they open on the one button
that uploads sessions and the list of projects, and a project's page is its oversight map.
The machine here is made up: its projects, its sessions and its commands. No model is called,
and neither Docent nor Hugging Face is reached: a test fails if either is asked."""

import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import replace
from datetime import UTC, datetime
from html import unescape
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from test_judge_claude_code import StandIn
from test_judge_maps import KEY_OF_THE_MAPS, _command, _ended
from test_judge_own import (
    IDS_HERE,
    LEDGER,
    LOG,
    TREE,
    _hub,
    _log_of,
    _upload,
    made_up_projects,
    made_up_repos,
)
from test_judge_projects import Machine
from test_judge_ui import IDS, KEY, TOKEN, _converter, _no_id, _pool, _text

from comprehension_analysis import judge_claude_code, swe_chat
from comprehension_analysis.config import load_settings
from comprehension_analysis.judge_runner import DocentBackend
from comprehension_analysis.judge_ui import front, runs
from comprehension_analysis.judge_ui import pool as pool_module
from comprehension_analysis.judge_ui import sample as sample_module
from comprehension_analysis.judge_ui.app import WHY_NOT, create_app, why_not
from comprehension_analysis.judge_ui.local import LocalLogs
from comprehension_analysis.judge_ui.oversight import (
    MADE,
    SCRIPT,
    STOPPED,
    Maps,
)
from comprehension_analysis.judge_ui.own import (
    FAILED,
    MOST_FILES,
    NO_ID,
    NOT_A_LOG,
    TOO_LARGE,
    TOO_MANY_IDS,
    Brought,
    OwnSessions,
)
from comprehension_analysis.judge_ui.pool import (
    IN_THE_STUDY,
    MOST_TAKEN,
    NOT_CONVERTED,
    PROJECT,
    NoSuchProject,
    PoolError,
    Told,
    release_projects_of,
)
from comprehension_analysis.judge_ui.runs import Jobs, list_runs
from comprehension_analysis.judge_ui.sample import (
    ABOUT_MAP,
    BY_RULE,
    DATA,
    FINISHED,
    MAP,
    Sample,
)

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git isn't installed")
# What the made-up release (test_judge_ui.py) tells of its sessions: three made-up
# repositories. One has only a session of the study's, and one session has no transcript.
SEEDBANK, KILN, ROTA = "a-dev/seedbank", "kiln/kiln-log", "choir/rota"


def _told(session_id: str, project: str, day: str | None, agent="Claude Code", prompts=12) -> Told:
    started = datetime.fromisoformat(day).replace(tzinfo=UTC) if day else None
    return Told(session_id, project, started, agent, prompts)


TOLD = [
    _told("cal-one", SEEDBANK, "2026-02-01"),
    _told("2026-03-01-study-other", SEEDBANK, "2026-03-01"),
    _told("new-a", SEEDBANK, "2026-09-14", prompts=7),
    _told("new-b", SEEDBANK, "2026-09-15"),
    _told("new-codex", SEEDBANK, "2026-09-16", agent="Codex", prompts=3),
    _told("no-transcript", SEEDBANK, "2026-09-17"),
    _told("new-empty", KILN, None, prompts=None),
    _told("new-twin", KILN, "2026-08-01"),
    _told("new-c", KILN, "2026-09-01"),
    _told("drawn-one", ROTA, "2026-01-20"),
]
RULE = Path(__file__).parent / "sample_judge.py"
COST = "/cost?judge=claude-code-haiku-5.5%2Fv0&{}&episodes=own&collection="


@pytest.fixture(autouse=True)
def no_claude_code_of_this_machines(monkeypatch):
    """No test here asks this machine's own Claude Code anything: where a test doesn't bring
    the stand-in (`claude`), there is no such command."""
    monkeypatch.setattr(judge_claude_code, "COMMAND", "/nowhere/claude")


@pytest.fixture
def newcomer(tmp_path, monkeypatch):
    """The settings of a machine that has nothing of the study: no Docent key, no Hugging
    Face token, an empty data folder. The rating queue is the study's, and read from the
    checkout: here it lists the sessions the other tests call calibration."""
    sample = tmp_path / "pilot_sample.csv"
    sample.write_text("session_id,role\n" + "".join(f"{sid},calibration\n" for sid in IDS))
    monkeypatch.setattr(runs, "PILOT_SAMPLE", sample)
    monkeypatch.setattr(runs, "QUEUE", tmp_path / "rating_queue.csv")  # not seeded here
    environ = {"CA_DATA_DIR": str(tmp_path / "data")}
    return load_settings(env_file=tmp_path / "no.env", environ=environ)


@pytest.fixture
def projects(tmp_path) -> LocalLogs:
    """The made-up machine's own Claude Code logs: three projects' (test_judge_own.py)."""
    return made_up_projects(tmp_path)


@pytest.fixture(scope="module")
def served(tmp_path_factory) -> Path:
    """Made-up public repos that Entire.io saved sessions in (test_judge_own.py)."""
    return made_up_repos(tmp_path_factory.mktemp("github"))


@pytest.fixture
def claude(tmp_path, monkeypatch) -> StandIn:
    """The stand-in for Claude Code, signed in with a plan, where the pages look for it.
    Docent refuses everything, and so does Hugging Face."""
    command = StandIn(tmp_path / "bin")
    monkeypatch.setattr(judge_claude_code, "COMMAND", str(command.path))

    def never(*args, **more):
        raise AssertionError("the pages went to Docent")

    monkeypatch.setattr(DocentBackend, "connect", never)
    return command


def _hub_never(settings):
    raise AssertionError("the pages asked Hugging Face")


def _front(settings, local=False, **more) -> tuple[TestClient, Jobs, OwnSessions]:
    """The pages as `judge-ui` gives them, on the made-up machine: no sample project and no
    map unless a test brings one."""
    own = more.pop("own", None) or OwnSessions(settings, study=_hub_never, tokenizer=lambda: None)
    jobs = Jobs()
    more.setdefault("sample", False)
    more.setdefault("maps", False)
    more.setdefault("new_release", None)
    app = create_app(
        settings, hosts=("testserver",), token=TOKEN, jobs=jobs, own=own, local=local, **more
    )
    return TestClient(app, follow_redirects=False), jobs, own


def _post(client, address: str, **fields):
    return client.post(address, data={"token": TOKEN, **fields})


def _bar(page: str) -> list[str]:
    """The places on a page's bar, as their words."""
    nav = page.split("<nav>")[1].split("</nav>")[0]
    return [part.split(">")[1].split("<")[0] for part in nav.split("<a ")[1:]]


def _tabs(page: str) -> list[str]:
    """The pages of a project, as its strip under the bar has them side by side."""
    nav = page.split("<div class=projbar>")[1].split("<nav>")[1].split("</nav>")[0]
    return [re.sub(r"<[^>]+>", "", part.split(">", 1)[1]).strip() for part in nav.split("<a ")[1:]]


@pytest.fixture
def machine(tmp_path) -> Machine:
    """The made-up machine's own work (test_judge_projects.py): a repository with a working
    tree added to it, another repository, and a folder of notes that is in none."""
    made = Machine(tmp_path)
    seedbank = made.repo("code/seedbank", "git@github.com:a-dev/seedbank.git")
    made.session(seedbank, "Fix the spacing of the bean rows")
    frost = made.tree(seedbank, "trees/seedbank-frost")
    made.session(frost, "Add the frost map " + "and more " * 30, branch="frost-map")
    made.session(made.repo("code/kiln-log"), "Log the firing")
    (made.home / "notes").mkdir()
    made.session(made.home / "notes", "Write up the week")
    made.session(seedbank, "Tidy the seed table")
    return made


# The first page


def _rows(page: str) -> list[str]:
    """The projects a page lists, as their names."""
    return [row.split("<b>")[1].split("</b>")[0] for row in page.split("<li data-words")[1:]]


# The wording of the main flow (#173). Each of these is a habit its copy had: the app called
# itself "these pages" and the computer "this machine", said "ticked" for selected and
# "for good" for permanently, put things in the passive ("until a model is asked", "given to
# a judge"), and had three sets of names for the map's three levels ("looked at by you",
# "inspected by you", "nobody"). The levels are checked by you, checked by AI only, unchecked.
# The first step chooses a project: it uploads nothing. And the map is of oversight, which
# "review" on its own isn't a word for (GLOSSARY.md), so no page of it is a "review queue".
NOT_SAID = (
    "upload your sessions",
    "review queue",
    "these pages",
    "this machine",
    "ticked",
    "goes by",
    "for good",
    "as git has it",
    " is asked",
    "given to a judge",
    "judge's calls",
    "nobody",
    "inspected",
    "looked at",
)


def _words(page: str) -> str:
    """What a page says to whoever reads it or points at it: its text and its labels, in
    lower case, without its scripts, its styles and its markup."""
    page = re.sub(r"<(script|style)\b.*?</\1>", " ", page, flags=re.S)
    labels = re.findall(r'(?:title|aria-label|placeholder)=(?:"([^"]*)"|([^\s>]+))', page)
    said = re.sub(r"<[^>]+>", " ", page) + " " + " ".join(a or b for a, b in labels)
    return re.sub(r"\s+", " ", unescape(said)).lower()


def test_the_main_flow_keeps_to_plain_wording(newcomer, machine, claude):
    maps = _maps(newcomer, machine.home.parent)
    client, _, _ = _front(newcomer, local=machine.logs, maps=maps, sample=True)
    seedbank, _, _ = machine.logs.groups()
    project = f"/projects/{seedbank.key}"
    addresses = ["/", "/upload", "/upload?q=nothing-by-this-name", project, f"{project}/sessions"]
    addresses += ["/projects/scratch", "/demo", "/demo/sessions", f"/maps/{FINISHED}", "/maps"]
    for address in addresses:
        got = client.get(address)
        assert got.status_code == 200, address
        words = _words(got.text)
        assert [phrase for phrase in NOT_SAID if phrase in words] == [], address
    # What a map would read, and the page that says so, are the flow's too.
    looked = _post(client, "/maps/check", local=seedbank.key, model="haiku", ref="usual")
    assert [phrase for phrase in NOT_SAID if phrase in _words(looked.text)] == []
    # The levels have one set of names: on the first page, where a project is analyzed, and
    # in the map's own pages, which the prototype's templates are.
    first, analyze = _words(client.get("/").text), _words(client.get(project).text)
    for page in (first, analyze):  # the first page sets each name in a chip of its colour
        assert re.search(r"checked by you ?, checked by ai only ?, or unchecked", page)
    templates = SCRIPT.parent / "pages"
    assert (
        "const LEVELS = ['Unchecked', 'Checked by AI only', 'Checked by you'];"
        in (templates / "lib.js").read_text()
    )
    for name in ("scorecard.html", "queue.html", "reader.html"):
        text = (templates / name).read_text().lower()
        for phrase in ("inspected by", "another ai only", "nobody looked", "session-written"):
            assert phrase not in text, (name, phrase)
        assert "judge run" not in text and "these pages" not in text, name
        assert "review queue" not in text, name
    # The map's second page is oversight by feature: every area with its levels, then its parts.
    by_feature = (templates / "queue.html").read_text()
    assert "<title>Oversight by feature</title>" in by_feature
    assert '<h1>Oversight by feature<span class="snap">' in by_feature
    assert "Which feature areas have you checked?" in by_feature
    assert (
        '<a href="queue.html">Oversight by feature</a>'
        in (templates / "scorecard.html").read_text()
    )
    assert '<a href="queue.html">By feature</a>' in (templates / "reader.html").read_text()


def test_the_first_page_says_the_three_steps_and_has_one_way_in(newcomer, machine, claude):
    hub = _hub(Path("/nowhere"))
    maps = _maps(newcomer, machine.home.parent)
    client, _, _ = _front(newcomer, local=machine.logs, sample=True, github=hub, maps=maps)

    page = _text(client.get("/"))

    assert "<title>Comprehension analysis</title>" in page
    assert '<body class="judge-pages front">' in page
    assert "<h1>How much agent-written code have you checked?</h1>" in page
    # What it is for, in a sentence, and the way through it: three steps, each said.
    assert "which only another AI checked, and which no one checked.</p>" in page
    told = page.split("<ol class='steps told'>")[1].split("</ol>")[0]
    assert re.findall(r"<li><b>([^<]+)</b>", told) == [
        "Choose a project",
        "Click Analyze",
        "Read your oversight map",
    ]
    assert "A session is one Claude Code conversation saved on your computer." in told
    assert "The next page lists them by project." in told
    assert "<span class='lv nobody'>unchecked</span>" in told
    # One button starts on the first step, and one shows what comes out of the last. Nothing
    # else is to be pressed, and nothing is asked for here: no file, no name, no key.
    assert '<a class="go big" href="/upload">Choose a project</a>' in page
    assert "Upload sessions" not in page and "Upload your sessions" not in page
    assert '<a class="plain big" href="/demo">See a sample map first</a>' in page
    assert page.count("<button") == 0 and "<input" not in page and "<form" not in page
    assert (
        "Found 5 Claude Code sessions on this computer. Data is only shared externally when you"
        " click Analyze." in page
    )
    # The machine's projects are the first step's, not this page's: none is named here until
    # it has a map. Nor is anything of the study's.
    assert "<li data-words" not in page and "seedbank" not in page and "Your projects" not in page
    for studys in ("What a run needs", "Docent key", "calibration", "Hugging Face"):
        assert studys not in page
    # The bar is the lab's name, which leads here, and nothing else. What isn't a project's
    # is a line at the foot, for the few who look for it.
    assert '<a class=brand href="/" title="Home">' in page and "Readback Labs" in page
    assert _bar(page) == []
    assert '<p class=more>For researchers: <a href="/outside">public datasets</a>.</p>' in page
    assert "<h1>How much agent-written code" in _text(client.get("/projects"))
    # The study's page is still at its address, with what its runs need.
    study = _text(client.get("/study"))
    assert "<h1>The study</h1>" in study and "No Docent key." in study
    assert "None of this is needed to look at your own work." in study
    assert 'href="/new">Start a run</a>' in study

    # Where something of the study is on the machine, its page is linked from the foot too.
    # Where the machine's projects aren't listed, there is no first step to go to.
    client, _, _ = _front(replace(newcomer, docent_api_key=KEY))
    page = _text(client.get("/"))
    assert (
        'For researchers: <a href="/outside">public datasets</a> and'
        ' <a href="/study">study runs</a>.' in page
    )
    assert "Projects on this computer aren't listed here." in page and 'href="/upload"' not in page
    assert client.get("/upload").status_code == 404
    # A machine with no sessions still has the button: a file from another one can be uploaded.
    nothing = LocalLogs(newcomer.data_dir / "none", uploads=newcomer.data_dir / "uploads")
    client, _, _ = _front(newcomer, local=nothing, sample=True, maps=maps)
    page = _text(client.get("/"))
    assert (
        "No Claude Code sessions found on this computer yet. You can still upload session files"
        " from another computer. Data is only shared" in page
    )
    assert '<a class="go big" href="/upload">' in page and "See a sample map first" in page
    # Where no file is taken either, it doesn't say one can be.
    client, _, _ = _front(newcomer, local=LocalLogs(newcomer.data_dir / "none"))
    page = _text(client.get("/"))
    assert "No Claude Code sessions found on this computer yet. Data is only shared" in page
    assert "id=drop" not in _text(client.get("/upload"))


def test_the_first_step_shows_the_machines_sessions_a_project_at_a_time(
    newcomer, machine, claude, tmp_path
):
    maps = _maps(newcomer, machine.home.parent)
    client, _, _ = _front(newcomer, local=machine.logs, sample=True, maps=maps)
    seedbank, kiln, scratch = machine.logs.groups()

    page = _text(client.get("/upload"))

    # Which step this is, and what to do at it.
    assert "<title>Choose a project: Comprehension analysis</title>" in page
    assert (
        "<ol class=steps><li aria-current=step><b>Choose a project</b></li>"
        "<li><b>Analyze</b></li><li><b>Read the map</b></li></ol>" in page
    )
    assert "<h1>Which project do you want to check?</h1>" in page
    assert "Browsing this list doesn't copy or send anything." in page
    # The sessions Claude Code saved here, a project at a time, the one worked in latest
    # first: a repository's folders are one. Each has its newest sessions as their own first
    # words show them, and one button.
    assert _rows(page) == ["seedbank", "kiln-log"]
    first, second = page.split("<li data-words")[1:3]
    assert (
        "<span class=name><b>seedbank</b></span><span class=meta>3 sessions</span>"
        f'<a class=go href="/projects/{seedbank.key}" aria-label="Choose seedbank">Choose</a>'
        in first
    )
    starts = re.findall(r"<span class=starts>([^<]*)</span>", first)
    assert starts[0] == "Tidy the seed table" and starts[2] == "Fix the spacing of the bean rows"
    assert starts[1].startswith("Add the frost map and more") and len(starts) == 3
    assert first.count("<span class=when>") == 3 and "earlier session" not in first
    assert f'href="/projects/{kiln.key}" aria-label="Choose kiln-log">Choose</a>' in second
    assert "<span class=starts>Log the firing</span>" in second
    assert page.count("<a class=go ") == 2  # a button a project, and no other blue one
    # What ran in no git project is on the machine like the rest, so it is the last of the
    # list, shown like the rest: with why it has no map, what would give it one, and the way
    # to read it in place of a button that chooses it.
    last = page.split("<li class=apart>")[1].split("</ul>")[0]
    assert (
        "<span class=name><b>Not in a git repository</b></span><span class=meta>1 session</span>"
        '<a class=plain href="/projects/scratch"'
        ' aria-label="View the sessions that are not in a git repository">View sessions</a>' in last
    )
    assert "ran in folders that aren't git repositories, so they can't be mapped." in last
    assert "To map one, put its folder under git first.</p>" in last
    assert "<span class=starts>Write up the week</span>" in last and "class=go" not in last
    assert page.index("<li class=apart>") > page.index("Choose kiln-log")
    # Where a project is isn't said, and no session's ID.
    assert "~/code" not in page and not any(f"{n:08x}-aaaa" in page for n in range(1, 9))
    # A file from another machine is the quieter way in, under the list: a button that opens
    # the machine's file window, and the page takes what is dropped on it.
    assert page.index("<ul class=picks>") < page.index(
        "<h2 id=file>Upload sessions from another computer"
    )
    assert (
        f'<section class=drop id=drop data-to="/sessions/upload" data-token="{TOKEN}"'
        f' data-most="{MOST_FILES}">' in page
    )
    assert "<span>Choose files</span><input type=file multiple" in page
    assert "<b>or drop them anywhere on this page</b>" in page
    assert 'Not ready to use your own sessions? <a href="/demo">Try the sample map</a>.' in page
    assert _bar(page) == []
    # A name finds a project.
    narrowed = _text(client.get("/upload", params={"q": "seed BANK"}))
    assert _rows(narrowed) == ["seedbank"] and 'value="seed BANK"' in narrowed
    assert "class=apart" not in narrowed  # a name was asked for, and those have none
    none = _text(client.get("/upload", params={"q": "no such project"}))
    assert _rows(none) == [] and "No project matches that name." in none

    # A machine with many: the ones worked in latest, each with its newest three sessions,
    # and the rest by name.
    many = Machine(tmp_path / "many")
    for number in range(14):
        repo = many.repo(f"code/plot-{number:02d}")
        for _ in range(5 if number == 13 else 1):
            many.session(repo, f"Dig plot {number}")
    client, _, _ = _front(newcomer, local=many.logs)
    page = _text(client.get("/upload"))
    assert _rows(page) == [f"plot-{number:02d}" for number in range(13, 1, -1)]
    assert "Showing the 12 most recent projects. Search by name for the other 2." in page
    newest = page.split("<li data-words")[1]
    assert newest.count("<span class=when>") == 3 and "and 2 earlier sessions</li>" in newest
    assert '<form class=filter method=get action="/upload">' in page
    assert _rows(_text(client.get("/upload", params={"q": "plot 01"}))) == ["plot-01"]

    # A machine whose sessions all ran outside git has them listed all the same.
    loose = Machine(tmp_path / "loose")
    (loose.home / "notes").mkdir()
    loose.session(loose.home / "notes", "Write up the week")
    loose.session(loose.home / "notes", "Plan the month")
    client, _, _ = _front(newcomer, local=loose.logs)
    page = _text(client.get("/upload"))
    assert _rows(page) == [] and "<ul class=picks><li class=apart>" in page
    assert "<span class=meta>2 sessions</span>" in page and "No Claude Code session" not in page
    assert "Found 2 Claude Code sessions on this computer." in _text(client.get("/"))

    # A machine with no sessions says where it looked, and still takes a file.
    nothing = LocalLogs(newcomer.data_dir / "none", uploads=newcomer.data_dir / "uploads")
    client, _, _ = _front(newcomer, local=nothing, sample=True, maps=maps)
    page = _text(client.get("/upload"))
    assert "No Claude Code sessions found in" in page and _rows(page) == []
    assert "class=picks" not in page and "id=drop" in page and "Try the sample map" in page
    # A machine without Claude Code says so here, before a project is chosen, and why it
    # matters. Someone who has only used the desktop app has sessions and no command.
    judge_claude_code.COMMAND = str(Path("/nowhere/claude"))
    client, _, _ = _front(newcomer, local=machine.logs, maps=maps)
    page = _text(client.get("/upload"))
    assert "<b>Set up Claude Code first.</b> " in page
    assert "The claude command wasn't found on this computer. The Claude desktop app" in page
    assert "code.claude.com/docs/en/setup" in page
    assert "claude command" not in _text(client.get("/"))
    client, _, _ = _front(newcomer, local=machine.logs)  # no map is made here: nothing to say
    assert "claude command" not in _text(client.get("/upload"))


def test_two_projects_of_one_name_say_where_each_is(newcomer, tmp_path):
    machine = Machine(tmp_path)
    machine.session(machine.repo("mine/rota", "git@github.com:choir/rota.git"))
    machine.session(machine.repo("theirs/rota", "git@github.com:someone-else/rota.git"))
    machine.session(machine.repo("code/kiln-log"))
    client, _, _ = _front(newcomer, local=machine.logs)

    page = _text(client.get("/upload"))

    assert _rows(page) == ["kiln-log", "rota", "rota"]
    assert "<b>rota</b><small>~/theirs/rota</small>" in page
    assert "<b>rota</b><small>~/mine/rota</small>" in page
    assert "<b>kiln-log</b></span>" in page and "~/code" not in page
    # A project is found by its name, as the list shows it.
    assert _rows(_text(client.get("/upload", params={"q": "theirs"}))) == []
    assert _rows(_text(client.get("/upload", params={"q": "ROTA"}))) == ["rota", "rota"]


def test_without_the_front_the_pages_are_the_studys(newcomer):
    client, _, _ = _front(newcomer, front=False)

    assert "What a run needs" in _text(client.get("/"))
    for address in ("/projects", "/demo", "/outside", "/study", "/results"):
        assert client.get(address).status_code == 404, address
    assert _post(client, "/demo/read", read="x").status_code == 404


# One project


def test_a_projects_page_is_the_one_form_that_makes_its_map(newcomer, machine, claude):
    maps = _maps(newcomer, machine.home.parent)
    client, _, _ = _front(newcomer, local=machine.logs, maps=maps)
    seedbank, _, scratch = machine.logs.groups()
    address = f"/projects/{seedbank.key}"

    page = _text(client.get(address))

    assert "<title>seedbank: Oversight map</title>" in page
    # The second step, and what it does.
    assert (
        "<ol class=steps><li class=done><b>Choose a project</b></li>"
        "<li aria-current=step><b>Analyze</b></li><li><b>Read the map</b></li></ol>" in page
    )
    assert "<h1>Analyze seedbank</h1>" in page
    assert "The analysis reads this project's code and its 3 sessions, then labels" in page
    # Its pages side by side, the map first: the list of its sessions is the other. The
    # page by feature and the code reader are a map's own pages, and it has no map yet.
    assert _tabs(page) == ["Oversight map", "Sessions 3"]
    assert f'<a href="{address}" aria-current=page>Oversight map</a>' in page
    assert f'<a href="{address}/sessions">Sessions <span class=count>3</span></a>' in page
    assert '<a class=up href="/">Projects</a>' in page and _bar(page) == []
    # One form: the model, one of the two picked, and the one button.
    assert f'<form class=analyze id=analyze method=post action="{address}/analyze">' in page
    assert '<label><input type=radio name=model value="haiku" checked> Haiku</label>' in page
    assert '<label><input type=radio name=model value="sonnet"> Sonnet</label>' in page
    assert "<button class='go big'>Analyze</button>" in page
    assert page.count("<button class=") == 2  # that, and the link to what it would read
    # Where the sessions go is said beside it. The rest is folded away: the judge's calls,
    # what it reads and costs, and the way to see what it would read first.
    assert (
        "The analysis runs through Claude Code on this computer, so your session text is sent to"
        " Anthropic under your Claude Code login. Claude Code 9.9.9 is signed in" in page
    )
    folded = page.split("<details class=said><summary>More options and cost</summary>")[1]
    assert (
        "<input type=checkbox name=calls form=analyze> Also label each turn (slower)</label>"
        in folded
    )
    assert "On a Claude plan, this counts against your plan's usage" in folded
    # The second pass uses the plan too: a login billed by the token is told it costs more.
    assert "It takes longer and uses more of your plan.</p>" in folded
    billed = front._also_calls({"calls": True, "most": MOST_FILES, "on_a_plan": False})
    assert "It takes longer and costs more.</p>" in billed and "your plan" not in billed
    assert f'<input type=hidden name=local value="{seedbank.key}">' in folded
    assert "Preview what will be read</button>" in folded
    # Until there is a map, the addresses of its other pages are the same form.
    for tab in ("queue", "reader"):
        other = _text(client.get(f"{address}/{tab}"))
        assert "<button class='go big'>Analyze</button>" in other
        assert f'<a href="{address}" aria-current=page>Oversight map</a>' in other
    # No page for a project that isn't there, or for a page a project doesn't have.
    for key in ("no-such-project", "%2e%2e", "seedbank", seedbank.key.upper(), ".hidden"):
        assert client.get(f"/projects/{key}").status_code == 404, key
    assert client.get(f"{address}/nothing").status_code == 404
    assert _post(client, "/projects/no-such-project/analyze").status_code == 404

    # What ran in no repository has its sessions, and no map: there is no code to lay them over.
    page = _text(client.get("/projects/scratch"))
    assert "<b>Not in a git repository</b>" in page
    assert _tabs(page) == ["Sessions 1"] and "Analyze" not in page
    assert "ran in folders that aren't git repositories" in page and "Write up the week" in page
    assert "<span class=where>~/notes, branch main</span>" in page
    assert _post(client, "/projects/scratch/analyze").status_code == 409

    # Where no map is made, or Claude Code isn't there to ask, the page says so and has no form.
    client, _, _ = _front(newcomer, local=machine.logs)
    page = _text(client.get(address))
    assert "<b>Can't analyze yet.</b> Oversight maps aren't available in this setup." in page
    assert "form class=analyze" not in page
    judge_claude_code.COMMAND = str(Path("/nowhere/claude"))
    client, _, _ = _front(newcomer, local=machine.logs, maps=maps)
    page = _text(client.get(address))
    assert "The claude command wasn't found" in page and "form class=analyze" not in page


def test_a_projects_sessions_come_from_all_its_folders(newcomer, machine):
    client, _, _ = _front(newcomer, local=machine.logs)
    seedbank = machine.logs.groups()[0]
    address = f"/projects/{seedbank.key}"

    page = _text(client.get(f"{address}/sessions"))

    assert "<title>seedbank: Sessions</title>" in page
    assert f'<a href="{address}/sessions" aria-current=page>Sessions' in page
    newest, tree, oldest = page.split("<ul class=logs>")[1].split("</ul>")[0].split("</li>")[:3]
    # The newest first, whichever folder it ran in, with the working tree and the branch.
    assert "<span class=starts>Tidy the seed table</span>" in newest
    assert "<span class=where>branch main</span>" in newest
    assert "<span class=where>working tree seedbank-frost, branch frost-map</span>" in tree
    assert "<span class=starts>Add the frost map and more" in tree
    assert "<span class=starts>Fix the spacing of the bean rows</span>" in oldest
    keys = re.findall(r'name=log value="([^"]+)"', page)
    assert len(keys) == 3 and len({key.split("/")[0] for key in keys}) == 2
    assert f'<button class="link read" name=read value="{keys[2]}"' in oldest
    assert f'formaction="{address}/read">Read</button>' in oldest
    # The judge's calls are asked for from a bar that is there once a session is ticked.
    assert f'<form class=sessions method=post action="{address}/judge">' in page
    bar = page.split("<div class=actbar>")[1].split("</div>")[0]
    assert "<button class=go>Label these sessions</button>" in bar
    assert f"One run takes up to {MOST_FILES} sessions." in bar
    assert "form.sessions:not(:has(.logs input:checked)) .actbar { display: none; }" in page


def test_a_session_is_read_from_its_projects_page_with_no_token_and_no_key(newcomer, machine):
    """What the PI tried on a machine without the study's keys. The session opens: nothing is
    asked of Hugging Face (`_hub_never`) or of Docent."""
    client, _, own = _front(newcomer, local=machine.logs)
    seedbank, kiln, _ = machine.logs.groups()
    address = f"/projects/{seedbank.key}"
    newest, tree, oldest = (found.key for found in machine.logs.sessions(seedbank))

    opened = _post(client, f"{address}/read", read=oldest)

    assert opened.status_code == 303 and opened.headers["location"] == "/sessions/own/1"
    (entry,) = own.entries()
    assert (
        entry.label.startswith("seedbank, as of ") and oldest.split("/")[1][:8] not in entry.label
    )
    folder, file = oldest.split("/")
    assert (entry.detail["project"], entry.detail["log"]) == (folder, file)
    assert entry.detail["local"] == seedbank.key
    assert not entry.may_send  # kept on this machine: reading sends it nowhere
    read = _text(client.get("/sessions/own/1"))
    assert "<h1>Uploaded session 1</h1>" in read and "This session is from seedbank." in read
    assert f'<a href="{address}/sessions">Back to sessions</a>' in read
    assert "Fix the spacing of the bean rows" in read
    # The session's page is one of its project's: the map is a step away.
    assert _tabs(read) == ["Oversight map", "Sessions 3"]
    assert f'<a href="{address}">Oversight map</a>' in read
    assert f'<a href="{address}/sessions" aria-current=page>Sessions' in read
    # Its project's page now leads to the copy that was made, and opening it again makes no
    # other.
    page = _text(client.get(f"{address}/sessions"))
    assert '<a class=read href="/sessions/own/1">Read</a>' in page
    assert f'name=read value="{tree}"' in page
    again = _post(client, f"{address}/read", read=oldest)
    assert again.headers["location"] == "/sessions/own/1" and len(own.entries()) == 1

    # A session that has gone on since is opened as it is now: another copy.
    path = machine.root / oldest
    path.write_text(path.read_text().replace("bean rows", "bean rows, and the peas"))
    assert f'name=read value="{oldest}"' in _text(client.get(f"{address}/sessions"))
    newer = _post(client, f"{address}/read", read=oldest)
    assert newer.headers["location"] == "/sessions/own/2" and len(own.entries()) == 2

    # Only a session of this project, by the key its page gave, and with the page's token.
    other = machine.logs.sessions(kiln)[0].key
    for key in (other, f"{folder}/../x.jsonl", "", f"{folder}/notes.jsonl"):
        refused = _post(client, f"{address}/read", read=key)
        assert refused.status_code == 409 and "The session wasn't opened. " in _text(refused)
    stale = client.post(f"{address}/read", data={"read": newest})
    assert stale.status_code == 403 and len(own.entries()) == 2
    # One that can't be read on is said, on the list of the project's sessions.
    (machine.root / newest).write_bytes(b'{"not": "a log"}\n')
    refused = _post(client, f"{address}/read", read=newest)
    assert refused.status_code == 409 and "<title>seedbank: Sessions</title>" in _text(refused)
    assert "That session can't be opened." in _text(refused)
    assert "It isn't a Claude Code session file (.jsonl)." in _text(refused)


def test_ticked_sessions_go_to_a_judge_through_claude_code(newcomer, machine, claude):
    client, jobs, own = _front(newcomer, local=machine.logs)
    seedbank = machine.logs.groups()[0]
    address = f"/projects/{seedbank.key}"
    newest, tree, oldest = (found.key for found in machine.logs.sessions(seedbank))

    asked = _post(client, f"{address}/judge", log=[tree, oldest], first="1")

    # Whoever asks to see first: they are brought in, and the next page says what a run on
    # them would send and cost.
    assert asked.status_code == 303 and asked.headers["location"] == COST.format("own=1&own=2")
    assert [entry.name for entry in own.entries()] == ["Uploaded session 1", "Uploaded session 2"]
    page = _text(client.get(asked.headers["location"]))
    assert (
        "The judge claude-code-haiku-5.5 would read uploaded sessions 1, 2: all ten readings."
        " A reading is one question put to the judge about a session" in page
    )
    assert "and nothing goes to Docent." in page and "Docent collection" not in page
    assert "<b>Asked through Claude Code.</b>" in page and "name=mine" in page
    assert not claude.asked  # nothing is sent by any of this

    # The list's own button sends them with one press, to the judge that asks the model picked.
    page = _text(client.get(f"{address}/sessions"))
    assert '<label><input type=radio name=model value="haiku" checked> Haiku</label>' in page
    assert "<button class=link name=first value=1>Preview data and cost</button>" in page
    assert (
        "Labeling runs through Claude Code on this computer, so your session text is sent to"
        " Anthropic under your Claude Code login. Claude Code 9.9.9 is signed in" in page
    )
    assert "The analysis runs through" not in page  # this page labels: it analyzes nothing
    sent = _post(client, f"{address}/judge", log=[tree, oldest], model="sonnet")
    assert sent.status_code == 303 and sent.headers["location"].startswith("/runs/"), _text(sent)
    jobs.of(sent.headers["location"].rsplit("/", 1)[1]).thread.join(timeout=60)
    (run,) = list_runs(newcomer.data_dir / "judge-runs")
    assert run.about["via"] == "claude-code" and run.about["collection_id"] is None
    assert run.about["candidate"] == "claude-code-sonnet-5.5" and len(own.entries()) == 2
    # The list of the project's sessions has the run, and each session it read leads to it.
    page = _text(client.get(f"{address}/sessions"))
    assert "<h2 id=runs>Turn labeling runs</h2>" in page
    assert page.count(f'<a class=called href="/runs/{run.name}"') == 2
    assert "Uploaded sessions 1, 2" in page
    # And the judge's own pages are pages of the project: its map is a step away from them.
    for judged in (f"/runs/{run.name}", f"/runs/{run.name}/sessions/1"):
        page = _text(client.get(judged))
        assert _tabs(page) == ["Oversight map", "Sessions 3"], judged
        assert f'<a href="{address}">Oversight map</a>' in page
        assert '<a class=up href="/">Projects</a>' in page
    said = _text(client.get(f"/runs/{run.name}"))
    assert "The judge's calls on 2 sessions of seedbank: what the person did at each turn" in said
    results = _text(client.get("/results"))
    assert f'href="/runs/{run.name}"' in results and "<h1>Results</h1>" in results
    # A run that also read a session of another project is no one project's page.
    assert _upload(client, LOG).json()["what"] == "was uploaded."
    assert own.entries()[-1].name == "Uploaded session 3"
    mixed = _post(
        client,
        "/runs",
        judge="claude-code-haiku-5.5/v0",
        own=["1", "3"],
        episodes="own",
        collection="",
        mine="on",
    )
    assert mixed.status_code == 303, _text(mixed)
    jobs.of(mixed.headers["location"].rsplit("/", 1)[1]).thread.join(timeout=60)
    page = _text(client.get(mixed.headers["location"]))
    assert "<div class=projbar>" not in page and "<h2>Progress</h2>" in page
    assert "<h2 id=score>Score against the raters</h2>" in page

    # Nothing ticked, or more than a page takes at a time: said on the list of sessions.
    none = _post(client, f"{address}/judge")
    assert none.status_code == 409 and "Select at least one session" in _text(none)
    folder = oldest.split("/")[0]
    many = [f"{folder}/{n:08x}-aaaa-4bbb-8ccc-000000000000.jsonl" for n in range(MOST_FILES + 1)]
    over = _post(client, f"{address}/judge", log=many)
    assert over.status_code == 409 and f"Select up to {MOST_FILES} sessions at a time" in _text(
        over
    )
    # One of the ticked that can't be read is named, and the rest can go on.
    (machine.root / newest).write_bytes(b'{"not": "a log"}\n')
    mixed = _post(client, f"{address}/judge", log=[tree, newest])
    page = _text(mixed)
    assert mixed.status_code == 200 and "1 of the 2 selected sessions can be labeled." in page
    assert "It isn't a Claude Code session file (.jsonl)." in page
    assert f'<a class=go href="{COST.format("own=1")}">Continue with the rest</a>' in page


def test_without_claude_code_the_ticked_sessions_go_to_the_form(newcomer, machine):
    client, _, _ = _front(newcomer, local=machine.logs, claude_code=False)
    seedbank = machine.logs.groups()[0]
    key = machine.logs.sessions(seedbank)[0].key
    asked = _post(client, f"/projects/{seedbank.key}/judge", log=key)
    assert asked.status_code == 303 and asked.headers["location"] == "/new?from=list&own=1"
    assert 'href="/projects">Add a session</a>' in _text(client.get("/new"))
    # Without it the judge's calls can't be asked for along with a map, and no box offers them.
    assert "name=calls" not in _text(client.get(f"/projects/{seedbank.key}"))


# Uploading sessions


def test_an_uploaded_session_goes_to_the_project_it_ran_in(newcomer, machine, claude):
    maps = _maps(newcomer, machine.home.parent)
    client, _, own = _front(newcomer, local=machine.logs, maps=maps)
    seedbank, kiln, _ = machine.logs.groups()
    ids = [f"{n}eeeeeee-aaaa-4bbb-8ccc-00000000000{n}" for n in range(1, 4)]

    # A session of a project this machine doesn't have. It is converted, as every session
    # brought in is, kept among the uploads, and is a project of its own from then on.
    away = _log_of("/Users/ana/work/harbor-buoy", "Moor the buoy", ids[0])
    said = _upload(client, away, name="a session.jsonl")

    assert said.status_code == 200, said.text
    buoy = next(group for group in machine.logs.groups() if group.uploaded)
    address = f"/projects/{buoy.key}"
    assert said.json() == {
        "what": "was uploaded.",
        "added": True,
        "project": {"name": "harbor-buoy", "address": address},
    }
    (entry,) = own.entries()
    assert (entry.label, entry.may_send) == ("a session.jsonl", False)
    assert (entry.detail["project"], entry.detail["log"]) == (buoy.folders[0], f"{ids[0]}.jsonl")
    assert (machine.uploads / buoy.folders[0] / f"{ids[0]}.jsonl").read_bytes() == away
    assert not claude.asked  # nothing went to a model
    # The first step has it among the projects to choose, marked as uploaded, and so does
    # the first page: someone brought it this far.
    choose = _text(client.get("/upload"))
    assert sorted(_rows(choose)) == ["harbor-buoy", "kiln-log", "seedbank"]
    assert "<b>harbor-buoy</b><span class=tag>Uploaded</span></span>" in choose
    assert f'href="{address}" aria-label="Choose harbor-buoy">Choose</a>' in choose
    home = _text(client.get("/"))
    assert _rows(home) == ["harbor-buoy"] and "<h2 class=shelf-title>Your projects</h2>" in home
    # What was uploaded isn't counted as found on this machine.
    assert "Found 5 Claude Code sessions on this computer." in home
    assert f'href="{address}"><span class=name><b>harbor-buoy</b><span class=tag>Uploaded' in home

    # Its page asks for the one thing a map of it lacks: where its code is. The page it is
    # sent to after the upload says what was uploaded.
    page = _text(client.get(f"{address}?up=1"))
    assert "<title>harbor-buoy: Oversight map</title>" in page
    assert "<b>harbor-buoy</b><span class=tag>Uploaded</span>" in page
    assert _tabs(page) == ["Oversight map", "Sessions 1"]
    assert "<h1>Where is harbor-buoy's code?</h1>" in page and "Uploaded 1 session." in page
    assert "<li aria-current=step><b>Analyze</b></li>" in page
    # It may be one of the projects this machine has: each is a press. Or a folder is typed.
    known = page.split("<form class=known method=post")[1].split("</form>")[0]
    assert "<b>Is it one of these projects?</b>" in known
    assert re.findall(r"<button class=plain name=project value=\"([^\"]+)\">([^<]+)<", known) == [
        (seedbank.key, "seedbank"),
        (kiln.key, "kiln-log"),
    ]
    assert f'<form class=place method=post action="{address}/code">' in page
    assert "Or enter the path to its git repository on this computer</label>" in page
    assert "<button class=go>Use this folder</button>" in page and "form class=analyze" not in page
    refused = _post(client, f"{address}/analyze", model="haiku")
    assert refused.status_code == 409 and "code isn't on this computer" in _text(refused)
    # Without it each session can be read, from the copy made when it was uploaded, and given
    # to a judge: its pages are the project's.
    sessions = _text(client.get(f"{address}/sessions"))
    assert "<span class=starts>Moor the buoy</span>" in sessions
    assert '<a class=read href="/sessions/own/1">Read</a>' in sessions
    key = re.findall(r'name=log value="([^"]+)"', sessions)[0]
    assert key == f"{buoy.folders[0]}/{ids[0]}.jsonl"
    opened = _post(client, f"{address}/read", read=key)
    assert opened.headers["location"] == "/sessions/own/1" and len(own.entries()) == 1
    read = _text(client.get("/sessions/own/1"))
    assert (
        _tabs(read) == ["Oversight map", "Sessions 1"]
        and "This session is from harbor-buoy." in read
    )
    assert f'<a href="{address}/sessions">Back to sessions</a>' in read
    asked = _post(client, f"{address}/judge", log=key, first="1")
    assert asked.headers["location"] == COST.format("own=1")

    # Where its code is. Said wrong, the page says why and keeps what was typed.
    for typed, why in (
        ("~/notes", "~/notes isn't in a git repository."),
        ("code/kiln-log", "Enter the folder's full path, starting with / or ~."),
        ("~/nowhere", "~/nowhere isn't a folder on this computer."),
        ("", "Choose a project or enter a folder."),
    ):
        wrong = _post(client, f"{address}/code", folder=typed)
        assert wrong.status_code == 409 and why in _text(wrong), typed
        assert 'placeholder="~/code/harbor-buoy"' in _text(wrong)
        assert f'value="{typed}"><button class=go>Use this folder' in _text(wrong)
    assert client.post(f"{address}/code", data={"folder": "~/code/kiln-log"}).status_code == 403
    for key in (buoy.key, "scratch", "no-such-project"):  # only a project with its code here
        wrong = _post(client, f"{address}/code", project=key)
        assert wrong.status_code == 409, key
        assert "That project has no code on this computer." in _text(wrong)
    # Said right, its sessions are that repository's, and its page is where the next one is:
    # by a press on the project it is, or by its folder.
    picked = _post(client, f"{address}/code", project=kiln.key)
    assert picked.status_code == 303 and picked.headers["location"] == f"/projects/{kiln.key}"
    assert _post(client, f"/projects/{kiln.key}/uncode").headers["location"] == address
    right = _post(client, f"{address}/code", folder="~/code/kiln-log")
    assert right.status_code == 303 and right.headers["location"] == f"/projects/{kiln.key}"
    assert client.get(address).status_code == 404
    page = _text(client.get(f"/projects/{kiln.key}"))
    assert _tabs(page) == ["Oversight map", "Sessions 2"]
    assert "<button class='go big'>Analyze</button>" in page
    sessions = _text(client.get(f"/projects/{kiln.key}/sessions"))
    assert "<span class=where>uploaded, branch main</span>" in sessions
    assert "Includes 1 uploaded session that you linked to this project." in sessions
    assert "<button class=link>Unlink it</button>" in sessions
    assert f'<form class=inline method=post action="/projects/{kiln.key}/uncode">' in sessions
    # It is still an uploaded one: not one of the sessions found on this machine.
    assert "Found 5 Claude Code sessions on this computer." in _text(client.get("/"))
    # The session's own page goes with it.
    assert f'<a href="/projects/{kiln.key}/sessions">Back to sessions</a>' in _text(
        client.get("/sessions/own/1")
    )
    # Taken out, they are a project of their own again. A project nobody put any in has
    # none to take out, and one that has its code isn't asked where it is.
    back = _post(client, f"/projects/{kiln.key}/uncode")
    assert back.status_code == 303 and back.headers["location"] == address
    assert client.get(address).status_code == 200
    none = _post(client, f"/projects/{seedbank.key}/uncode")
    assert none.status_code == 409 and "This project has no linked sessions." in _text(none)
    has = _post(client, f"/projects/{seedbank.key}/code", folder="~/code/kiln-log")
    assert has.status_code == 409 and "code is already on this computer" in _text(has)

    # A session one of this machine's projects has already is left where it is.
    newest = machine.logs.sessions(seedbank)[0]
    said = _upload(client, (machine.root / newest.key).read_bytes(), name=newest.file).json()
    assert said == {
        "what": "is already in seedbank.",
        "added": False,
        "project": {"name": "seedbank", "address": f"/projects/{seedbank.key}"},
    }
    assert len(own.entries()) == 1 and len(list(machine.uploads.rglob("*.jsonl"))) == 1
    # One that ran somewhere else, in a folder named for a project that is here, joins it.
    said = _upload(client, _log_of("/Users/ana/src/seedbank", "Sow the peas", ids[1])).json()
    assert (said["what"], said["project"]["address"]) == (
        "was uploaded.",
        f"/projects/{seedbank.key}",
    )
    page = _text(client.get(f"/projects/{seedbank.key}/sessions?up=1"))
    assert _tabs(page) == ["Oversight map", "Sessions 4"] and "Uploaded 1 session." not in page
    assert "<span class=starts>Sow the peas</span>" in page
    assert "<span class=where>uploaded, branch main</span>" in page
    assert "here because this was said" not in page  # nobody said: its name did
    assert "Uploaded 1 session." in _text(client.get(f"/projects/{seedbank.key}?up=1"))

    # What isn't a Claude Code log, or is a session of the study's, is left out, and nothing
    # of it is kept. Nor is anything taken without the page's token.
    kept = sorted(path.name for path in machine.uploads.rglob("*") if path.is_file())
    notes = _upload(client, b"Just some notes.\n", name="notes.txt")
    assert notes.status_code == 200 and notes.json() == {
        "what": "wasn't uploaded. It isn't a Claude Code session file (.jsonl).",
        "added": False,
    }
    studys = _upload(client, _log_of("/Users/ana/x", "A study session", IDS[0])).json()
    assert studys == {
        "what": "wasn't uploaded. It's one of the study's sessions, which a rater may still need"
        " to label.",
        "added": False,
    }
    stale = client.post("/sessions/upload", params={"name": "x.jsonl"}, content=away)
    assert stale.status_code == 403
    assert sorted(path.name for path in machine.uploads.rglob("*") if path.is_file()) == kept
    assert len(own.entries()) == 2 and not claude.asked

    # What was uploaded can be removed from the pages again: the copy kept, and its
    # conversion. It takes a tick, and it is a project's uploaded sessions that go: the
    # machine's own are where they were.
    page = _text(client.get(f"/projects/{seedbank.key}/sessions"))
    folded = page.split("<details class=said><summary>Remove uploaded sessions</summary>")[1]
    assert f'<form method=post action="/projects/{seedbank.key}/forget">' in folded
    assert "Permanently remove the 1 uploaded session from this app" in folded
    unsure = _post(client, f"/projects/{seedbank.key}/forget")
    assert unsure.status_code == 409 and "Nothing was removed. Check the box" in _text(unsure)
    assert client.post(f"/projects/{seedbank.key}/forget", data={"sure": "on"}).status_code == 403
    removed = _post(client, f"/projects/{seedbank.key}/forget", sure="on")
    assert removed.status_code == 303
    assert removed.headers["location"] == f"/projects/{seedbank.key}/sessions"
    page = _text(client.get(f"/projects/{seedbank.key}/sessions"))
    assert _tabs(page) == ["Oversight map", "Sessions 3"] and "Sow the peas" not in page
    assert "Remove uploaded sessions" not in page
    assert [entry.name for entry in own.entries()] == ["Uploaded session 1"]
    none = _post(client, f"/projects/{kiln.key}/forget", sure="on")
    assert none.status_code == 409 and "This project has no uploaded sessions." in _text(none)
    # A project that was uploaded sessions alone is gone with them.
    page = _text(client.get(f"{address}/sessions"))
    assert "Permanently remove this uploaded session from this app" in page
    removed = _post(client, f"{address}/forget", sure="on")
    assert removed.status_code == 303 and removed.headers["location"] == "/"
    assert client.get(address).status_code == 404 and not own.entries()
    assert not list(machine.uploads.rglob("*.jsonl"))
    assert sorted(_rows(_text(client.get("/upload")))) == ["kiln-log", "seedbank"]
    assert _rows(_text(client.get("/"))) == []
    assert len(list(machine.root.rglob("*.jsonl"))) == 5  # the machine's own, untouched


def test_why_a_file_wasnt_uploaded_is_a_sentence():
    """The list of sessions words why it left a log out as the end of a line ("left out, not
    a Claude Code log"). The upload page says it after the file's name, so each reason has a
    sentence of its own, and one that has none yet is still said as one."""
    reasons = (NOT_A_LOG, TOO_LARGE, FAILED, NO_ID, TOO_MANY_IDS, IN_THE_STUDY)
    assert set(reasons) < set(WHY_NOT)
    for reason, sentence in WHY_NOT.items():
        assert why_not(f"left out, {reason}") == why_not(reason) == sentence
        assert sentence[0].isupper() and sentence.endswith(".") and ": " not in sentence
    assert why_not(f"left out, {NOT_A_LOG}") == "It isn't a Claude Code session file (.jsonl)."
    assert why_not("left out, something new.") == "Something new."
    assert why_not("left out, that session's file no longer exists") == (
        "That session's file no longer exists."
    )


# The sessions brought in, and outside data


def test_the_sessions_brought_in_have_a_page_of_their_own(newcomer, claude):
    client, _, own = _front(newcomer)
    assert _upload(client, LOG).json()["what"] == "Uploaded session 1 (kept on this machine)"

    page = _text(client.get("/sessions"))

    # The list and one button. Nothing is headed "On the list", and no file is chosen here:
    # uploading is the first page's.
    assert "<h1>Sessions brought in</h1>" in page and "On the list" not in page
    assert "Uploaded session 1</label>" in page and "<input type=file" not in page
    assert '<a href="/">upload them on the first page</a>' in page
    heads = re.findall(r"<th[^>]*>([^<]*)</th>", page)
    assert heads == ["Session", "From", "Started", "Messages", "Brought in", ""]
    assert page.count("<button class=go") == 1
    assert "<button class=go name=do value=run>Give the ticked ones to a judge</button>" in page
    # What only a judge reached through Docent needs is folded away, with removing.
    folded = page.split(
        "<details class=said><summary>Remove sessions, and what a judge reached through"
        " Docent needs</summary>"
    )[1].split("</details>")[0]
    assert "name=do value=remove>" in folded and "name=do value=allow>" in folded
    assert "None is marked as one that may be sent to Docent." in folded
    assert "Find a session on this machine" not in page and "SWE-chat" not in page
    assert _bar(page) == []
    # The list's button goes to what a run through Claude Code would send and cost.
    run = _post(client, "/sessions/own", do="run", own="1")
    assert run.status_code == 303 and run.headers["location"] == COST.format("own=1")
    read = _text(client.get("/sessions/own/1"))
    assert '<a href="/sessions">Back to the sessions brought in</a>' in read
    # The rest of the list's buttons do what they did.
    kept = _post(client, "/sessions/own", do="remove", own="1", sure="on")
    assert "Uploaded session 1 was removed from this machine." in _text(kept)
    assert "<h1>Sessions brought in</h1>" in _text(kept) and not own.entries()


def test_outside_data_says_what_each_source_needs(newcomer):
    client, _, _ = _front(newcomer, github=None)

    page = _text(client.get("/outside"))

    assert "<h1>Public datasets</h1>" in page and "none of it is needed for your own work" in page
    assert "<h2 id=release>SWE-chat</h2>" in page
    assert "No release is named to take them from" in page
    assert "<h2 id=github>Sessions Entire.io saved in a public GitHub repo</h2>" in page
    assert "Repos aren't asked from these pages" in page and "Look at the repo" not in page
    assert "<h2 id=docent>Docent datasets</h2>" in page
    assert "Loading one into these pages isn't built yet." in page

    # With a release named and no token, the page says what adding takes and offers no form.
    client, _, _ = _front(newcomer, new_release="f" * 40, github=_hub(Path("/nowhere")))
    page = _text(client.get("/outside"))
    assert "There is none here yet, so nothing can be added until there is." in page
    assert "Draw at random" not in page and "<h3>On the list</h3>" in page
    assert "no account and no token is" in page and "Look at the repo</button>" in page
    assert 'action="/sessions/github#github"' in page


@needs_git
def test_a_repos_sessions_are_pulled_from_the_page_of_outside_data(newcomer, served, claude):
    client, _, own = _front(newcomer, github=_hub(served))

    looked = _post(client, "/sessions/github", repo="a-dev/exporter")
    page = _text(looked)
    assert "<h1>Public datasets</h1>" in page and "<b>a-dev/exporter</b>" in page
    assert 'action="/sessions/github/pull#github"' in page
    pulled = _post(client, "/sessions/github/pull", repo="a-dev/exporter", count="1")
    page = _text(pulled)

    # A machine with no token and no release pulls all the same: the queue is what is
    # checked. What came is offered to a judge, and is on the list.
    assert pulled.status_code == 200 and "<h1>Public datasets</h1>" in page
    assert "<b>Pulled from a-dev/exporter.</b>" in page
    assert [entry.name for entry in own.entries()] == ["GitHub session 1", "GitHub session 2"]
    assert f'<a class=go href="{COST.format("own=1&own=2")}">Start a run on these</a>' in page
    assert '2 sessions pulled so far: <a href="/sessions#list">see them on the list</a>' in page
    # What it says of them names no list below: the list is a page of its own here.
    assert "Docent is sent nothing." in page and "on the list below" not in page
    assert "GitHub session 1</label>" in _text(client.get("/sessions"))
    refused = _post(client, "/sessions/github", repo="not a repo")
    assert refused.status_code == 409 and "<h1>Public datasets</h1>" in _text(refused)


# SWE-chat by project


def _release(settings, **more):
    """The pages with the made-up release, on a machine that has a Hugging Face token."""
    with_token = replace(settings, hf_token="a-hub-token")
    convert = _converter()
    pool = _pool(with_token, convert, projects=lambda settings: TOLD)
    client, _, _ = _front(with_token, pool=pool, **more)
    return client, pool, convert


def test_a_releases_projects_are_listed_and_one_shows_all_its_sessions(newcomer, claude):
    client, pool, convert = _release(newcomer)

    outside = _text(client.get("/outside"))
    listed = client.get("/outside/swe-chat")
    page = _text(listed)

    assert '<a class=go href="/outside/swe-chat">Browse it by project</a>' in outside
    assert listed.status_code == 200 and "<h1>SWE-chat by project</h1>" in page
    assert "2 projects here, with 5 sessions that can be taken. 4 of those are labelled" in page
    # The one with the most sessions first. A project with nothing to take isn't listed:
    # its one session is the study's.
    assert page.index(SEEDBANK) < page.index(KILN) and ROTA not in page
    seedbank = f'<a href="/outside/swe-chat/1">{SEEDBANK}</a></td>'
    assert f"{seedbank}<td class=num>3</td><td class=num>2</td>" in page  # one is Codex's
    assert f'<a href="/outside/swe-chat/3">{KILN}</a></td><td class=num>2</td>' in page
    assert "<td>Sep 2026</td>" in page and "the study names no repository" in page
    assert _no_id(page) and _bar(page) == []
    narrowed = _text(client.get("/outside/swe-chat?q=kiln log"))
    assert KILN in narrowed and SEEDBANK not in narrowed
    assert "No project of the release goes by that name." in _text(
        client.get("/outside/swe-chat?q=nothing-like-it")
    )

    # A project's page: every session that can be taken, the newest first, by the day it
    # started and never by its ID. The study's sessions aren't offered, and it says so.
    page = _text(client.get("/outside/swe-chat/1"))
    assert f"<h1>{SEEDBANK}</h1>" in page and "<title>a-dev/seedbank" in page
    assert "3 sessions of SWE-chat release abababab, started Sep 2026, 2 of them labelled" in page
    assert "2 more are in the study's release, where a rater may be asked to label them" in page
    days = [page.index(day) for day in ("Sep 16, 2026", "Sep 15, 2026", "Sep 14, 2026")]
    assert days == sorted(days) and "Feb 1, 2026" not in page and "Sep 17, 2026" not in page
    assert '<input type=checkbox name=session value="5"> Sep 16, 2026</label>' in page
    assert "<td>Codex</td><td class=num>3</td>" in page
    assert 'name=read value="3" formaction="/outside/swe-chat/1/read">Read</button>' in page
    assert f"Up to {MOST_TAKEN} at a time." in page and _no_id(page)
    # A session with no day is listed all the same, and one that is a study session's twin
    # is held back with the study's.
    page = _text(client.get("/outside/swe-chat/3"))
    assert "2 sessions of SWE-chat release abababab" in page and "1 more is in the study" in page
    assert '<input type=checkbox name=session value="1"> unknown</label>' in page
    assert client.get("/outside/swe-chat/99").status_code == 404
    assert client.get("/outside/swe-chat/0").status_code == 404
    # Looking converts nothing and lists nothing.
    assert convert.asked == [] and pool.entries() == []

    # Without a token the release can't be asked: the page says what it takes, and the page
    # of outside data doesn't send anyone there.
    client, _, _ = _front(newcomer, pool=_pool(newcomer, projects=lambda settings: TOLD))
    refused = client.get("/outside/swe-chat")
    assert refused.status_code == 409 and "add a line HF_TOKEN=... to your .env" in _text(refused)
    assert client.get("/outside/swe-chat/1").status_code == 409
    assert "Browse it by project" not in _text(client.get("/outside"))
    # And the study's own pages, as an app that hosts them has them, don't have these.
    client, _, _ = _front(newcomer, front=False, pool=_pool(newcomer))
    assert client.get("/outside/swe-chat").status_code == 404


def test_a_releases_session_is_read_and_ticked_ones_go_to_a_judge(newcomer, claude):
    client, pool, convert = _release(newcomer)
    to_cost = COST.format("new=1&new=2")

    read = _post(client, "/outside/swe-chat/1/read", read="3")

    # Reading one downloads and converts that one, and it is on the list from then on.
    assert read.status_code == 303 and read.headers["location"] == "/sessions/new/1"
    assert [asked[0] for asked in convert.asked] == [["new-a"]]
    assert [(e.number, e.session_id, e.how, e.project) for e in pool.entries()] == [
        (1, "new-a", PROJECT, 1)
    ]
    page = _text(client.get("/sessions/new/1"))
    assert "<h1>New session 1</h1>" in page and _no_id(page)
    assert '<a href="/outside/swe-chat/1#sessions">Back to the project</a>' in page
    page = _text(client.get("/outside/swe-chat/1"))
    assert "Sep 14, 2026 <span class=tag>New session 1</span></label>" in page
    assert '<a href="/sessions/new/1">Read</a>' in page and 'name=read value="3"' not in page
    assert (
        f"{SEEDBANK}</a></td><td class=num>3</td><td class=num>2</td><td class=num>1</td>"
        in _text(client.get("/outside/swe-chat"))
    )
    assert "From its project, " in _text(client.get("/outside"))

    # Ticked sessions: the one on the list keeps its number, the others are converted, and
    # one that can't be is said by its day with why. The rest can go on.
    some = _post(client, "/outside/swe-chat/1/judge", session=["3", "4", "5"])
    page = _text(some)
    assert some.status_code == 200 and f"<h1>{SEEDBANK}</h1>" in page
    assert "<b>2 of the 3 ticked sessions can be given to a judge.</b>" in page
    assert f"<li>The session of Sep 16, 2026: {NOT_CONVERTED}.</li>" in page
    assert f'<a class=go href="{to_cost}">Go on with the rest</a>' in page.replace("&amp;", "&")
    assert [asked[0] for asked in convert.asked] == [["new-a"], ["new-b", "new-codex"]]
    assert [e.session_id for e in pool.entries()] == ["new-a", "new-b"] and _no_id(page)
    # With nothing left out it goes straight to the page that says what a run would send:
    # on a machine with no Docent key, a run by the judge reached through Claude Code.
    sent = _post(client, "/outside/swe-chat/1/judge", session=["4", "3"])
    assert sent.status_code == 303 and sent.headers["location"] == COST.format("new=2&new=1")
    cost = _text(client.get(to_cost))
    assert "The judge claude-code-haiku-5.5 would read new sessions 1, 2: all ten readings." in cost
    assert "nothing goes to Docent." in cost and len(convert.asked) == 2

    # What can't be taken, and what isn't asked right.
    none = _post(client, "/outside/swe-chat/3/judge", session=["1"])
    assert none.status_code == 409 and "None of the ticked sessions can be given" in _text(none)
    assert "The session of unknown: outside the study population" in _text(none)
    held = _post(client, "/outside/swe-chat/1/read", read="1")  # a session of the study's
    assert held.status_code == 409 and "That session can't be read here: in the study" in _text(
        held
    )
    for fields, why in (
        ({}, "tick at least one session"),
        ({"session": [str(n) for n in range(1, MOST_TAKEN + 2)]}, f"at most {MOST_TAKEN} sessions"),
        ({"session": ["77"]}, "that isn't one of this project's sessions"),
        ({"session": ["3; drop"]}, "that isn't one of this project's sessions"),
    ):
        refused = _post(client, "/outside/swe-chat/1/judge", **fields)
        assert refused.status_code == 409 and f"Nothing was given to a judge: {why}" in _text(
            refused
        )
    assert _post(client, "/outside/swe-chat/99/judge", session=["1"]).status_code == 404
    assert client.post("/outside/swe-chat/1/read", data={"read": "4"}).status_code == 403
    assert [e.session_id for e in pool.entries()] == ["new-a", "new-b"]

    # Where there is a Docent key the judge is picked on the form for a run.
    client, pool, _ = _release(replace(newcomer, docent_api_key=KEY))
    sent = _post(client, "/outside/swe-chat/1/judge", session=["3"])
    assert sent.headers["location"] == "/new?from=list&new=1"


def test_a_releases_projects_are_numbered_the_same_whatever_is_taken(
    newcomer, tmp_path, monkeypatch
):
    with_token = replace(newcomer, hf_token="a-hub-token")
    pool = _pool(with_token, projects=lambda settings: TOLD)

    before = [(p.number, p.name, p.sessions, p.labelled, p.listed) for p in pool.projects()]
    taken = pool.take(3, [3, 1, 3])
    after = [(p.number, p.name, p.sessions, p.labelled, p.listed) for p in pool.projects()]

    assert before == [(1, SEEDBANK, 3, 2, 0), (3, KILN, 2, 2, 0)]
    assert after == [(1, SEEDBANK, 3, 2, 0), (3, KILN, 2, 2, 1)]
    assert pool_module.CLAUDE_CODE_LABEL == swe_chat.CLAUDE_CODE_LABEL
    assert taken.numbers == [1] and [where for where, _ in taken.left] == [1]
    about, rows, held = pool.project(3)
    assert (about.name, held) == (KILN, 1)
    assert [(row.place, row.number) for row in rows] == [(3, 1), (1, None)]
    with pytest.raises(NoSuchProject):
        pool.project(4)
    with pytest.raises(PoolError, match="tick at least one session"):
        pool.take(1, [])

    # What the release's own table tells: its repository, when a session started, the
    # label and the prompts. A table that names no repository tells of no project.
    table = pd.DataFrame(
        {
            "session_id": ["new-a", "new-b", "new-c"],
            "repo_id": [SEEDBANK, None, f" {KILN} "],
            # One finer than a microsecond, as the release's are.
            "created_at": pd.to_datetime(
                ["2026-09-14T10:00:00.000000123Z", None, "2026-09-01T08:30:00.000000000Z"]
            ),
            "agent": ["Claude Code", "Codex", None],
            "prompt_count": [7, 2, 5],
        }
    )
    table.to_parquet(tmp_path / "sessions.parquet", index=False)
    monkeypatch.setattr(swe_chat, "fetch_sessions_parquet", lambda s: tmp_path / "sessions.parquet")
    told = release_projects_of(with_token)
    assert [(t.session_id, t.project, t.agent, t.prompts) for t in told] == [
        ("new-a", SEEDBANK, "Claude Code", 7),
        ("new-c", KILN, "", 5),
    ]
    assert told[0].started == datetime(2026, 9, 14, 10, tzinfo=UTC)
    table.drop(columns=["repo_id"]).to_parquet(tmp_path / "sessions.parquet", index=False)
    assert release_projects_of(with_token) == []


# The demo: the sample project the pages come with


def _git(folder: Path, *args: str) -> str:
    command = ["git", "-C", str(folder), "-c", "user.name=T", "-c", "user.email=t@example.com"]
    return subprocess.run([*command, *args], capture_output=True, text=True, check=True).stdout


def _statements(data_js: bytes) -> dict[str, dict]:
    """What a map's data.js sets, by name: window.PROJECT and window.META."""
    found, text, decoder = {}, data_js.decode("utf-8"), json.JSONDecoder()
    while text.strip():
        name, _, rest = text.partition("=")
        value, end = decoder.raw_decode(rest.lstrip())
        found[name.strip().removeprefix("window.")] = value
        text = rest.lstrip()[end:].lstrip().removeprefix(";")
    return found


def _bones(data_js: bytes) -> dict:
    """What a map of the sample holds whoever answers its questions: the project and its
    snapshot, every file with its code, the sessions, the words of the human turns it
    shows, the prototype's own table of levels, and how the whole is laid out."""
    found = _statements(data_js)
    project, meta = found["PROJECT"], found["META"]
    return {
        "laid out": (sorted(project), sorted({key for file in project["files"] for key in file})),
        "project": (project["name"], project["snapshot"]),
        "paths": sorted(
            [f["path"] for f in project["files"]] + [o["path"] for o in project["others"]]
        ),
        "code": {file["path"]: file["src"] for file in project["files"]},
        "sessions": [(s["key"], s["prefix"], s["dates"]) for s in project["sessions"]],
        "levels": meta,
        "turns": {(turn["s"], turn["n"]): turn["text"] for turn in project["turns"]},
    }


def _same_bones(shipped: bytes, by_rule: bytes) -> bool:
    """Whether a map a model answered in is a map of the sample as the rule's is: all that
    doesn't hang on the answers is the same. Which turns a map shows hangs on them, so a
    turn is compared where both show it."""
    ours, theirs = _bones(shipped), _bones(by_rule)
    shown, known = ours.pop("turns"), theirs.pop("turns")
    return ours == theirs and all(known.get(at, text) == text for at, text in shown.items())


def _rule(tmp_path, monkeypatch) -> Path:
    """The rule that answers for the sample's map, as the `claude` command of a made-up
    machine: the folder it is in."""
    folder = tmp_path / "rule"
    command = _command(folder, "claude", RULE.read_text(encoding="utf-8"))
    monkeypatch.setattr(judge_claude_code, "COMMAND", str(command))
    return folder


def _maps(settings, tmp_path, commands: Path | None = None, **more) -> Maps:
    """The maps of the made-up machine, with the prototype's own file."""
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    path = os.environ["PATH"] if commands is None else f"{commands}{os.pathsep}{os.environ['PATH']}"
    environ = {
        "PATH": path,
        "HOME": str(home),
        "CA_DATA_DIR": str(settings.data_dir),
        "PYTHONPATH": os.environ.get("PYTHONPATH", ""),
    }
    given = {"home": home, "environ": environ, "every": 0.05, "key": KEY_OF_THE_MAPS, **more}
    return Maps(settings, **given)


@needs_git
def test_the_sample_project_is_written_once_and_the_same_everywhere(newcomer, tmp_path):
    sample = Sample(newcomer)
    home = tmp_path / "home"
    home.mkdir()

    sample.ensure()

    assert sample.folder == newcomer.data_dir / "sample-project" / "v1" and sample.has_git
    assert (sample.name, sample.branch) == ("tidebot", "main")
    # Three commits by a made-up author, the same on every machine whatever its git is set to.
    # The times are read as seconds: how git writes a date out differs between its versions
    # (2.56 ends one in UTC with Z, where 2.43 has +00:00).
    log = [
        (commit, author, f"{datetime.fromtimestamp(int(seconds), UTC):%Y-%m-%d %H:%M} UTC")
        for commit, author, seconds in (
            line.split("|")
            for line in _git(sample.repo, "log", "--format=%h|%an <%ae>|%at").splitlines()
        )
    ]
    assert log == [
        ("25b4882", "Ada Demo <ada@example.com>", "2026-03-04 09:00 UTC"),
        ("5a8f60b", "Ada Demo <ada@example.com>", "2026-03-03 15:00 UTC"),
        ("750cc59", "Ada Demo <ada@example.com>", "2026-03-01 12:00 UTC"),
    ]
    assert not _git(sample.repo, "status", "--porcelain")
    # Two sessions, in a projects folder of the sample's own, named as Claude Code names one.
    logs = sample.logs
    (project,) = logs.projects()
    assert (project.name, project.count, project.folder) == ("tidebot", 2, sample.project)
    assert sample.project.endswith("-sample-project-v1-tidebot") and "/" not in sample.project
    listed = logs.project(sample.project)
    assert [log.starts[:26] for log in listed.logs] == [
        "Now alerts: when the heigh",
        "Build a tide module for th",
    ]
    assert f"{listed.logs[0].changed:%Y-%m-%d}" == "2026-03-03"
    assert logs.where_ran(sample.project) == str(sample.repo)
    # The sessions name the files where the checkout is, and nothing of this machine's own.
    text = (sample.projects / sample.project / listed.logs[1].file).read_text()
    assert f'"file_path": "{sample.repo}/tidebot/tides.py"' in text and "{repo}" not in text
    # Asked for again, nothing is written again.
    built = (sample.folder / "built.json").read_bytes()
    sample.ensure()
    Sample(newcomer).ensure()
    assert (sample.folder / "built.json").read_bytes() == built
    assert sorted(path.name for path in sample.folder.parent.iterdir()) == ["v1"]
    assert not list(home.iterdir())

    # A machine without git gets the files and the sessions: a map can't be made of them.
    other = replace(newcomer, data_dir=tmp_path / "elsewhere")
    bare = Sample(other, git="no-such-git-command")
    bare.ensure()
    assert not bare.has_git and (bare.repo / "tidebot" / "cli.py").is_file()
    assert bare.logs.project(bare.project).count == 2


@needs_git
def test_the_demo_opens_on_a_map_already_made_with_nothing_set_up(newcomer, tmp_path, claude):
    maps = _maps(newcomer, tmp_path)
    client, _, own = _front(newcomer, sample=True, maps=maps)
    sample = Sample(newcomer)
    files = f"/maps/{FINISHED}/files/{KEY_OF_THE_MAPS}"

    page = _text(client.get("/demo"))

    # The sample is a project like any other, and its map came with the pages: what opens is
    # the scorecard itself, as the prototype wrote it, in a frame that is boxed in.
    assert "<title>tidebot: Oversight map</title>" in page
    assert "<b>tidebot</b><span class=tag>Sample project</span>" in page
    assert _tabs(page) == ["Oversight map", "By feature", "Code reader", "Sessions 2"]
    assert f'<iframe class=map sandbox="allow-scripts" src="{files}/scorecard.html"' in page
    assert _bar(page) == [] and '<a class=up href="/">Projects</a>' in page
    # Its strip says whose answers the map holds, and the whole of it for whoever points.
    # Nothing is between the strip and the map.
    assert f"Sample map, {sample.map_by}</span>" in page
    assert "</details></div><iframe class=map" in page
    assert f'title="{sample.map_note}"' in page
    assert f'<a href="/maps/{FINISHED}">About this map</a>' in page
    # Making one's own is a step away, folded under a button.
    assert "<details class=again><summary>Analyze again</summary>" in page
    assert '<form class=analyze method=post action="/demo/analyze">' in page
    for tab in ("queue", "reader"):
        other = _text(client.get(f"/demo/{tab}"))
        assert f'src="{files}/{tab}.html"' in other and f'href="/demo/{tab}" aria-current' in other
    # The strip's name for the second is short. The page's own title has the whole of it.
    by_feature = _text(client.get("/demo/queue"))
    assert '<a href="/demo/queue" aria-current=page>By feature</a>' in by_feature
    assert "<title>tidebot: Oversight by feature</title>" in by_feature
    assert 'title="tidebot: Oversight by feature"></iframe>' in by_feature
    assert client.get(f"{files}/data.js").content == (DATA / MAP).read_bytes()
    assert (
        client.get(f"{files}/scorecard.html").content
        == (SCRIPT.parent / "pages" / "scorecard.html").read_bytes()
    )
    about = _text(client.get(f"/maps/{FINISHED}"))
    assert sample.map_note in about and "Sample project included with the app." in about
    # Nothing in the sample is anyone's own, and its pages don't say it is.
    assert "Its sessions are made up, so nothing in it is private." in about
    assert "your session text" not in about and "your session text" not in page
    assert "the sample's made-up session text is sent to Anthropic" in page
    assert '<p class=crumb><a href="/demo">tidebot</a> › About this map</p>' in about
    assert "<h2>Analyze again</h2>" not in about  # the one that came isn't made again: one's own is
    # It isn't among what was made on this machine.
    assert "No maps on this computer yet." in _text(client.get("/results"))
    assert FINISHED not in _text(client.get("/maps"))  # nor on the form for a map of one's own
    # The first page has the way to it, beside the button that starts on one's own.
    home = _text(client.get("/"))
    assert '<a class="plain big" href="/demo">See a sample map first</a>' in home
    assert "<li data-words" not in home

    # Its sessions are listed as a project's are, read like any other, and lead back to it.
    page = _text(client.get("/demo/sessions"))
    assert page.count('<button class="link read" name=read') == 2 and "Now alerts: when" in page
    assert '<form class=sessions method=post action="/demo/judge">' in page
    opened = _post(client, "/demo/read", read=f"{maps.settings.data_dir.name}/x")
    assert opened.status_code == 409  # only by the key the page gave
    key = page.split('name=read value="')[1].split('"')[0]
    opened = _post(client, "/demo/read", read=key)
    assert opened.headers["location"] == "/sessions/own/1"
    read = _text(client.get("/sessions/own/1"))
    assert '<a href="/demo/sessions">Back to sessions</a>' in read
    assert "This session is from tidebot." in read and '<a href="/demo">Oversight map</a>' in read
    assert own.entry(1).detail["sample"] is True
    # And given to a judge like any other.
    asked = _post(client, "/demo/judge", log=key, first="1")
    assert asked.headers["location"] == COST.format("own=1")
    # Nothing was written to the machine's own Claude Code folder.
    assert not (tmp_path / "home" / ".claude").exists()


@needs_git
def test_the_map_that_ships_is_a_map_of_the_sample_as_the_prototype_makes_one(
    newcomer, tmp_path, monkeypatch
):
    """The whole way, with the prototype's own file and the rule as its judge: the sample's
    map is made from the demo's page, and the map the pages come with is held to it. Where
    the rule answered in that one, the two are the same file. Where a model did
    (sample_data/map.json), what doesn't hang on the answers is the same. Where the
    prototype or the sample changes, the map that ships is made again: by a model from the
    demo's page (docs/judge-ui.md), or by the rule with
    SAMPLE_MAP_WRITE=1 uv run pytest tests/test_judge_front.py -k ships"""
    maps = _maps(newcomer, tmp_path, _rule(tmp_path, monkeypatch), cwd=tmp_path)
    client, _, _ = _front(newcomer, sample=True, maps=maps)
    client.get("/demo")
    sample = Sample(newcomer)

    # What it would read, for whoever asks first: the sample, wherever a form says it is.
    looked = _post(client, "/maps/check", sample="1", repo="/etc", name="passwd", ref="x")
    page = _text(looked)
    assert looked.status_code == 200, page
    assert f"Project: tidebot, in {sample.repo}." in page
    assert "Snapshot: main (25b4882 2026-03-04), with 6 code files." in page
    assert f"2 sessions in {sample.projects}" in page and "/etc" not in page
    assert "Pull requests won't be read" in page and "Codex threads aren't included." in page
    assert '<a class=plain href="/demo">Cancel</a>' in page
    assert "<input type=hidden name=sample value=1>" in page
    # The demo's own button makes it, and the page it leads back to shows it being made.
    started = _post(client, "/demo/analyze", model="haiku")
    assert started.status_code == 303 and started.headers["location"] == "/demo", _text(started)
    (slug,) = [made.slug for made in maps.listed() if made.slug != FINISHED]
    assert _ended(maps, slug, seconds=120) == MADE, maps.said(slug)[-12:]

    made = maps.made(slug)
    assert (made.sample, made.logs, made.failed, made.ready) == (True, 2, 0, True)
    assert slug.startswith("tidebot-haiku-") and slug != FINISHED
    written = (maps.folder / slug / "data.js").read_bytes()
    if os.environ.get("SAMPLE_MAP_WRITE"):
        (DATA / MAP).write_bytes(written)
        (DATA / ABOUT_MAP).write_text(json.dumps({"answers": sample_module.RULE}, indent=1) + "\n")
    by = sample.map_about()["answers"]
    shipped = (DATA / MAP).read_bytes()
    assert _same_bones(shipped, written)
    assert by == sample_module.MODEL or shipped == written
    # What is compared where a model answered lets its answers differ, and nothing else: a
    # map with other areas, parts and credits passes, and one of another snapshot doesn't.
    found = _statements(written)
    project = found["PROJECT"]
    project["areas"][0]["name"] = "Another name for it"
    project["files"][0]["kind"], project["files"][0]["parts"] = "test", []
    project["turns"], project["claims"], project["cost"] = project["turns"][:1], [], 0.07

    def js(project: dict, meta: dict) -> bytes:
        return (
            f"window.PROJECT = {json.dumps(project)};\nwindow.META = {json.dumps(meta)};\n".encode()
        )

    assert _same_bones(js(project, found["META"]), written)
    assert not _same_bones(js({**project, "snapshot": "main at 0000000"}, found["META"]), written)
    assert not _same_bones(js(project, {**found["META"], "inspected": 9}), written)
    other = [{**project["files"][0], "src": []}, *project["files"][1:]]
    assert not _same_bones(js({**project, "files": other}, found["META"]), written)
    # The demo now opens the map that was made here, and the one that came is a step away.
    page = _text(client.get("/demo"))
    assert f'src="/maps/{slug}/files/{KEY_OF_THE_MAPS}/scorecard.html"' in page
    assert '<span class=made title="Read 2 sessions on ' in page
    assert re.search(r">Analyzed \w+ \d+ with Haiku</span>", page)
    assert f'<a href="/demo?map={FINISHED}">Sample map</a>' in page
    came = _text(client.get(f"/demo?map={FINISHED}"))
    assert f'src="/maps/{FINISHED}/files/{KEY_OF_THE_MAPS}/scorecard.html"' in came
    assert f'<a href="/demo?map={slug}">Haiku map</a>' in came
    about = _text(client.get(f"/maps/{slug}"))
    assert "Sample project included with the app." in about and str(sample.repo) not in about
    assert '<a href="/demo">tidebot</a> › About this map' in about
    results = _text(client.get("/results"))
    assert f'href="/maps/{slug}">tidebot</a> <span class=tag>Sample project</span>' in results
    assert str(sample.folder) not in results
    # A start from the careful way that is refused comes back to the demo's page, not to a
    # form with its folder.
    refused = _post(client, "/maps", sample="1")
    assert refused.status_code == 409 and "<title>tidebot: Oversight map</title>" in _text(refused)
    assert "The analysis didn't start. Confirm that you're allowed to send these sessions" in _text(
        refused
    )


@needs_git
def test_the_pages_say_who_answered_in_the_map_that_ships(newcomer, tmp_path, monkeypatch, claude):
    data = tmp_path / "sample_data"
    shutil.copytree(DATA, data)
    named = {"answers": "model", "judge": "Claude Haiku 5.5", "made": "Dec 16, 2026"}
    (data / ABOUT_MAP).write_text(json.dumps(named))
    monkeypatch.setattr(sample_module, "DATA", data)
    client, _, _ = _front(newcomer, sample=True, maps=_maps(newcomer, tmp_path))

    page = _text(client.get("/demo"))
    frame = _text(client.get(f"/maps/{FINISHED}/scorecard"))

    # A model answered: its name is on the line over the map, with the day for whoever
    # points at it, and on the map's own pages. Nothing says a rule did.
    told = "Claude Haiku 5.5 analyzed it on Dec 16, 2026."
    assert "Sample map, analyzed by Claude Haiku 5.5</span>" in page
    assert told in page and "Re-running may give slightly different results." in page
    assert "Sample map, analyzed by Claude Haiku 5.5</span>" in frame
    assert "fixed rules" not in page and "fixed rules" not in frame
    assert told in _text(client.get(f"/maps/{FINISHED}"))
    # A file that doesn't say who answered names no model: the map is taken for the rule's.
    for unsaid in ("{", '{"answers": "model"}', '["model"]', '{"answers": "rule", "judge": "x"}'):
        (data / ABOUT_MAP).write_text(unsaid)
        assert Sample(newcomer).map_note == BY_RULE, unsaid
    (data / ABOUT_MAP).unlink()
    assert Sample(newcomer).map_by == "generated by fixed rules"
    # As it ships, the file says one or the other, and a model is named with its day.
    shipped = json.loads((DATA / ABOUT_MAP).read_text())
    assert shipped["answers"] in (sample_module.RULE, sample_module.MODEL)
    assert shipped["answers"] == sample_module.RULE or (shipped["judge"] and shipped["made"])


def test_a_map_is_put_on_the_shelf_with_the_prototypes_own_pages(newcomer, tmp_path):
    maps = _maps(newcomer, tmp_path)
    data = tmp_path / "data.js"
    data.write_text("window.PROJECT = {};")

    assert maps.shelve(FINISHED, data, {"name": "tidebot", "sample": True, "note": BY_RULE})

    made = maps.made(FINISHED)
    assert (made.name, made.state, made.ready) == ("tidebot", MADE, True)
    assert (made.sample, made.note, made.repo, made.started) == (True, BY_RULE, "", "")
    folder = maps.folder / FINISHED
    assert (folder / "data.js").read_text() == "window.PROJECT = {};"
    assert (folder / "lib.js").read_bytes() == (SCRIPT.parent / "pages" / "lib.js").read_bytes()
    # Done again it brings the pages up to date, and writes nothing that is as it was.
    (folder / "lib.js").write_text("stale")
    kept = (folder / "queue.html").stat().st_mtime_ns
    assert maps.shelve(FINISHED, data, {"name": "tidebot", "sample": True, "note": BY_RULE})
    assert (folder / "lib.js").read_bytes() == (SCRIPT.parent / "pages" / "lib.js").read_bytes()
    assert (folder / "queue.html").stat().st_mtime_ns == kept
    # Not under a name that isn't a map's, and not where the prototype's pages aren't.
    assert not maps.shelve("../x", data, {})
    elsewhere = _maps(newcomer, tmp_path, script=tmp_path / "none" / "project_map.py")
    assert not elsewhere.shelve(FINISHED, data, {})


# A project's map, from its own page


def _a_project(tmp_path, settings, **plan):
    """A made-up project with a real checkout (test_judge_maps.py), a working tree added to
    it, and sessions that ran in each. Another project's folder has its name in it."""
    from test_judge_maps import Project

    project = Project(tmp_path, settings, **plan)
    tree = project.home / "trees" / "tidebot-faster"
    tree.parent.mkdir()
    _git(project.repo, "worktree", "add", "-q", "-b", "faster", str(tree))
    for number, ran in enumerate((project.repo, tree), 1):
        folder = project.projects / ("-" + str(ran).strip("/").replace("/", "-"))
        folder.mkdir()
        session = f"{number}ddddddd-1111-4222-8333-444444444444"
        log = _log_of(str(ran), "Make the bot answer faster", session)
        (folder / f"{session}.jsonl").write_bytes(log)
        os.utime(folder / f"{session}.jsonl", (number * 1_000, number * 1_000))
    return project


@needs_git
def test_a_projects_map_is_made_with_one_press_from_its_page(newcomer, tmp_path, claude):
    project = _a_project(tmp_path, newcomer)
    maps = project.maps()
    local = LocalLogs(project.projects, project.home)
    client, _, _ = _front(newcomer, local=local, maps=maps, sample=False)
    tidebot, scratch = local.groups()
    address = f"/projects/{tidebot.key}"
    # The checkout, its working tree, and a folder that is gone and was named for it. The
    # folders of the test's other projects ran elsewhere: they are scratch.
    assert (tidebot.name, tidebot.trees, tidebot.count) == ("tidebot", 3, 3)
    assert [member.folder for member in scratch.members] == ["-work-garden", "-work-Tidebot-tools"]

    started = _post(client, f"{address}/analyze", model="haiku")

    # One press: nothing to fill in, and no page in between. It comes back to the project.
    assert started.status_code == 303 and started.headers["location"] == address, _text(started)
    slug = project.slug
    assert _ended(maps, slug) == MADE
    # The map read this project's sessions and no others: the folders that are its own, linked
    # for the prototype's one pattern. A folder with its name that is another's is left out,
    # where the prototype's own rule would have read it.
    asked = project.asked["args"]
    links = maps.folder / slug / "sessions"
    assert asked["sessions"] == f"{links}/*/[0-9a-f]*-*.jsonl"
    assert (asked["repo"], asked["name"], asked["ref"]) == (str(project.repo), "tidebot", "main")
    linked = {link.name[4:]: Path(os.readlink(link)) for link in links.iterdir()}
    assert set(linked) == set(tidebot.folders) and "-work-Tidebot-tools" not in linked
    assert all(linked[folder] == project.projects / folder for folder in linked)
    made = maps.made(slug)
    assert (made.local, made.logs, made.ready) == (tidebot.key, 3, True)

    # The project's page is now its map: the scorecard as the prototype wrote it, in a frame,
    # with a line that says whose answers it holds.
    page = _text(client.get(address))
    files = f"/maps/{slug}/files/{KEY_OF_THE_MAPS}"
    assert f'<iframe class=map sandbox="allow-scripts" src="{files}/scorecard.html"' in page
    assert '<span class=made title="Read 3 sessions on ' in page
    assert re.search(r">Analyzed \w+ \d+ with Haiku</span>", page)
    assert _tabs(page) == ["Oversight map", "By feature", "Code reader", "Sessions 3"]
    # What else there is to do with it is folded under one button on the strip.
    again = page.split("<details class=again><summary>Analyze again</summary>")[1]
    assert f'<form class=analyze method=post action="{address}/analyze">' in again
    assert f'<a href="/maps/{slug}">About this map</a>' in again
    assert f'<a href="{files}/scorecard.html" target=_blank rel=noopener>Open in a new tab</a>' in (
        again
    )
    assert f'src="{files}/queue.html"' in _text(client.get(f"{address}/queue"))
    assert f'src="{files}/reader.html"' in _text(client.get(f"{address}/reader"))
    # The first page lists it now, and where projects are chosen it is opened, not chosen.
    home = _text(client.get("/"))
    assert _rows(home) == ["tidebot"] and '<span class="has ready">Map ready</span>' in home
    choose = _text(client.get("/upload"))
    assert '<span class="has ready">Map ready</span>' in choose
    assert f'<a class=go href="{address}" aria-label="Open tidebot">Open</a>' in choose
    # The page about the map leads back, and its project's page is where it is made again.
    about = _text(client.get(f"/maps/{slug}"))
    assert f'<p class=crumb><a href="{address}">tidebot</a> › About this map</p>' in about
    assert "Analyze again from the project page</a>" in about
    assert "Preview what will be read" not in about
    # Whoever wants to see first what it would read can: the check reads the same folders.
    looked = _post(client, "/maps/check", local=tidebot.key, model="haiku", ref="usual")
    check = _text(looked)
    assert looked.status_code == 200 and "From this project's folders: " in check
    assert "3 sessions in" in check and f'name=local value="{tidebot.key}"' in check
    assert f'<a class=plain href="{address}">Cancel</a>' in check
    # A session written since is said on the line over the map.
    newest = project.projects / tidebot.folders[0]
    later = time.time() + 60
    os.utime(next(newest.glob("*.jsonl")), (later, later))
    assert "This project has newer sessions. Analyze again to include them." in _text(
        client.get(address)
    )

    # While one is being made, the page says how it stands and has the way to stop it.
    project.plan(sleep=60)
    again = _post(client, f"{address}/analyze", model="haiku")
    assert again.status_code == 303
    page = _text(client.get(address))
    assert "<h1>Analyzing tidebot</h1>" in page and f'data-status="/maps/{slug}/status"' in page
    assert f'<form method=post action="{address}/stop">' in page
    assert "View the previous map</a>" in page
    assert "<ol class=steps>" not in page  # it has been through the steps: it has a map
    assert f'is being analyzed. <a href="{address}">View progress</a>.' in _text(client.get("/"))
    busy = _post(client, f"{address}/analyze", model="haiku")
    assert (
        busy.status_code == 409
        and "The analysis didn't start. An analysis is already running" in _text(busy)
    )
    # Nor is a judge asked meanwhile: the two go through the same login.
    key = local.sessions(tidebot)[0].key
    refused = _post(client, f"{address}/judge", log=key, model="haiku")
    assert refused.status_code == 409 and "<title>tidebot: Sessions</title>" in _text(refused)
    assert "Labeling didn't start. An analysis is running, and it uses Claude Code too." in _text(
        refused
    )
    stopped = _post(client, f"{address}/stop")
    assert stopped.status_code == 303 and stopped.headers["location"] == address
    assert _ended(maps, slug) == STOPPED
    # The map from before is still what opens, and its line says it is from before.
    page = _text(client.get(address))
    assert "<iframe class=map" in page and "From the last complete analysis." in page

    # What keeps a map from being made is said on the project's own page, with the form.
    (project.repo / "src" / "calc.py").unlink()
    (project.repo / "run.sh").unlink()
    _git(project.repo, "commit", "-q", "-am", "no code")
    refused = _post(client, f"{address}/analyze", model="haiku")
    page = _text(refused)
    assert refused.status_code == 409 and "<title>tidebot: Oversight map</title>" in page
    assert (
        "The analysis didn't start. The snapshot main has no files of the types the analysis reads"
        in page
    )
    assert "<button class=go>Analyze again</button>" in page
    assert "View the current map</a>" in page and "<ol class=steps>" not in page
    refused = _post(client, f"{address}/analyze", model="no-such-model")
    assert refused.status_code == 409 and "That model isn't available for the analysis." in _text(
        refused
    )
    # A stale form starts nothing.
    assert client.post(f"{address}/analyze", data={"model": "haiku"}).status_code == 403


@needs_git
def test_a_project_being_analyzed_shows_how_far_it_is(newcomer, tmp_path, claude):
    project = _a_project(tmp_path, newcomer, answers=2, sleep=60)
    maps = project.maps()
    local = LocalLogs(project.projects, project.home)
    client, _, _ = _front(newcomer, local=local, maps=maps, sample=False)
    address = f"/projects/{local.groups()[0].key}"
    assert _post(client, f"{address}/analyze", model="haiku").status_code == 303
    slug = project.slug
    job = maps.of(slug)
    until = time.monotonic() + 30
    while (job.turn_calls is None or job.turn_answers < 2) and time.monotonic() < until:
        time.sleep(0.05)

    page = _text(client.get(address))

    # It is still the second of the three steps, and a bar says how much of it is done, with
    # a few words under it: the prototype said it had four questions to ask about what the
    # human said, and two are answered.
    assert "<li aria-current=step><b>Analyze</b></li><li><b>Read the map</b></li>" in page
    assert "<h1>Analyzing tidebot</h1>" in page
    assert (
        f'<div class=progress id=making data-status="/maps/{slug}/status">'
        '<div class=track><i id=part style="width: 50%"></i></div>'
        "<p id=stage>2 of 4 questions answered.</p></div>" in page
    )
    # How many answers that is and what they cost is folded away, with what it printed.
    folded = page.split("<details class=said><summary>Details</summary>")[1]
    assert (
        folded.startswith(
            "<p class=note id=count>2 model calls answered so far. Claude Code reports $"
        )
        and "id=log" in folded
    )
    status = client.get(f"/maps/{slug}/status").json()
    assert (status["part"], status["stage"]) == (50, "2 of 4 questions answered.")
    assert status["count"].startswith("2 model calls answered so far")
    # It is never shown as done while it is going: what is made from the answers comes after.
    for calls in ((1, 6), (2, 6)):
        job.turn_calls = calls
        status = client.get(f"/maps/{slug}/status").json()
        assert (status["part"], status["stage"]) == (99, "Building the map.")
    # Before the prototype has said how many there are, or when none is left to ask, the bar
    # says only that it is at work.
    for unknown, stage in ((None, "Reading the code and sessions."), ((0, 6), "Building")):
        job.turn_calls = unknown
        status = client.get(f"/maps/{slug}/status").json()
        assert status["part"] is None and status["stage"].startswith(stage)
        assert "<div class='track waiting'><i id=part></i></div>" in _text(client.get(address))
    # A call that failed is said while it goes on.
    job.turn_calls, job.failed = (4, 6), 1
    assert client.get(f"/maps/{slug}/status").json()["stage"] == (
        "2 of 4 questions answered. 1 call failed so far."
    )
    job.failed = 3
    assert "3 calls failed so far." in _text(client.get(address))
    job.failed = 0

    assert _post(client, f"{address}/stop").status_code == 303
    assert _ended(maps, slug) == STOPPED
    # Stopped before it was done, it is the second step still, and nothing is in the way of
    # pressing again.
    page = _text(client.get(address))
    assert "<li aria-current=step><b>Analyze</b></li>" in page and "id=making" not in page
    status = client.get(f"/maps/{slug}/status").json()
    assert (status["part"], status["stage"]) == (None, "")


@needs_git
def test_a_projects_map_reads_its_uploaded_sessions_too(newcomer, tmp_path, claude):
    project = _a_project(tmp_path, newcomer)
    uploads = tmp_path / "uploads"
    maps = project.maps(uploads=uploads)
    local = LocalLogs(project.projects, project.home, uploads)
    client, _, _ = _front(newcomer, local=local, maps=maps, sample=False)
    tidebot = local.groups()[0]
    address = f"/projects/{tidebot.key}"
    ids = [f"{n}eeeeeee-aaaa-4bbb-8ccc-00000000000{n}" for n in range(1, 3)]

    # One that ran elsewhere in a folder of the project's name is its own at once. One that
    # ran in a folder of another name is, once someone says this is its code.
    named = _upload(client, _log_of("/Users/ana/src/tidebot", "Answer in French too", ids[0]))
    assert named.json()["project"]["address"] == address
    other = _upload(client, _log_of("/Users/ana/work/chat-thing", "Rename the bot", ids[1]))
    loose = other.json()["project"]["address"]
    assert loose != address and "Where is chat-thing's code?" in _text(client.get(loose))
    placed = _post(client, f"{loose}/code", folder=str(project.repo))
    assert placed.status_code == 303 and placed.headers["location"] == address
    tidebot = local.groups()[0]
    assert (tidebot.count, len(tidebot.placed)) == (5, 1)

    started = _post(client, f"{address}/analyze", model="haiku")

    assert started.status_code == 303 and started.headers["location"] == address, _text(started)
    assert _ended(maps, project.slug) == MADE
    # The map read all five: the machine's own folders from where Claude Code keeps them, and
    # the uploaded ones from where the pages do, linked for the prototype's one pattern.
    links = maps.folder / project.slug / "sessions"
    assert project.asked["args"]["sessions"] == f"{links}/*/[0-9a-f]*-*.jsonl"
    linked = {link.name[4:]: Path(os.readlink(link)) for link in links.iterdir()}
    assert set(linked) == set(tidebot.folders)
    theirs = {folder for folder in linked if folder.startswith("uploaded.")}
    assert theirs == {"uploaded.-Users-ana-src-tidebot", "uploaded.-Users-ana-work-chat-thing"}
    assert all(linked[folder] == uploads / folder for folder in theirs)
    assert all(linked[folder] == project.projects / folder for folder in set(linked) - theirs)
    assert len(list(links.glob("*/[0-9a-f]*-*.jsonl"))) == 5
    made = maps.made(project.slug)
    assert (made.local, made.logs, made.ready) == (tidebot.key, 5, True)
    # Whoever looks first at what it would read sees the same five.
    looked = _text(_post(client, "/maps/check", local=tidebot.key, model="haiku", ref="usual"))
    assert "5 sessions in" in looked
    # Taken out again, the session is no longer the project's.
    assert _post(client, f"{address}/uncode").headers["location"] == loose
    assert local.groups()[0].count == 4 and client.get(loose).status_code == 200


@needs_git
def test_the_judges_calls_follow_the_map_when_they_are_asked_for(
    newcomer, tmp_path, claude, monkeypatch
):
    project = _a_project(tmp_path, newcomer)
    maps = project.maps()
    local = LocalLogs(project.projects, project.home)
    client, jobs, own = _front(newcomer, local=local, maps=maps, sample=False)
    tidebot = local.groups()[0]
    address = f"/projects/{tidebot.key}"

    def run_of() -> runs.Run | None:
        """The run that followed the map, once it has ended."""
        for _ in range(600):
            found = list_runs(newcomer.data_dir / "judge-runs")
            if found and jobs.of(found[0].name) is not None:
                jobs.of(found[0].name).thread.join(timeout=60)
                return list_runs(newcomer.data_dir / "judge-runs")[0]
            time.sleep(0.05)
        return None

    # Left as it is, the box asks for nothing more than the map.
    assert _post(client, f"{address}/analyze", model="haiku").status_code == 303
    assert _ended(maps, project.slug) == MADE
    time.sleep(0.3)
    assert not list_runs(newcomer.data_dir / "judge-runs") and not own.entries()

    # Ticked, the project's sessions go to the judge that asks the same model, once the map
    # is made: the two aren't asked at the same time.
    project.plan(sleep=1)
    started = _post(client, f"{address}/analyze", model="haiku", calls="on")
    assert started.status_code == 303
    page = _text(client.get(address))
    assert "Turn labeling starts when the map is done." in page
    assert not list_runs(newcomer.data_dir / "judge-runs")
    assert _ended(maps, project.slug) == MADE
    run = run_of()
    assert run is not None and run.about["candidate"] == "claude-code-haiku-5.5"
    assert run.about["via"] == "claude-code" and len(run.session_ids) == 3
    assert [entry.detail["local"] for entry in own.entries()] == [tidebot.key] * 3
    page = _text(client.get(address))
    assert "<iframe class=map" in page  # the map is what the page shows, with a line about it
    assert "<span class=says>Turn labels for 3 sessions are under Sessions.</span>" in page
    sessions = _text(client.get(f"{address}/sessions"))
    assert sessions.count(f'<a class=called href="/runs/{run.name}"') == 3

    # The other way round: while a judge is reading, no map is started.
    claude.plan(**{"else": {"sleep": 0.5}})
    project.plan()
    time.sleep(1.1)  # a run's folder is named to the second: this one is another run
    sent = _post(client, f"{address}/judge", log=local.sessions(tidebot)[0].key, model="haiku")
    assert sent.status_code == 303, _text(sent)
    busy = _post(client, f"{address}/analyze", model="haiku")
    assert busy.status_code == 409
    assert "The analysis didn't start. Turn labeling is running" in _text(busy)
    jobs.of(sent.headers["location"].rsplit("/", 1)[1]).thread.join(timeout=60)
    claude.plan()

    # A map that doesn't finish is followed by nothing, and the page says so.
    project.plan(fails="boom")
    (project.repo / "src" / "more.py").write_text("x = 1\n")
    _git(project.repo, "add", "-A")
    _git(project.repo, "commit", "-q", "-m", "more")
    assert _post(client, f"{address}/analyze", model="haiku", calls="on").status_code == 303
    _ended(maps, project.slug)
    for _ in range(100):
        page = _text(client.get(address))
        if "Turn labeling didn't start" in page:
            break
        time.sleep(0.05)
    assert "Turn labeling didn't start because the analysis didn't finish." in page
    assert len(list_runs(newcomer.data_dir / "judge-runs")) == 2

    # A map is made, and then none of its sessions can be opened: the page says so, with the
    # first one's reason, and no run is started.
    project.plan()

    def none_added(logs, may_send=False) -> Brought:
        return Brought(
            outcomes=[f"left out, {NOT_A_LOG}" for _ in logs], listed=[None for _ in logs]
        )

    monkeypatch.setattr(own, "add", none_added)
    assert _post(client, f"{address}/analyze", model="haiku", calls="on").status_code == 303
    assert _ended(maps, project.slug) == MADE
    for _ in range(100):
        page = _text(client.get(address))
        if "Turn labeling didn't start" in page:
            break
        time.sleep(0.05)
    assert "Turn labeling didn't start. None of the project's sessions could be opened." in page
    assert re.search(r"Session from [^<]+: It isn't a Claude Code session file \(\.jsonl\)\.", page)
    assert len(list_runs(newcomer.data_dir / "judge-runs")) == 2


# This machine's logs, by project


def test_projects_and_their_sessions_are_listed_without_reading_logs_whole(projects, tmp_path):
    listed = projects.projects()

    assert [(project.name, project.count) for project in listed] == [
        ("tidebot", 1),
        ("Garden Seed Ledger (working tree keen-tree)", 1),
        ("Garden Seed Ledger", 2),
    ]
    assert [len(project.logs) for project in listed] == [1, 1, 1]  # the newest alone
    assert listed[0].changed is not None and listed[0].path == "~/code/tidebot"
    ledger = projects.project(LEDGER)
    assert [log.session for log in ledger.logs] == [IDS_HERE[1], IDS_HERE[0]]
    assert projects.project(LEDGER, most=1).count == 2
    assert len(projects.project(LEDGER, most=1).logs) == 1
    # Where its sessions ran: the project's folder, for a working tree of the desktop app's.
    home = projects.home
    assert projects.where_ran(LEDGER) == f"{home}/Documents/Shed - Yard/Garden Seed Ledger"
    assert projects.where_ran(TREE) == f"{home}/Documents/Garden Seed Ledger"
    assert projects.where_ran("no-such") == "" and projects.where_ran("../x") == ""
    # Only a folder of the projects folder, itself: no way up, down or out by a link.
    for folder in ("", ".", "..", "no-such", f"{LEDGER}/..", f"../{LEDGER}", ".hidden"):
        assert projects.project(folder) is None, folder
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / f"{IDS_HERE[0]}.jsonl").write_bytes(LOG)
    (projects.root / "-a-link").symlink_to(outside, target_is_directory=True)
    assert projects.project("-a-link") is None
    assert "-a-link" not in [project.folder for project in projects.projects()]
    # A folder with no session's log is no project.
    (projects.root / "-empty").mkdir()
    assert projects.project("-empty") is None

    # A log's first lines are read, and no more than it takes. One that opens with a line
    # longer than what is read says nothing of itself, and is still listed.
    huge = projects.root / "-huge"
    huge.mkdir()
    line = json.dumps({"type": "user", "cwd": "/somewhere", "message": {"content": "x" * 600_000}})
    (huge / f"{IDS_HERE[0]}.jsonl").write_text(line + "\n" + LOG.decode())
    found = projects.project("-huge")
    assert (found.name, found.path, found.logs[0].starts) == ("huge", "", "")
    reads = []
    real = Path.open

    def counting(self, *args, **more):
        file = real(self, *args, **more)
        if self.suffix == ".jsonl":
            reads.append(file)
        return file

    try:
        Path.open = counting
        projects.project(LEDGER)
    finally:
        Path.open = real
    assert reads and all(file.closed for file in reads)
