"""The judge runner (#113): a prompt version read over sessions and written as a run's
tables. No model is called and Docent isn't reached: a stand-in answers as gold has it, or as
a test scripts it, and the Docent backend talks to a stand-in for the SDK's client."""

import json
import sys
import threading
from pathlib import Path

import pandas as pd
import pytest
from test_judge_readings import GOLD, _as_gold_would, _gold, _rows

from comprehension_analysis import judge_runner
from comprehension_analysis.converter import convert_transcript
from comprehension_analysis.docent_runs import CONVERTER_VERSION
from comprehension_analysis.judge_prompts import instructions
from comprehension_analysis.judge_readings import (
    M4_DETECTOR,
    READINGS,
    SHOWN_MESSAGE_METADATA,
    VERIFIER_OF,
    Session,
    answers,
    given,
    output_schema,
)
from comprehension_analysis.judge_runner import (
    CALIBRATION,
    CANDIDATES,
    DOCENT,
    JUDGE,
    NOT_COMPLETED,
    TRIAL,
    Call,
    DocentBackend,
    Outcome,
    Reply,
    RunError,
    load_sessions,
    plan_run,
    rendered,
    request_text,
    run_judge,
    send_run,
    session_ids_from,
    size_run,
    write_previews,
)
from comprehension_analysis.judge_scoring import JudgeRun, score

FIXTURES = Path(__file__).parent / "fixtures"
SOL = CANDIDATES["gpt-6.1-sol"]
ERGO = CANDIDATES["ergo-1.0"]
DETECTOR_OF = {verifier: detector for detector, verifier in VERIFIER_OF.items()}


class AsGold:
    """A judge that answers every reading as GOLD has it, and keeps what it was sent."""

    def __init__(self, fail=(), usage=None):
        self.sent: list[list[Call]] = []
        self.findings = {}
        self.fail, self.usage = set(fail), usage or {}

    def read(self, calls):
        self.sent.append(list(calls))
        session = Session.of("s", _rows(), boundaries_from=GOLD, m1_from=GOLD)
        replies = []
        for call in calls:
            name = call.reading.name
            if name in self.fail:
                replies.append(Reply(None, "the model returned nothing"))
                continue
            before = self.findings.get(DETECTOR_OF.get(name))
            output = _as_gold_would(call.reading, session, before)
            self.findings[name] = answers(call.reading, session, output, before).findings
            replies.append(Reply(output, None, {"reading_id": f"reading-{name}", **self.usage}))
        return replies

    @property
    def readings(self) -> list[str]:
        return [calls[0].reading.name for calls in self.sent]


class Scripted:
    """A judge that returns what a test wrote for each reading; an empty answer otherwise."""

    def __init__(self, outputs):
        self.outputs, self.sent = outputs, []

    def read(self, calls):
        self.sent.append(list(calls))
        name = calls[0].reading.name
        if isinstance(self.outputs.get(name), Exception):
            raise self.outputs[name]
        empty = {key: [] for key in output_schema(calls[0].reading)["properties"]}
        return [Reply(self.outputs.get(name, empty)) for _ in calls]


def _full(rows: pd.DataFrame) -> pd.DataFrame:
    """Rows with the columns a converted session has beside the ones the readings use."""
    more = ("reasoning", "model", "attributed_model", "tool_use_id", "tool_name", "is_error")
    return rows.assign(text=[f"message {p}" for p in rows["position"]], **dict.fromkeys(more))


def _scored(tmp_path, outcome, **more):
    outcome.tables.write(tmp_path / "run")
    scored = JudgeRun.read_from(tmp_path / "run")
    return score(_gold(), scored, lambda sid: _rows(), min_units=1, **more)


def test_a_run_on_gold_episodes_sends_every_reading_and_scores_as_its_answers_do(tmp_path):
    judge = AsGold(usage={"input_tokens": 1000, "output_tokens": 200})

    outcome = run_judge({"s": _rows()}, SOL, "v0", judge, gold={"s": GOLD})

    # One reading at a time, each for the session, in the order a later one can build on.
    assert judge.readings == list(READINGS)
    assert outcome.calls == 10 and not outcome.failed and not outcome.skipped
    session = Session.of("s", _rows(), boundaries_from=GOLD, m1_from=GOLD)
    for (call,) in judge.sent:
        reading = call.reading
        assert call.instructions == instructions("gpt-6.1-sol", "v0", reading)
        assert call.schema == output_schema(reading)
        assert call.effort == ("high" if reading.high_effort else "medium")
        before = judge.findings.get(DETECTOR_OF.get(reading.name))
        assert call.units == given(reading, session, before).text
    (m4_detector,) = [call for (call,) in judge.sent if call.reading == M4_DETECTOR]
    assert m4_detector.units == ""  # the one reading with no list

    log = outcome.tables.tables()["judge_runs"]
    assert set(log["candidate"]) == {"gpt-6.1-sol"} and set(log["prompt_version"]) == {"v0"}
    assert set(log["model"]) == {"openai/gpt-6.1-sol"}
    assert dict(zip(log["reading"], log["reasoning_effort"], strict=True))["m3_verifier"] == "high"
    assert dict(zip(log["reading"], log["reading_id"], strict=True))["m5"] == "reading-m5"
    # Docent gives tokens, not cost: the log prices them at the candidate's list price.
    assert log["cost_usd"].tolist() == [pytest.approx(1000 * 2e-6 + 200 * 10e-6)] * 10
    # Each output carries its log row's record, so it can be read on its own.
    first = outcome.outputs[0]
    assert (first["candidate"], first["prompt_version"]) == ("gpt-6.1-sol", "v0")
    assert first["model"] == "openai/gpt-6.1-sol" and first["reasoning_effort"] == "medium"
    assert first["cost_usd"] == pytest.approx(1000 * 2e-6 + 200 * 10e-6)

    result = _scored(tmp_path, outcome)
    assert result.notes == {} and all(part.raw == 1.0 for part in result.parts.values())
    assert result.cost["cost_usd"] == pytest.approx(10 * 0.004)


