"""Sessions brought in from outside SWE-chat (docs/judge-ui.md): a log uploaded as a file.
No model is called, and Docent and Hugging Face aren't reached."""

import json
import os
import re
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from test_judge_runner import Scripted, _full
from test_judge_ui import IDS, KEY, TOKEN, _pool, _text

from comprehension_analysis.config import load_settings
from comprehension_analysis.judge_runner import DocentBackend
from comprehension_analysis.judge_ui import own as own_module
from comprehension_analysis.judge_ui import runs
from comprehension_analysis.judge_ui.app import create_app
from comprehension_analysis.judge_ui.local import LocalError, LocalLogs
from comprehension_analysis.judge_ui.own import (
    MOST_IDS,
    UPLOADED,
    Log,
    OwnError,
    OwnSessions,
    clean_name,
    own_ids,
)
from comprehension_analysis.judge_ui.pool import PoolError
from comprehension_analysis.judge_ui.runs import Jobs, list_runs

FIXTURES = Path(__file__).parent / "fixtures"
LOG = (FIXTURES / "claude_code_session.jsonl").read_bytes()  # its session: fixture-session
# The study's release, as far as these tests go: one of its sessions has the day in front.
STUDY = ({*IDS, "2026-02-02-study-dated", "study-plain"}, {"sha256:hash-of-a-study-session"})
FORM = {"judge": "gpt-6.1-sol/v0", "episodes": "own", "collection": ""}
HEADERS = {"X-Judge-Token": TOKEN}


def _log(session: str) -> bytes:
    """The made-up log, as another session's."""
    return LOG.replace(b"fixture-session", session.encode())


class Silent(Scripted):
    """A judge that finds nothing, where `send_run` expects hosted Docent."""

    collection_id, url = "collection-9", "https://docent.example/dashboard/collection-9"

    def __init__(self):
        super().__init__({})
        self.uploaded, self.revision = [], ""

    def upload(self, sessions, revision):
        self.uploaded, self.revision = list(sessions), revision
        return len(sessions)


@pytest.fixture
def settings(tmp_path, monkeypatch):
    """A data folder with the calibration sessions converted, and a Docent key."""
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


def _own(settings, **more) -> OwnSessions:
    """The list of sessions brought in, with a stand-in for the study's release."""
    known = {"study": lambda settings: STUDY, "tokenizer": lambda: None, **more}
    return OwnSessions(settings, **known)


def _client(settings, own=None, **more) -> tuple[TestClient, Jobs, OwnSessions]:
    own = own or _own(settings)
    jobs = Jobs()
    more.setdefault("local", False)  # never the logs of the machine the tests run on
    app = create_app(
        settings, hosts=("testserver",), token=TOKEN, jobs=jobs, new_release=None, own=own, **more
    )
    return TestClient(app, follow_redirects=False), jobs, own


def _upload(client, data: bytes, name: str = "a session.jsonl", send: str = ""):
    return client.post(
        "/sessions/upload", params={"name": name, "send": send}, content=data, headers=HEADERS
    )


# A file


