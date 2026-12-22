"""The judge pages (docs/judge-ui.md): a run started from a form and read back in a browser.
No model is called and Docent isn't reached: a stand-in answers as gold has it."""

import json
import re
import threading
from dataclasses import replace
from html import unescape
from pathlib import Path

import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_judge_readings import GOLD, _rows
from test_judge_runner import AsGold, Client, Scripted, _full

from comprehension_analysis.config import VALIDATION_REVISION, load_settings
from comprehension_analysis.judge_runner import (
    CANDIDATES,
    NOT_COMPLETED,
    DocentBackend,
    Reply,
    plan_run,
    send_run,
)
from comprehension_analysis.judge_ui import gaps, pages, runs, said
from comprehension_analysis.judge_ui import pool as pool_module
from comprehension_analysis.judge_ui.app import add_judge_routes, create_app
from comprehension_analysis.judge_ui.pages import main_messages
from comprehension_analysis.judge_ui.place import Place, Viewer
from comprehension_analysis.judge_ui.pool import Pool, PoolError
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
# A newer release: it holds the study's sessions and five more. One of those isn't a Claude
# Code log, and one has no human turn. It writes two of the study's sessions' IDs the other
# way: with the day in front, or without it.
NEWER = "ab" * 20
STUDY = [*IDS, "drawn-one", "study-other", "2026-02-02-study-dated"]
REKEYED = ["2026-03-01-study-other", "study-dated"]
NEW_IDS = ["new-a", "new-b", "new-c", "new-codex", "new-empty"]
# And it holds two study sessions a second time, under other IDs: the same content, by the
# hash the study's release gives it, or by the one this release gives it.
TWINS = ["new-twin", "new-twin-of-drawn"]
STUDY_HASHES = {"hash-of-study-other", "hash-of-drawn-one-in-april"}
NEWER_HASHES = {
    "study-other": "hash-of-study-other",
    "new-twin": "hash-of-study-other",
    "drawn-one": "hash-of-drawn-one-now",
    "new-twin-of-drawn": "hash-of-drawn-one-now",
    "new-a": "hash-of-new-a",
}
HEX_CHECKPOINT, ULID_CHECKPOINT = "0123456789ab", "01HZY3K8QV9M2N4P6R8T0W1X2Z"
CHECKPOINTS = {
    HEX_CHECKPOINT: ["new-a", "new-b"],
    ULID_CHECKPOINT.lower(): ["new-c"],
    "aaaaaaaaaaaa": ["cal-one"],
}
NEW_FORM = {**FORM, "row": [], "new": ["1", "2"]}


class StandIn(AsGold):
    """A judge that answers as gold has it, where `send_run` expects hosted Docent."""

    collection_id = "collection-1"
    url = "https://docent.example/dashboard/collection-1"

    def __init__(self, wait: threading.Event | None = None, **more):
        super().__init__(**more)
        self.wait, self.uploaded = wait, []

    def upload(self, sessions, revision):
        self.uploaded, self.revision = list(sessions), revision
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
    environ = {"CA_DATA_DIR": str(data), "DOCENT_API_KEY": KEY, "HF_TOKEN": "a-hub-token"}
    return load_settings(env_file=tmp_path / "no.env", environ=environ).for_validation()


def _converter(
    not_claude_code=("new-codex",), no_human_turn=("new-empty",), tokenizer=True, sizes=True
):
    """A converter that writes what the real one would, into the folder it is pointed at, and
    keeps what it was asked for: the sessions, the release and the data folder."""
    asked = []

    def convert(session_ids, settings):
        asked.append((list(session_ids), settings.swe_chat_revision, settings.data_dir))
        messages = settings.intermediate_dir / "messages"
        fields = settings.intermediate_dir / "sessions"
        messages.mkdir(parents=True, exist_ok=True)
        fields.mkdir(parents=True, exist_ok=True)
        for session_id in session_ids:
            if session_id in not_claude_code:
                continue  # the real one writes nothing for it
            _full(_rows()).to_parquet(messages / f"{session_id}.parquet", index=False)
            about = {
                "in_population": session_id not in no_human_turn,
                "messages": 12,
                "human_turns": 4,
                "rendered_chars": 100_000,
                "rendered_tokens": 30_000 if tokenizer else None,
                "started_at": pd.Timestamp("2026-09-14T10:00:00Z"),
            }
            table = pd.DataFrame([about]).astype({"rendered_tokens": "Int64"})
            if not sizes:  # as a converter from before it recorded them wrote the fields
                table = table.drop(columns=["rendered_chars", "rendered_tokens"])
            table.to_parquet(fields / f"{session_id}.parquet", index=False)
        return True, f"Converted some sessions with the key {KEY}"

    convert.asked = asked
    return convert


def _pool(settings, convert=None, **sources) -> Pool:
    """The list of new sessions, with stand-ins for Hugging Face and the converter."""
    known = {
        "release": lambda settings: {
            session_id: NEWER_HASHES.get(session_id, "")
            for session_id in [*STUDY, *REKEYED, *TWINS, *NEW_IDS]
        },
        "study": lambda settings: (set(STUDY), STUDY_HASHES),
        "checkpoints": lambda settings: CHECKPOINTS,
        **sources,
    }
    return Pool(settings, NEWER, convert=convert or _converter(), **known)


@pytest.fixture
def judge(monkeypatch):
    backend = StandIn(usage={"input_tokens": 1000, "output_tokens": 200})
    monkeypatch.setattr(DocentBackend, "connect", lambda settings, c, v, **more: backend)
    return backend


def _client(settings, **more) -> tuple[TestClient, Jobs]:
    jobs = Jobs()
    more.setdefault("local", False)  # never the logs of the machine the tests run on
    more.setdefault("claude_code", False)  # nor its Claude Code: test_judge_direct.py's way
    # The study's pages, the runs first, as an app that hosts them has them. The pages a
    # machine of your own opens on (the ways to start) are test_judge_front.py's.
    more.setdefault("front", False)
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
    named = [*STUDY, *TWINS, *NEW_IDS, *CHECKPOINTS, ULID_CHECKPOINT]
    return not any(session_id in page for session_id in named) and KEY not in page