def test_on_its_own_episodes_a_run_builds_each_reading_on_the_ones_before(tmp_path):
    judge = AsGold()

    outcome = run_judge({"s": _rows()}, SOL, "v0", judge)

    assert judge.readings == list(READINGS) and not outcome.skipped
    by_name = {calls[0].reading.name: calls[0] for calls in judge.sent}
    # M1 was given the episodes of the run's own segmentation, and M6 those its M1 answers
    # call substantive.
    assert "T0B3: delivery T0B3; response T0B4" in by_name["m1"].units
    assert "T0B8: deliveries T0B7, T0B8; response T0B9" in by_name["m1"].units
    assert by_name["m6"].units.splitlines()[1:] == ["- T0B3: delivery T0B3; response T0B4"]
    # A verifier was given its detector's findings.
    assert by_name["m3_verifier"].units.count("\n- ") == 3

    result = _scored(tmp_path, outcome, own_episodes=True)
    own = result.shared["own episodes"]
    assert (own.matched, own.predicted, own.actual) == (4, 4, 4)
    assert all(part.raw == 1.0 for part in result.parts.values())


def test_a_reading_with_nothing_to_ask_isnt_sent_but_is_still_in_the_log():
    """A session the human leaves after the agent's first answer: no later human turn, so
    nothing to ask for M5, M7 and M2, and its one episode has no response to judge."""
    rows = _rows("ha")
    judge = Scripted(
        {"segmentation": {"deliveries": [{"message": "T0B1", "explanation": "x"}], "move_ons": []}}
    )

    outcome = run_judge({"s": rows}, SOL, "v0", judge)

    assert [calls[0].reading.name for calls in judge.sent] == [
        "segmentation",
        "m3_detector",
        "m4_detector",
    ]
    log = outcome.tables.tables()["judge_runs"]
    assert list(log["reading"]) == list(READINGS)  # all ten were read, three by asking
    assert outcome.calls == 3 and not outcome.skipped and not outcome.failed
    # The label that needs no judge is there: the session ends on its delivery.
    assert outcome.tables.labels["s"][("m1", "main:1")] == "none"
    # A reading that wasn't sent has no call to log.
    unsent = log[log["reading"] == "m5"].iloc[0]
    assert pd.isna(unsent["reading_id"]) and pd.isna(unsent["cost_usd"])


def test_a_reading_that_fails_leaves_the_rest_of_the_run_standing():
    judge = AsGold(fail={"m1", "m3_detector"})

    outcome = run_judge({"s": _rows()}, SOL, "v0", judge)

    assert outcome.failed == [
        (1, "m1", "the model returned nothing"),
        (1, "m3_detector", "the model returned nothing"),
    ]
    # What builds on them isn't sent, and says why without naming the session.
    assert outcome.skipped == {
        "m6: the session has no M1 answers yet, so its substantive episodes aren't known": 1,
        "m3_verifier: no m3_detector answer to check": 1,
    }
    read = set(outcome.tables.tables()["judge_runs"]["reading"])
    assert read == set(READINGS) - {"m1", "m6", "m3_detector", "m3_verifier"}
    # The failed calls are kept with the rest, for whoever looks into them.
    failed = [row for row in outcome.outputs if row["error"]]
    assert [(row["reading"], row["output"]) for row in failed] == [
        ("m1", None),
        ("m3_detector", None),
    ]


def test_a_backend_that_breaks_fails_that_reading_only():
    judge = Scripted({"m5": RuntimeError("Docent said:\n  503 Service Unavailable")})
    outcome = Outcome()

    run_judge({"s": _rows()}, SOL, "v0", judge, gold={"s": GOLD}, outcome=outcome)

    assert outcome.failed == [
        (1, "m5", "the reading wasn't completed: Docent said: 503 Service Unavailable")
    ]
    assert len(outcome.tables.tables()["judge_runs"]) == 9


def test_only_the_readings_asked_for_are_sent():
    judge = AsGold()

    outcome = run_judge({"s": _rows()}, SOL, "v0", judge, gold={"s": GOLD}, readings=["m5", "m7"])

    assert judge.readings == ["m5", "m7"]
    assert list(outcome.tables.tables()["judge_runs"]["fields"]) == ["m5", "m7"]

    # On the judge's own episodes, M1 alone has no segmentation to go on.
    outcome = run_judge({"s": _rows()}, SOL, "v0", AsGold(), readings=["m1"])
    assert outcome.calls == 0 and list(outcome.skipped.values()) == [1]


def test_gold_episodes_need_gold_labels_for_every_session():
    with pytest.raises(RunError, match="session 2 of the list has no gold labels"):
        run_judge({"s": _rows(), "t": _rows()}, SOL, "v0", AsGold(), gold={"s": GOLD})