def test_an_uploaded_log_is_converted_and_kept_on_this_machine(settings, monkeypatch):
    judge = Silent()
    monkeypatch.setattr(DocentBackend, "connect", lambda settings, c, v, **more: judge)
    client, jobs, own = _client(settings)
    page = _text(client.get("/sessions"))
    assert "<h2 id=own>From a file of your own</h2>" in page and "None yet." in page
    assert "Kept on this machine until you say otherwise." in page and "(#134)" in page
    # Without a newer SWE-chat release the page has this list alone.
    assert "From a newer SWE-chat release" not in page and "Draw at random" not in page

    sent = _upload(client, LOG, name="../../my session (1).jsonl")

    assert sent.status_code == 200
    # No run can read it while it is kept here, so the page is given none to offer a run on.
    assert sent.json() == {
        "what": "Uploaded session 1 (kept on this machine)",
        "added": True,
        "numbers": [],
    }
    (entry,) = own.entries()
    assert (entry.name, entry.source, entry.label) == (
        "Uploaded session 1",
        UPLOADED,
        "my session (1).jsonl",
    )
    assert entry.origin_ids == ("fixture-session",) and not entry.may_send and entry.sendable
    assert (entry.messages, entry.human_turns, entry.month) == (21, 5, "2026-02")
    assert entry.tokens and entry.detail["bytes"] == len(LOG)
    # Kept apart from the study's data: the log as it came, and its conversion.
    folder = settings.data_dir / "own-sessions"
    assert (folder / "logs" / f"{entry.session_id}.jsonl").read_bytes() == LOG
    assert (folder / "intermediate" / "messages" / f"{entry.session_id}.parquet").exists()
    assert entry.session_id.startswith("up-") and "fixture" not in entry.session_id
    kept = settings.intermediate_dir / "messages"
    assert sorted(path.stem for path in kept.iterdir()) == sorted(IDS)

    page = _text(client.get("/sessions"))
    row = page.split("Uploaded session 1</label>")[1].split("</tr>")[0]
    assert "<td>my session (1).jsonl</td><td>2026-02</td>" in row
    assert "<td>Kept on this machine</td>" in row and 'href="/sessions/own/1">read' in row
    assert entry.session_id not in page and "fixture-session" not in page
    # It can be read as it was converted, with no judge's labels on it.
    read = _text(client.get("/sessions/own/1"))
    assert "<h1>Uploaded session 1</h1>" in read and "Add a color picker" not in read
    assert "class=judged" not in read and entry.session_id not in read
    assert client.get("/sessions/own/2").status_code == 404
    part = client.get("/sessions/own/1/part", params={"ref": "main:0", "part": "text"})
    assert part.status_code == 200 and part.text

    # No run reads it while it is kept on this machine, however the run is asked for.
    form = _text(client.get("/new"))
    assert "<div class=sub>From a file of your own</div>" in form
    assert 'name=own value="1" disabled> Uploaded session 1: 21 messages' in form
    assert "(kept on this machine)" in form
    started = client.post("/sessions/own", data={"token": TOKEN, "do": "run", "own": "1"})
    assert started.status_code == 303 and started.headers["location"] == "/new?from=list&own=1"
    form = _text(client.get(started.headers["location"]))
    assert "A run can't read Uploaded session 1 (kept on this machine)." in form
    assert "can be marked, on the list, as one that may be sent" in form
    page = _text(client.get("/cost", params={**FORM, "own": "1"}))
    assert "A run can't read Uploaded session 1 (kept on this machine)" in page
    refused = client.post("/runs", data={"token": TOKEN, **FORM, "own": "1"})
    assert refused.status_code == 409 and not judge.uploaded and not jobs.current

    # Marking it takes saying it is yours to send.
    refused = client.post("/sessions/own", data={"token": TOKEN, "do": "allow", "own": "1"})
    assert refused.status_code == 409 and "tick the box that says" in _text(refused)
    assert not own.entry(1).may_send
    marked = client.post(
        "/sessions/own", data={"token": TOKEN, "do": "allow", "own": "1", "mine": "on"}
    )
    assert "Uploaded session 1: may be sent." in _text(marked) and own.entry(1).may_send
    assert "<td>May be sent</td>" in _text(client.get("/sessions"))

    page = _text(client.get("/cost", params={**FORM, "own": "1"}))
    assert "reading uploaded session 1 on the judge's own episodes: all ten readings" in page
    assert "<td>Uploaded session 1</td>" in page
    sent = client.post("/runs", data={"token": TOKEN, **FORM, "own": "1"})
    assert sent.status_code == 303, _text(sent)
    jobs.of(sent.headers["location"].rsplit("/", 1)[1]).thread.join(timeout=30)

    # It went up under its own name for a release, and the run is kept with the others.
    assert judge.uploaded == [entry.session_id] and judge.revision == "own-sessions"
    (run,) = list_runs(settings.data_dir / "judge-runs")
    assert run.session_ids == [entry.session_id] and run.about["release"] == "own-sessions"
    page = _text(client.get(sent.headers["location"]))
    assert "on uploaded session 1, the judge's own episodes" in page
    assert '<h3 id="session-1">Uploaded session 1</h3><p>No deliveries. No move-ons.' in page
    assert "No rater has labeled sessions you brought in, so there is no score." in page
    assert "own=1" in page and entry.session_id not in page
    assert "Uploaded session 1" in _text(client.get("/"))
    opened = _text(client.get(f"{sent.headers['location']}/sessions/1"))
    assert "Uploaded session 1: what the judge said" in opened

    # Marked as kept here again, no further run reads it.
    client.post("/sessions/own", data={"token": TOKEN, "do": "keep", "own": "1"})
    assert not own.entry(1).may_send and own.entry(1).allowed == ""
    assert client.post("/runs", data={"token": TOKEN, **FORM, "own": "1"}).status_code == 409


def test_a_file_can_be_marked_as_it_comes_in_and_mixes_with_no_other_kind(settings):
    client, _, own = _client(settings)

    assert _upload(client, LOG, send="1").json()["what"] == "Uploaded session 1 (may be sent)"

    assert own.entry(1).may_send and own.entry(1).allowed
    page = _text(client.get("/cost", params={**FORM, "own": "1", "row": "1"}))
    assert "Pick sessions you brought in on their own: a run reads one kind" in page
    page = _text(client.get("/cost", params={**FORM, "own": "1", "episodes": "gold"}))
    assert "No rater has labeled sessions you brought in" in page
    assert "Pick at least one session" in _text(client.get("/cost", params={**FORM, "own": "7"}))