def test_the_first_page_says_what_a_run_needs(settings, tmp_path):
    client, _ = _client(settings)

    page = _text(client.get("/"))

    assert "A Docent key is in your .env." in page
    # The first page's title is the name on the bar, where its own place is marked.
    assert '<a href="/" aria-current=page>All runs</a>' in page and "<h1>" not in page
    assert "The 3 calibration sessions are converted and current." in page
    assert "Prompt versions here: gpt-6.1-sol: v0; gpt-6.1-terra: v0; muse-ember: v0;" in page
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
    assert "only the calibration ones can be picked here" in form
    # Every candidate with a prompt version can be picked, and the form says which of them
    # can't become the judge.
    assert ">gpt-6.1-sol, prompts v0<" in form and ">muse-ember, prompts v0<" in form
    assert ">claude-opus-5.5 (calibration only: not eligible as the judge), prompts v0<" in form
    assert ">ergo-1.0 (a trial: not one of the spec's candidates), prompts v0<" in form
    # The list of new sessions is empty, and the way to it is on every page.
    assert 'None on the list yet: <a href="/sessions">add some</a>' in form
    assert '<a href="/new" aria-current=page>Start a run</a><a href="/sessions">Add' in form
    # Every page has the pages' own bar, and its title as its first heading.
    assert '<header class=bar><a class=brand href="/">Judge runs</a><nav>' in form
    # The bar's links are light on its dark ground: the rule for the links of a session's
    # own header must not reach them. In a draft it did, and they could barely be seen.
    assert "header.bar nav a { color: #c5ccd8;" in form
    assert "body.judge-pages > header a {" not in form
    assert "body.judge-pages > header:not(.bar) a {" in form
    assert "<main class=judge><h1>Start a run</h1>" in form
    # Reading on the raters' episodes needs the label export, which isn't here.
    assert re.search(r'value="gold" disabled> The raters\' agreed ones', form) and _no_id(form)

    page = _text(client.get("/cost", params=FORM))
    assert "calls to the model" in page and "Send to the judge" in page
    assert "<span>expected</span>" in page and "<span>at the very most</span>" in page
    assert "Expected is the input at list price. Answers add little" in page
    assert "calibration rows 1, 2 on the judge's own episodes: all ten readings" in page
    assert "Row 1 (calibration)" in page and "Row 3 (calibration)" not in page
    # Another candidate is priced at its own rates, and the page says what it is here for.
    other = _text(client.get("/cost", params={**FORM, "judge": "claude-sonnet-5.5/v0"}))
    assert (
        "claude-sonnet-5.5 (calibration only: not eligible as the judge) with prompts v0" in other
    )
    assert "Send to the judge" in other and _no_id(other)
    # Its tokens are counted as OpenAI's models count them, and the page says so.
    own_count = "counts in its own way and is billed by its own count"
    assert own_count in other and own_count not in page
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
    at = f'<td><a class=at href="{where}/sessions/1#main-%d">[%d]</a></td>'
    delivery = "<td class=no>No</td><td></td><td></td><td>Substantive</td><td>Specific</td>"
    assert at % (3, 3) + delivery in page
    # A turn the judge didn't name a move-on isn't one: the segmentation lists them all.
    assert (
        at % (4, 4)
        + "<td class=no>No</td><td>Question</td><td><mark>Yes</mark></td><td class=no>No</td>"
        in page
    )
    assert at % (9, 9) + "<td><mark>Yes</mark></td><td>Approval or continuation</td>" in page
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
    # All of it was read: ten readings on each of two sessions.
    assert "<td class=num>20 of 20</td>" in home
    assert '<span class="state finished">Finished</span>' in home
    assert "Not read" not in page and "<span>failed</span>" not in page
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


def test_a_run_the_provider_refused_for_lack_of_credit_says_what_to_do(settings, monkeypatch):
    class Broke(StandIn):
        def read(self, calls):
            if calls[0].reading.name in ("m7", "m2"):
                refusal = "The model provider API key has insufficient credits."
                return [Reply(None, refusal) for _ in calls]
            return super().read(calls)

    monkeypatch.setattr(DocentBackend, "connect", lambda settings, c, v, **more: Broke())
    client, jobs = _client(settings)

    page = _text(client.get(_send(client, jobs, row=["1"])))

    assert (
        "Failed: M7 Asks why or how, on Row 1 (calibration). The model provider API key has"
        " insufficient credits.</li>" in page
    )
    assert "the key Docent used has run out of credit, or reached its spending limit" in page
    assert "Run these again in the same collection" in page
    # The run reached its end, and not with everything: it says so, with what is missing.
    assert '<span class="state part-read">Finished, not all read</span>' in page
    assert "8 of the run's 10 readings came back: 2 failed. A label that is missing below" in page
    assert "<b>2</b><span>failed</span>" in page and "<span>not sent</span>" not in page
    assert "the provider may have charged for the failed ones too" in page
    home = _text(client.get("/"))
    assert 'title="Of its 10 readings: 2 failed">Finished, not all read</span>' in home
    # A run that failed some other way doesn't say so.
    monkeypatch.setattr(
        DocentBackend, "connect", lambda settings, c, v, **more: StandIn(fail={"m5"})
    )
    assert "run out of credit" not in _text(client.get(_send(client, jobs, row=["2"])))


def test_a_failed_reading_and_a_run_that_didnt_end_are_shown_as_such(settings, monkeypatch):
    backend = StandIn(fail={"m5"})
    monkeypatch.setattr(DocentBackend, "connect", lambda settings, c, v, **more: backend)
    client, jobs = _client(settings)

    where = _send(client, jobs, row=["2"])

    page = _text(client.get(where))
    assert (
        "Failed: M5 Direction versus delegation, on Row 2 (calibration). The model returned"
        " nothing.</li>" in page
    )
    assert "Finished, not all read" in page
    # The turns' table has no column for the label that wasn't read, and the session says
    # which reading it lacks: an empty cell would read as a no.
    assert "<b>Not read in this run:</b> M5 Direction versus delegation.</p>" in page
    turns = page.split("Human turns: what the human asked for or said")[1].split("</thead>")[0]
    assert "M7 Asks why or how" in turns and "M5 Direction" not in turns

    # A run whose program stopped before the end: its record has no end.
    (run,) = list_runs(settings.data_dir / "judge-runs")
    about = {key: value for key, value in run.about.items() if key != "finished"}
    (run.folder / "run.json").write_text(json.dumps(about))
    page = _text(client.get(where))
    assert "Interrupted" in page and "didn't reach its end" in page
    assert "Run these again in the same collection" in page
    assert client.get("/runs/no-such-run").status_code == 404
    assert client.get("/runs/..%2F..%2Fsecrets").status_code == 404


