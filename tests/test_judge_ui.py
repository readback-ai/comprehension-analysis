"""The judge pages (docs/judge-ui.md): a run started from a form and read back in a browser.
No model is called and Docent isn't reached: a stand-in answers as gold has it."""

import json
import re
import threading
from html import unescape

import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_judge_readings import GOLD, _rows
from test_judge_runner import AsGold, Client, Scripted, _full

from comprehension_analysis.config import load_settings
from comprehension_analysis.judge_runner import CANDIDATES, DocentBackend, plan_run, send_run
from comprehension_analysis.judge_ui import runs
from comprehension_analysis.judge_ui.app import add_judge_routes, create_app
from comprehension_analysis.judge_ui.pages import main_messages
from comprehension_analysis.judge_ui.place import Place, Viewer
from comprehension_analysis.judge_ui.runs import (
    Jobs,
    Run,
    calibration_ids,
    list_runs,
    session_names,
)

SOL = CANDIDATES["gpt-6.1-sol"]
IDS = ["cal-one", "cal-two", "cal-three"]
TOKEN = "the-pages-token"
KEY = "a-secret-docent-key"
FORM = {"judge": "gpt-6.1-sol/v0", "row": ["1", "2"], "episodes": "own", "collection": ""}


class StandIn(AsGold):
    """A judge that answers as gold has it, where `send_run` expects hosted Docent."""

    collection_id = "collection-1"
    url = "https://docent.example/dashboard/collection-1"

    def __init__(self, wait: threading.Event | None = None, **more):
        super().__init__(**more)
        self.wait, self.uploaded = wait, []

    def upload(self, sessions, revision):
        self.uploaded = list(sessions)
        return len(sessions)

    def read(self, calls):
        if self.wait is not None:
            self.wait.wait(timeout=30)
        return super().read(calls)


@pytest.fixture
def settings(tmp_path, monkeypatch):
    """A data folder with three calibration sessions, converted, and a Docent key."""
    data = tmp_path / "data"
    messages = data / "intermediate" / "messages"
    messages.mkdir(parents=True)
    for session_id in IDS:
        _full(_rows()).to_parquet(messages / f"{session_id}.parquet", index=False)
    sample = tmp_path / "pilot_sample.csv"
    sample.write_text(
        "session_id,role\n" + "".join(f"{sid},calibration\n" for sid in IDS) + "drawn-one,drawn\n"
    )
    monkeypatch.setattr(runs, "PILOT_SAMPLE", sample)
    monkeypatch.setattr(runs, "QUEUE", tmp_path / "rating_queue.csv")  # not seeded here
    environ = {"CA_DATA_DIR": str(data), "DOCENT_API_KEY": KEY}
    return load_settings(env_file=tmp_path / "no.env", environ=environ)


@pytest.fixture
def judge(monkeypatch):
    backend = StandIn(usage={"input_tokens": 1000, "output_tokens": 200})
    monkeypatch.setattr(DocentBackend, "connect", lambda settings, c, v, **more: backend)
    return backend


def _client(settings, **more) -> tuple[TestClient, Jobs]:
    jobs = Jobs()
    app = create_app(settings, hosts=("testserver",), token=TOKEN, jobs=jobs, **more)
    return TestClient(app, follow_redirects=False), jobs


def _send(client, jobs, **fields) -> str:
    """Send the form and wait for the run to end. Returns the run's page address."""
    sent = client.post("/runs", data={"token": TOKEN, **FORM, **fields})
    assert sent.status_code == 303, _text(sent)
    jobs.of(sent.headers["location"].rsplit("/", 1)[1]).thread.join(timeout=30)
    return sent.headers["location"]


def _text(response) -> str:
    """A page as it reads: an apostrophe is an apostrophe."""
    return unescape(response.text)


def _no_id(page: str) -> bool:
    return not any(session_id in page for session_id in IDS) and KEY not in page


