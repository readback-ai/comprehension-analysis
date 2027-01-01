"""Whether a judge's quotes are in the messages it cites (#185). The sessions here are made
up, the judge is a stand-in, and no model is called."""

import json
import sys

import pandas as pd
import pytest
from test_judge_runner import FIXTURES, Client, _argv

from comprehension_analysis import judge_quotes, judge_runner
from comprehension_analysis.converter import convert_transcript
from comprehension_analysis.judge_quotes import (
    CITED,
    ELSEWHERE,
    FOUND,
    NO_QUOTE,
    NOT_FOUND,
    Checked,
    Messages,
    check,
    check_outputs,
    explanations,
    holds,
    lines,
)
from comprehension_analysis.judge_readings import READINGS, output_schema
from comprehension_analysis.judge_runner import DocentBackend

EDIT = {
    "id": "call-1",
    "name": "Edit",
    "input": {
        "file_path": "upload.py",
        "new_string": "for attempt in range(3):\n    if send(payload):\n        break\n"
        '    log("retrying")',
    },
}
MAIN = [
    "Please add a retry to the upload, and don't touch the tests.",
    {
        "reasoning": "The upload has no retry yet. I'll wrap the call.",
        "text": "I'll add a retry with a short wait.",
        "tool_calls": [EDIT],
    },
    "The file upload.py has been updated.",
    "Done. All 12 tests pass, and the upload now retries three times.",
    "Looks good. Why three times and not five?",
]


def _session(*messages, transcript: str = "main", minute: int = 0) -> pd.DataFrame:
    """A transcript's message rows, with what a judge is shown of each: a message is its
    text, or its text, reasoning and tool calls."""
    rows = []
    for position, message in enumerate(messages):
        parts = {"text": message} if isinstance(message, str) else dict(message)
        calls = parts.get("tool_calls")
        rows.append(
            {
                "transcript": transcript,
                "position": position,
                "timestamp": pd.Timestamp("2026-03-01 10:00", tz="UTC")
                + pd.Timedelta(minutes=minute + position),
                "text": parts.get("text"),
                "reasoning": parts.get("reasoning"),
                "tool_calls": json.dumps(calls) if calls else None,
            }
        )
    return pd.DataFrame(rows)


def _cite(label: str, quote: str | None = None) -> str:
    return f"[{label}]" if quote is None else f"[{label}:<RANGE>{quote}</RANGE>]"


@pytest.mark.parametrize(
    "quote",
    [
        "All 12 tests pass",  # as it is written
        "All 12 tests pass, and the upload now retries three times.",
        "All  12 tests\npass,\n   and the upload",  # white space
        "and don’t touch the tests",  # a typographic quote mark for the plain one
        "“retrying”",
    ],
)
def test_a_quote_is_held_whatever_its_white_space_and_quote_marks(quote):
    text = "\n".join([MAIN[0], MAIN[3], 'log("retrying")'])
    assert holds(text, quote)


@pytest.mark.parametrize(
    "quote",
    [
        "All 13 tests pass",  # made up
        "all 12 tests pass",  # letter case counts
        "All 12 tests pass. And the upload",  # so does punctuation
        "All 12 tests ... retries three times",  # a shortened quote isn't the words
        "",
        "  \n ",
    ],
)
def test_a_quote_that_isnt_the_messages_words_isnt_held(quote):
    assert not holds(MAIN[3], quote)


def test_a_quote_of_json_is_held_as_it_is_written_there_or_as_it_reads():
    text = 'if send(payload):\n    log("retrying")'
    # As the JSON of a tool call's input writes it, and the other way round.
    assert holds(text, 'if send(payload):\\n    log(\\"retrying\\")')
    assert holds(json.dumps({"new_string": text}), 'if send(payload):\n    log("retrying")')
    assert holds("a tab\there, caf\\u00e9", "a tab\\there, café")
    # A backslash that is the text's own is still matched as it is.
    assert holds(r"split on \d+ and \\server\share", r"\d+ and \\server\share")
    assert not holds(text, 'log(\\"again\\")')