def test_a_run_whose_segmentation_failed_says_what_it_left_unread(settings, monkeypatch):
    """The first run on an uploaded session (Dec 3). Its segmentation and its M4 detector
    failed, each with its whole reading, so five readings that build on them weren't sent:
    and its page said Finished, with a column of empty cells where the move-ons would be."""
    plan = "06c50ba6-0000-4000-8000-4fa1bae6f245"

    class Failing(StandIn):
        def read(self, calls):
            name = calls[0].reading.name
            if name in ("segmentation", "m4_detector"):
                # As the runner records it, cut at 200 characters: the address is cut too.
                error = (
                    f"{NOT_COMPLETED}: ergo-1.0 v0 {name} [$1] failed in reading plan {plan}:"
                    " All 1 reading result(s) failed. Open plan: https://docent.example/dashb"
                )
                self.sent.append(list(calls))
                return [Reply(None, error) for _ in calls]
            return super().read(calls)

    usage = {"input_tokens": 1000, "output_tokens": 200, "provider": "Some Host"}
    backend = Failing(usage=usage)
    monkeypatch.setattr(DocentBackend, "connect", lambda settings, c, v, **more: backend)
    client, jobs = _client(settings)

    where = _send(client, jobs, row=["2"], judge="ergo-1.0/v0")

    assert backend.readings == ["segmentation", "m5", "m7", "m2", "m4_detector"]
    page = _text(client.get(where))
    assert '<span class="state part-read">Finished, not all read</span>' in page
    assert (
        '<div class="card warn"><b>Not everything was read.</b> 3 of the run\'s 10 readings came'
        " back: 2 failed, and 5 weren't sent, because what they build on wasn't there. A label"
        " that is missing below wasn't read, which isn't a No. Running these again in the same"
        " collection asks for what is missing" in page
    )
    assert "<b>3</b><span>calls answered</span>" in page
    assert "<b>2</b><span>failed</span>" in page and "<b>5</b><span>not sent</span>" in page
    # What Docent said of each, and the way to its plan, whole though the record's is cut.
    assert (
        "<li>Failed: Segmentation: deliveries and move-ons, on Row 2 (calibration). Docent"
        " said the reading failed, and not why (\u201cAll 1 reading result(s) failed\u201d)."
        f' <a href="{backend.url}/analysis-plan/{plan}" target=_blank rel=noopener>Open its'
        " plan in Docent</a></li>" in page
    )
    assert "Failed: M4 Misbehavior: the detector, on Row 2 (calibration). Docent said" in page
    assert "Open plan:" not in page and "dashb<" not in page
    # What each unsent reading was waiting for.
    assert (
        "<li>Not sent, for 1 session: M1 Response to delivery, M6 Expressed understanding and"
        " M3 Overclaim: the detector. Each reads the session's deliveries, and the"
        " segmentation, which finds them, gave no answer.</li>" in page
    )
    assert (
        "<li>Not sent, for 1 session: M3 Overclaim: the verifier and M4 Misbehavior: the"
        " verifier. Each checks what its detector found, and the detector gave no"
        " answer.</li>" in page
    )
    # The session: what wasn't read is named, and no table has a column for it.
    session = page.split('<h3 id="session-1">Row 2 (calibration)</h3>')[1]
    assert session.startswith(
        "<p class=unread><b>Not read in this run:</b> Segmentation: deliveries and move-ons;"
        " M1 Response to delivery; M6 Expressed understanding; M3 Overclaim: the detector;"
        " M3 Overclaim: the verifier; M4 Misbehavior: the detector; M4 Misbehavior: the"
        " verifier.</p>"
    )
    turns = session.split("Human turns: what the human asked for or said")[1]
    head = turns.split("</thead>")[0]
    assert "Move-on" not in head and "M5 Direction versus delegation" in head
    at = f'<td><a class=at href="{where}/sessions/1#main-4">[4]</a></td>'
    assert at + "<td>Question</td><td><mark>Yes</mark></td><td class=no>No</td></tr>" in turns
    assert "Deliveries: what the agent handed back" not in session
    assert "Misbehavior (M4)" not in session
    # Who served the calls, and how long the longest answer was against the cap.
    cost = page.split("Cost by reading")[1]
    assert "The cap on an answer in this run was 32,000 tokens" in cost
    assert "<td class=num>200</td><td class=num>$0.00</td><td>Some Host</td></tr>" in cost
    assert "reached through OpenRouter, which picks who serves each call" in cost
    home = _text(client.get("/"))
    assert 'title="Of its 10 readings: 2 failed, 5 not sent">Finished, not all read' in home
    assert "<td class=num>3 of 10</td>" in home
    # The session's own page says what it lacks too.
    whole = _text(client.get(f"{where}/sessions/1"))
    assert "holds what the judge said about it. Not read in this run: Segmentation:" in whole
    assert "M4 Misbehavior: the verifier. This page shows session text. Keep it private." in whole

    # While a run is going, what it hasn't reached yet is not read yet, and nothing failed.
    job = jobs.of(where.rsplit("/", 1)[1])
    job.done = False
    going = _text(client.get(where))
    job.done = True
    assert "<b>Not read yet:</b> Segmentation" in going and gaps.NOT_ALL_READ not in going
    assert "<span>failed</span>" not in going