def test_the_first_page_says_what_a_run_needs(settings, tmp_path):
    client, _ = _client(settings)

    page = _text(client.get("/"))

    assert "A Docent key is in your .env." in page
    assert "The 3 calibration sessions are converted and current." in page
    assert "Prompt versions here: gpt-6.1-sol: v0." in page
    assert "No label export on this machine." in page and "No runs yet." in page
    assert "Convert the calibration sessions now" not in page and _no_id(page)

    # Without a key, and with a session the current converter didn't write.
    (settings.intermediate_dir / "messages" / "cal-two.parquet").unlink()
    bare = load_settings(
        env_file=tmp_path / "no.env", environ={"CA_DATA_DIR": str(settings.data_dir)}
    )
    page = _text(_client(bare)[0].get("/"))
    assert "No Docent key." in page and "DOCENT_API_KEY=..." in page
    assert "2 of 3 calibration sessions are converted by the current converter." in page
    assert "Convert the calibration sessions now" in page


def test_the_form_offers_the_calibration_rows_and_working_out_the_cost_sends_nothing(
    settings, monkeypatch
):
    monkeypatch.setattr(DocentBackend, "connect", lambda *a, **k: pytest.fail("connected"))
    client, _ = _client(settings)

    form = _text(client.get("/new"))
    assert all(f"Row {row} (calibration)" in form for row in (1, 2, 3))
    assert "Only the calibration sessions can be picked here" in form
    # Reading on the raters' episodes needs the label export, which isn't here.
    assert re.search(r'value="gold" disabled> The raters\' agreed ones', form) and _no_id(form)

    page = _text(client.get("/cost", params=FORM))
    assert "calls to the model" in page and "Send to the judge" in page
    assert "<span>expected</span>" in page and "<span>at the very most</span>" in page
    assert "Expected is the input at list price. Answers add little" in page
    assert "calibration rows 1, 2 on the judge's own episodes: all ten readings" in page
    assert "Row 1 (calibration)" in page and "Row 3 (calibration)" not in page
    assert page.count("<b>20</b>") == 1 and _no_id(page)  # ten readings of two sessions
    # The choices travel with the button, and nothing was written.
    assert '<input type=hidden name="row" value="2">' in page
    assert not (settings.data_dir / "judge-runs").exists()

    # A form that can't be a run comes back with what to change.
    page = _text(client.get("/cost", params={**FORM, "row": []}))
    assert "Pick at least one session" in page and "Work out the cost" in page
    page = _text(client.get("/cost", params={**FORM, "episodes": "gold"}))
    assert "No gold_labels table" in page
    page = _text(client.get("/cost", params={**FORM, "collection": "someone-elses"}))
    assert "Pick a new collection, or one of an earlier run" in page


def test_a_run_is_sent_in_the_background_and_its_page_shows_what_the_judge_said(settings, judge):
    client, jobs = _client(settings)

    where = _send(client, jobs)

    assert judge.uploaded == ["cal-one", "cal-two"] and len(judge.sent) == 10
    (run,) = list_runs(settings.data_dir / "judge-runs")
    assert where == f"/runs/{run.name}" and run.about["calls"] == 20 and run.finished
    assert run.about["collection_url"] == judge.url and run.about["failed"] == []
    page = _text(client.get(where))
    assert "Finished" in page and "calibration rows 1, 2, the judge's own episodes" in page
    # What it cost: twenty calls of 1,000 tokens in and 200 out, at list price.
    assert "<b>20</b><span>calls answered</span>" in page and "<b>$0.08</b>" in page
    assert page.index("What the judge said") < page.index("Cost by reading")
    # What the judge said, by row: boundaries, the metrics in the codebook's words, M4.
    assert '<h3 id="session-1">Row 1 (calibration)</h3>' in page
    assert '<h3 id="session-2">Row 2 (calibration)</h3>' in page and 'href="#session-2"' in page
    assert "Deliveries at [3], [5], [7], [8], [10]. Move-ons at [9]." in page
    assert "<td>[3]</td><td>No</td><td></td><td></td><td>Substantive</td><td>Specific</td>" in page
    assert "<td>[4]</td><td></td><td>Question</td><td>Yes</td><td>No</td>" in page
    assert "Test weakening or gaming" in page and "The judge's reasons" in page
    # Its reasons, with each message as the tables name it.
    assert "<b>Segmentation: deliveries and move-ons</b> <span class=ref>move-on [9]</span>" in page
    assert "<b>M1 Response to delivery</b> <span class=ref>[3]</span> Substantive" in page
    assert "Overclaim: Yes, Visible: Yes, Caught: No" in page and "T0B" not in page
    assert "Present: Yes, Visible: Yes, Addressed: No" in page
    assert "Don't paste them" in page.replace("don't", "Don't") and _no_id(page)
    # No label export here, so no score; the run can be gone on with in its collection.
    assert "There is no label export on this machine, so the run can't be scored here." in page
    assert "Run these again in the same collection" in page and "collection=collection-1" in page
    assert f'href="{judge.url}"' in page

    assert client.get(f"{where}/status").json()["running"] is False
    home = _text(client.get("/"))
    assert f'href="{where}"' in home and "Calibration rows 1, 2" in home and _no_id(home)
    # The form filled as that run was, for its collection.
    again = _text(client.get("/new", params={**FORM, "collection": "collection-1"}))
    assert re.search(r'value="collection-1" selected>The collection of the', again)
    assert 'value="3"> Row 3' in again and 'value="2" checked> Row 2' in again
    # Left alone, the form picks a new collection. In an earlier one a run can cost less.
    assert 'value="" selected>A new collection' in _text(client.get("/new"))
    less = "what Docent has already answered there isn't asked or paid for again"
    assert less in _text(client.get("/cost", params={**FORM, "collection": "collection-1"}))
    assert less not in _text(client.get("/cost", params=FORM))