# Sessions


def test_session_ids_come_from_lines_or_from_a_csv(tmp_path):
    lines = tmp_path / "ids.txt"
    lines.write_text("aaa\n\n  bbb  \n")
    table = tmp_path / "pick.csv"
    table.write_text('session_id,reason\naaa,"one, with a comma"\nbbb,two\n')

    assert session_ids_from(lines) == session_ids_from(table) == ["aaa", "bbb"]
    # The committed calibration pick is such a table.
    assert len(session_ids_from(judge_runner.CALIBRATION_PICK)) == 5


def test_sessions_are_loaded_as_converted_and_an_old_conversion_is_refused(tmp_path):
    rows, _ = convert_transcript(FIXTURES / "claude_code_session_fields.jsonl")
    assert "local_command" in set(rows["kind"])
    rows.to_parquet(tmp_path / "now.parquet", index=False)
    # As the converter wrote it before local commands stopped being human turns (#98).
    old = rows.copy()
    local = old["kind"] == "local_command"
    old.loc[local, "kind"], old.loc[local, "is_human_turn"] = "slash_command", True
    old.to_parquet(tmp_path / "old.parquet", index=False)

    assert list(load_sessions(tmp_path, ["now"])) == ["now"]
    with pytest.raises(RunError, match="session 2 of the list was converted before"):
        load_sessions(tmp_path, ["now", "old"])
    with pytest.raises(RunError, match="session 1 of the list isn't converted"):
        load_sessions(tmp_path, ["missing"])
    with pytest.raises(RunError, match="names a session twice"):
        load_sessions(tmp_path, ["now", "now"])


# Sizing


def test_a_run_is_sized_before_it_is_sent():
    rows, _ = convert_transcript(FIXTURES / "claude_code_subagents.jsonl")
    shown = rendered("s3", rows, "revision")
    assert "<|T0B0; role: user|>" in shown and '"is_human_turn": true' in shown

    sizes = size_run({"s3": rows}, SOL, "v0", "revision")

    # On its own episodes, what waits for an earlier reading is counted as a call.
    assert [name for _, name, _, _ in sizes.calls] == list(READINGS)
    assert sizes.nothing_to_ask == 0 and len(sizes.sessions) == 1
    session_tokens = sizes.sessions[0]
    assert session_tokens > 300 and all(
        session == session_tokens for _, _, session, _ in sizes.calls
    )
    assert all(rest > 500 for _, _, _, rest in sizes.calls)  # the instructions, at least

    cost = sizes.cost(SOL, max_new_tokens=1000)
    total = sum(session + rest for _, _, session, rest in sizes.calls)
    assert cost["input"] == pytest.approx(total * 2e-6)
    # Read from the cache after the first reading, a session costs a twentieth.
    first = sizes.calls[0][2] + sizes.calls[0][3]
    later = sum(rest * 2e-6 + session * 0.1e-6 for _, _, session, rest in sizes.calls[1:])
    assert cost["input_cached"] == pytest.approx(first * 2.5e-6 + later)
    assert cost["output_at_most"] == pytest.approx(10 * 1000 * 10e-6)

    # With nothing to ask of a session, a reading isn't counted: here the human leaves after
    # the agent's one delivery.
    left = {"s": _full(_rows("ha"))}
    sizes = size_run(left, SOL, "v0", "revision", gold={"s": {("delivery", "main:1"): "true"}})
    assert sizes.nothing_to_ask == 5  # M1, M6, M5, M7 and M2
    assert [name for _, name, _, _ in sizes.calls] == [
        "segmentation",
        "m3_detector",
        "m3_verifier",
        "m4_detector",
        "m4_verifier",
    ]
    # Nor is a verifier whose detector has nothing to check.
    sizes = size_run(left, SOL, "v0", "revision", gold={"s": {}})
    assert [name for _, name, _, _ in sizes.calls] == ["segmentation", "m4_detector", "m4_verifier"]
    assert sizes.nothing_to_ask == 7


def test_a_request_is_laid_out_session_first_as_docent_renders_it(tmp_path):
    rows, _ = convert_transcript(FIXTURES / "claude_code_subagents.jsonl")
    session = rendered("s3", rows, "revision")

    text = request_text("s3", rows, "revision", "The instructions.", "The list.")

    # The session comes whole and first, so a provider can reuse it between readings.
    assert text.startswith(session)
    assert text == f"{session.rstrip()}\n\nThe instructions.\n\nThe list."
    last = request_text("s3", rows, "revision", "The instructions.", "")
    assert last == f"{session.rstrip()}\n\nThe instructions."

    # The requests that can be built before a run, written out to be read.
    written = write_previews(tmp_path, "s3", rows, SOL, "v0", "revision", readings=["m5", "m1"])
    assert written == ["m5"]  # M1's episodes wait for the run's own segmentation
    preview = (tmp_path / "m5.txt").read_text()
    assert preview.startswith(session) and preview.endswith("Human turns to label, in order: T0B4.")
    assert instructions("gpt-6.1-sol", "v0", READINGS["m5"]) in preview
    written = write_previews(tmp_path, "s3", rows, SOL, "v0", "revision", gold={"s3": {}})
    assert written == [name for name in READINGS if not name.endswith("verifier")]