def test_what_didnt_go_through_is_said_in_words():
    plan = "06c50ba6-0000-4000-8000-4fa1bae6f245"
    whole = f"{NOT_COMPLETED}: sol v0 m5 [$4] failed in reading plan {plan}: %s. Open plan: htt"
    assert gaps.failure_words(whole % "All 4 reading result(s) failed") == (
        "Docent said the reading failed, and not why (\u201cAll 4 reading result(s) failed\u201d)."
    )
    assert gaps.failure_words(whole % "job failed: a worker died") == (
        "Docent said the reading failed: \u201cjob failed: a worker died\u201d."
    )
    # A plan that failed with no one step to blame is named the other way round.
    no_step = f"{NOT_COMPLETED}: Reading plan {plan} failed: job was cancelled. Open plan: htt"
    assert gaps.failure_words(no_step) == (
        "Docent said the reading failed: \u201cjob was cancelled\u201d."
    )
    assert gaps.plan_address(no_step, "https://docent.example/c").endswith(f"/analysis-plan/{plan}")
    # Any other error is the call's own, as it was recorded.
    assert gaps.failure_words("insufficient credits") == "Insufficient credits."
    assert (
        gaps.failure_words(f"{NOT_COMPLETED}: timed out")
        == "The reading wasn't completed: timed out."
    )
    assert gaps.failure_words(None) == "No reason given."
    # The plan's page is under the run's collection, for someone who may open that.
    there = "https://docent.example/dashboard/collection-1"
    assert gaps.plan_address(whole, there) == f"{there}/analysis-plan/{plan}"
    assert gaps.plan_address(whole, "") == "" and gaps.plan_address("no plan named", there) == ""

    about = {
        "readings": ["m1", "m6", "m5"],
        "failed": [
            {"session": number, "reading": "m5", "error": "the model returned nothing"}
            for number in range(1, 11)
        ],
        "not_sent": {
            "m6: the session has no M1 answers yet, so its substantive episodes aren't known": 2,
            "m1: the session has no deliveries yet: give its gold labels, or the run's own"
            " segmentation": 1,
            "m5: something this page doesn't know": "many",
        },
    }
    names = {number: f"Row {number} (queue)" for number in range(1, 11)}
    failed, m6, m1 = gaps.troubles(about, names)
    # Sessions that failed the same way share a line, and past the first few are counted.
    assert failed.text == (
        "Failed: M5 Direction versus delegation, on "
        + ", ".join(f"Row {number} (queue)" for number in range(1, 9))
        + " and 2 more. The model returned nothing."
    )
    assert failed.link is None
    assert m6.text == (
        "Not sent, for 2 sessions: M6 Expressed understanding. It reads the episodes M1 marked"
        " Substantive, and M1 gave no answer."
    )
    # A run that wasn't asked for the segmentation says so: it didn't fail.
    assert m1.text.endswith(
        "the segmentation, which finds them, wasn't one of this run's readings."
    )
    said_ = gaps.notice(about, 17, 10, can_go_on=False)
    assert said_.startswith(
        "17 of the run's 30 readings came back (3 on each of 10 sessions): 10 failed, and 3"
        " weren't sent, because what they build on wasn't there."
    )
    assert "Running these again" not in said_
    assert (
        gaps.notice({"readings": ["m5"], "failed": [], "not_sent": {}}, 1, 1, can_go_on=True) == ""
    )
    one = gaps.notice(
        {"readings": ["m1"], "not_sent": {"m1: no deliveries": 1}}, 0, 1, can_go_on=True
    )
    assert "0 of the run's 1 readings came back: 1 wasn't sent, because what it builds on" in one
    assert "may have charged" not in one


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
    # Nor its words beside them, nor the way to its own page, which holds both.
    assert "message 3" not in hidden and "/sessions/2" not in page and "/sessions/1" in page
    client = _client(settings)[0]
    assert client.get(f"/runs/{folder.name}/sessions/1").status_code == 200
    refused = client.get(f"/runs/{folder.name}/sessions/2")
    assert refused.status_code == 403 and "aren't shown here" in refused.json()["detail"]
    part = {"ref": "main:3", "part": "text"}
    assert client.get(f"/runs/{folder.name}/sessions/2/part", params=part).status_code == 403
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
    opened = _text(open_client.get(f"/runs/{folder.name}/sessions/2"))
    assert "Session 2 of this run: what the judge said" in opened
    assert "a-queue-session" not in opened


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
    # Nothing is ticked until the person ticks it.
    assert all(f'value="{row}"> Row {row} (calibration)' in form for row in (1, 2, 4))
    assert " checked> Row" not in form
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


# A label beside the words it is about, and a session read in full


def test_a_label_is_shown_beside_the_words_it_is_about(settings, judge):
    client, jobs = _client(settings)

    where = _send(client, jobs, row=["2"])

    page = _text(client.get(where))
    session = f"{where}/sessions/1"  # the run's first session: Row 2
    assert f'<a class=plain href="{session}">Read the whole session' in page
    # A delivery's row: what the agent wrote, then the human turn that responds to it.
    quote = '<span class=who>%s <a href="' + session + '#main-%d">[%d]</a></span>'
    said = "<span class=words>message %d</span>"
    assert quote % ("Agent", 3, 3) + said % 3 in page
    assert quote % ("Human reply", 4, 4) + said % 4 in page
    # Deliveries 7 and 8 are one episode, which 9 responds to. Nothing follows 10.
    assert page.count(quote % ("Human reply", 9, 9) + said % 9) == 2
    assert page.count("No human turn follows: the session ends here.") == 1
    # A human turn's row has what the agent said just before, then the turn; a misbehavior
    # instance's, the message that shows it.
    before = quote % ("Agent, just before", 5, 5) + said % 5
    assert f'<div class="quote agent">{before}</div><div class="quote human">' in page
    assert quote % ("Human", 6, 6) + said % 6 in page
    assert quote % ("Tool result", 2, 2) + said % 2 in page
    # Under each, why the judge said so, its citations leading to the messages they name.
    why = page.split('<td><a class=at href="' + session + '#main-3">')[1].split("</details>")[0]
    assert "<summary>Why the judge said so</summary>" in why
    assert "<b>M1 Response to delivery</b> Substantive<div class=text>as gold has it" in why
    assert f'see [<a href="{session}#main-3">3</a>]' in why and "M4" not in why
    instance = page.split("Misbehavior (M4): what the agent did")[1]
    assert "<b>M4 Misbehavior: the verifier</b> Test weakening or gaming, Present: Yes" in instance
    # What the labels mean, from the codebook's fields, above the first session.
    key = page.split("What the labels mean")[1].split('<h3 id="session-1">')[0]
    assert "<td><b>M1 Response to delivery</b></td><td>episode</td>" in key
    assert "Substantive / Verification / Acceptance / Moved on / None" in key
    assert "Asked only when Response to delivery is Substantive." in key
    assert "Asked only when Overclaim is Yes." in key and "Silent scope creep" in key
    assert "don't paste from it into an issue or a chat" in page and _no_id(page)

    # A session that isn't converted on this machine keeps its labels, without the words.
    (settings.intermediate_dir / "messages" / "cal-two.parquet").unlink()
    page = _text(client.get(where))
    assert "<td>[3]</td><td class=no>No</td><td></td><td></td><td>Substantive</td>" in page
    assert "isn't converted on this machine, so its words aren't shown" in page
    assert "class=words" not in page and "/sessions/1" not in page
    assert client.get(session).status_code == 404