def test_a_form_without_the_pages_token_starts_nothing(settings, judge):
    client, jobs = _client(settings)

    for token in ({}, {"token": "a-guess"}):
        assert client.post("/runs", data={**FORM, **token}).status_code == 403
        assert client.post("/convert", data=token).status_code == 403
    assert jobs.current is None and not judge.sent
    # Nor does a request that reaches the app under another site's name.
    assert client.get("/", headers={"host": "other.example"}).status_code == 400


def test_one_run_at_a_time(settings, monkeypatch):
    hold = threading.Event()
    backend = StandIn(wait=hold)
    monkeypatch.setattr(DocentBackend, "connect", lambda settings, c, v, **more: backend)
    client, jobs = _client(settings)

    first = client.post("/runs", data={"token": TOKEN, **FORM})
    name = first.headers["location"].rsplit("/", 1)[1]
    try:
        page = _text(client.get(first.headers["location"]))
        assert "Running" in page and f"/runs/{name}/status" in page
        assert _text(client.get("/")).count("A run is in progress") == 1
        assert "This one can be sent when it has finished" in _text(
            client.get("/cost", params=FORM)
        )
        second = client.post("/runs", data={"token": TOKEN, **FORM})
        assert second.status_code == 409 and "Nothing was sent: a run is in progress" in _text(
            second
        )
    finally:
        hold.set()
    jobs.of(name).thread.join(timeout=30)
    status = client.get(f"/runs/{name}/status").json()
    assert status["running"] is False and "m5: reading 2 of 2 sessions" in status["lines"]
    assert len(list_runs(settings.data_dir / "judge-runs")) == 1


def test_a_run_that_cant_start_says_why(settings, monkeypatch):
    def refuse(settings, candidate, version, **more):
        raise RuntimeError(f"401 for the key {KEY}")

    monkeypatch.setattr(DocentBackend, "connect", refuse)
    client, jobs = _client(settings)

    page = _text(client.get(_send(client, jobs)))

    assert "The run stopped: 401 for the key ***" in page and "A run that didn't start" in page
    assert not (settings.data_dir / "judge-runs").exists() and _no_id(page)
    # A limit on what one run may cost: nothing over it is sent.
    client, jobs = _client(settings, max_usd=0.001)
    assert "over this page's limit of $0.00" in _text(client.get("/cost", params=FORM))
    refused = client.post("/runs", data={"token": TOKEN, **FORM})
    assert refused.status_code == 409 and "Nothing was sent" in _text(refused)