def test_what_isnt_a_session_a_run_could_read_is_left_out(settings, tmp_path, monkeypatch):
    client, _, own = _client(settings)
    first_line = LOG.splitlines()[1] + b"\n"  # what the human typed, and nothing after

    said = [
        _upload(client, data).json()["what"]
        for data in (
            LOG,
            LOG,  # the same log again
            b"notes from a meeting\n",
            b"",
            first_line,
            _log("study-plain"),
            _log("2026-05-05-study-dated"),  # the study's, whatever day is in front
            _log("study-dated"),
            _log("cal-one"),  # in the rating queue
            _log("someone-elses"),
        )
    ]

    study = "left out, in the study's release, where a rater may be asked to label it"
    assert said == [
        "Uploaded session 1 (kept on this machine)",
        "already Uploaded session 1",
        "left out, not a Claude Code log: the page reads the JSONL files Claude Code writes,"
        " one a session",
        "left out, not a Claude Code log: the page reads the JSONL files Claude Code writes,"
        " one a session",
        "left out, outside the study population: no human turn that the agent answered",
        study,
        study,
        study,
        study,
        "Uploaded session 2 (kept on this machine)",
    ]
    # Nothing is kept of a log that was left out.
    logs = settings.data_dir / "own-sessions" / "logs"
    assert sorted(path.stem for path in logs.iterdir()) == sorted(
        entry.session_id for entry in own.entries()
    )
    # A log goes by each ID it carries: one that was resumed carries two.
    resumed = LOG + _log("study-plain").splitlines()[3] + b"\n"
    assert set(own_ids(resumed)) == {"fixture-session", "study-plain"}
    assert _upload(client, resumed).json()["what"] == study

    # Too large a file is refused before it is read, or as soon as it has grown too large.
    monkeypatch.setattr("comprehension_analysis.judge_ui.app.MOST_BYTES", 1000)
    refused = _upload(client, LOG)
    assert refused.status_code == 413 and refused.json()["what"] == "left out, larger than 200 MB"
    # A form without the page's token brings nothing in.
    assert client.post("/sessions/upload", content=LOG).status_code == 403
    odd = client.post("/sessions/upload", content=LOG, headers={"X-Judge-Token": b"caf\xe9"})
    assert odd.status_code == 403 and len(own.entries()) == 2
    assert clean_name("C:\\Users\\me\\<my> log.jsonl") == "_my_ log.jsonl"
    assert clean_name("") == "a file"


def test_a_damaged_log_of_the_study_is_still_known_as_the_studys(settings):
    """The converter repairs a line that holds two records, and skips padding around one.
    The check against the study reads a log the same way, so such a log hides no ID."""
    client, _, own = _client(settings)
    lines = _log("study-plain").splitlines()
    joined = b"".join(lines) + b"\n"  # every record on one line
    padded = b"\n".join(b"\x00\x00" + line + b"\x00" for line in lines) + b"\n"
    assert own_ids(joined) == ("study-plain",) and own_ids(padded) == ("study-plain",)
    study = "left out, in the study's release, where a rater may be asked to label it"
    assert _upload(client, joined).json()["what"] == study
    assert _upload(client, padded).json()["what"] == study
    # A log whose entries carry no ID of their own has nothing to be checked by.
    records = [json.loads(line) for line in LOG.splitlines()]
    nameless = "\n".join(
        json.dumps({**record, "sessionId": ""} if "sessionId" in record else record)
        for record in records
    )
    assert own_ids(nameless.encode()) == ()
    assert _upload(client, nameless.encode() + b"\n").json()["what"] == (
        "left out, its log carries no ID of the session's own, so it can't be checked against"
        " the study's sessions"
    )
    assert not own.entries() and not list((settings.data_dir / "own-sessions" / "logs").iterdir())
    # The same damage in a log that isn't the study's: brought in, as the converter reads it.
    mine = b"".join(LOG.splitlines()) + b"\n"
    assert _upload(client, mine).json()["what"] == "Uploaded session 1 (kept on this machine)"
    assert own.entries()[0].origin_ids == ("fixture-session",)


