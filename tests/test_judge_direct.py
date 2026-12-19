"""The pages with a judge reached through Claude Code (docs/judge-ui.md). The `claude` command
is a stand-in (test_judge_claude_code.py), and Docent is never reached."""

import re

import pytest
from test_judge_claude_code import StandIn
from test_judge_own import FORM, LOG, _client, _upload
from test_judge_runner import _full
from test_judge_ui import IDS, KEY, TOKEN, _text

from comprehension_analysis import judge_claude_code
from comprehension_analysis.config import load_settings
from comprehension_analysis.judge_runner import DocentBackend
from comprehension_analysis.judge_ui import runs
from comprehension_analysis.judge_ui.runs import list_runs

DIRECT = {"judge": "claude-code-haiku-5.5/v0", "episodes": "own", "collection": ""}
LIMIT = "You've hit your session limit · resets 3pm"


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


@pytest.fixture
def claude(tmp_path, monkeypatch) -> StandIn:
    """The stand-in command, where the pages look for Claude Code. Docent refuses everything:
    a run that reached it would fail."""
    command = StandIn(tmp_path / "bin")
    monkeypatch.setattr(judge_claude_code, "COMMAND", str(command.path))

    def never(*args, **more):
        raise AssertionError("a judge reached through Claude Code went to Docent")

    monkeypatch.setattr(DocentBackend, "connect", never)
    return command


def _sent(client, jobs, **fields) -> str:
    """Send the form with its box ticked, wait for the run and return its page's address."""
    sent = client.post("/runs", data={"token": TOKEN, **DIRECT, "mine": "on", **fields})
    assert sent.status_code == 303, _text(sent)
    jobs.of(sent.headers["location"].rsplit("/", 1)[1]).thread.join(timeout=60)
    return sent.headers["location"]


def test_a_session_kept_on_this_machine_is_read_through_claude_code(settings, claude):
    client, jobs, own = _client(settings, claude_code=True)
    said = _upload(client, LOG).json()
    assert said["what"] == "Uploaded session 1 (kept on this machine)"
    # A run can be started on it from the page that brought it in, kept as it is.
    assert said["numbers"] == [1]
    page = _text(client.get("/sessions"))
    assert "A judge reached through Claude Code is the exception" in page

    # On the form it can be ticked, and the form says which judges can read it.
    form = _text(client.get("/new"))
    assert 'name=own value="1"> Uploaded session 1: 21 messages' in form
    assert "(kept on this machine: only a judge reached through Claude Code can read it)" in form
    assert (
        '<option value="claude-code-haiku-5.5/v0">claude-code-haiku-5.5 (through Claude Code;'
        " a trial: not one of the spec's candidates), prompts v0</option>" in form
    )
    assert "A judge reached through Claude Code has no collection." in form
    # Asked for from the list, the form picks such a judge and says why.
    started = client.post("/sessions/own", data={"token": TOKEN, "do": "run", "own": "1"})
    form = _text(client.get(started.headers["location"]))
    assert (
        "Kept on this machine: Uploaded session 1. Only a judge reached through Claude Code can"
        " read a session kept here, so one is picked below." in form
    )
    assert '<option value="claude-code-haiku-5.5/v0" selected>' in form
    assert re.search(r'name=own value="1" checked', form)
    assert '<div class="card ">Kept on this machine' in form  # said plainly: nothing is wrong

    # Another judge still can't read it, and its refusal names the two ways on.
    page = _text(client.get("/cost", params={**FORM, "own": "1"}))
    assert (
        "A run can't read Uploaded session 1 (kept on this machine): mark it on the list as one"
        " that may be sent, or pick a judge reached through Claude Code" in page
    )
    assert client.post("/runs", data={"token": TOKEN, **FORM, "own": "1"}).status_code == 409

    # The cost page says who is asked, who pays, and where the session goes.
    page = _text(client.get("/cost", params={**DIRECT, "own": "1"}))
    assert "in no Docent collection: it is asked through Claude Code on this machine." in page
    assert (
        "<b>Asked through Claude Code.</b> Claude Code 9.9.9 is signed in with a Claude plan."
        " A Claude plan isn't charged by the call" in page
    )
    assert "<span>expected at list price</span>" in page
    assert (
        "<input type=checkbox name=mine> These sessions may be sent to Anthropic under the login"
        " Claude Code has on this machine.</label>" in page
    )
    assert "Nothing is uploaded to Docent." in page and "used for training when" in page
    assert "Sending uploads the sessions to a Docent collection" not in page

    # Sending takes the box, each time: it isn't one of the choices the form keeps.
    refused = client.post("/runs", data={"token": TOKEN, **DIRECT, "own": "1"})
    assert refused.status_code == 409
    assert "Nothing was sent: tick that these sessions may be sent to Anthropic" in _text(refused)
    assert "name=mine" not in _text(refused) and not claude.asked and not jobs.current

    address = _sent(client, jobs, own="1")

    # It was read where it is: still kept on this machine, and never marked.
    entry = own.entry(1)
    assert not entry.may_send and entry.allowed == ""
    (run,) = list_runs(settings.data_dir / "judge-runs")
    assert run.session_ids == [entry.session_id] and run.about["via"] == "claude-code"
    assert run.about["collection_id"] is None and run.about["release"] == "own-sessions"
    assert claude.asked and all("<|T0B0; role: user|>" in asked["system"] for asked in claude.asked)
    assert not (settings.data_dir / "judge-runs" / run.name / ".claude-code").exists()
    page = _text(client.get(address))
    assert "claude-code-haiku-5.5 (through Claude Code; a trial" in page
    assert "Asked through Claude Code 9.9.9, signed in with a Claude plan." in page
    assert "went to Anthropic, and Docent was sent nothing." in page
    assert "A Claude plan isn't charged by the call: the run drew on the plan's usage." in page
    assert "<td>Claude Code</td>" in page  # who served each reading's calls
    assert '<h3 id="session-1">Uploaded session 1</h3><p>No deliveries. No move-ons.' in page
    assert "Open the collection in Docent" not in page and "Run these again" not in page
    assert entry.session_id not in page
    home = _text(client.get("/"))
    assert "claude-code-haiku-5.5, prompts v0" in home and "Uploaded session 1" in home

    # One whose license doesn't let it be passed on stays where it is, whichever judge asks.
    assert own.ready(direct=True) == {1: ""} and own.ready() == {1: "kept on this machine"}