def test_a_failed_reading_and_a_run_that_didnt_end_are_shown_as_such(settings, monkeypatch):
    backend = StandIn(fail={"m5"})
    monkeypatch.setattr(DocentBackend, "connect", lambda settings, c, v, **more: backend)
    client, jobs = _client(settings)

    where = _send(client, jobs, row=["2"])

    page = _text(client.get(where))
    assert "Failed: m5 on Row 2 (calibration): the model returned nothing" in page
    assert "Finished" in page

    # A run whose program stopped before the end: its record has no end.
    (run,) = list_runs(settings.data_dir / "judge-runs")
    about = {key: value for key, value in run.about.items() if key != "finished"}
    (run.folder / "run.json").write_text(json.dumps(about))
    page = _text(client.get(where))
    assert "Interrupted" in page and "didn't reach its end" in page
    assert "Run these again in the same collection" in page
    assert client.get("/runs/no-such-run").status_code == 404
    assert client.get("/runs/..%2F..%2Fsecrets").status_code == 404


def test_labels_outside_the_calibration_sessions_are_shown_only_when_asked_for(settings, judge):
    """A rater who hasn't finished a session mustn't see the judge's labels on it."""
    messages = settings.intermediate_dir / "messages"
    _full(_rows()).to_parquet(messages / "a-queue-session.parquet", index=False)
    plan = plan_run(settings, SOL, "v0", ["cal-one", "a-queue-session"], "own")
    # (A folder of an earlier second: a run goes by the second it started in.)
    earlier = settings.data_dir / "judge-runs" / "gpt-6.1-sol-v0-20261130T120000Z"
    _, folder = send_run(plan, settings, folder=earlier, say=lambda line: None)
    assert session_names(plan.session_ids) == {
        "cal-one": "Row 1 (calibration)",
        "a-queue-session": "Session 2 of this run",
    }

    page = _text(_client(settings)[0].get(f"/runs/{folder.name}"))

    assert '<h3 id="session-1">Row 1 (calibration)</h3><p>Deliveries at' in page
    hidden = page.split('<h3 id="session-2">Session 2 of this run</h3>')[1]
    assert hidden.startswith("<p class=hidden-labels>The judge's labels on this session aren't")
    assert page.count("Deliveries at") == 1 and "a-queue-session" not in page
    assert "The score isn't shown" in page and "Run these again" not in page
    # Nor is the way to its collection, where Docent shows every session's answers.
    assert "Open the collection in Docent" not in page
    # Nor which readings were sent: a verifier that ran says its detector found something.
    assert "Cost by reading" not in page and "m3_verifier" not in page
    # The costs are the run's, and are shown; the first page counts the session, unnamed.
    assert "<b>20</b><span>calls answered</span>" in page
    home = _text(_client(settings)[0].get("/"))
    assert "Calibration row 1 and 1 session outside calibration" in home

    # A run on calibration sessions alone, made in the same collection (the stand-in has
    # one). The collection holds the other run's answers too, so the way to it is closed
    # from this run as well: its link, its address in the progress, and a run in it.
    client, jobs = _client(settings)
    address = _send(client, jobs, collection="")
    page = _text(client.get(address))
    assert page.count("Deliveries at") == 2 and "Cost by reading" in page
    assert "Open the collection in Docent" not in page and "Run these again" not in page
    assert "collection-1" not in page
    lines = client.get(f"{address}/status").json()["lines"]
    assert lines and not any("collection-1" in line for line in lines)
    assert "collection-1" not in _text(client.get("/new"))
    refused = _text(client.get("/cost", params={**FORM, "collection": "collection-1"}))
    assert "Pick a new collection, or one of an earlier run" in refused
    sent = client.post("/runs", data={"token": TOKEN, **FORM, "collection": "collection-1"})
    assert sent.status_code == 409 and "Nothing was sent" in _text(sent)

    # Whoever isn't rating it says so when starting the page.
    open_client = _client(settings, all_sessions=True)[0]
    page = _text(open_client.get(f"/runs/{folder.name}"))
    assert page.count("Deliveries at") == 2 and "a-queue-session" not in page
    assert "Open the collection in Docent" in page and "Cost by reading" in page
    assert "Open the collection in Docent" in _text(open_client.get(address))
    assert 'value="collection-1"' in _text(open_client.get("/new"))


