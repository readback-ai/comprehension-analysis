"""Sessions brought in from outside SWE-chat (docs/judge-ui.md): a log uploaded as a file.
No model is called, and Docent and Hugging Face aren't reached."""

import json
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from test_judge_runner import Scripted, _full
from test_judge_ui import IDS, KEY, TOKEN, _text

from comprehension_analysis.config import load_settings
from comprehension_analysis.judge_runner import DocentBackend
from comprehension_analysis.judge_ui import own as own_module
from comprehension_analysis.judge_ui import runs
from comprehension_analysis.judge_ui.app import create_app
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
    assert sent.json() == {"what": "Uploaded session 1 (kept on this machine)", "added": True}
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


def test_the_pages_without_a_list_of_sessions_brought_in(settings):
    app = create_app(settings, hosts=("testserver",), token=TOKEN, new_release=None, own=False)
    client = TestClient(app)

    assert "New sessions" not in _text(client.get("/new"))
    assert client.get("/sessions").status_code == 404
    assert client.post("/sessions/upload", content=LOG, headers=HEADERS).status_code == 404
    assert client.get("/sessions/own/1").status_code == 404
    assert isinstance(OwnError("x"), PoolError)