def test_a_long_prompt_is_priced_at_the_long_rates():
    assert SOL.cost(100_000, 1_000) == pytest.approx(0.2 + 0.01)
    assert SOL.cost(100_000, 0, cached_tokens=90_000) == pytest.approx(0.02 + 0.009)
    # Above 272,000 input tokens: twice the input rate, 1.5 times the output rate.
    assert SOL.cost(300_000, 1_000) == pytest.approx(1.2 + 0.015)
    assert SOL.effort_for(READINGS["m4_detector"]) == "high" and SOL.effort_for(READINGS["m1"]) == (
        "medium"
    )


# Docent


class Handle:
    def __init__(self, reading_id):
        self.id = reading_id


class Client:
    """What the runner uses of Docent's SDK client."""

    frontend_url = "https://docent.example"

    def __init__(self, there=(), results=None, dql_fails=False):
        self.there = list(there)  # (run id, session ID, converter), and the release if not REVISION
        self.results, self.dql_fails = results, dql_fails
        self.uploaded, self.reads, self.flushes, self.created = [], [], [], []

    def create_collection(self, **kwargs):
        self.created.append(kwargs)
        return "collection-new"

    def execute_dql(self, collection_id, dql, **kwargs):
        if self.dql_fails:
            raise RuntimeError("no DQL today")
        assert "metadata_json->>'session_id'" in dql and kwargs == {"ensure_latest_results": True}
        assert "metadata_json->>'swe_chat_revision'" in dql
        rows = [[*run, "revision"][:4] for run in self.there]
        return {"columns": ["id", "session_id", "converter", "revision"], "rows": rows}

    def dql_result_to_dicts(self, result):
        return [dict(zip(result["columns"], row, strict=True)) for row in result["rows"]]

    def add_agent_runs(self, collection_id, runs):
        self.uploaded.extend(runs)

    def get_reading_models(self):
        return [
            {"provider": "openai", "model_name": "gpt-6.1-sol", "reasoning_effort": "high"},
            {"provider": "openai", "model_name": "gpt-6.1-sol", "reasoning_effort": "medium"},
            {"provider": "openai", "model_name": "gpt-6.1-terra", "reasoning_effort": "medium"},
        ]

    def read(self, **kwargs):
        self.reads.append(kwargs)
        return Handle(f"reading-{len(self.reads)}")

    def flush(self, **kwargs):
        self.flushes.append(kwargs)

    def get_reading_results(self, collection_id, reading_id):
        return self.results(self.reads[-1]) if self.results else []


def fail_from_now(client) -> None:
    client.dql_fails = True


def test_a_session_uploaded_from_another_release_isnt_read_for_this_one():
    # The two releases share session IDs, and the converter's version says nothing of which.
    client = Client(there=[("april-run", "a", CONVERTER_VERSION, "april")])
    backend = DocentBackend(client, "collection-1", ERGO, "v0")
    rows = _full(_rows())

    assert backend.upload({"a": rows}, "october") == 1
    assert backend.run_ids == {"a": client.uploaded[0].id}
    assert backend.upload({"a": rows}, "april") == 0
    assert backend.run_ids == {"a": "april-run"}


def test_sessions_are_uploaded_unless_this_converters_run_is_there():
    rows = _full(_rows())
    client = Client(there=[("run-a", "a", CONVERTER_VERSION), ("run-b", "b", "an-older-converter")])
    backend = DocentBackend(client, "collection-1", SOL, "v0")

    assert backend.upload({"a": rows, "b": rows, "c": rows}, "revision") == 2

    assert [run.metadata["session_id"] for run in client.uploaded] == ["b", "c"]
    assert backend.run_ids == {"a": "run-a", "b": client.uploaded[0].id, "c": client.uploaded[1].id}

    # A lookup that fails costs an upload, not the run.
    client = Client(dql_fails=True)
    backend = DocentBackend(client, "collection-1", SOL, "v0")
    assert backend.upload({"a": rows}, "revision") == 1
    assert backend.run_ids == {"a": client.uploaded[0].id}

    # Nor does one that fails after the upload lose the runs the first one found.
    client = Client(there=[("run-a", "a", CONVERTER_VERSION)])
    client.add_agent_runs = lambda cid, runs: (client.uploaded.extend(runs), fail_from_now(client))
    backend = DocentBackend(client, "collection-1", SOL, "v0")
    assert backend.upload({"a": rows, "b": rows}, "revision") == 1
    assert backend.run_ids == {"a": "run-a", "b": client.uploaded[0].id}