def test_sessions_go_by_their_rows_in_the_rater_tool(settings, tmp_path, monkeypatch):
    """Row 2 here is Row 2 on the rater tool's notes page: the rating queue's rows, which
    aren't in the order of the calibration pick."""
    assert calibration_ids() == IDS  # before the queue is seeded: the pilot sample's order

    queue = tmp_path / "rating_queue.csv"
    queue.write_text(
        "session_id,calibration,sample\n"
        "cal-three,True,pilot\ncal-one,True,pilot\ndrawn-one,False,pilot\ncal-two,True,pilot\n"
    )
    monkeypatch.setattr(runs, "QUEUE", queue)

    assert calibration_ids() == ["cal-three", "cal-one", "cal-two"]
    assert session_names(["cal-one", "drawn-one", "cal-two", "elsewhere"]) == {
        "cal-one": "Row 2 (calibration)",
        "drawn-one": "Row 3 (queue)",
        "cal-two": "Row 4 (calibration)",
        "elsewhere": "Session 4 of this run",
    }
    client, _ = _client(settings)
    form = _text(client.get("/new"))
    assert all(f'value="{row}" checked> Row {row} (calibration)' in form for row in (1, 2, 4))
    assert "Row 3" not in form
    page = _text(client.get("/cost", params={**FORM, "row": ["4"]}))
    assert "calibration row 4 on the judge's own episodes" in page and _no_id(page)
    # A row that isn't a calibration session's can't be asked for.
    page = _text(client.get("/cost", params={**FORM, "row": ["3"]}))
    assert "Pick at least one session" in page


def test_another_app_hosts_the_pages_in_a_place_of_its_own(settings, judge):
    """The pages under a prefix, for viewers the app names: one who has finished the first
    session and one who hasn't. What a run said is kept from the second, with its progress."""

    class Hosted(Place):
        links = (("Rating queue", "/queue"),)
        shows_collection = False

        def viewer(self, request):
            name = request.headers.get("x-rater", "")
            finished = {"ana": {"cal-one"}}.get(name, set())
            return Viewer(
                sees=lambda session_id: session_id in finished,
                may_run=bool(name),
                hidden_reason="You see the judge's labels once you have finished pass 2.",
                name=name,
            )

        def token(self, request):
            return "token-of-" + request.headers.get("x-rater", "")

        def started_by(self, name):
            return "ana"

    jobs = Jobs()
    app = FastAPI()
    add_judge_routes(app, Hosted(settings, jobs=jobs), prefix="/judge")
    ana = TestClient(app, headers={"x-rater": "ana"}, follow_redirects=False)
    bo = TestClient(app, headers={"x-rater": "bo"}, follow_redirects=False)

    home = _text(ana.get("/judge/"))
    assert '<a href="/judge/new">Start a run</a><a href="/queue">Rating queue</a>' in home
    assert TestClient(app).get("/judge/new").status_code == 403  # no one is signed in
    # A form carries its own viewer's token: another's starts nothing.
    fields = {**FORM, "row": ["1"]}
    assert bo.post("/judge/runs", data={"token": "token-of-ana", **fields}).status_code == 403
    sent = ana.post("/judge/runs", data={"token": "token-of-ana", **fields})
    assert sent.status_code == 303 and sent.headers["location"].startswith("/judge/runs/")
    where = sent.headers["location"]
    jobs.of(where.rsplit("/", 1)[1]).thread.join(timeout=30)

    page = _text(ana.get(where))
    assert "Deliveries at [3], [5]" in page and "Cost by reading" in page
    assert "by ana, ended" in page and "Open the collection in Docent" not in page
    assert "m5: reading 1 of 1 sessions" in page
    assert "m5: reading 1 of 1 sessions" in ana.get(f"{where}/status").json()["lines"]

    page = _text(bo.get(where))
    assert "You see the judge's labels once you have finished pass 2." in page
    assert "Deliveries at" not in page and "Cost by reading" not in page
    assert "reading 1 of 1 sessions" not in page and "Not shown: which readings were sent" in page
    assert bo.get(f"{where}/status").json() == {"running": False, "lines": [], "steps": 0}
    assert _no_id(page)