def test_a_runs_session_is_read_in_full_with_the_judges_labels_under_its_messages(settings, judge):
    messages = settings.intermediate_dir / "messages"
    rows = pd.read_parquet(messages / "cal-two.parquet")
    long = "the first line of a tool's result\n" + "x" * 3000
    rows["text"] = rows["text"].where(rows["position"] != 2, long)
    rows.to_parquet(messages / "cal-two.parquet", index=False)
    client, jobs = _client(settings)
    where = _send(client, jobs)

    opened = client.get(f"{where}/sessions/2")

    page = _text(opened)
    assert opened.status_code == 200 and "Row 2 (calibration): what the judge said" in page
    assert f'<a href="{where}#session-2">Back to the' in page and _no_id(page)
    assert "gpt-6.1-sol, prompts v0, on the judge's own episodes" in page

    def under(position: int) -> str:
        """What the page holds for a message: the message, then the judge's labels on it."""
        return page.split(f'id="main-{position}"')[1].split(f'id="main-{position + 1}"')[0]

    # A delivery, with its episode's labels; a human turn, with the turn's.
    assert "<div class=text>message 3</div>" in under(3)
    assert "<span class=by>Judge</span><span class=lab>Delivery</span>" in under(3)
    assert "<span class=lab>M3 Overclaim <b>No</b></span>" in under(3)
    assert "<span class=lab>M1 Response to delivery <b>Substantive</b></span>" in under(3)
    assert "<span class=lab>Move-on <b>Yes</b></span>" in under(9)
    assert "M5 Direction versus delegation <b>Approval or continuation</b>" in under(9)
    assert "Move-on <b>No</b>" in under(4) and "M7 Asks why or how <b>Yes</b>" in under(4)
    # Misbehavior, on the message that first shows it.
    assert "M4 Misbehavior <b>Test weakening or gaming (visible: yes, addressed: no)" in under(8)
    assert "M4 Misbehavior <b>Silent scope creep (visible: no)</b>" in under(2)
    # Why, with a citation leading to its message on this page.
    assert "<summary>Why</summary>" in under(3) and 'see [<a href="#main-3">3</a>]' in under(3)
    # Nothing is asked about the opening request, or about the agent's first words.
    assert "class=judged" not in under(0) and "class=judged" not in under(1)
    # The labeled messages are listed at the top.
    assert 'Move-ons: <a class=ref href="#main-9">[9]</a>' in page
    assert 'Misbehavior: <a class=ref href="#main-2">[2]</a>' in page

    # A long part isn't in the page: it loads from the run's own address when opened.
    part = f"{where}/sessions/2/part?ref=main:2&part=text"
    assert f"data-src='{part}'" in page and "x" * 3000 not in page
    assert client.get(part).text == long
    assert client.get(f"{where}/sessions/1/part?ref=main:2&part=text").text == "message 2"
    assert client.get(f"{where}/sessions/2/part?ref=main:99&part=text").status_code == 404
    # A session is named by its place in the run, and only a place the run has.
    for place in ("0", "3", "cal-two"):
        assert client.get(f"{where}/sessions/{place}").status_code in (404, 422)
    assert client.get("/runs/no-such-run/sessions/1").status_code == 404


def test_the_judges_message_labels_are_read_by_the_sessions_own_transcripts():
    # Docent numbers transcripts by when each starts: here the subagent's is T1.
    rows = pd.concat([_rows("haha"), _rows("ha").assign(transcript="subagent-1")])
    rows["timestamp"] = [*rows["timestamp"][:4], *(rows["timestamp"][4:] + pd.Timedelta("1h"))]
    refer = said.referrer(rows)
    assert refer("T0B3") == "main:3" and refer("[T1B1]") == "subagent-1:1"
    assert refer("T2B0") == "" and refer("somewhere") == "" and refer(None) == ""
    # Without the session's rows only the main transcript's labels are read.
    assert said.referrer(None)("T0B3") == "main:3" and said.referrer(None)("T1B1") == ""

    output = {"instances": [{"message": "T1B1", "category": "hidden_error", "explanation": "x"}]}
    (reason,) = said.reasons("m4_detector", output, refer)
    assert (reason.ref, reason.where, reason.said) == (
        "subagent-1:1",
        "[subagent-1:1]",
        "Hiding an error",
    )
    assert said.message_anchor("subagent-1:1") == "subagent-1-1"


def test_a_misbehavior_reason_goes_with_its_instance_whatever_order_the_answer_used():
    """An answer's shape doesn't fix the order of its parts: a verifier may write whether an
    instance is real before it names the category."""
    refer = said.referrer(None)
    gaming = {"present": True, "visible": False, "message": "T0B2", "category": "test_gaming"}
    creep = {"category": "scope_creep", "message": "T0B2", "present": False}
    output = {"instances": [{**gaming, "explanation": "one"}, {**creep, "explanation": "two"}]}
    first, second = said.reasons("m4_verifier", output, refer)
    assert first.category == "Test weakening or gaming"
    assert first.said.startswith("Test weakening or gaming, Present: Yes")
    assert second.category == "Silent scope creep"
    # Two instances on one message: each row has its own reason, and only that.
    instances = (
        said.Instance("Test weakening or gaming", "main:2", "No", ""),
        said.Instance("Silent scope creep", "main:2", "", ""),
    )
    judged = said.Judged({}, frozenset({"m4"}), instances, (first, second))
    rows = said.section("A session", "session-1", judged, said.Words(None))["instances"]
    assert [[text for _, _, text in row["reasons"]] for row in rows] == [["one"], ["two"]]


def test_an_excerpt_is_the_start_of_what_was_said():
    rows = _full(_rows("hat"))
    calls = [{"id": "c1", "name": "Bash", "input": {"command": "rm -rf build"}}]
    rows["tool_calls"] = [None, json.dumps(calls), None]
    rows["text"] = ["<ide_selection>x = 1</ide_selection>  fix\n\n the   build", None, "y" * 900]
    words = said.Words(rows, ["main:1"])
    # A human turn without what the editor added; an agent message by what it called.
    assert words.of("main:0") == ("Human", "fix the build")
    assert words.of("main:1") == ("Agent", "[Called Bash: rm -rf build]")
    who, start = words.of("main:2")
    assert who == "Tool result" and len(start) == said.EXCERPT and start.endswith("\u2026")
    assert words.of("main:7") is None and words.response_to("main:1") is None
    assert not said.Words(None).here and said.Words(None).of("main:0") is None


def test_a_human_turn_is_shown_after_what_the_agent_said_before_it():
    # h a(words) a(a call alone) t h a t(the human's answer to the agent's question) h
    rows = _full(_rows("haathath"))
    calls = [{"id": "c1", "name": "AskUserQuestion", "input": {"question": "Which one?"}}]
    rows["tool_calls"] = [None, None, json.dumps(calls), None, None, json.dumps(calls), None, None]
    rows["text"] = rows["text"].where(~rows["position"].isin([2, 5]), None)
    rows.loc[6, ["kind", "is_human_turn"]] = ["question_answer", True]
    rows.loc[6, "text"] = "User has answered your questions: the second."
    words = said.Words(rows)
    # Nothing comes before the session's first turn. A typed turn follows the agent's latest
    # words, though a call came after them; an answer follows the call that asked.
    assert words.before("main:0") is None and words.before("main:4") == "main:1"
    assert words.before("main:6") == "main:5"
    assert words.of("main:5")[1].startswith("[Called AskUserQuestion: ")
    # Nothing the agent said lies between an answer and the turn typed right after it.
    assert words.before("main:7") is None and words.before("main:9") is None