def test_a_log_with_more_ids_than_one_sessions_has_is_left_out(settings):
    """A log's IDs are read to the end, not up to a number a study session's ID could sit
    past. A log with more of them than one session's has is left out whole."""
    client, _, own = _client(settings)

    def others(count: int) -> bytes:
        entries = [{"type": "system", "sessionId": f"other-{number}"} for number in range(count)]
        return "".join(json.dumps(entry) + "\n" for entry in entries).encode()

    # As the last ID a log may carry, the study's is still found.
    full = others(MOST_IDS - 1) + _log("study-plain")
    assert len(own_ids(full)) == MOST_IDS and own_ids(full)[-1] == "study-plain"
    assert _upload(client, full).json()["what"] == (
        "left out, in the study's release, where a rater may be asked to label it"
    )
    # Past that, reading stops, and the IDs that were read aren't taken for all of them.
    over = others(MOST_IDS + 1) + _log("study-plain")
    assert len(own_ids(over)) == MOST_IDS + 1 and "study-plain" not in own_ids(over)
    assert _upload(client, over).json()["what"] == (
        "left out, its log carries more than 64 sessions' IDs, so it isn't one session's log and"
        " can't be checked against the study's sessions"
    )
    # Nothing of either was kept.
    assert not own.entries() and not (settings.data_dir / "own-sessions" / "logs").exists()


def test_nothing_is_brought_in_without_the_studys_release_to_check_against(settings, tmp_path):
    def unreachable(settings):
        raise OSError(f"no route to the hub with {KEY}")

    client, _, own = _client(settings, own=_own(settings, study=unreachable))

    refused = _upload(client, LOG)

    assert refused.status_code == 409 and not own.entries()
    assert "the release couldn't be read from Hugging Face (OSError)" in refused.json()["what"]
    assert KEY not in refused.text
    # Nor into a folder that git tracks.
    (settings.data_dir / ".git").mkdir()
    with pytest.raises(OwnError, match="inside a git working tree"):
        _own(settings).add([Log(LOG, UPLOADED, "x.jsonl")])
    with pytest.raises(OwnError, match="no log to bring in"):
        _own(settings).add([])


def test_a_batch_cut_short_keeps_what_it_had_brought_in(settings, monkeypatch):
    own = _own(settings)
    convert, asked = own_module.convert_transcript, []

    def cut_short(path):
        asked.append(path)
        if len(asked) == 2:
            raise KeyboardInterrupt
        return convert(path)

    monkeypatch.setattr(own_module, "convert_transcript", cut_short)
    logs = [Log(_log(name), UPLOADED, f"{name}.jsonl") for name in ("one", "two", "three")]

    with pytest.raises(KeyboardInterrupt):
        own.add(logs)

    assert [entry.name for entry in own.entries()] == ["Uploaded session 1"]
    # Nothing is kept of the log it stopped in, and the list can be added to again.
    kept = settings.data_dir / "own-sessions" / "logs"
    assert [path.stem for path in kept.iterdir()] == [own.entry(1).session_id]
    assert own.add(logs[1:2]).outcomes == ["Uploaded session 2 (kept on this machine)"]


def test_a_session_is_removed_from_this_machine_for_good(settings, monkeypatch):
    monkeypatch.setattr(DocentBackend, "connect", lambda settings, c, v, **more: Silent())
    client, jobs, own = _client(settings)
    _upload(client, LOG, send="1")
    _upload(client, _log("another"), send="1")
    sent = client.post("/runs", data={"token": TOKEN, **FORM, "own": ["1", "2"]})
    jobs.of(sent.headers["location"].rsplit("/", 1)[1]).thread.join(timeout=30)
    first = own.entry(1)
    folder = settings.data_dir / "own-sessions"

    refused = client.post("/sessions/own", data={"token": TOKEN, "do": "remove", "own": "1"})

    assert refused.status_code == 409 and "it can't be undone" in _text(refused)
    assert own.entry(1) is not None
    page = _text(
        client.post(
            "/sessions/own", data={"token": TOKEN, "do": "remove", "own": "1", "sure": "on"}
        )
    )
    assert "Uploaded session 1 was removed from this machine." in page
    assert [entry.name for entry in own.entries()] == ["Uploaded session 2"]
    assert not list(folder.rglob(f"{first.session_id}*"))
    # What the list's file still holds of it says nothing of where it was from.
    kept = json.loads((folder / "own-sessions.json").read_text())["sessions"][0]
    assert kept["removed"] and kept["label"] == "" and kept["origin_ids"] == []
    # Its number isn't given to the next one, and a run already made keeps its labels.
    assert _upload(client, _log("a-third")).json()["what"].startswith("Uploaded session 3")
    page = _text(client.get(sent.headers["location"]))
    assert '<h3 id="session-1">Session 1 of this run</h3>' in page
    assert '<h3 id="session-2">Uploaded session 2</h3>' in page
    # With none ticked, nothing is changed.
    nothing = client.post("/sessions/own", data={"token": TOKEN, "do": "keep"})
    assert nothing.status_code == 409 and "tick at least one session" in _text(nothing)
    assert client.post("/sessions/own", data={"do": "keep", "own": "2"}).status_code == 403