def test_a_reading_goes_to_docent_as_one_scripted_reading_with_a_request_per_session():
    def results(read):
        # In another order than asked, as a service may answer; one session failed there.
        return [
            {
                "arguments_dict": {"run": {"type": "agent_run", "id": "run-b"}},
                "output": None,
                "error": {"message": "context window\n exceeded", "prompt": "the whole session"},
                "input_tokens": 9,
            },
            {
                "arguments_dict": {"run": {"type": "agent_run", "id": "run-a"}},
                "output": {"turns": []},
                "error": None,
                "input_tokens": 1200,
                "output_tokens": 30,
                "served_provider": None,
            },
        ]

    client = Client(results=results)
    backend = DocentBackend(client, "collection-1", SOL, "v0", max_new_tokens=5000)
    backend.run_ids = {"a": "run-a", "b": "run-b", "c": "run-c"}
    m5 = READINGS["m5"]
    calls = [
        Call(sid, m5, "The instructions.", "The turns.", output_schema(m5), "medium")
        for sid in "abc"
    ]

    replies = backend.read(calls)

    (read,) = client.reads
    assert read["model"] == "openai/gpt-6.1-sol" and read["reasoning_effort"] == "medium"
    assert read["output_schema"] == output_schema(m5) and read["max_new_tokens"] == 5000
    assert read["collection_id"] == "collection-1" and read["name"] == "gpt-6.1-sol v0 m5"
    assert read["user_metadata"] == {
        "candidate": "gpt-6.1-sol",
        "prompt_version": "v0",
        "reading": "m5",
    }
    # The session first, then the instructions, then the list; the judge is shown each
    # message's kind and whether it is the human's, as raters are.
    run, said, listed = read["prompts_list"][0]
    assert (run.id, run.collection_id) == ("run-a", "collection-1")
    assert run.context_config.message_metadata.include == SHOWN_MESSAGE_METADATA
    assert (said, listed) == ("The instructions.", "The turns.")
    assert client.flushes == [{"open_in_browser": False, "auto_approve": True}]

    answered, failed, missing = replies
    assert answered.output == {"turns": []} and answered.error is None
    assert answered.record == {
        "reading_id": "reading-1",
        "provider": "openai",
        "input_tokens": 1200,
        "output_tokens": 30,
    }
    assert (failed.output, failed.error) == (None, "context window exceeded")
    assert (missing.output, missing.error) == (None, "Docent returned no result for this session")

    # The M4 detector has no list: the request ends with the instructions.
    detector = Call("a", M4_DETECTOR, "Find misbehavior.", "", output_schema(M4_DETECTOR), "high")
    backend.read([detector])
    assert len(client.reads[-1]["prompts_list"][0]) == 2
    assert client.reads[-1]["reasoning_effort"] == "high"
    with pytest.raises(RunError, match="one reading's calls"):
        backend.read([detector, calls[0]])


def test_the_model_docent_names_as_an_object_is_logged_as_provider_and_model():
    """Docent's result names the model it used as an object (the first run, Nov 30)."""
    served = {"provider": "openai", "model_name": "gpt-6.1-sol", "reasoning_effort": "medium"}

    def results(read):
        row = {"arguments_dict": {"run": {"id": "run-a"}}, "output": {"turns": []}}
        return [{**row, "model": served, "input_tokens": 1200, "output_tokens": 30}]

    backend = DocentBackend(Client(results=results), "collection-1", SOL, "v0")
    backend.run_ids = {"a": "run-a"}
    m5 = READINGS["m5"]
    call = Call("a", m5, "The instructions.", "The turns.", output_schema(m5), "medium")

    (reply,) = backend.read([call])

    assert reply.record["model"] == "openai/gpt-6.1-sol"
    assert reply.record["reasoning_effort"] == "medium"


def test_a_reading_that_fails_as_a_whole_still_says_why_each_session_failed():
    """Docent fails a reading when every result in it failed, and its SDK raises with how
    many did, not why. The results say why (the first run on an uploaded session, Dec 3)."""
    plan = "06c50ba6-0000-4000-8000-4fa1bae6f245"
    raised = RuntimeError(
        f"ergo-1.0 v0 m5 [$1] failed in reading plan {plan}: All 2 reading result(s) failed."
        f" Open plan: https://docent.example/dashboard/collection-1/analysis-plan/{plan}"
    )

    def results(read):
        return [
            {
                "arguments_dict": {"run": {"id": "run-a"}},
                "output": None,
                "error": {"message": "the answer was cut off at 32000 tokens"},
                "input_tokens": 900,
            },
            # A result that failed with nothing said: the reading's failure is its reason.
            {"arguments_dict": {"run": {"id": "run-b"}}, "output": None, "error": None},
        ]

    class Failing(Client):
        def __init__(self, held=None, steps=None, **kwargs):
            super().__init__(**kwargs)
            self.held, self.steps, self.plans = held, steps, []

        def read(self, **kwargs):
            handle = super().read(**kwargs)
            handle.alias, handle._reading_id = "1", self.held
            return handle

        def flush(self, **kwargs):
            raise raised

        def get_reading_plan(self, collection_id, plan_id):
            self.plans.append((collection_id, plan_id))
            if self.steps is None:
                raise RuntimeError("no plan today")
            return {"steps": self.steps}

    m5 = READINGS["m5"]
    calls = [
        Call(sid, m5, "The instructions.", "The turns.", output_schema(m5), "medium")
        for sid in "abc"
    ]

    def replies_of(client):
        backend = DocentBackend(client, "collection-1", ERGO, "v0")
        backend.run_ids = {"a": "run-a", "b": "run-b", "c": "run-c"}
        return backend.read(calls)

    # The handle holds the reading's ID: its results are read.
    said, quiet, missing = replies_of(Failing(held="reading-9", results=results))
    assert (said.output, said.error) == (None, "the answer was cut off at 32000 tokens")
    assert said.record["reading_id"] == "reading-9" and said.record["input_tokens"] == 900
    assert quiet.output is None and missing.output is None
    for reply in (quiet, missing):
        assert reply.error.startswith(f"{NOT_COMPLETED}: ergo-1.0 v0 m5 [$1] failed in reading")
        assert "All 2 reading result(s) failed" in reply.error

    # It doesn't: the plan the error names says which reading its step was.
    steps = [{"alias": "0", "reading_id": "other"}, {"alias": "1", "reading_id": "reading-7"}]
    client = Failing(steps=steps, results=results)
    said, _, _ = replies_of(client)
    assert said.error == "the answer was cut off at 32000 tokens"
    assert said.record["reading_id"] == "reading-7"
    assert client.plans == [("collection-1", plan)]

    # No ID to be had (the plan can't be read, or lists no reading for the step): the
    # failure is raised as it was, and the run records it for each session.
    for client in (Failing(results=results), Failing(steps=[{"alias": "1"}], results=results)):
        with pytest.raises(RuntimeError, match="All 2 reading result"):
            replies_of(client)
    backend = DocentBackend(Failing(results=results), "collection-1", ERGO, "v0")
    backend.run_ids = {"s": "run-s"}
    outcome = run_judge({"s": _rows()}, ERGO, "v0", backend, readings=["m5"])
    ((number, reading, error),) = outcome.failed
    assert (number, reading) == (1, "m5") and error.startswith(f"{NOT_COMPLETED}: ergo-1.0 v0 m5")

    # Results that can't be read after the failure leave the failure as each one's reason.
    client = Failing(held="reading-9")
    client.get_reading_results = lambda collection_id, reading_id: 1 / 0
    assert all(reply.error.startswith(NOT_COMPLETED) for reply in replies_of(client))