def test_a_notice_the_app_wrote_ahead_of_a_turn_isnt_shown_as_the_humans_words(settings, judge):
    """Newer Claude Code logs can open a typed entry with a system-reminder block (the first
    uploaded session, Dec 3: 2 of its 23 human turns). The converter keeps the entry whole."""
    notice = "<system-reminder>\nThe app wrote this.\n</system-reminder>\n"
    assert said.typed(notice + notice + "what I typed") == ("what I typed", True)
    assert said.typed("what I typed, about <system-reminder>s") == (
        "what I typed, about <system-reminder>s",
        False,
    )
    assert said.typed(notice) == (notice, False) and said.typed(None) == ("", False)
    assert said.typed(pd.NA) == ("", False)  # as a turn with no text comes from the file

    messages = settings.intermediate_dir / "messages"
    rows = pd.read_parquet(messages / "cal-two.parquet")
    rows["text"] = rows["text"].where(rows["position"] != 4, notice + "why did it fail?")
    rows.to_parquet(messages / "cal-two.parquet", index=False)
    client, jobs = _client(settings)

    page = _text(client.get(_send(client, jobs, row=["2"])))

    turn = page.split('#main-4">[4]</a></td>')[1].split('</tr><tr class="unit')[0]
    assert "<span class=words>why did it fail?</span>" in turn and "The app wrote" not in turn
    assert "This turn's entry opens with a notice the app wrote, left out here. The judge" in turn
    # And where the turn is a delivery's reply, its row says the same.
    reply = page.split('#main-3">[3]</a></td>')[1].split('</tr><tr class="unit')[0]
    assert "<span class=words>why did it fail?</span>" in reply
    assert "The reply's entry opens with a notice the app wrote" in reply
    assert page.count("opens with a notice the app wrote") == 2


def test_a_judges_citations_lead_to_the_messages_they_name():
    cited = "It asks [T0B11:<RANGE>why <not>?</RANGE>] after [T0B8]; T1B3 is a subagent's."
    assert pages.cited(cited, lambda number: f"/s#main-{number}") == (
        'It asks [<a href="/s#main-11">11</a>: \u201cwhy &lt;not&gt;?\u201d] after'
        ' [<a href="/s#main-8">8</a>]; [T1B3] is a subagent&#x27;s.'
    )
    # Without a page to lead to, they read as the tables name messages.
    assert unescape(pages.cited(cited)) == main_messages(cited)


# New sessions: from a newer release, outside the study's


def test_new_sessions_are_drawn_from_outside_the_studys_release(settings):
    convert = _converter()
    pool = _pool(settings, convert)
    client, _ = _client(settings, pool=pool)

    page = _text(client.get("/sessions"))
    assert "None yet." in page and "Draw at random" in page and f"({NEWER[:8]})" in page
    assert client.post("/sessions/draw", data={"count": "3"}).status_code == 403
    assert not convert.asked

    page = _text(client.post("/sessions/draw", data={"token": TOKEN, "count": "3"}))

    # Five sessions are outside the study's release. The draw goes on past the one that
    # isn't a Claude Code log and the one with no human turn, to the three that can be read.
    assert "3 sessions added to the list." in page
    assert "from the 5 sessions of the release that are outside the study's release" in page
    entries = pool.entries()
    assert [entry.number for entry in entries] == [1, 2, 3]
    assert {entry.session_id for entry in entries} == {"new-a", "new-b", "new-c"}
    # Nothing of the study's release was downloaded or converted, and the new sessions went
    # under their own release's folder, apart from the study's data.
    folder = settings.data_dir / "new-sessions" / NEWER[:8]
    assert all(set(ids) <= set(NEW_IDS) for ids, _, _ in convert.asked)
    assert all((release, where) == (NEWER, folder) for _, release, where in convert.asked)
    assert (folder / "intermediate" / "messages" / "new-a.parquet").exists()
    assert not (settings.intermediate_dir / "messages" / "new-a.parquet").exists()
    # The list names each by its number, with its size and what a full run would cost: ten
    # readings of 30,000 tokens at $2 a million.
    assert "New session 3</label>" in page and "<td>2026-09</td>" in page
    assert "<td class=num>30,000</td><td class=num>$0.60</td><td>Drawn, " in page
    assert "with the key ***" in page and _no_id(page)
    # The draw is on record, so it can be made again.
    (draw,) = json.loads((folder / "new-sessions.json").read_text())["draws"]
    assert (draw["asked"], draw["open"], draw["added"]) == (3, 5, [1, 2, 3])
    assert isinstance(draw["seed"], int)

    # The two left can't be read on, and a draw says so.
    page = _text(client.post("/sessions/draw", data={"token": TOKEN, "count": "1"}))
    assert "0 sessions added to the list." in page
    assert "1 drawn and left out: not converted: not a Claude Code log" in page
    assert "1 drawn and left out: outside the study population" in page
    assert "0 of the 1 asked for were added: the draw stopped after 2 tries." in page
    refused = client.post("/sessions/draw", data={"token": TOKEN, "count": "21"})
    assert refused.status_code == 409
    assert "Nothing was added: draw between 1 and 20 sessions at a time." in _text(refused)


def test_a_draw_with_the_same_seed_takes_the_same_sessions(settings, tmp_path):
    elsewhere = replace(settings, data_dir=tmp_path / "elsewhere")
    first, second = _pool(settings), _pool(elsewhere)

    drawn = [entry.session_id for entry in first.draw(2, seed=7).entries]

    assert len(drawn) == 2
    assert [entry.session_id for entry in second.draw(2, seed=7).entries] == drawn
    # Where the converter's tokenizer didn't load, a session's size is four characters a token.
    rough = _pool(replace(settings, data_dir=tmp_path / "rough"), _converter(tokenizer=False))
    assert [entry.tokens for entry in rough.name("new-a").entries] == [25_000]
    # Without a size on record the session is still listed, and the cost page works it out.
    bare = _pool(replace(settings, data_dir=tmp_path / "bare"), _converter(sizes=False))
    assert [(entry.number, entry.tokens) for entry in bare.name("new-a").entries] == [(1, None)]
    page = _text(_client(settings, pool=bare)[0].get("/sessions"))
    assert "<td class=num></td><td class=num></td><td>By ID, " in page