def test_a_session_the_rating_queue_comes_to_list_is_a_queue_session(
    settings, tmp_path, monkeypatch
):
    monkeypatch.setattr(DocentBackend, "connect", lambda settings, c, v, **more: Silent())
    client, jobs, own = _client(settings)
    _upload(client, _log("later-sampled"), send="1")
    sent = client.post("/runs", data={"token": TOKEN, **FORM, "own": "1"})
    jobs.of(sent.headers["location"].rsplit("/", 1)[1]).thread.join(timeout=30)
    assert "No deliveries. No move-ons." in _text(client.get(sent.headers["location"]))

    # The queue lists sessions by SWE-chat's ID for them: the agent's own, a day in front.
    queue = tmp_path / "rating_queue.csv"
    queue.write_text(
        "session_id,calibration,sample\ncal-one,True,pilot\n2026-03-03-later-sampled,False,pilot\n"
    )
    monkeypatch.setattr(runs, "QUEUE", queue)

    page = _text(client.get(sent.headers["location"]))
    assert "No deliveries" not in page and "The judge's labels on this session aren't" in page
    assert client.get(f"{sent.headers['location']}/sessions/1").status_code == 403
    form = _text(client.get("/new"))
    assert 'name=own value="1" disabled> Uploaded session 1' in form
    assert "(in the rating queue now)" in form and own.ready()[1] == "in the rating queue now"
    assert client.post("/runs", data={"token": TOKEN, **FORM, "own": "1"}).status_code == 409


def test_a_log_converted_by_an_older_converter_is_converted_again(settings):
    own = _own(settings)
    own.add([Log(LOG, UPLOADED, "x.jsonl")], may_send=True)
    entry = own.entry(1)
    path = own.messages / f"{entry.session_id}.parquet"
    rows = pd.read_parquet(path)
    # As a converter from before local commands stopped being human turns wrote it.
    rows.loc[rows["kind"] == "local_command", ["kind", "is_human_turn"]] = ["slash_command", True]
    rows.to_parquet(path, index=False)
    assert own.ready() == {1: "converted by an older converter"}

    assert own.convert_again() == (True, "Converted 1 sessions.")

    assert own.ready() == {1: ""}
    # One that can no longer be converted keeps what it had.
    (own.logs / f"{entry.session_id}.jsonl").write_bytes(b"not a log any more\n")
    ok, said = own.convert_again()
    assert not ok and "1 couldn't be converted: what they had is as it was." in said
    assert path.exists() and own.entry(1) is not None


# Finding a session on this machine by its project's name


def _log_of(project: str, first: str, session: str) -> bytes:
    """A Claude Code log as the finder reads it: the fixture's, as a session of its own in a
    project of its own, with the human's first typed words changed. The fixture opens, as
    logs do, with a caveat the app wrote and a command's wrapper."""
    records = [json.loads(line) for line in LOG.decode().splitlines()]
    for record in records:
        if "sessionId" in record:
            record["sessionId"], record["cwd"] = session, project
    assert records[3]["message"]["content"] == "Add a retry to the fetch helper"
    records[3]["message"]["content"] = first
    return ("\n".join(json.dumps(record) for record in records) + "\n").encode()


LEDGER = "-home-Documents-Shed---Yard-Garden-Seed-Ledger"  # as Claude Code names the folder
TREE = "-home-Documents-Garden-Seed-Ledger--claude-worktrees-keen-tree"
IDS_HERE = [f"{n}{n}{n}{n}{n}{n}{n}{n}-aaaa-4bbb-8ccc-00000000000{n}" for n in range(1, 5)]


@pytest.fixture
def projects(tmp_path):
    """A home folder with Claude Code's logs of three projects in it."""
    home = tmp_path / "home"
    root = home / ".claude" / "projects"
    there = f"{home}/Documents/Shed - Yard/Garden Seed Ledger"
    tree = f"{home}/Documents/Garden Seed Ledger/.claude/worktrees/keen-tree"
    notice = "<system-reminder>\nThe app wrote this.\n</system-reminder>\n"
    long = notice + "Add the frost map " + "and more " * 30
    one, two, three, four = IDS_HERE
    files = {  # a file: what it holds, and when it was written
        f"{LEDGER}/{one}.jsonl": (
            _log_of(there, "Fix the spacing of the bean rows", one),
            1_000,
        ),
        f"{LEDGER}/{two}.jsonl": (_log_of(there, long, two), 2_000),
        # Not a session's own log: a subagent's sits below, and other files have other names.
        f"{LEDGER}/{two}/subagents/agent-1.jsonl": (b"{}\n", 2_500),
        f"{LEDGER}/notes.jsonl": (b"{}\n", 2_600),
        f"{TREE}/{three}.jsonl": (_log_of(tree, "Tidy the working tree", three), 3_000),
        f"-home-code-tidebot/{four}.jsonl": (
            _log_of(f"{home}/code/tidebot", "Make the bot answer faster", four),
            4_000,
        ),
    }
    for name, (data, written) in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        os.utime(path, (written, written))
    return LocalLogs(root, home)