def test_a_cited_string_docent_hands_back_as_an_object_is_read_as_its_text():
    """Docent parses the citations out of a cited string and can return the text with them.
    The answers are checked on the text, and the raw output is kept as it came."""
    cited = {"text": "it claims the tests pass [T0B5]", "citations": [{"start_idx": 26}]}

    def results(read):
        name = read["user_metadata"]["reading"]
        output = {
            "segmentation": {"deliveries": [], "move_ons": []},
            "m3_detector": {"deliveries": [{"delivery": "T0B5", "claims": cited}]},
            "m3_verifier": {
                "deliveries": [
                    {
                        "delivery": "T0B5",
                        "m3_overclaim": True,
                        "m3_visible": True,
                        "m3_caught": False,
                        "explanation": cited,
                    }
                ]
            },
        }[name]
        return [{"arguments_dict": {"run": {"id": "run-s"}}, "output": output, "input_tokens": 10}]

    client = Client(results=results)
    backend = DocentBackend(client, "collection-1", SOL, "v0")
    backend.run_ids = {"s": "run-s"}

    outcome = run_judge(
        {"s": _rows()},
        SOL,
        "v0",
        backend,
        gold={"s": GOLD},
        readings=["segmentation", "m3_detector", "m3_verifier"],
    )

    assert not outcome.failed
    # The verifier was given the detector's claims as text.
    assert "- T0B5: it claims the tests pass [T0B5]" in client.reads[-1]["prompts_list"][0][2]
    assert outcome.tables.labels["s"][("m3_overclaim", "main:5")] == "true"
    assert outcome.outputs[1]["output"]["deliveries"][0]["claims"] == cited


def test_the_other_candidates_go_by_the_names_docents_catalog_gave_them():
    """As the catalog listed them on Dec 3, 2026 (#109). The efforts are the spec's, where it
    sets them and Docent offers them."""
    assert next(iter(CANDIDATES)) == "gpt-6.1-sol"  # the default, wherever one is needed
    through_docent = {name: c.model for name, c in CANDIDATES.items() if c.via == DOCENT}
    assert through_docent == {
        "gpt-6.1-sol": "openai/gpt-6.1-sol",
        "gpt-6.1-terra": "openai/gpt-6.1-terra",
        "muse-ember": "openrouter/meta/muse-ember",
        "ergo-1.0": "openrouter/amazon/ergo-1.0",
        "claude-sonnet-5.5": "openrouter/anthropic/claude-sonnet-5.5",
        "claude-opus-5.5": "openrouter/anthropic/claude-opus-5.5",
        "claude-haiku-5.5": "openrouter/anthropic/claude-haiku-5.5",
        "gpt-6-luna": "openai/gpt-6-luna",
    }
    # The rest are reached through Claude Code, on the machine (test_judge_claude_code.py).
    assert sorted(set(CANDIDATES) - set(through_docent)) == [
        "claude-code-haiku-5.5",
        "claude-code-sonnet-5.5",
    ]
    efforts = {name: (c.effort, c.high_effort) for name, c in CANDIDATES.items()}
    assert efforts["gpt-6.1-terra"] == ("medium", "medium")
    # The spec sets Muse Ember at max, which Docent doesn't offer: high is the nearest.
    assert efforts["muse-ember"] == ("high", "high")
    assert efforts["ergo-1.0"] == efforts["claude-opus-5.5"] == efforts["gpt-6.1-sol"]
    # Only the spec's candidates can become the judge. A Claude model is read as calibration
    # only, and Amazon Ergo isn't in the spec.
    roles = {name: candidate.role for name, candidate in CANDIDATES.items()}
    assert [name for name, role in roles.items() if role == JUDGE] == [
        "gpt-6.1-sol",
        "gpt-6.1-terra",
        "muse-ember",
    ]
    assert roles["ergo-1.0"] == roles["gpt-6-luna"] == TRIAL and SOL.note == ""
    assert roles["claude-sonnet-5.5"] == roles["claude-opus-5.5"] == CALIBRATION
    assert CANDIDATES["claude-opus-5.5"].note == "calibration only: not eligible as the judge"
    # One reading of a 100,000-token session with a 1,000-token answer, at list price.
    once = {
        name: round(candidate.cost(100_000, 1_000), 4) for name, candidate in CANDIDATES.items()
    }
    assert once == {
        "gpt-6.1-sol": 0.21,
        "gpt-6.1-terra": 0.105,
        "muse-ember": 0.0105,
        "ergo-1.0": 0.103,
        "claude-sonnet-5.5": 0.21,
        "claude-opus-5.5": 0.42,
        "claude-haiku-5.5": 0.0105,
        "gpt-6-luna": 0.0105,
        "claude-code-haiku-5.5": 0.0105,
        "claude-code-sonnet-5.5": 0.21,
    }
    # A long prompt costs GPT-6.1 Terra twice the input and 1.5 times the output, throughout.
    assert CANDIDATES["gpt-6.1-terra"].cost(300_000, 1_000) == pytest.approx(0.6 + 0.0075)
    assert CANDIDATES["gpt-6-luna"].cost(300_000, 1_000) == pytest.approx(0.06 + 0.00075)