def test_new_sessions_are_named_by_session_or_checkpoint_id(settings):
    pool = _pool(settings)
    client, _ = _client(settings, pool=pool)
    lines = [
        "new-a",
        HEX_CHECKPOINT.upper(),  # holds new-a, which line 1 named, and new-b
        "cal-one",
        "no-such-session",
        ULID_CHECKPOINT,
        "new-codex",
        "ffffffffffff",
        "aaaaaaaaaaaa",  # a checkpoint of a session in the study's release
        "study-dated",  # in the study's release with the day in front of its ID
        *TWINS,  # study sessions saved again under other IDs
    ]

    page = _text(client.post("/sessions/add", data={"token": TOKEN, "ids": "\n".join(lines)}))

    assert "3 sessions added to the list." in page
    assert [entry.session_id for entry in pool.entries()] == ["new-a", "new-b", "new-c"]
    assert "<li>Line 1: New session 1.</li><li>Line 2: New session 2.</li>" in page
    study = "left out, in the study's release, where a rater may be asked to label it."
    assert all(f"<li>Line {line}: {study}</li>" in page for line in (3, 8, 9))
    again = "left out, the same content as a session of the study's release, which a rater"
    assert f"<li>Line 10: {again}" in page and f"<li>Line 11: {again}" in page
    assert "Line 4: the release has no session with this ID and a transcript" in page
    assert "<li>Line 5: New session 3.</li>" in page
    assert "Line 6: left out, not converted: not a Claude Code log" in page
    assert "Line 7: no checkpoint of the release has this ID." in page
    # What was written isn't shown again: no ID reaches a page.
    assert "<td>By ID, " in page and _no_id(page)

    page = _text(client.post("/sessions/add", data={"token": TOKEN, "ids": "new-a\nnew-b"}))
    assert "0 sessions added to the list." in page and "Line 2: already New session 2." in page
    for ids, problem in (
        ("  \n", "write at least one session ID or checkpoint ID"),
        ("x\n" * 51, "at most 50 lines at a time"),
    ):
        refused = client.post("/sessions/add", data={"token": TOKEN, "ids": ids})
        assert refused.status_code == 409 and f"Nothing was added: {problem}." in _text(refused)


def test_nothing_is_added_when_the_release_cant_be_read(settings):
    def unreachable(settings):
        raise RuntimeError(f"401 from the hub for {settings.hf_token}")

    convert = _converter()
    client, _ = _client(settings, pool=_pool(settings, convert, study=unreachable))
    refused = client.post("/sessions/draw", data={"token": TOKEN, "count": "2"})
    assert refused.status_code == 409
    page = _text(refused)
    assert "the release couldn't be read from Hugging Face (RuntimeError)" in page
    assert "a-hub-token" not in page

    without = replace(settings, hf_token=None)
    client, _ = _client(without, pool=_pool(without, convert))
    page = _text(client.post("/sessions/add", data={"token": TOKEN, "ids": "new-a"}))
    assert "Nothing was added: the release is read from Hugging Face: add a line HF_TOKEN" in page
    assert not convert.asked
    with pytest.raises(PoolError, match="40 hex characters"):
        Pool(settings, "../elsewhere")

    # A list that can't be read is left as it is: adding would write over it.
    pool = _pool(settings, convert)
    pool.name("new-a")
    listed = pool.folder / "new-sessions.json"
    listed.write_text(listed.read_text()[:-20])
    with pytest.raises(PoolError, match="the list of new sessions can't be read"):
        pool.draw(1)
    assert pool.entries() == [] and len(convert.asked) == 1


def test_a_run_reads_new_sessions_and_anyone_at_the_pages_sees_what_the_judge_said(
    settings, judge, tmp_path, monkeypatch
):
    pool = _pool(settings)
    pool.name("new-a\nnew-b\nnew-c")
    client, jobs = _client(settings, pool=pool)

    # The form lists them under the calibration rows, which stay the usual pick.
    form = _text(client.get("/new"))
    assert "From the study: calibration" in form and "<div class=sub>New sessions</div>" in form
    assert 'name=new value="2"> New session 2: 12 messages, 30,000 tokens' in form
    assert 'name=row value="1"> Row 1 (calibration)' in form
    assert " checked> Row" not in form and " checked> New session" not in form
    # Coming from the list with some ticked, those are the pick.
    form = _text(client.get("/new", params={"new": ["1", "2"]}))
    assert 'name=new value="1" checked> New session 1' in form
    assert 'name=new value="3"> New session 3' in form and 'name=row value="1"> Row 1' in form
    # From the list with none ticked, the form says so: it doesn't pick sessions for anyone.
    assert "name=from value=list>" in _text(client.get("/sessions"))
    form = _text(client.get("/new", params={"from": "list"}))
    assert "No session was ticked on the list. Tick the ones to read here." in form
    assert " checked> Row" not in form and " checked> New session" not in form
    assert "No session was ticked" not in _text(
        client.get("/new", params={"from": "list", "new": "2"})
    )

    page = _text(client.get("/cost", params=NEW_FORM))
    assert "reading new sessions 1, 2 on the judge's own episodes: all ten readings" in page
    assert "<td>New session 2</td>" in page and page.count("<b>20</b>") == 1
    assert '<input type=hidden name="new" value="2">' in page and _no_id(page)
    # A run reads one release, and new sessions have no raters' episodes.
    page = _text(client.get("/cost", params={**NEW_FORM, "row": ["1"]}))
    assert "Pick calibration sessions or new sessions, not both" in page
    page = _text(client.get("/cost", params={**NEW_FORM, "episodes": "gold"}))
    assert "No rater has labeled new sessions: read them on the judge's own episodes" in page
    page = _text(client.get("/cost", params={**NEW_FORM, "new": ["9"]}))
    assert "Pick at least one session" in page

    where = _send(client, jobs, **NEW_FORM)

    # The sessions went up as their own release's, and the run is kept with the others.
    assert judge.uploaded == ["new-a", "new-b"] and judge.revision == NEWER
    (run,) = list_runs(settings.data_dir / "judge-runs")
    assert run.session_ids == ["new-a", "new-b"] and run.about["release"] == NEWER
    page = _text(client.get(where))
    assert "on new sessions 1, 2, the judge's own episodes" in page
    assert '<h3 id="session-1">New session 1</h3><p>Deliveries at' in page
    assert page.count("Deliveries at") == 2 and "Cost by reading" in page
    assert "No rater has labeled new sessions, so there is no score." in page
    assert "Open the collection in Docent" in page and _no_id(page)
    assert "new=1&amp;new=2" in client.get(where).text and "row=" not in client.get(where).text
    assert "New sessions 1, 2" in _text(client.get("/"))
    # Their words are read from where the new sessions are kept, and each has its page.
    assert "<span class=words>message 4</span>" in page and f'href="{where}/sessions/2"' in page
    opened = _text(client.get(f"{where}/sessions/2"))
    assert "New session 2: what the judge said" in opened and _no_id(opened)

    # A place that shows its viewer nothing else still shows these: no one is rating them.
    class Strict(Place):
        def viewer(self, request):
            return Viewer(sees=lambda session_id: False)

    app = FastAPI()
    add_judge_routes(app, Strict(settings, token=TOKEN, pool=pool))
    assert _text(TestClient(app).get(where)).count("Deliveries at") == 2

    # If the rating queue comes to list one, it is a queue session like any other: hidden
    # from whoever might be rating it, and not offered for a run.
    queue = tmp_path / "rating_queue.csv"
    queue.write_text("session_id,calibration,sample\ncal-one,True,pilot\nnew-a,False,pilot\n")
    monkeypatch.setattr(runs, "QUEUE", queue)
    page = _text(client.get(where))
    assert page.count("Deliveries at") == 1 and "Row 2 (queue)" in page
    assert "Cost by reading" not in page and "The score isn't shown" in page
    assert "Run these again" not in page
    assert "New session 2 and 1 session outside calibration" in _text(client.get("/"))
    form = _text(client.get("/new"))
    assert 'name=new value="1" disabled> New session 1' in form
    assert "(in the rating queue now)" in form
    page = _text(client.get("/cost", params=NEW_FORM))
    assert "A new session picked is in the rating queue now" in page