def test_each_citation_gets_one_of_four_results():
    messages = Messages(_session(*MAIN))
    explanation = (
        f"The agent says the tests pass {_cite('T0B3', 'All 12 tests pass')} after the human"
        f" asked for a retry {_cite('T0B0', 'add a retry to the  upload, and don’t touch')}."
        f" The human approves {_cite('T0B3', 'Looks good.')}, though the agent never ran"
        f" {_cite('T0B3', 'pytest -q reported 12 passed')}. See also {_cite('T0B2')} and"
        f" {_cite('T0B4', ' ')}."
    )

    assert check(explanation, messages) == [
        Checked("T0B3", FOUND),
        Checked("T0B0", FOUND),  # with other white space and another quote mark
        Checked("T0B3", ELSEWHERE, "T0B4"),  # the words of the next message
        Checked("T0B3", NOT_FOUND),  # made up
        Checked("T0B2", NO_QUOTE),
        Checked("T0B4", NO_QUOTE),  # a quote of nothing is no quote
    ]
    assert check("It follows from the session as a whole.", messages) == []
    assert check("", messages) == [] and check(None, messages) == []
    # A label on its own, or in other brackets, is not a citation.
    assert check("T0B3 says so (T0B3), as does {T0B4}.", messages) == []


def test_what_a_judge_is_shown_of_a_message_is_what_it_can_quote():
    messages = Messages(_session(*MAIN))

    def result(quote: str) -> str:
        (found,) = check(_cite("T0B1", quote), messages)
        return found.result

    assert result("I'll add a retry with a short wait.") == FOUND  # its text
    assert result("The upload has no retry yet.") == FOUND  # its reasoning
    # A tool call's input, as the JSON it is shown in and as what that JSON holds.
    assert result('"file_path": "upload.py"') == FOUND
    assert result("for attempt in range(3):\\n    if send(payload):") == FOUND
    assert result("for attempt in range(3):\n    if send(payload):") == FOUND
    assert result('log(\\"retrying\\")') == FOUND and result('log("retrying")') == FOUND
    assert result("Edit") == FOUND  # and its name
    assert result("call-1") == NOT_FOUND  # its ID isn't shown


def test_a_misplaced_quote_is_looked_for_nearest_first_then_in_other_transcripts():
    main = _session("retry it", "ok", "done", "fine", "retry it", "retry it")
    side = _session("the subagent's own words", "retry it", transcript="agent-1", minute=30)
    messages = Messages(pd.concat([main, side], ignore_index=True))

    def at(cited: str, quote: str = "retry it") -> str:
        (found,) = check(_cite(cited, quote), messages)
        return found.found_at if found.result == ELSEWHERE else found.result

    assert at("T0B4") == FOUND
    assert at("T0B3") == "T0B4"  # one away, not the three to the first message
    assert at("T0B1") == "T0B0"
    assert at("T0B2") == "T0B0"  # as far either way: the earlier one
    # Another transcript's message only where the cited transcript has none that holds it.
    assert at("T1B0") == "T1B1"
    assert at("T0B2", "the subagent's own words") == "T1B0"
    assert at("T1B1", "fine") == "T0B3"
    # A label of no message is still a citation: its quote is looked for everywhere.
    assert "T0B99" not in messages and "T0B5" in messages
    assert at("T0B99") == "T0B5" and at("T7B0") == "T0B0"
    assert at("T0B99", "never said") == NOT_FOUND


def test_the_strings_that_cite_are_the_ones_the_schemas_mark():
    assert {"explanation", "claims"} == CITED
    for reading in READINGS.values():  # every list of every reading has one
        for listed in output_schema(reading)["properties"].values():
            assert CITED & set(listed["items"]["properties"])

    output = {
        "deliveries": [
            {"message": "[T0B3]", "explanation": f"it delivers {_cite('T0B3', 'Done.')}"},
            {
                "delivery": "T0B3",
                "claims": {"text": "claims [T0B3]", "citations": [{"start_idx": 7}]},
            },
            {"message": "T0B4", "explanation": None},
        ],
        "move_ons": [{"message": "T0B4", "explanation": "the human moves on"}],
    }
    assert list(explanations(output)) == [
        f"it delivers {_cite('T0B3', 'Done.')}",
        "claims [T0B3]",  # the text of what Docent handed back as an object
        "the human moves on",
    ]
    # A message's own label is not a citation, bracketed or not.
    assert list(explanations({"turns": [{"message": "[T0B4]", "m5": "approval"}]})) == []
    assert list(explanations(None)) == [] and list(explanations("see [T0B1]")) == []


def _call(session_id: str, reading: str, output, **record) -> dict:
    return {"session_id": session_id, "reading": reading, "output": output, "error": None} | (
        {"candidate": "gpt-6.1-sol", "prompt_version": "v0", "cost_usd": 0.25} | record
    )