def test_the_logs_on_this_machine_are_found_by_a_projects_name(projects):
    # Nothing typed: the projects worked in latest, each with its newest sessions.
    latest, more = projects.find()
    assert [project.name for project in latest] == [
        "tidebot",
        "Garden Seed Ledger (working tree keen-tree)",
        "Garden Seed Ledger",
    ]
    assert more == 0 and latest[0].path == "~/code/tidebot"
    # A name is met whatever joins its parts, and in any case: every word, in the folder.
    for typed in ("seed", "Garden Seed Ledger", "garden-seed-ledger", "SEED shed yard"):
        found, _ = projects.find(typed)
        assert [project.name for project in found][-1] == "Garden Seed Ledger", typed
    (project,) = projects.find("shed yard seed")[0]
    assert (project.path, project.count) == ("~/Documents/Shed - Yard/Garden Seed Ledger", 2)
    newest, older = project.logs
    # The newest first; a session's own logs only; how the human's first words start, after
    # a notice the app wrote, cut to a line.
    assert newest.session == "22222222-aaaa-4bbb-8ccc-000000000002"
    assert newest.key == f"{project.folder}/{newest.file}" and newest.size > 100
    assert newest.starts.startswith("Add the frost map and more") and newest.starts.endswith(
        "\u2026"
    )
    assert len(newest.starts) <= 111 and "The app wrote" not in newest.starts
    assert older.starts == "Fix the spacing of the bean rows"
    # The caveat and the command's wrapper ahead of them aren't the human's words.
    (tree,) = projects.find("keen tree")[0]
    assert tree.logs[0].starts == "Tidy the working tree"
    assert projects.find("no such project") == ([], 0)
    assert LocalLogs(projects.root / "missing").find() == ([], 0)
    assert not LocalLogs(projects.root / "missing").here and projects.where == "~/.claude/projects"


def test_a_found_log_is_read_by_its_key_and_nothing_else_is(projects):
    (project,) = projects.find("tidebot")[0]
    name, data = projects.read(project.logs[0].key)
    assert name == "44444444-aaaa-4bbb-8ccc-000000000004.jsonl" and b"tidebot" in data
    outside = projects.root.parent / "secret.jsonl"
    outside.write_text("{}")
    (
        projects.root / "-home-code-tidebot" / "55555555-aaaa-4bbb-8ccc-000000000005.jsonl"
    ).symlink_to(outside)
    for key in (
        "../secret.jsonl",
        "-home-code-tidebot/../../secret.jsonl",
        "-home-code-tidebot/notes.txt",
        "/etc/passwd",
        "-home-code-tidebot",
        "-home-code-tidebot/44444444-aaaa-4bbb-8ccc-000000000004.jsonl/x",
        "-home-code-tidebot/55555555-aaaa-4bbb-8ccc-000000000005.jsonl",  # a link out of the folder
        "-home-code-tidebot/66666666-aaaa-4bbb-8ccc-000000000006.jsonl",  # not there
    ):
        with pytest.raises(LocalError):
            projects.read(key)


def test_a_link_out_of_the_projects_folder_is_neither_listed_nor_read(projects):
    """Looking for a session reads how each log starts. That goes no further than the
    folder: not by a log that is a link, and not by a project's folder that is one."""
    elsewhere = projects.root.parent / "elsewhere"
    elsewhere.mkdir()
    private = _log_of("/somewhere/else", "A plan nobody asked to see", IDS_HERE[0])
    (elsewhere / "77777777-aaaa-4bbb-8ccc-000000000007.jsonl").write_bytes(private)
    linked_log = projects.root / "-home-code-tidebot" / "77777777-aaaa-4bbb-8ccc-000000000007.jsonl"
    linked_log.symlink_to(elsewhere / linked_log.name)
    (projects.root / "-home-code-linked").symlink_to(elsewhere, target_is_directory=True)

    (project,) = projects.find("tidebot")[0]
    assert project.count == 1 and [log.file for log in project.logs] == [
        "44444444-aaaa-4bbb-8ccc-000000000004.jsonl"
    ]
    assert projects.find("linked") == ([], 0)
    everything = [log for project in projects.find()[0] for log in project.logs]
    assert not any("nobody asked" in log.starts for log in everything)
    # A link that stays in the folder is a project like any other.
    (projects.root / "-home-code-again").symlink_to(
        projects.root / "-home-code-tidebot", target_is_directory=True
    )
    (again,) = projects.find("again")[0]
    assert again.count == 1 and again.logs[0].starts == "Make the bot answer faster"