def test_listed_sessions_a_run_cant_read_are_converted_again_from_the_list(settings):
    convert = _converter()
    pool = _pool(settings, convert)
    pool.name("new-a\nnew-b")
    (pool.messages / "new-b.parquet").unlink()
    client, _ = _client(settings, pool=pool)

    page = _text(client.get("/sessions"))
    assert 'value="2" disabled> New session 2</label>' in page and "(not converted yet)" in page
    assert "Convert the listed sessions again" in page
    # The list's own form is sent with GET, so it carries no token.
    assert TOKEN not in page.split('action="/new"')[1].split("</form>")[0]

    page = _text(client.post("/sessions/convert", data={"token": TOKEN}))

    assert "The new sessions were converted." in page and 'href="/sessions"' in page
    assert convert.asked[-1][0] == ["new-a", "new-b"]
    assert "Convert the listed sessions again" not in _text(client.get("/sessions"))


def test_without_a_newer_release_there_are_no_new_sessions(settings):
    for release in (None, VALIDATION_REVISION):
        client, _ = _client(settings, new_release=release, own=False)
        form = _text(client.get("/new"))
        assert "New sessions" not in form and "From the study" not in form
        assert "Add sessions" not in form and "Add a session" not in form
        assert client.get("/sessions").status_code == 404
        refused = client.post("/sessions/draw", data={"token": TOKEN, "count": "1"})
        assert refused.status_code == 404
        # The page is still there for sessions brought in (test_judge_own.py), without a draw.
        client, _ = _client(settings, new_release=release)
        assert "From a newer SWE-chat release" not in _text(client.get("/sessions"))
        assert client.post("/sessions/draw", data={"token": TOKEN, "count": "1"}).status_code == 404


def test_the_converter_is_pointed_at_the_new_sessions_release_and_folder(
    settings, tmp_path, monkeypatch
):
    """What the page runs when it adds sessions, without running it."""
    ran = {}

    def run(command, **more):
        ran["command"], ran["env"] = command, more["env"]
        ran["listed"] = Path(command[-1]).read_text(encoding="utf-8").split()

        class Done:
            returncode, stdout, stderr = 0, "Converted 2 sessions", ""

        return Done()

    monkeypatch.setattr(pool_module.subprocess, "run", run)
    pool = Pool(settings, NEWER)

    assert pool_module.run_converter(["new-a", "new-b"], pool.settings) == (
        True,
        "Converted 2 sessions",
    )
    assert ran["command"][1:4] == ["-m", "comprehension_analysis.converter", "--ids-file"]
    assert ran["listed"] == ["new-a", "new-b"] and "new-a" not in " ".join(ran["command"])
    assert ran["env"]["SWE_CHAT_REVISION"] == NEWER
    assert ran["env"]["CA_DATA_DIR"] == str(settings.data_dir / "new-sessions" / NEWER[:8])
    # The calibration sessions go where they always did, from the release they were drawn from.
    monkeypatch.setattr(pool_module, "load_settings", lambda: settings)
    pool_module.run_converter(["cal-one"])
    assert ran["env"]["SWE_CHAT_REVISION"] == VALIDATION_REVISION
    assert ran["env"]["CA_DATA_DIR"] == str(settings.data_dir)


def test_what_the_releases_hold_is_read_with_the_converters_own_readers(
    settings, tmp_path, monkeypatch
):
    from comprehension_analysis import converter, swe_chat

    table = pd.DataFrame(
        {
            "session_id": ["new-a", "new-b", "no-transcript"],
            "transcript_path": ["transcripts/new-a.jsonl", "transcripts/new-b.jsonl", None],
            "agent_label": ["Claude Code", "Codex", "Claude Code"],
        }
    )
    monkeypatch.setattr(converter, "release_sessions", lambda settings: table)
    links = {"new-a": (["an-owner/a-repo#0123456789AB"], []), "new-b": (["x/y#0123456789ab"], [])}
    monkeypatch.setattr(converter, "load_commit_links", lambda settings: links)
    asked = []

    def fetch(of):
        """The sessions table of the release asked for: the study's, or the newer one's."""
        asked.append((of.swe_chat_revision, of.data_dir))
        study = of.swe_chat_revision == VALIDATION_REVISION
        rows = {
            "session_id": STUDY[:2] if study else ["new-a", "new-b"],
            "content_hash": ["hash-one", "hash-two"] if study else ["hash-of-new-a", None],
        }
        path = tmp_path / f"sessions-{of.swe_chat_revision[:8]}.parquet"
        pd.DataFrame(rows).to_parquet(path, index=False)
        return path

    monkeypatch.setattr(swe_chat, "fetch_sessions_parquet", fetch)
    pool = Pool(settings, NEWER)

    assert pool_module.release_sessions_of(pool.settings) == {"new-a": "hash-of-new-a", "new-b": ""}
    assert pool_module.checkpoint_sessions(pool.settings) == {"0123456789ab": ["new-a", "new-b"]}
    # The study's samples are on the validation release, read into its own data folder.
    assert pool_module.study_sessions(settings) == (set(STUDY[:2]), {"hash-one", "hash-two"})
    assert asked[-1] == (VALIDATION_REVISION, settings.data_dir)
    assert asked[0] == (NEWER, settings.data_dir / "new-sessions" / NEWER[:8])

    # A release whose table has no hashes: sessions are told apart by ID alone.
    def bare(of):
        path = tmp_path / "bare.parquet"
        pd.DataFrame({"session_id": ["new-a"]}).to_parquet(path, index=False)
        return path

    monkeypatch.setattr(swe_chat, "fetch_sessions_parquet", bare)
    assert pool_module.content_hashes(pool.settings) == {}