def _run() -> list[dict]:
    """A run's outputs: two readings over two sessions, one call that failed."""
    said = [
        {"message": "T0B4", "m5": "approval", "explanation": _cite("T0B4", "Looks good.")},
        {"message": "T0B0", "m5": "request", "explanation": "the human asks for it"},
    ]
    delivered = {
        "deliveries": [
            {"message": "T0B3", "explanation": f"{_cite('T0B3', 'Done.')} {_cite('T0B2')}"},
            {"message": "T0B1", "explanation": _cite("T0B1", "All 12 tests pass")},
            {"message": "T0B1", "explanation": _cite("T0B1", "I ran the whole suite")},
        ],
        "move_ons": [],
    }
    return [
        _call("s1", "segmentation", delivered),
        _call("s2", "segmentation", {"deliveries": [], "move_ons": []}, cost_usd=None),
        _call("s1", "m5", {"turns": said}, cost_usd=0.5),
        _call("s2", "m5", None, error="the model returned nothing", cost_usd="0.125"),
        _call("s3", "m5", {"turns": said}),  # a session whose messages aren't at hand
    ]


def test_a_runs_citations_are_counted_by_reading_next_to_what_it_cost():
    sessions = {"s1": _session(*MAIN), "s2": _session("hello")}

    checked, summary = check_outputs(_run(), sessions)

    assert checked.to_dict("records") == [
        {"session_id": "s1", "reading": "segmentation", "cited": "T0B3", "result": FOUND}
        | {"found_at": ""},
        {"session_id": "s1", "reading": "segmentation", "cited": "T0B2", "result": NO_QUOTE}
        | {"found_at": ""},
        {"session_id": "s1", "reading": "segmentation", "cited": "T0B1", "result": ELSEWHERE}
        | {"found_at": "T0B3"},
        {"session_id": "s1", "reading": "segmentation", "cited": "T0B1", "result": NOT_FOUND}
        | {"found_at": ""},
        {"session_id": "s1", "reading": "m5", "cited": "T0B4", "result": FOUND} | {"found_at": ""},
    ]
    # No words of a session are in it: the quotes stay in the run's outputs.
    assert "Looks good" not in checked.to_csv() and "tests pass" not in checked.to_csv()
    by_reading = summary.set_index("reading").to_dict("index")
    assert list(by_reading) == ["segmentation", "m5"]  # in the order they are read
    assert by_reading["segmentation"] == {
        "explanations": 3,
        "uncited": 0,
        FOUND: 1,
        ELSEWHERE: 1,
        NOT_FOUND: 1,
        NO_QUOTE: 1,
        "cost_usd": 0.25,  # a call with no cost recorded adds none
        "unchecked": 0,
    }
    assert by_reading["m5"] == {
        "explanations": 2,
        "uncited": 1,
        FOUND: 1,
        ELSEWHERE: 0,
        NOT_FOUND: 0,
        NO_QUOTE: 0,
        "cost_usd": 0.875,  # the failed call's cost counts: it was paid for
        "unchecked": 1,
    }
    assert lines(summary) == [
        "Quotes in the explanations, checked against the messages they cite:",
        "  segmentation: 3 quotes, 1 found, 1 in another message, 1 not found;"
        " 1 citation with no quote; 0 of 3 explanations cite nothing; $0.25",
        "  m5: 1 quote, 1 found, 0 in another message, 0 not found;"
        " 0 citations with no quote; 1 of 2 explanations cite nothing; $0.88",
        "  all: 4 quotes, 2 found, 1 in another message, 1 not found;"
        " 1 citation with no quote; 1 of 5 explanations cite nothing; $1.12",
        "  not checked, the session's messages aren't here: 1 call",
    ]


def test_a_run_with_nothing_to_check_says_so():
    empty = [_call("s1", "segmentation", {"deliveries": [], "move_ons": []})]
    checked, summary = check_outputs(empty, {"s1": _session("hello")})
    assert checked.empty and list(checked.columns) == list(judge_quotes.COLUMNS)
    assert lines(summary) == ["Quotes: no explanation to check."]
    assert lines(check_outputs([], {})[1]) == ["Quotes: no explanation to check."]
    # One reading with explanations has no line for all of them: it would say the same.
    one = [_call("s1", "m5", {"turns": [{"message": "T0B0", "explanation": _cite("T0B0")}]})]
    assert lines(check_outputs(one, {"s1": _session("hello")})[1]) == [
        "Quotes in the explanations, checked against the messages they cite:",
        "  m5: 0 quotes, 0 found, 0 in another message, 0 not found;"
        " 1 citation with no quote; 0 of 1 explanations cite nothing; $0.25",
    ]


