"""The pages as your own machine has them (docs/judge-ui.md): they open on three ways to
start. The machine here is made up: its projects, its sessions and its commands. No model is
called, and neither Docent nor Hugging Face is reached: a test fails if either is asked."""

import json
import os
import shutil
import subprocess
from dataclasses import replace
from datetime import UTC, datetime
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
from test_judge_ui import IDS, KEY, TOKEN, _converter, _no_id, _pool, _text

from comprehension_analysis import judge_claude_code, swe_chat
from comprehension_analysis.config import load_settings
from comprehension_analysis.judge_runner import DocentBackend
from comprehension_analysis.judge_ui import pool as pool_module
from comprehension_analysis.judge_ui import runs
from comprehension_analysis.judge_ui import sample as sample_module
from comprehension_analysis.judge_ui.app import create_app
from comprehension_analysis.judge_ui.local import LocalLogs
from comprehension_analysis.judge_ui.oversight import (
    DEFAULT_REF,
    MADE,
    SCRIPT,
    Maps,
)
from comprehension_analysis.judge_ui.own import MOST_FILES, OwnSessions
from comprehension_analysis.judge_ui.pool import (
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


# The first page


def test_the_first_page_offers_three_ways_to_start_and_asks_for_no_key(newcomer, projects, claude):
    client, _, _ = _front(newcomer, local=projects, sample=True, github=_hub(Path("/nowhere")))

    page = _text(client.get("/"))

    assert "<title>Comprehension analysis</title>" in page
    assert "<h1>How closely was the agent's work followed?</h1>" in page
    for start in ("Run the demo", "Browse your own work", "Load outside data"):
        assert f"<section class=choice><h2>{start}</h2>" in page
    assert 'href="/demo">Open the demo</a>' in page
    assert "3 projects here; tidebot was worked in latest." in page
    assert "what Entire.io saved in a public GitHub repo, Docent datasets." in page
    # What asking a judge takes here is said, and nothing of the study's is asked for.
    assert "<span class=ok>Claude Code 9.9.9 is signed in with a Claude plan.</span>" in page
    assert "Your own work needs no Docent key and no Hugging Face token." in page
    for studys in ("What a run needs", "No Docent key", "calibration", "Latest results"):
        assert studys not in page
    assert _bar(page) == ["Demo", "Your projects", "Outside data", "Results"]
    # The study's page is still at its address, with what its runs need.
    study = _text(client.get("/study"))
    assert "<h1>The study</h1>" in study and "No Docent key." in study
    assert "None of this is needed to look at your own work." in study
    assert 'href="/new">Start a run</a>' in study

    # Where something of the study is on the machine, its page is on the bar.
    client, _, _ = _front(replace(newcomer, docent_api_key=KEY))
    page = _text(client.get("/"))
    assert _bar(page) == ["Outside data", "Results", "The study"]
    assert "Run the demo" not in page and "Browse your own work" not in page
    assert "<h2>Load outside data</h2>" in page and "Sessions from somewhere else: Docent" in page

    # A machine without Claude Code says so, and why it matters.
    judge_claude_code.COMMAND = str(Path("/nowhere/claude"))
    client, _, _ = _front(newcomer, local=LocalLogs(newcomer.data_dir / "none"))
    page = _text(client.get("/"))
    assert "<span class=missing>" in page and "None were found in" in page
    # Someone who has only used the desktop app has sessions and no command: it says so.
    assert "there is no claude command. The Claude desktop app doesn't add it." in page
    assert "code.claude.com/docs/en/setup" in page


def test_without_the_front_the_pages_are_the_studys(newcomer):
    client, _, _ = _front(newcomer, front=False)

    assert "What a run needs" in _text(client.get("/"))
    for address in ("/projects", "/demo", "/outside", "/study", "/results"):
        assert client.get(address).status_code == 404, address
    assert _post(client, "/demo/read", read="x").status_code == 404


# Your projects


def test_this_machines_projects_are_listed_and_narrowed_by_name(newcomer, projects):
    client, _, _ = _front(newcomer, local=projects)

    page = _text(client.get("/projects"))

    assert "<h1>Your projects</h1>" in page and "~/.claude/projects" in page
    names = [row.split("</a>")[0].rsplit(">", 1)[1] for row in page.split("<tr data-words")[1:]]
    assert names == ["tidebot", "Garden Seed Ledger (working tree keen-tree)", "Garden Seed Ledger"]
    assert f'<a href="/projects/{LEDGER}">Garden Seed Ledger</a>' in page
    assert "<span class=note>~/Documents/Shed - Yard/Garden Seed Ledger</span>" in page
    assert "<td class=num>2</td>" in page and 'href="/sessions#file">Bring' in page
    # No session's ID is on the list: a project is named, and counted.
    assert not any(session in page for session in IDS_HERE)
    narrowed = _text(client.get("/projects", params={"q": "seed LEDGER"}))
    assert narrowed.count("<tr data-words") == 2 and "tidebot</a>" not in narrowed
    assert 'value="seed LEDGER"' in narrowed
    none = _text(client.get("/projects", params={"q": "no such project"}))
    assert "<p class=note id=none-match>No project here goes by that name.</p>" in none

    # A machine with no sessions says where it looked, and what else there is.
    client, _, _ = _front(newcomer, local=LocalLogs(newcomer.data_dir / "none"), sample=True)
    page = _text(client.get("/projects"))
    assert "No Claude Code sessions were found there." in page
    assert 'href="/demo">Run the demo</a>' in page


def test_a_projects_page_lists_all_its_sessions(newcomer, projects):
    client, _, _ = _front(newcomer, local=projects)
    one, two = IDS_HERE[:2]

    page = _text(client.get(f"/projects/{LEDGER}"))

    assert "<h1>Garden Seed Ledger</h1>" in page and "2 sessions, the latest of" in page
    assert '<p class=crumb><a href="/projects">Your projects</a> › Garden Seed Ledger</p>' in page
    newest, older = page.split("<tbody>")[1].split("</tbody>")[0].split("</tr>")[:2]
    assert f'name=log value="{LEDGER}/{two}.jsonl"' in newest
    assert "<td class=starts>Add the frost map and more" in newest
    assert "<td class=starts>Fix the spacing of the bean rows</td>" in older
    assert f'<button class=link name=read value="{LEDGER}/{one}.jsonl"' in older
    assert f'formaction="/projects/{LEDGER}/read">Read</button>' in older
    assert f'<form method=post action="/projects/{LEDGER}/judge">' in page
    assert "Judge the ticked sessions</button>" in page and f"Up to {MOST_FILES} at a time" in page
    # No map is made here (the pages were started without it), and the page says so.
    assert "The oversight map isn't made from these pages here." in page
    # A session the desktop app gave a working tree of its own has its own folder's page.
    assert "Tidy the working tree" in _text(client.get(f"/projects/{TREE}"))
    # No way up or out of the projects folder, and no page for a folder that isn't there.
    for folder in ("no-such-project", "%2e%2e", ".hidden", f"{LEDGER}%2f..", f"{LEDGER}/x"):
        assert client.get(f"/projects/{folder}").status_code == 404, folder
    assert _post(client, "/projects/no-such-project/judge", log="x").status_code == 404


def test_a_session_is_read_from_its_projects_page_with_no_token_and_no_key(newcomer, projects):
    """What the PI tried on a machine without the study's keys. The session opens: nothing is
    asked of Hugging Face (`_hub_never`) or of Docent."""
    client, _, own = _front(newcomer, local=projects)
    one, two = IDS_HERE[:2]
    address = f"/projects/{LEDGER}"

    opened = _post(client, f"{address}/read", read=f"{LEDGER}/{one}.jsonl")

    assert opened.status_code == 303 and opened.headers["location"] == "/sessions/own/1"
    (entry,) = own.entries()
    assert entry.label.startswith("Garden Seed Ledger, as of ") and one not in entry.label
    assert (entry.detail["project"], entry.detail["log"]) == (LEDGER, f"{one}.jsonl")
    assert not entry.may_send  # kept on this machine: reading sends it nowhere
    read = _text(client.get("/sessions/own/1"))
    assert "<h1>Uploaded session 1</h1>" in read and "A session of Garden Seed Ledger." in read
    assert f'<a href="/projects/{LEDGER}#sessions">Back to the project</a>' in read
    assert "Fix the spacing of the bean rows" in read
    # Its page now leads to the copy that was made, and opening it again makes no other.
    page = _text(client.get(address))
    assert '<a href="/sessions/own/1">Read</a>' in page
    assert f'name=read value="{LEDGER}/{two}.jsonl"' in page
    again = _post(client, f"{address}/read", read=f"{LEDGER}/{one}.jsonl")
    assert again.headers["location"] == "/sessions/own/1" and len(own.entries()) == 1

    # A session that has gone on since is opened as it is now: another copy.
    path = projects.root / LEDGER / f"{one}.jsonl"
    path.write_bytes(_log_of("x", "Fix the spacing of the bean rows, and the peas", one))
    assert f'name=read value="{LEDGER}/{one}.jsonl"' in _text(client.get(address))
    newer = _post(client, f"{address}/read", read=f"{LEDGER}/{one}.jsonl")
    assert newer.headers["location"] == "/sessions/own/2" and len(own.entries()) == 2
    assert '<a href="/sessions/own/2">Read</a>' in _text(client.get(address))

    # Only a session of this project, by the key its page gave, and with the page's token.
    for key in (f"{TREE}/{IDS_HERE[2]}.jsonl", f"{LEDGER}/../x.jsonl", "", f"{LEDGER}/notes.jsonl"):
        refused = _post(client, f"{address}/read", read=key)
        assert refused.status_code == 409 and "The session wasn't opened: " in _text(refused), key
    stale = client.post(f"{address}/read", data={"read": f"{LEDGER}/{two}.jsonl"})
    assert stale.status_code == 403 and len(own.entries()) == 2
    # One that can't be read on is said, on the project's page.
    (projects.root / LEDGER / f"{IDS_HERE[3]}.jsonl").write_bytes(b'{"not": "a log"}\n')
    refused = _post(client, f"{address}/read", read=f"{LEDGER}/{IDS_HERE[3]}.jsonl")
    assert refused.status_code == 409
    assert "That session can't be read here." in _text(refused)
    assert "not a Claude Code log" in _text(refused)


def test_ticked_sessions_go_to_a_judge_through_claude_code(newcomer, projects, claude):
    client, jobs, own = _front(newcomer, local=projects)
    one, two = IDS_HERE[:2]
    address = f"/projects/{LEDGER}"
    keys = [f"{LEDGER}/{two}.jsonl", f"{LEDGER}/{one}.jsonl"]

    asked = _post(client, f"{address}/judge", log=keys)

    # They are brought in, and the next page says what a run on them would send and cost.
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

    sent = _post(
        client,
        "/runs",
        judge="claude-code-haiku-5.5/v0",
        own=["1", "2"],
        episodes="own",
        collection="",
        mine="on",
    )
    assert sent.status_code == 303, _text(sent)
    jobs.of(sent.headers["location"].rsplit("/", 1)[1]).thread.join(timeout=60)
    (run,) = list_runs(newcomer.data_dir / "judge-runs")
    assert run.about["via"] == "claude-code" and run.about["collection_id"] is None
    # The project's page has the run, and each session leads to it.
    page = _text(client.get(address))
    assert "<h2 id=runs>Judge runs on these sessions</h2>" in page
    assert page.count(f'<a class=note href="/runs/{run.name}">judged ') == 2
    assert "Uploaded sessions 1, 2" in page
    results = _text(client.get("/results"))
    assert f'href="/runs/{run.name}"' in results and "<h1>Results</h1>" in results
    home = _text(client.get("/"))
    assert "<h2>Latest results</h2>" in home and f'href="/runs/{run.name}"' in home

    # Nothing ticked, or more than a page takes at a time: said on the project's page.
    none = _post(client, f"{address}/judge")
    assert none.status_code == 409 and "tick at least one session" in _text(none)
    many = [f"{LEDGER}/{n:08x}-aaaa-4bbb-8ccc-000000000000.jsonl" for n in range(MOST_FILES + 1)]
    over = _post(client, f"{address}/judge", log=many)
    assert over.status_code == 409 and f"at most {MOST_FILES} sessions at a time" in _text(over)
    # One of the ticked that can't be read is named, and the rest can go on.
    (projects.root / LEDGER / f"{IDS_HERE[3]}.jsonl").write_bytes(b'{"not": "a log"}\n')
    mixed = _post(client, f"{address}/judge", log=[keys[0], f"{LEDGER}/{IDS_HERE[3]}.jsonl"])
    page = _text(mixed)
    assert (
        mixed.status_code == 200 and "1 of the 2 ticked sessions can be given to a judge." in page
    )
    assert "not a Claude Code log" in page
    assert f'<a class=go href="{COST.format("own=1")}">Go on with the rest</a>' in page


def test_without_claude_code_the_ticked_sessions_go_to_the_form(newcomer, projects):
    client, _, _ = _front(newcomer, local=projects, claude_code=False)
    asked = _post(client, f"/projects/{LEDGER}/judge", log=f"{LEDGER}/{IDS_HERE[0]}.jsonl")
    assert asked.status_code == 303 and asked.headers["location"] == "/new?from=list&own=1"
    assert 'href="/projects">Add a session</a>' in _text(client.get("/new"))


# The sessions brought in, and outside data


def test_the_sessions_brought_in_have_a_page_of_their_own(newcomer, claude):
    client, _, own = _front(newcomer)
    assert _upload(client, LOG).json()["what"] == "Uploaded session 1 (kept on this machine)"

    page = _text(client.get("/sessions"))

    assert "<h1>Sessions brought in</h1>" in page and "<h2 id=list>On the list</h2>" in page
    assert "Uploaded session 1</label>" in page and "<h2 id=file>Bring in a log file</h2>" in page
    # What only a judge reached through Docent needs is folded away, and no box offers it.
    assert "<details><summary>For a judge reached through Docent</summary>" in page
    assert "<input type=checkbox name=send hidden>" in page
    assert "Find a session on this machine" not in page and "SWE-chat" not in page
    assert _bar(page) == ["Outside data", "Results"]
    # The list's button goes to what a run through Claude Code would send and cost.
    run = _post(client, "/sessions/own", do="run", own="1")
    assert run.status_code == 303 and run.headers["location"] == COST.format("own=1")
    assert '<a href="/sessions#list">Back to the list</a>' in _text(client.get("/sessions/own/1"))
    # The rest of the list's buttons do what they did.
    kept = _post(client, "/sessions/own", do="remove", own="1", sure="on")
    assert "Uploaded session 1 was removed from this machine." in _text(kept)
    assert "<h1>Sessions brought in</h1>" in _text(kept) and not own.entries()


def test_outside_data_says_what_each_source_needs(newcomer):
    client, _, _ = _front(newcomer, github=None)

    page = _text(client.get("/outside"))

    assert "<h1>Outside data</h1>" in page and "none of it is needed for your own work" in page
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
    assert "<h1>Outside data</h1>" in page and "<b>a-dev/exporter</b>" in page
    assert 'action="/sessions/github/pull#github"' in page
    pulled = _post(client, "/sessions/github/pull", repo="a-dev/exporter", count="1")
    page = _text(pulled)

    # A machine with no token and no release pulls all the same: the queue is what is
    # checked. What came is offered to a judge, and is on the list.
    assert pulled.status_code == 200 and "<h1>Outside data</h1>" in page
    assert "<b>Pulled from a-dev/exporter.</b>" in page
    assert [entry.name for entry in own.entries()] == ["GitHub session 1", "GitHub session 2"]
    assert f'<a class=go href="{COST.format("own=1&own=2")}">Start a run on these</a>' in page
    assert '2 sessions pulled so far: <a href="/sessions#list">see them on the list</a>' in page
    # What it says of them names no list below: the list is a page of its own here.
    assert "Docent is sent nothing." in page and "on the list below" not in page
    assert "GitHub session 1</label>" in _text(client.get("/sessions"))
    refused = _post(client, "/sessions/github", repo="not a repo")
    assert refused.status_code == 409 and "<h1>Outside data</h1>" in _text(refused)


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
    assert _no_id(page) and _bar(page)[-2:] == ["Outside data", "Results"]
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
def test_the_demo_opens_with_a_map_already_made_and_nothing_set_up(newcomer, tmp_path, claude):
    maps = _maps(newcomer, tmp_path)
    client, _, own = _front(newcomer, sample=True, maps=maps)

    page = _text(client.get("/demo"))

    assert "<title>Demo: tidebot</title>" in page
    assert "<h1>tidebot <span class=tag>Sample project</span></h1>" in page
    assert "A made-up project: a small tool that reads a harbour's tide gauge" in page
    assert "2 sessions with a coding agent. All of it is made up." in page
    assert _bar(page) == ["Demo", "Outside data", "Results"] and 'href="/demo" aria-current' in page
    # Its map came with the pages, and the page says how its answers were made.
    assert f'<a class=go href="/maps/{FINISHED}/scorecard">Open the scorecard</a>' in page
    assert Sample(newcomer).map_note in page
    assert "<button class=plain>Make it yourself</button>" in page
    assert "<input type=hidden name=sample value=1>" in page
    assert 'name=repo value=""' in page  # the form says it is the sample's, and no folder
    # Its sessions are listed as a project's are.
    assert page.count("<button class=link name=read") == 2 and "Now alerts: when" in page
    assert '<form method=post action="/demo/judge">' in page

    # The map's pages are the prototype's, with the map that ships, and say what it is.
    frame = _text(client.get(f"/maps/{FINISHED}/scorecard"))
    assert "<span class=tag" in frame
    assert f"Sample project: {Sample(newcomer).map_by}</span>" in frame
    assert 'href="/demo" aria-current=page' in frame
    files = f"/maps/{FINISHED}/files/{KEY_OF_THE_MAPS}"
    assert client.get(f"{files}/data.js").content == (DATA / MAP).read_bytes()
    assert (
        client.get(f"{files}/scorecard.html").content
        == (SCRIPT.parent / "pages" / "scorecard.html").read_bytes()
    )
    about = _text(client.get(f"/maps/{FINISHED}"))
    assert Sample(newcomer).map_note in about
    assert "Of the sample project these pages come with." in about
    assert "Make it again" not in about  # the one that came isn't made again: one's own is
    # It isn't among what was made on this machine.
    assert "No map has been made on this machine yet." in _text(client.get("/results"))
    assert "Latest results" not in _text(client.get("/"))
    assert FINISHED not in _text(client.get("/maps"))  # nor on the form for a map of one's own

    # A session of the sample is read like any other, and leads back to the demo.
    opened = _post(client, "/demo/read", read=f"{maps.settings.data_dir.name}/x")
    assert opened.status_code == 409  # only by the key the page gave
    key = page.split('name=read value="')[1].split('"')[0]
    opened = _post(client, "/demo/read", read=key)
    assert opened.headers["location"] == "/sessions/own/1"
    read = _text(client.get("/sessions/own/1"))
    assert '<a href="/demo#sessions">Back to the demo</a>' in read
    assert "A session of tidebot." in read and 'href="/demo" aria-current=page' in read
    assert own.entry(1).detail["sample"] is True
    # And given to a judge like any other.
    asked = _post(client, "/demo/judge", log=key)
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

    # What it would read: the sample, wherever a form says it is.
    looked = _post(client, "/maps/check", sample="1", repo="/etc", name="passwd", ref="x")
    page = _text(looked)
    assert looked.status_code == 200, page
    assert f"The project: tidebot, in {sample.repo}." in page
    assert "The snapshot: main (25b4882 2026-03-04), with 6 code files." in page
    assert f"2 sessions in {sample.projects}" in page and "/etc" not in page
    assert "No pull requests are read" in page and "Codex threads are left out." in page
    assert '<a class=plain href="/demo#map">Not now</a>' in page
    assert "<input type=hidden name=sample value=1>" in page
    started = _post(client, "/maps", sample="1", model="haiku", mine="on")
    assert started.status_code == 303, _text(started)
    slug = started.headers["location"].rsplit("/", 1)[1]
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
    # The demo now opens the map that was made here, and still has the one that came.
    page = _text(client.get("/demo"))
    assert f'<a class=go href="/maps/{slug}/scorecard">Open the scorecard</a>' in page
    assert f"The map that came with the pages ({sample.map_by}):" in page
    assert f'<a href="/maps/{FINISHED}/queue">review queue</a>' in page
    assert "<button class=plain>Make it again</button>" in page
    about = _text(client.get(f"/maps/{slug}"))
    assert "Of the sample project these pages come with." in about and str(sample.repo) not in about
    assert "<input type=hidden name=sample value=1>" in about
    results = _text(client.get("/results"))
    assert f'href="/maps/{slug}">tidebot</a> <span class=tag>Sample project</span>' in results
    assert str(sample.folder) not in results
    # A start that is refused comes back to the demo's page, not to a form with its folder.
    refused = _post(client, "/maps", sample="1")
    assert refused.status_code == 409 and "<title>Demo: tidebot</title>" in _text(refused)
    assert "Nothing was started. Tick that these sessions are yours to send" in _text(refused)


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

    # A model answered: its name and the day are on the page that opens the map, and on
    # the map's own pages. Nothing says a rule did.
    told = (
        "The judge's answers in it are Claude Haiku 5.5's, asked through Claude Code on"
        " Dec 16, 2026."
    )
    assert told in page and "a model doesn't answer the same way twice" in page
    assert "Sample project: answers by Claude Haiku 5.5</span>" in frame
    assert "by rule" not in page and "by rule" not in frame
    assert told in _text(client.get(f"/maps/{FINISHED}"))
    # A file that doesn't say who answered names no model: the map is taken for the rule's.
    for unsaid in ("{", '{"answers": "model"}', '["model"]', '{"answers": "rule", "judge": "x"}'):
        (data / ABOUT_MAP).write_text(unsaid)
        assert Sample(newcomer).map_note == BY_RULE, unsaid
    (data / ABOUT_MAP).unlink()
    assert Sample(newcomer).map_by == "answers written by rule"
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


@needs_git
def test_a_projects_map_is_made_from_its_page_with_nothing_to_fill_in(newcomer, tmp_path, claude):
    from test_judge_maps import Project

    project = Project(tmp_path, newcomer)
    folder = "-" + str(project.repo).strip("/").replace("/", "-")
    session = "dddddddd-1111-4222-8333-444444444444"
    (project.projects / folder).mkdir()
    log = _log_of(str(project.repo), "Make the bot answer faster", session)
    (project.projects / folder / f"{session}.jsonl").write_bytes(log)
    maps = project.maps()
    local = LocalLogs(project.projects, project.home)
    client, _, _ = _front(newcomer, local=local, maps=maps)

    page = _text(client.get(f"/projects/{folder}"))

    # The page knows where the project is, and asks for nothing but a click.
    assert "<button class=go>Make the map</button>" in page
    assert f'name=repo value="{project.repo}"' in page and 'name=ref value="usual"' in page
    assert f'<input type=hidden name=from value="{folder}">' in page
    form = {"repo": str(project.repo), "name": "", "ref": "usual", "model": "haiku", "from": folder}
    looked = _post(client, "/maps/check", **form)
    check = _text(looked)
    assert looked.status_code == 200, check
    # The snapshot is the main branch as the checkout has it: it has no remote's.
    assert "The snapshot: main (" in check and 'name=ref value="main"' in check
    assert f'<a class=plain href="/projects/{folder}#map">Not now</a>' in check
    assert 'href="/projects" aria-current=page' in check
    started = _post(client, "/maps", repo=str(project.repo), ref="main", model="haiku", mine="on")
    slug = started.headers["location"].rsplit("/", 1)[1]
    assert _ended(maps, slug) == MADE
    page = _text(client.get(f"/projects/{folder}"))
    assert f'<a class=go href="/maps/{slug}/scorecard">Open the scorecard</a>' in page
    assert "<button class=plain>Make it again</button>" in page

    # With the remote's main branch in the checkout, that is the snapshot.
    _git(project.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    assert maps.usual_ref(str(project.repo)) == "origin/main"
    assert maps.usual_ref(str(tmp_path)) == DEFAULT_REF  # not a checkout: the form's own
    # What keeps a map from being made is said on the check's page, with the way to the form.
    (project.repo / "src" / "calc.py").unlink()
    (project.repo / "run.sh").unlink()
    _git(project.repo, "commit", "-q", "-am", "no code")
    _git(project.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    looked = _post(client, "/maps/check", **form)
    check = _text(looked)
    assert looked.status_code == 409 and "has no file of the kinds the map reads" in check
    assert f'<a class=go href="/projects/{folder}#map">Back to the project</a>' in check
    assert "Fill in the form instead</a>" in check

    # A project whose folder isn't a checkout, or isn't there, says so on its own page.
    assert maps.checkout(str(project.home)).endswith("which it reads from git.")
    (project.projects / "-gone").mkdir()
    gone = _log_of(str(project.home / "gone"), "Sort the shed", session)
    (project.projects / "-gone" / f"{session}.jsonl").write_bytes(gone)
    page = _text(client.get("/projects/-gone"))
    assert "There is no folder ~/gone on this machine." in page and "Make the map" not in page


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