def test_a_session_is_found_by_its_project_and_brought_in_from_the_page(settings, projects):
    client, _, own = _client(settings, local=projects)

    # The way there is on the form where sessions are picked, and on the bar.
    form = _text(client.get("/new"))
    assert '<a class=plain href="/sessions#add">Add a session</a>' in form
    assert '<a href="/sessions">Add sessions</a>' in form
    page = _text(client.get("/sessions"))
    assert "<h1>Add sessions</h1>" in page
    assert "<h3 id=add>Find a session on this machine</h3>" in page
    assert "Looks in ~/.claude/projects, where Claude Code keeps a log" in page
    assert "These are the projects worked in latest" in page and "<b>tidebot</b>" in page
    assert "<h3 id=file>Or choose a file yourself</h3>" in page
    # The ways to add a session lead the page.
    assert (
        '<p class=ways><a class=plain href="#add">Find a session on this machine</a>'
        '<a class=plain href="#file">Choose a log file</a></p>' in page
    )

    # What the box asks for while someone types: the matching projects, to tick.
    found = _text(client.get("/sessions/find", params={"q": "seed yard"}))
    assert "<b>Garden Seed Ledger</b>" in found and "tidebot" not in found
    assert "~/Documents/Shed - Yard/Garden Seed Ledger, 2 sessions" in found
    assert "<td class=starts>Fix the spacing of the bean rows</td>" in found
    assert 'name=find value="seed yard"' in found and "<html" not in found
    assert "No project on this machine goes by that name" in _text(
        client.get("/sessions/find", params={"q": "zzz"})
    )
    # The same, without scripts: the box is a form, and the page comes back with it.
    assert "<b>Garden Seed Ledger</b>" in _text(
        client.get("/sessions", params={"find": "seed yard"})
    )
    keys = re.findall(r'name=log value="([^"]+)"', found)
    assert len(keys) == 2 and all(key.startswith("-home-Documents-Shed---Yard-") for key in keys)

    # Nothing ticked, or without the page's token: nothing is brought in.
    none = client.post("/sessions/find", data={"token": TOKEN, "find": "seed"})
    assert none.status_code == 409 and "tick at least one session" in none.text
    assert client.post("/sessions/find", data={"log": keys}).status_code == 403
    assert not own.entries()

    # Ticked: read where Claude Code keeps it, converted, and kept on this machine.
    done = client.post("/sessions/find", data={"token": TOKEN, "log": keys[:1], "find": "seed"})
    assert done.status_code == 200
    page = _text(done)
    assert "Brought in from this machine." in page
    assert "Session 1: Uploaded session 1 (kept on this machine)." in page
    # No run can read it while it is kept here: the page says what to do, and offers no run.
    assert "To run a judge on them, tick them on the list below and choose They may be sent" in page
    assert 'href="/new?from=list' not in page
    (entry,) = own.entries()
    assert (entry.name, entry.label, entry.may_send) == (
        "Uploaded session 1",
        "22222222-aaaa-4bbb-8ccc-000000000002.jsonl",
        False,
    )
    # It is marked as on the list, and can't be ticked again; the other one can, to be sent.
    again = _text(client.get("/sessions/find", params={"q": "seed yard"}))
    assert "on the list as Uploaded session 1" in again
    assert re.findall(r'name=log value="([^"]+)"', again) == keys[1:]
    sent = client.post("/sessions/find", data={"token": TOKEN, "log": keys[1:], "send": "on"})
    assert "Session 1: Uploaded session 2 (may be sent)." in _text(sent)
    assert [e.may_send for e in own.entries()] == [False, True]
    # One that may be sent can be run on at once, ticked on the form.
    assert '<a class=go href="/new?from=list&own=2">Start a run on these</a>' in _text(sent)
    form = _text(client.get("/new", params={"from": "list", "own": "2"}))
    assert re.search(r"<input type=checkbox name=own value=\"?2\"? checked", form)

    # A key that isn't one of the logs listed brings nothing in: not the listed ones
    # ticked with it either.
    for key in ("../x.jsonl", "-home-code-tidebot/notes.txt"):
        refused = client.post("/sessions/find", data={"token": TOKEN, "log": [key]})
        assert refused.status_code == 409 and "isn't one of the logs listed" in _text(refused)
    (bot,) = re.findall(r'name=log value="([^"]+)"', _text(client.get("/sessions/find?q=tidebot")))
    refused = client.post("/sessions/find", data={"token": TOKEN, "log": [bot, "../x.jsonl"]})
    assert refused.status_code == 409 and len(own.entries()) == 2