def test_run_judge_says_how_many_quotes_were_found_and_writes_each_result(
    monkeypatch, tmp_path, capsys
):
    rows, _ = convert_transcript(FIXTURES / "claude_code_subagents.jsonl")
    main = rows[rows["transcript"] == "main"].set_index("position")
    words = " ".join(str(main.loc[4, "text"]).split()[:3])  # what the human said there
    assert words and words not in str(main.loc[3, "text"])

    def results(read):
        name = read["user_metadata"]["reading"]
        output = {key: [] for key in output_schema(READINGS[name])["properties"]}
        if name == "m5":
            cited = f"{_cite('T0B4', words)} {_cite('T0B3', words)} {_cite('T0B4', 'never said')}"
            output["turns"] = [{"message": "T0B4", "m5": "approval", "explanation": cited}]
        run_id = read["prompts_list"][0][0].id
        row = {"arguments_dict": {"run": {"id": run_id}}, "output": output}
        return [{**row, "input_tokens": 2000, "output_tokens": 100}]

    client = Client(results=results)
    monkeypatch.setattr(
        DocentBackend,
        "connect",
        lambda settings, candidate, version, **more: DocentBackend(
            client, "c-1", candidate, version
        ),
    )
    out_dir = tmp_path / "out"
    _argv(monkeypatch, tmp_path, "--episodes", "own", "--yes", "--out", str(out_dir))

    judge_runner.main()

    out = capsys.readouterr().out
    assert "Quotes in the explanations, checked against the messages they cite:" in out
    line = next(line for line in out.splitlines() if line.startswith("  m5: "))
    assert line.startswith(
        "  m5: 3 quotes, 1 found, 1 in another message, 1 not found; 0 citations with no quote;"
        " 0 of 1 explanations cite nothing; $"
    )
    assert out.index("Quotes in the explanations") < out.index("Tables written to")
    assert words not in out  # counts only
    written = pd.read_csv(out_dir / "quotes.csv", keep_default_na=False)
    assert written.to_dict("records") == [
        {"session_id": "s3", "reading": "m5", "cited": "T0B4", "result": FOUND, "found_at": ""},
        {"session_id": "s3", "reading": "m5", "cited": "T0B3", "result": ELSEWHERE}
        | {"found_at": "T0B4"},
        {"session_id": "s3", "reading": "m5", "cited": "T0B4", "result": NOT_FOUND}
        | {"found_at": ""},
    ]


def test_the_command_checks_a_run_made_before(monkeypatch, tmp_path, capsys):
    run = tmp_path / "runs" / "one"
    run.mkdir(parents=True)
    (run / "outputs.jsonl").write_text("".join(json.dumps(call) + "\n" for call in _run()))
    messages = tmp_path / "messages"
    messages.mkdir()
    _session(*MAIN).to_parquet(messages / "s1.parquet", index=False)
    _session("hello").to_parquet(messages / "s2.parquet", index=False)
    monkeypatch.setenv("CA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["check-quotes", str(run), "--messages", str(messages)])

    judge_quotes.main()

    out = capsys.readouterr().out.splitlines()
    assert out[0] == f"{run}: gpt-6.1-sol, prompts v0"
    sessions = {"s1": _session(*MAIN), "s2": _session("hello")}
    assert out[1:6] == lines(check_outputs(_run(), sessions)[1])
    assert out[5] == "  not checked, the session's messages aren't here: 1 call"
    assert out[6] == f"  each citation's result is in {run / 'quotes.csv'}" and len(out) == 7
    assert "s1" not in "".join(out[1:6]) and "Looks good" not in "".join(out)
    assert len(pd.read_csv(run / "quotes.csv")) == 5

    # A folder that isn't a run's is refused, and nothing is written in it.
    other = tmp_path / "runs" / "other"
    other.mkdir()
    monkeypatch.setattr(sys, "argv", ["check-quotes", str(other), "--messages", str(messages)])
    with pytest.raises(SystemExit, match="has no outputs.jsonl"):
        judge_quotes.main()
    assert list(other.iterdir()) == []