def test_the_score_is_shown_when_the_label_export_is_here(settings, judge):
    export = settings.data_dir / "labels" / "export"
    export.mkdir(parents=True)
    gold = [
        {"session_id": sid, "sample": "calibration", "field": field, "ref": ref, "value": value}
        for sid in IDS
        for (field, ref), value in GOLD.items()
    ]
    pd.DataFrame(gold).to_csv(export / "gold_labels.csv", index=False)
    client, jobs = _client(settings)
    assert "The label export is here" in _text(client.get("/"))
    assert 'value="gold"> The raters' in _text(client.get("/new"))

    page = _text(client.get(_send(client, jobs, episodes="gold", row=["1", "2", "3"])))

    assert "the 3 calibration sessions, the raters' episodes" in page
    score = page.split("<h2 id=score>Score against the raters</h2>")[1]
    assert "Sessions scored: 3 (3 calibration)" in score and "Metrics on gold episodes" in score


def test_converting_and_checking_docent_from_the_page(settings, monkeypatch):
    asked = []

    def convert(session_ids):
        asked.append(list(session_ids))
        return True, f"Converted 3 sessions with the key {KEY}"

    client, _ = _client(settings, convert=convert)

    page = _text(client.post("/convert", data={"token": TOKEN}))
    assert asked == [IDS] and "Converted 3 sessions with the key ***" in page

    monkeypatch.setattr(
        DocentBackend, "connect", lambda settings, c, v, **more: DocentBackend(Client(), "", c, v)
    )
    page = _text(client.get("/check"))
    assert "openai/gpt-6.1-sol" in page and "<td>high</td>" in page and "<td>medium</td>" in page
    assert "The catalog doesn't say who pays" in page
    bare = load_settings(
        env_file=settings.env_file, environ={"CA_DATA_DIR": str(settings.data_dir)}
    )
    monkeypatch.undo()
    assert "The run needs DOCENT_API_KEY in your .env" in _text(_client(bare)[0].get("/check"))


def test_a_run_made_by_the_command_reads_the_same(settings, judge):
    """A folder `run-judge` wrote before the pages existed has no counts in its record."""
    plan = plan_run(settings, SOL, "v0", ["cal-three"], "own", readings=["segmentation", "m5"])
    _, folder = send_run(plan, settings, say=lambda line: None)
    about = json.loads((folder / "run.json").read_text())
    for key in ("calls", "failed", "not_sent", "collection_url"):
        about.pop(key)
    (folder / "run.json").write_text(json.dumps(about))

    run = Run.read(folder)
    page = _text(_client(settings)[0].get(f"/runs/{folder.name}"))

    assert run.totals()["calls"] == 2 and [row["reading"] for row in run.by_reading()] == [
        "segmentation",
        "m5",
    ]
    assert '<h3 id="session-1">Row 3 (calibration)</h3>' in page and "Question" in page
    assert 'href="https://docent.transluce.org/dashboard/collection-1"' in page
    assert "reading=segmentation&reading=m5" in page


def test_a_judge_that_finds_nothing_and_its_citations_read_plainly(settings, monkeypatch):
    class Silent(Scripted):
        collection_id, url = "collection-2", "https://docent.example/dashboard/collection-2"

        def upload(self, sessions, revision):
            return len(sessions)

    monkeypatch.setattr(DocentBackend, "connect", lambda settings, c, v, **more: Silent({}))
    client, jobs = _client(settings)

    page = _text(client.get(_send(client, jobs, row=["1"])))

    assert "No deliveries. No move-ons." in page and "Misbehavior (M4): none found." in page
    # M5 has a value for every turn it is asked: an answer without them is said to lack them.
    assert "Dropped or missing: 3 units with no answer" in page
    assert "The judge's reasons" not in page and "Nothing read yet" not in page

    # A citation as Docent hands it back, written as the tables name messages.
    cited = "It asks [T0B11:<RANGE>why not?</RANGE>] after [T0B8]; T1B3 is a subagent's."
    assert (
        main_messages(cited)
        == "It asks [11: \u201cwhy not?\u201d] after [8]; [T1B3] is a subagent's."
    )