def test_ticked_logs_are_read_one_at_a_time(settings, projects, monkeypatch):
    """Twenty logs of 200 MB each are not held in memory together: each is read, kept and
    let go of before the next. One that went away meanwhile is left out, and says so."""
    client, _, own = _client(settings, local=projects)
    found = _text(client.get("/sessions/find", params={"q": ""}))
    keys = re.findall(r'name=log value="([^"]+)"', found)
    assert len(keys) == 4
    batches, read = [], projects.read

    def add(logs, may_send=False, keep=own.add):
        batches.append(len(logs))
        return keep(logs, may_send)

    def gone_meanwhile(key):
        if key == keys[1]:
            raise LocalError("that log isn't there any more")
        return read(key)

    monkeypatch.setattr(own, "add", add)
    monkeypatch.setattr(projects, "read", gone_meanwhile)
    page = _text(client.post("/sessions/find", data={"token": TOKEN, "log": keys}))
    assert batches == [1, 1, 1]
    assert "Session 2: left out, that log isn't there any more." in page
    assert [note.split(":")[0] for note in re.findall(r"Session \d: [^<]+", page)] == [
        "Session 1",
        "Session 2",
        "Session 3",
        "Session 4",
    ]
    assert len(own.entries()) == 3


def test_the_ways_to_add_a_session_come_before_the_lists(settings, projects):
    pool = _pool(settings)
    client, _, own = _client(settings, local=projects, pool=pool)

    def order(page: str, *parts: str) -> None:
        places = [page.index(part) for part in parts]
        assert places == sorted(places), list(zip(parts, places, strict=True))

    # Bringing a session in is what the page is opened for: the search comes first, then the
    # file, then what has been brought in, and the newer release's sessions after those.
    page = _text(client.get("/sessions"))
    order(
        page,
        "<h1>Add sessions</h1>",
        "<p class=ways>",
        "<h2 id=own>",
        "Kept on this machine until you say otherwise.",  # read before anything is ticked
        "<h3 id=add>Find a session on this machine</h3>",
        "<h3 id=file>Or choose a file yourself</h3>",
        "<h3 id=list>On the list</h3>",
        "<h2 id=release>",
        "<h3 id=draw>Add sessions</h3>",
    )
    assert '<a class=plain href="#release">Take from a newer SWE-chat release</a>' in page
    # With nothing on either list the page doesn't count them. The release's empty list
    # points at its own way to add, not at the search.
    assert "On the lists now" not in page
    assert 'None yet. <a href="#draw">Add one</a>.' in page

    # Each list is further down, so the top of the page says what is on them and leads there.
    found = _text(client.get("/sessions/find", params={"q": "seed yard"}))
    keys = re.findall(r'name=log value="([^"]+)"', found)
    kept = _text(client.post("/sessions/find", data={"token": TOKEN, "log": keys[:1]}))
    assert '<p class=note>On the lists now: <a href="#list">1 brought in</a>.</p>' in kept
    # One kept on this machine is marked on the list, which the note leads to.
    assert 'choose They may be sent. <a href="#list">To the list</a>' in kept
    client.post("/sessions/draw", data={"token": TOKEN, "count": "2"})
    page = _text(client.get("/sessions"))
    assert (
        'On the lists now: <a href="#list">1 brought in</a> and'
        ' <a href="#release">2 from the newer release</a>.' in page
    )
    assert "A page names one by its number on this list." in page.split("<h3 id=list>")[1]

    # Where nothing can be brought in from the page, the release's sessions keep first place.
    own.can_add = False
    order(_text(client.get("/sessions")), "<h2 id=release>", "<h2 id=own>")


def test_a_machine_without_claude_codes_folder_has_the_file_alone(settings, tmp_path):
    client, _, _ = _client(settings, local=LocalLogs(tmp_path / "nowhere"))
    page = _text(client.get("/sessions"))
    assert "Find a session on this machine" not in page
    assert "<h3 id=add>Bring in a file</h3>" in page
    assert client.get("/sessions/find").status_code == 404
    assert (
        client.post("/sessions/find", data={"token": TOKEN, "log": ["a/b.jsonl"]}).status_code
        == 404
    )


def test_the_pages_without_a_list_of_sessions_brought_in(settings):
    app = create_app(settings, hosts=("testserver",), token=TOKEN, new_release=None, own=False)
    client = TestClient(app)

    form = _text(client.get("/new"))
    assert "Add sessions" not in form and "Add a session" not in form
    assert client.get("/sessions/find").status_code == 404
    assert client.get("/sessions").status_code == 404
    assert client.post("/sessions/upload", content=LOG, headers=HEADERS).status_code == 404
    assert client.get("/sessions/own/1").status_code == 404
    assert isinstance(OwnError("x"), PoolError)