def test_the_studys_sessions_can_be_read_through_claude_code_and_a_usage_limit_is_said(
    settings, claude
):
    client, jobs, _ = _client(settings, claude_code=True)
    page = _text(client.get("/cost", params={**DIRECT, "row": ["1", "2"]}))
    assert "reading calibration rows 1, 2 on the judge's own episodes" in page
    assert "name=mine" in page and "it is asked through Claude Code on this machine" in page

    claude.plan(**{"else": {"is_error": True, "result": LIMIT}})
    address = _sent(client, jobs, row=["1", "2"])

    page = _text(client.get(address))
    assert "Claude Code said the login had reached a usage limit" in page
    assert f"Claude Code said: {LIMIT}." in page
    assert "Not everything was read." in page and "Finished, not all read" in page
    # Nothing answered, so nothing of the sessions' labels is there to show.
    (run,) = list_runs(settings.data_dir / "judge-runs")
    assert len(run.about["failed"]) == len(claude.asked) > 0


def test_the_pages_say_how_claude_code_is_signed_in(settings, claude):
    client, _, _ = _client(settings, claude_code=True)
    home = _text(client.get("/"))
    assert "<li class=ok>Claude Code 9.9.9 is signed in with a Claude plan." in home
    assert "needs no Docent key" in home
    assert 'href="/check?judge=claude-code-haiku-5.5%2Fv0">Check Claude Code</a>' in home
    assert "a Claude plan isn't charged by the call" in home

    asked = {"judge": "claude-code-haiku-5.5/v0"}
    page = _text(client.get("/check", params=asked))
    assert "<h1>Claude Code check</h1>" in page and "draws on the plan's usage" in page
    assert "a@example.com" not in page  # nothing of the account but how it is signed in
    # A key's account is billed by the token, and the pages say so where it matters.
    claude.plan(signed_in="api_key")
    page = _text(client.get("/check", params=asked))
    assert "signed in with an API key" in page and "is billed by the token" in page
    page = _text(client.get("/cost", params={**DIRECT, "row": "1"}))
    assert "Each call is billed by the token, and the figures here are what to expect." in page
    assert "isn't charged by the call" not in page

    # Not signed in: the cost page says so, and nothing can be sent.
    claude.plan(signed_in="none")
    page = _text(client.get("/cost", params={**DIRECT, "row": "1"}))
    assert "Claude Code isn't signed in on this computer. Run claude in a terminal" in page
    assert "<button class=go disabled>Send to the judge</button>" in page
    refused = client.post("/runs", data={"token": TOKEN, **DIRECT, "row": "1", "mine": "on"})
    assert refused.status_code == 409 and "isn't signed in on this computer" in _text(refused)
    assert "Claude Code check" in _text(client.get("/check", params=asked))
    again, _, _ = _client(settings, claude_code=True)  # a page started now asks afresh
    home = _text(again.get("/"))
    assert "<li class=optional>Claude Code isn't signed in on this computer." in home
    assert "Only a judge reached through Claude Code needs it." in home
    assert not claude.asked


def test_where_claude_code_isnt_used_its_judges_arent_offered(settings, claude):
    client, jobs, _ = _client(settings)  # the pages as an app that hosts them has them

    home = _text(client.get("/"))
    assert "Claude Code" not in home
    form = _text(client.get("/new"))
    assert "claude-code-" not in form and "Claude Code" not in form
    assert "claude-haiku-5.5 (a trial: not one of the spec's candidates), prompts v0" in form
    page = _text(client.get("/cost", params={**DIRECT, "row": "1"}))
    assert "Claude-code-haiku-5.5 can't be run from here" in page
    refused = client.post("/runs", data={"token": TOKEN, **DIRECT, "row": "1", "mine": "on"})
    assert refused.status_code == 409 and not jobs.current and not claude.asked
    assert client.get("/check", params={"judge": "claude-code-haiku-5.5/v0"}).status_code == 404
    # A session kept on this machine is as it was: no run reads it, and the form says so.
    assert _upload(client, LOG).json()["numbers"] == []
    form = _text(client.get("/new"))
    assert 'name=own value="1" disabled> Uploaded session 1' in form
    assert "A judge reached through Claude Code" not in _text(client.get("/sessions"))