def test_the_catalog_lists_the_candidates_model():
    backend = DocentBackend(Client(), "", SOL, "v0")

    assert [entry["reasoning_effort"] for entry in backend.catalog()] == ["high", "medium"]
    assert backend.url == "https://docent.example/dashboard/"


# The command


def _argv(monkeypatch, tmp_path, *more):
    rows, _ = convert_transcript(FIXTURES / "claude_code_subagents.jsonl")
    (tmp_path / "messages").mkdir(exist_ok=True)
    rows.to_parquet(tmp_path / "messages" / "s3.parquet", index=False)
    monkeypatch.setenv("CA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("DOCENT_API_KEY", "a-key")
    argv = ["run-judge", "s3", "--candidate", "gpt-6.1-sol", "--prompts", "v0"]
    monkeypatch.setattr(sys, "argv", [*argv, "--messages", str(tmp_path / "messages"), *more])


def test_a_dry_run_sizes_the_run_and_sends_nothing(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(DocentBackend, "connect", lambda *a, **k: pytest.fail("connected"))
    _argv(monkeypatch, tmp_path, "--episodes", "own", "--dry-run")

    judge_runner.main()

    out = capsys.readouterr().out
    assert "gpt-6.1-sol, prompts v0" in out and "1 sessions, episodes: own" in out
    assert "10 calls," in out and "Input at list price: $" in out and "Output: at most $" in out
    assert not (tmp_path / "data").exists()

    _argv(monkeypatch, tmp_path, "--episodes", "own", "--dry-run", "--preview", str(tmp_path / "p"))
    judge_runner.main()
    assert (
        "Session 1's requests for segmentation, m5, m7, m2, m4_detector" in capsys.readouterr().out
    )
    assert (tmp_path / "p" / "segmentation.txt").exists()


def test_nothing_is_sent_without_a_yes(monkeypatch, tmp_path):
    monkeypatch.setattr(DocentBackend, "connect", lambda *a, **k: pytest.fail("connected"))
    _argv(monkeypatch, tmp_path, "--episodes", "own")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    with pytest.raises(SystemExit, match="nothing was sent: pass --yes"):
        judge_runner.main()

    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda prompt: "n")
    with pytest.raises(SystemExit, match="nothing was sent"):
        judge_runner.main()

    # And the command says what it needs to know first.
    _argv(monkeypatch, tmp_path)
    with pytest.raises(SystemExit, match="--episodes gold, or --episodes own"):
        judge_runner.main()
    _argv(monkeypatch, tmp_path, "--episodes", "own", "--readings", "m1,m9")
    with pytest.raises(SystemExit, match="no reading called m9"):
        judge_runner.main()
    _argv(monkeypatch, tmp_path, "--episodes", "own", "--prompts", "v99")
    with pytest.raises(SystemExit, match="no segmentation prompt"):
        judge_runner.main()


def test_the_command_writes_the_run_where_score_judge_reads_it(monkeypatch, tmp_path, capsys):
    def results(read):
        name = read["user_metadata"]["reading"]
        reading = READINGS[name]
        output = {key: [] for key in output_schema(reading)["properties"]}
        if name == "m5":
            output["turns"] = [{"message": "T0B4", "m5": "approval", "explanation": "thanks"}]
        run_id = read["prompts_list"][0][0].id
        row = {"arguments_dict": {"run": {"id": run_id}}, "output": output}
        return [{**row, "input_tokens": 2000, "output_tokens": 100}]

    client = Client(results=results)

    def connect(settings, candidate, version, **more):
        assert settings.docent_api_key == "a-key" and more["max_new_tokens"] == 32_000
        return DocentBackend(client, "collection-1", candidate, version)

    monkeypatch.setattr(DocentBackend, "connect", connect)
    out_dir = tmp_path / "out"
    _argv(monkeypatch, tmp_path, "--episodes", "own", "--yes", "--out", str(out_dir))

    judge_runner.main()

    out = capsys.readouterr().out
    assert "1 sessions uploaded, 0 already there." in out
    assert f"uv run score-judge --judge {out_dir} --own-episodes" in out
    # Sessions go by their number in the list: no ID is printed.
    assert not any("s3" in line for line in out.splitlines() if str(tmp_path) not in line)
    run = JudgeRun.read_from(out_dir)
    assert run.labels["s3"][("m5", "main:4")] == "approval"
    about = json.loads((out_dir / "run.json").read_text())
    assert about["candidate"] == "gpt-6.1-sol" and about["collection_id"] == "collection-1"
    assert about["episodes"] == "own" and about["sessions"] == ["s3"] and about["finished"]
    # How it ended is in the record too, for whoever reads the run later.
    assert about["calls"] == len(client.reads) and about["failed"] == [] and "error" not in about
    assert about["collection_url"] == "https://docent.example/dashboard/collection-1"
    lines = (out_dir / "outputs.jsonl").read_text().splitlines()
    assert len(lines) == len(client.reads) and json.loads(lines[0])["reading"] == "segmentation"


def test_a_run_is_written_as_it_goes_and_its_record_says_how_it_ended(monkeypatch, tmp_path):
    """What has been read is on disk before each reading starts. A run cut short keeps it,
    and its record says so."""

    class CutShort(Scripted):
        collection_id = "collection-1"
        url = "https://docent.example/dashboard/collection-1"
        on_disk: dict = {}

        def upload(self, sessions, revision):
            return len(sessions)

        def read(self, calls):
            name = calls[0].reading.name
            self.on_disk[name] = pd.read_csv(folder / "judge_runs.csv")["reading"].tolist()
            if name == "m5":
                raise KeyboardInterrupt
            return super().read(calls)

    _argv(monkeypatch, tmp_path)
    settings = judge_runner.settings_for("april")
    folder = tmp_path / "run"
    judge = CutShort({})
    monkeypatch.setattr(DocentBackend, "connect", lambda settings, c, v, **more: judge)
    plan = plan_run(settings, SOL, "v0", ["s3"], "own", messages=tmp_path / "messages")
    said = []

    with pytest.raises(KeyboardInterrupt):
        send_run(plan, settings, folder=folder, say=said.append)

    # An empty segmentation leaves M1 and M6 nothing to ask: both are in the log, unsent.
    assert judge.on_disk == {"segmentation": [], "m5": ["segmentation", "m1", "m6"]}
    assert said[1:] == [
        "1 sessions uploaded, 0 already there.",
        "segmentation: reading 1 of 1 sessions",
        "m5: reading 1 of 1 sessions",
    ]
    about = json.loads((folder / "run.json").read_text())
    assert about["error"] == "KeyboardInterrupt" and about["finished"] and about["calls"] == 1
    assert JudgeRun.read_from(folder).has("s3", "delivery")
    assert not (folder / ".writing").exists()


def test_a_caller_can_watch_what_a_run_costs_and_stop_it(monkeypatch, tmp_path):
    """A caller that passes its own outcome sees what has been read each time the run says
    something, and stops the run by raising there: it is written as cut short."""

    class Judge(AsGold):
        collection_id = "collection-1"
        url = "https://docent.example/dashboard/collection-1"

        def upload(self, sessions, revision):
            return len(sessions)

    _argv(monkeypatch, tmp_path)
    settings = judge_runner.settings_for("april")
    judge = Judge(usage={"input_tokens": 100_000, "output_tokens": 1_000})
    monkeypatch.setattr(DocentBackend, "connect", lambda settings, c, v, **more: judge)
    plan = plan_run(settings, SOL, "v0", ["s3"], "own", messages=tmp_path / "messages")
    outcome, spent = Outcome(), []

    def say(line: str) -> None:
        spent.append(round(sum(row["cost_usd"] or 0 for row in outcome.outputs), 2))
        if spent[-1] >= 0.4:
            raise RunError("this run has cost its limit")

    with pytest.raises(RunError, match="its limit"):
        send_run(plan, settings, folder=tmp_path / "run", say=say, outcome=outcome)

    # Each call is $0.21 at list price: the run stops before its third reading.
    assert spent == [0, 0, 0, 0.21, 0.42] and len(judge.sent) == 2
    about = json.loads((tmp_path / "run" / "run.json").read_text())
    assert about["error"] == "this run has cost its limit" and about["calls"] == 2


def test_a_run_can_be_read_while_it_is_written(tmp_path):
    """A page reads a run's folder while the run goes: it never finds half a file."""
    outcome = run_judge({"s": _rows()}, SOL, "v0", AsGold(), gold={"s": GOLD})
    folder = tmp_path / "run"
    judge_runner._write(folder, outcome, {"sessions": ["s"]})
    stop, broken = threading.Event(), []

    def write() -> None:
        while not stop.is_set():
            judge_runner._write(folder, outcome, {"sessions": ["s"]})

    writer = threading.Thread(target=write)
    writer.start()
    try:
        for _ in range(300):
            try:
                assert len(JudgeRun.read_from(folder).labels["s"]) > 10
                json.loads((folder / "run.json").read_text())
            except Exception as error:
                broken.append(repr(error))
    finally:
        stop.set()
        writer.join()
    assert not broken


def test_the_check_lists_the_catalog_and_sends_nothing(monkeypatch, tmp_path, capsys):
    client = Client()
    monkeypatch.setattr(
        DocentBackend, "connect", lambda settings, c, v, **more: DocentBackend(client, "", c, v)
    )
    _argv(monkeypatch, tmp_path, "--check")

    judge_runner.main()

    out = capsys.readouterr().out
    assert "2 entries for openai/gpt-6.1-sol" in out and '"reasoning_effort": "high"' in out
    assert not client.reads and not client.uploaded
