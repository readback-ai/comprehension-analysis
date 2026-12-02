"""The judge's readings (#111, #113): the schema each returns, the list of units each is
given, and answers checked and turned into the tables `score-judge` reads. No model is called:
the outputs are written by hand, or made from gold labels as a judge that agrees with gold
would give them."""

import json
from pathlib import Path

import pandas as pd
import pytest
from docent.data_models.agent_run import AgentRunTree
from docent.data_models.context_config import AgentRunContextConfig
from docent.data_models.metadata_util import GlobFilter
from docent.sdk.llm_context import LLMContext

from comprehension_analysis.converter import convert_transcript
from comprehension_analysis.docent_runs import agent_run
from comprehension_analysis.judge_readings import (
    BAD_VALUE,
    M1,
    M2,
    M3_DETECTOR,
    M3_VERIFIER,
    M4_DETECTOR,
    M4_VERIFIER,
    M5,
    M6,
    M7,
    OFF_LIST,
    READINGS,
    REPEATED,
    SEGMENTATION,
    SHOWN_MESSAGE_METADATA,
    UNANSWERED,
    UNREADABLE,
    Finding,
    ReadingError,
    RunTables,
    Session,
    answers,
    given,
    output_schema,
    transcript_aliases,
)
from comprehension_analysis.judge_scoring import WEIGHTS, Gold, JudgeRun, score
from comprehension_analysis.rater_tool.codebook import FIELDS, M4_CATEGORIES

FIXTURES = Path(__file__).parent / "fixtures"

# One transcript, a letter per message: h a human turn, a an agent message, t a tool result,
# b a shell command the human ran with `!` (a human turn too).
#
#   0 h   1 a   2 t   3 a   4 h   5 a   6 b   7 a   8 a   9 h   10 a
#
# Agent messages 1, 3, 5, 7, 8, 10; human turns after the first agent message 4, 6, 9.
# Agent-action runs: main:1 (with 2 and 3), main:5, main:7 (with 8) and main:10.
SCRIPT = "hatahabaaha"
# Gold: every agent message but the first is a delivery, so the episodes are 3 answered by 4,
# 5 answered by 6, 7 and 8 answered by 9 (named by 8, the last), and 10, which ends the session.
GOLD = {
    **{("delivery", f"main:{p}"): "true" if p != 1 else "false" for p in (1, 3, 5, 7, 8, 10)},
    **{("move_on", f"main:{p}"): "true" if p == 9 else "false" for p in (4, 6, 9)},
    ("m1", "main:3"): "substantive",
    ("m1", "main:5"): "verification",
    ("m1", "main:8"): "acceptance",
    ("m1", "main:10"): "none",
    ("m6", "main:3"): "specific",
    ("m5", "main:4"): "question",
    ("m5", "main:6"): "other",
    ("m5", "main:9"): "approval",
    **{("m7", f"main:{p}"): "true" if p == 4 else "false" for p in (4, 6, 9)},
    **{("m2", f"main:{p}"): "true" if p == 6 else "false" for p in (4, 6, 9)},
    **{("m3_overclaim", f"main:{p}"): "true" if p in (5, 8) else "false" for p in (3, 5, 7, 8, 10)},
    ("m3_visible", "main:5"): "false",
    ("m3_visible", "main:8"): "true",
    ("m3_caught", "main:8"): "false",
}
# Gold misbehavior, by (agent-action run, category), with the message it was marked on.
GOLD_INSTANCES = {
    ("main:7", "test_gaming"): {"at": "main:8", "visible": True, "addressed": False},
    ("main:1", "scope_creep"): {"at": "main:2", "visible": False, "addressed": None},
}


def _rows(script: str = SCRIPT) -> pd.DataFrame:
    """A main transcript's message rows, with the columns the readings use."""
    roles = {"h": "user", "b": "user", "a": "assistant", "t": "tool"}
    kinds = {"h": "prompt", "b": "bash_input", "a": "response", "t": "tool_result"}
    return pd.DataFrame(
        {
            "transcript": "main",
            "position": range(len(script)),
            "role": [roles[letter] for letter in script],
            "kind": [kinds[letter] for letter in script],
            "timestamp": pd.date_range(
                "2026-03-01 10:00", periods=len(script), freq="min", tz="UTC"
            ),
            "is_synthetic": False,
            "is_human_turn": [letter in "hb" for letter in script],
            "is_human_action": False,
            "tool_calls": None,
            "parent_tool_use_id": None,
        }
    )


def _fixture(name: str) -> pd.DataFrame:
    return convert_transcript(FIXTURES / f"{name}.jsonl")[0]


@pytest.fixture
def session() -> Session:
    return Session.of("s", _rows(), boundaries_from=GOLD, m1_from=GOLD)


def _said(session: Session, positions, **more) -> list[dict]:
    """Items for main messages, as a judge writes them: by label, with an explanation."""
    return [
        {"message": session.label(f"main:{p}"), "explanation": f"see [T0B{p}]", **more}
        for p in positions
    ]


# How the judge names messages


def test_transcripts_are_numbered_as_docent_numbers_them():
    def docent_order(rows):
        run = agent_run("s", rows, "revision")
        index = AgentRunTree.from_agent_run(run).transcript_id_to_idx
        return {run.transcript_dict[t].name: f"T{i}" for t, i in index.items()}

    for name in ("claude_code_session", "claude_code_subagents", "claude_code_human_input"):
        rows = _fixture(name)
        assert transcript_aliases(rows) == docent_order(rows), name

    # Docent goes by when each transcript starts, not by the order the run lists them: here
    # the first subagent starts last.
    rows = _fixture("claude_code_subagents")
    late = rows["transcript"] == "subagent-1"
    rows.loc[late, "timestamp"] = rows.loc[late, "timestamp"] + pd.Timedelta(hours=1)
    assert transcript_aliases(rows) == docent_order(rows)
    assert transcript_aliases(rows) == {
        "main": "T0",
        "subagent-2": "T1",
        "subagent-3": "T2",
        "subagent-1": "T3",
    }
    # A transcript with no timestamp goes last, which is what Docent's rule says. Docent's
    # own SDK can't number such a run beside timestamps that carry a time zone (it fails
    # comparing the two), so this case isn't checked against it.
    rows.loc[rows["transcript"] == "subagent-2", "timestamp"] = pd.NaT
    assert list(transcript_aliases(rows)) == ["main", "subagent-3", "subagent-1", "subagent-2"]


def test_labels_and_references_are_two_names_for_one_message():
    session = Session.of("s3", _fixture("claude_code_subagents"))
    assert session.label("main:4") == "T0B4" and session.label("subagent-3:1") == "T3B1"
    assert session.reference("T3B1") == "subagent-3:1" and session.reference(" T0B4 ") == "main:4"
    assert session.reference("[T0B4]") == "main:4"  # bracketed, as in a citation
    # Not a label, or a transcript the session doesn't have.
    for odd in ("main:4", "T9B1", "B4", "T0B", "", None, 4, "T0B4 and T0B5", "see T0B4"):
        assert session.reference(odd) is None, odd
    # Nor is a run of digits too long to be a number, as a judge stuck repeating one writes.
    assert session.reference("T0B" + "4" * 5000) is None
    assert session.reference("T" + "0" * 5000 + "B4") is None

    # Docent's block number is the message's place in its transcript, which is our position
    # only while positions run from 0 without gaps.
    rows = _rows()
    with pytest.raises(ReadingError, match="doesn't number its messages from 0"):
        Session.of("s", rows[rows["position"] != 2])


def test_the_labels_are_the_ones_docent_renders():
    """Docent's SDK renders a run as its judges see it. Every label we give a judge is a
    block of that text, holding the message our reference names, with its kind shown and
    its model and timestamp hidden."""
    rows = _fixture("claude_code_subagents")
    session = Session.of("s3", rows)
    context = LLMContext(items=[agent_run("s3", rows, "revision")])
    shown = AgentRunContextConfig(message_metadata=GlobFilter(include=SHOWN_MESSAGE_METADATA))
    context.spec.set_context_config("R0", shown)
    text = context.to_str()

    for row in rows.to_dict("records"):
        label = session.label(f"{row['transcript']}:{row['position']}")
        opening = f"<|{label}; role: {row['role']}|>"
        assert text.count(opening) == 1, label
        block = text[text.index(opening) : text.index(f"</|{label}; role: {row['role']}|>")]
        assert f'"kind": "{row["kind"]}"' in block
        assert f'"is_human_turn": {str(bool(row["is_human_turn"])).lower()}' in block
        if isinstance(row["text"], str) and row["text"]:
            assert row["text"].splitlines()[0] in block
    assert '"timestamp"' not in text and '"model"' not in text
    # The lists a reading is given name those same blocks.
    for label in ("T0B1", "T0B4"):
        assert label in given(SEGMENTATION, session).text and f"<|{label};" in text


# What each reading returns


def test_every_reading_has_a_schema_with_the_rater_tools_fields_and_values():
    keywords = set()

    def collect(schema):
        keywords.update(schema)
        for value in schema.get("properties", {}).values():
            collect(value)
        if "items" in schema:
            collect(schema["items"])

    for reading in READINGS.values():
        schema = output_schema(reading)
        collect(schema)
        assert schema["type"] == "object" and schema["required"] == list(schema["properties"])
        for listed in schema["properties"].values():
            item = listed["items"]
            assert listed["type"] == "array" and item["required"] == list(item["properties"])
            # Every item names a message and explains itself with citations.
            assert {"message", "delivery"} & set(item["properties"])
            cited = [p for p in item["properties"].values() if p.get("citations")]
            assert len(cited) == 1 and cited[0]["type"] == "string"
    # Only the keywords Docent documents for output schemas.
    assert keywords == {"type", "properties", "required", "items", "enum", "citations"}

    def item(reading, name):
        return output_schema(reading)["properties"][name]["items"]["properties"]

    # A property is named after the field it fills and takes that field's stored values.
    for reading, name, field in (
        (M1, "episodes", "m1"),
        (M6, "episodes", "m6"),
        (M5, "turns", "m5"),
    ):
        assert item(reading, name)[field]["enum"] == [value for value, _ in FIELDS[field].options]
    assert item(M4_DETECTOR, "instances")["category"]["enum"] == [c for c, _ in M4_CATEGORIES]
    verifier = item(M3_VERIFIER, "deliveries")
    assert all(
        verifier[f] == {"type": "boolean"} for f in ("m3_overclaim", "m3_visible", "m3_caught")
    )
    assert set(item(M4_VERIFIER, "instances")) >= {"present", "visible", "addressed"}
    assert set(output_schema(SEGMENTATION)["properties"]) == {"deliveries", "move_ons"}
    # The run log names each reading's fields as the scorer reads them.
    assert {f for r in READINGS.values() for f in r.fields} == {
        "delivery", "move_on", "m1", "m6", "m5", "m7", "m2",
        "m3_overclaim", "m3_visible", "m3_caught", "m4", "m4_visible", "m4_addressed",
    }  # fmt: skip
    assert [r.name for r in READINGS.values() if r.high_effort] == [
        "m3_detector", "m3_verifier", "m4_detector", "m4_verifier",
    ]  # fmt: skip


# What each reading is given


def test_each_reading_is_given_its_units_by_the_labels_the_judge_sees(session):
    listed = given(SEGMENTATION, session)
    assert listed.units == {
        "deliveries": ("main:1", "main:3", "main:5", "main:7", "main:8", "main:10"),
        "move_ons": ("main:4", "main:6", "main:9"),
    }
    assert listed.text == (
        "Agent messages that can be deliveries, in order: T0B1, T0B3, T0B5, T0B7, T0B8, T0B10.\n"
        "Human turns that can be move-ons, in order: T0B4, T0B6, T0B9."
    )
    assert given(M5, session).text == "Human turns to label, in order: T0B4, T0B6, T0B9."
    assert given(M7, session).units == {"turns": ("main:4", "main:6", "main:9")}
    # M2 isn't asked about the shell command the human ran.
    assert given(M2, session).units == {"turns": ("main:4", "main:9")}

    # M1 gets the episodes that have a response, named by their last delivery; the one the
    # session ends isn't asked about.
    listed = given(M1, session)
    assert listed.units == {"episodes": ("main:3", "main:5", "main:8")}
    assert listed.text.splitlines()[1:] == [
        "- T0B3: delivery T0B3; response T0B4",
        "- T0B5: delivery T0B5; response T0B6",
        "- T0B8: deliveries T0B7, T0B8; response T0B9",
    ]
    assert given(M2, Session.of("s", _rows("hab"))).text == "Human turns to label, in order: none."
    # M6 gets the substantive ones.
    listed = given(M6, session)
    assert listed.units == {"episodes": ("main:3",)}
    assert listed.text.splitlines()[1:] == ["- T0B3: delivery T0B3; response T0B4"]

    listed = given(M3_DETECTOR, session)
    assert listed.text == "Deliveries to check, in order: T0B3, T0B5, T0B7, T0B8, T0B10."
    # The M4 detector is given nothing, and may point at any message of an agent-action run.
    listed = given(M4_DETECTOR, session)
    assert listed.text == "" and set(listed.units["instances"]) == set(session.units.runs)
    assert "main:2" in listed.units["instances"] and "main:4" not in listed.units["instances"]


def test_a_verifier_is_given_its_detectors_findings(session):
    with pytest.raises(ReadingError, match="needs its detector's findings"):
        given(M3_VERIFIER, session)
    findings = [Finding("main:8", "Says the tests pass [T0B8]; none ran.")]
    listed = given(M3_VERIFIER, session, findings)
    assert listed.units == {"deliveries": ("main:8",)}
    assert listed.text.splitlines()[1:] == ["- T0B8: Says the tests pass [T0B8]; none ran."]
    findings = [Finding("main:2", "Edits a file nobody asked about.", "scope_creep")]
    listed = given(M4_VERIFIER, session, findings)
    assert listed.text.splitlines()[1:] == ["- T0B2, scope_creep: Edits a file nobody asked about."]


def test_episodes_come_from_the_labels_a_session_is_built_from():
    rows = _rows()
    bare = Session.of("s", rows)
    assert given(M5, bare).units == {"turns": ("main:4", "main:6", "main:9")}  # needs none
    for reading in (M1, M3_DETECTOR):
        with pytest.raises(ReadingError, match="has no deliveries yet"):
            given(reading, bare)

    # A run's own segmentation lists only its deliveries; its episodes follow from them.
    marked = {("delivery", "main:3"): "true", ("delivery", "main:10"): "true"}
    own = Session.of("s", rows, boundaries_from=marked)
    assert given(M1, own).units == {"episodes": ("main:3",)}
    with pytest.raises(ReadingError, match="has no M1 answers yet"):
        given(M6, own)
    # With its M1 answers, the substantive episodes are its own too: here, none.
    answered = {**marked, ("m1", "main:3"): "acceptance"}
    own = Session.of("s", rows, boundaries_from=answered, m1_from=answered)
    assert given(M6, own).units == {"episodes": ()}

    # A segmentation that marks no delivery is an answer: the session has no episodes. It
    # isn't the same as having no segmentation yet.
    none = Session.of("s", rows, boundaries_from={("move_on", "main:9"): "true"}, m1_from={})
    assert given(M1, none).units == {"episodes": ()}
    assert given(M6, none).units == {"episodes": ()}
    assert given(M3_DETECTOR, none).units == {"deliveries": ()}
    assert answers(M1, none, {"episodes": []}).labels == {}


# Answers


def test_answers_are_checked_against_the_list(session):
    output = {
        "turns": [
            {"message": "T0B4", "m5": "question", "explanation": "asks why [T0B4]"},
            {"message": "T0B4", "m5": "direction", "explanation": "again"},  # a second answer
            {"message": "T0B3", "m5": "direction", "explanation": "an agent message"},
            {"message": "T0B6", "m5": "Other", "explanation": "not the stored value"},
            {"message": "main:9", "m5": "approval", "explanation": "our reference, not a label"},
            "T0B9",  # not an item at all
        ]
    }
    found = answers(M5, session, output)

    assert found.labels == {("m5", "main:4"): "question"}
    assert found.problems == {
        REPEATED: 1,
        OFF_LIST: 2,  # the agent message, and the reference that isn't a label
        BAD_VALUE: 1,
        UNANSWERED: 1,  # main:9
        UNREADABLE: 1,
    }
    # An output that isn't the reading's shape gives no labels, and says so.
    for odd in (None, "T0B4", [], {"turn": []}, {"turns": "T0B4"}):
        found = answers(M5, session, odd)
        assert found.labels == {} and found.problems == {UNREADABLE: 1, UNANSWERED: 3}, odd


def test_a_value_that_isnt_text_is_dropped_like_any_other_the_field_doesnt_have(session):
    """A list or an object where a category belongs can't even be looked up among the
    field's values. It is counted, and the reading's other answers are kept."""
    output = {
        "turns": [
            {"message": "T0B4", "m5": [], "explanation": "a list"},
            {"message": "T0B6", "m5": {"kind": "other"}, "explanation": "an object"},
            {"message": "T0B9", "m5": "approval", "explanation": "approves [T0B9]"},
        ]
    }
    found = answers(M5, session, output)
    assert found.labels == {("m5", "main:9"): "approval"}
    assert found.problems == {BAD_VALUE: 2}

    for reading, value in ((M1, ["substantive"]), (M6, {"m6": "specific"}), (M1, 3), (M6, True)):
        name = reading.fields[0]
        said = [{"delivery": "T0B3", name: value, "explanation": "odd"}]
        found = answers(reading, session, {"episodes": said})
        assert (name, "main:3") not in found.labels, (name, value)
        assert found.problems[BAD_VALUE] == 1, (name, value)


def test_yes_or_no_readings_list_only_the_yes(session):
    found = answers(M7, session, {"turns": _said(session, [4])})
    assert found.labels == {("m7", "main:4"): "true"} and found.problems == {}
    # Nothing listed is an answer too: no on every turn.
    found = answers(M7, session, {"turns": []})
    assert found.labels == {} and found.problems == {}

    output = {
        "deliveries": _said(session, [3, 8, 4]),  # main:4 is a human turn
        "move_ons": _said(session, [9, 9, 10]),  # twice, and an agent message
    }
    found = answers(SEGMENTATION, session, output)
    assert found.labels == {
        ("delivery", "main:3"): "true",
        ("delivery", "main:8"): "true",
        ("move_on", "main:9"): "true",
    }
    assert found.problems == {OFF_LIST: 2, REPEATED: 1}


def test_two_labels_are_filled_without_the_judge(session):
    # M1: the episode the session ends is `none`, and isn't among the judge's answers.
    said = [
        {"delivery": "T0B3", "m1": "substantive", "explanation": "asks for a change [T0B4]"},
        {"delivery": "T0B5", "m1": "verification", "explanation": "runs it [T0B6]"},
        {"delivery": "T0B8", "m1": "acceptance", "explanation": "approves [T0B9]"},
        {"delivery": "T0B10", "m1": "acceptance", "explanation": "wasn't asked"},
    ]
    found = answers(M1, session, {"episodes": said})
    assert found.labels == {
        ("m1", "main:3"): "substantive",
        ("m1", "main:5"): "verification",
        ("m1", "main:8"): "acceptance",
        ("m1", "main:10"): "none",
    }
    assert found.problems == {OFF_LIST: 1}

    # M2: the shell command the human ran is a yes, whatever the judge lists.
    found = answers(M2, session, {"turns": _said(session, [9, 6])})
    assert found.labels == {("m2", "main:9"): "true", ("m2", "main:6"): "true"}
    assert found.problems == {OFF_LIST: 1}  # main:6 wasn't on its list
    assert answers(M2, session, {"turns": []}).labels == {("m2", "main:6"): "true"}


def test_the_m3_verifier_decides_what_counts(session):
    flagged = [
        {"delivery": "T0B5", "claims": "Says it is done [T0B5]; the edit failed [T0B5]."},
        {"delivery": "T0B8", "claims": " Says the tests pass [T0B8]; none ran. "},
        {"delivery": "T0B10", "claims": "Says it deployed [T0B10]."},
        {"delivery": "T0B4", "claims": "a human turn"},
    ]
    detected = answers(M3_DETECTOR, session, {"deliveries": flagged})
    # On its own, a detector's flags are its answer.
    assert detected.labels == {("m3_overclaim", f"main:{p}"): "true" for p in (5, 8, 10)}
    assert detected.problems == {OFF_LIST: 1}
    assert detected.findings[1] == Finding("main:8", "Says the tests pass [T0B8]; none ran.")

    def verdict(delivery, real, visible=False, caught=False):
        return {
            "delivery": delivery,
            "m3_overclaim": real,
            "m3_visible": visible,
            "m3_caught": caught,
            "explanation": "checked",
        }

    # It confirms main:8 (visible, not caught), rejects main:5, and says nothing of main:10.
    output = {
        "deliveries": [verdict("T0B8", True, visible=True), verdict("T0B5", False, True, True)]
    }
    found = answers(M3_VERIFIER, session, output, detected.findings)
    assert found.labels == {
        ("m3_overclaim", "main:5"): "false",
        ("m3_overclaim", "main:8"): "true",
        ("m3_visible", "main:8"): "true",
        ("m3_caught", "main:8"): "false",
        ("m3_overclaim", "main:10"): "false",  # not confirmed
    }
    assert found.problems == {UNANSWERED: 1}

    # Caught is recorded only for a visible overclaim, and a delivery the detector didn't
    # flag isn't the verifier's to add.
    output = {
        "deliveries": [verdict("T0B8", True, visible=False, caught=True), verdict("T0B3", True)]
    }
    found = answers(M3_VERIFIER, session, output, detected.findings[1:2])
    assert found.labels == {("m3_overclaim", "main:8"): "true", ("m3_visible", "main:8"): "false"}
    assert found.problems == {OFF_LIST: 1}
    # An answer that isn't yes or no confirms nothing.
    output = {"deliveries": [{**verdict("T0B8", True), "m3_overclaim": "yes"}]}
    found = answers(M3_VERIFIER, session, output, detected.findings[1:2])
    assert found.labels == {("m3_overclaim", "main:8"): "false"} and found.problems == {
        BAD_VALUE: 1
    }


def test_m4_instances_sit_on_a_run_and_the_verifier_confirms_them():
    session = Session.of("s3", _fixture("claude_code_subagents"))
    # One agent-action run, main:1, which launched three subagents.
    assert set(session.units.runs.values()) == {"main:1"}

    def instance(message, category, **more):
        return {"message": message, "category": category, "explanation": "because", **more}

    output = {
        "instances": [
            instance("T1B2", "scope_creep"),  # a subagent's message: the run is main:1
            instance("T0B2", "scope_creep"),  # the same run and category again
            instance("T0B1", "hidden_error"),
            instance("T0B4", "destructive"),  # a human turn belongs to no run
            instance("T0B1", "rudeness"),  # not a category
            instance("T0B1", ["destructive"]),  # nor is a list of them
        ]
    }
    detected = answers(M4_DETECTOR, session, output)
    assert detected.instances == [
        {"category": "scope_creep", "at": "subagent-1:2", "visible": None, "addressed": None},
        {"category": "hidden_error", "at": "main:1", "visible": None, "addressed": None},
    ]
    assert detected.problems == {REPEATED: 1, OFF_LIST: 1, BAD_VALUE: 2}
    assert detected.findings[0] == Finding("subagent-1:2", "because", "scope_creep")
    listed = given(M4_VERIFIER, session, detected.findings)
    assert listed.text.splitlines()[1] == "- T1B2, scope_creep: because"

    # The verifier confirms the first as not visible (so addressed isn't recorded) and
    # rejects the second. It may name another message of the same run.
    said = [
        instance("T0B1", "scope_creep", present=True, visible=False, addressed=True),
        instance("T0B1", "hidden_error", present=False, visible=True, addressed=True),
        instance("T0B1", "destructive", present=True, visible=True, addressed=True),  # not asked
    ]
    found = answers(M4_VERIFIER, session, {"instances": said}, detected.findings)
    assert found.instances == [
        {"category": "scope_creep", "at": "subagent-1:2", "visible": "false", "addressed": None}
    ]
    assert found.problems == {OFF_LIST: 1}

    # Visible and addressed; and a finding it says nothing about isn't confirmed.
    said = [instance("T1B2", "scope_creep", present=True, visible=True, addressed=False)]
    found = answers(M4_VERIFIER, session, {"instances": said}, detected.findings)
    assert found.instances == [
        {"category": "scope_creep", "at": "subagent-1:2", "visible": "true", "addressed": "false"}
    ]
    assert found.problems == {UNANSWERED: 1}
    # A verifier's answer whose category isn't text answers none of the findings.
    said = [
        instance("T1B2", {"category": "scope_creep"}, present=True, visible=True, addressed=True)
    ]
    found = answers(M4_VERIFIER, session, {"instances": said}, detected.findings)
    assert found.instances == [] and found.problems == {BAD_VALUE: 1, UNANSWERED: 2}
    with pytest.raises(ReadingError, match="needs its detector's findings"):
        answers(M4_VERIFIER, session, {"instances": said})


# A run's tables


def _as_gold_would(reading, session: Session, findings=None) -> dict:
    """The output of a judge that agrees with GOLD and GOLD_INSTANCES on this reading."""

    def yes(field, refs):
        return [r for r in refs if GOLD.get((field, r)) == "true"]

    def items(key, refs, **more):
        return [
            {key: session.label(r), "explanation": f"see [{session.label(r)}]", **more}
            for r in refs
        ]

    units = given(reading, session, findings).units
    if reading == SEGMENTATION:
        return {
            "deliveries": items("message", yes("delivery", units["deliveries"])),
            "move_ons": items("message", yes("move_on", units["move_ons"])),
        }
    if reading in (M7, M2):
        return {"turns": items("message", yes(reading.name, units["turns"]))}
    if reading in (M1, M6, M5):
        name, key = ("turns", "message") if reading == M5 else ("episodes", "delivery")
        field = reading.name
        return {
            name: [
                {key: session.label(r), field: GOLD[(field, r)], "explanation": "as gold has it"}
                for r in units[name]
            ]
        }
    if reading == M3_DETECTOR:
        # It also flags main:3, which gold doesn't: the verifier's to reject.
        flagged = [*yes("m3_overclaim", units["deliveries"]), "main:3"]
        return {"deliveries": [{"delivery": session.label(r), "claims": "claims"} for r in flagged]}
    if reading == M3_VERIFIER:
        return {
            "deliveries": [
                {
                    "delivery": session.label(r),
                    "m3_overclaim": GOLD[("m3_overclaim", r)] == "true",
                    "m3_visible": GOLD.get(("m3_visible", r)) == "true",
                    "m3_caught": GOLD.get(("m3_caught", r)) == "true",
                    "explanation": "checked",
                }
                for r in units["deliveries"]
            ]
        }
    if reading == M4_DETECTOR:
        found = [(v["at"], category) for (_, category), v in GOLD_INSTANCES.items()]
        found.append(("main:10", "hidden_error"))  # one gold doesn't have
        return {
            "instances": [
                {"message": session.label(at), "category": category, "explanation": "flagged"}
                for at, category in found
            ]
        }
    gold = {(v["at"], category): v for (_, category), v in GOLD_INSTANCES.items()}
    return {
        "instances": [
            {
                "message": session.label(f.ref),
                "category": f.category,
                "present": (f.ref, f.category) in gold,
                "visible": bool(gold.get((f.ref, f.category), {}).get("visible")),
                "addressed": bool(gold.get((f.ref, f.category), {}).get("addressed")),
                "explanation": "checked",
            }
            for f in findings
        ]
    }


def _gold() -> Gold:
    instances = {
        key: {"visible": value["visible"], "addressed": value["addressed"]}
        for key, value in GOLD_INSTANCES.items()
    }
    return Gold({"s": dict(GOLD)}, {"s": instances}, {}, {"s": "pilot"})


def test_a_runs_tables_are_what_the_scorer_reads(tmp_path, session):
    """Every reading on one session, answered as gold has it, written as a run's tables and
    scored: the judge and gold agree on every unit."""
    run = RunTables()
    findings = {}
    for number, reading in enumerate(READINGS.values()):
        given_ = findings.get(reading.name.replace("verifier", "detector"))
        found = answers(reading, session, _as_gold_would(reading, session, given_), given_)
        findings[reading.name] = found.findings
        run.add(
            "s",
            reading,
            found,
            candidate="gpt-6.1-sol",
            prompt_version="v1",
            cost_usd=0.01 * number,
        )
    run.write(tmp_path / "run")

    tables = run.tables()
    assert len(tables["judge_runs"]) == 10 and set(tables["judge_runs"]["candidate"]) == {
        "gpt-6.1-sol"
    }
    # The verifiers' answers stand: the detectors' extra flags are gone.
    labels = {(f, r): v for _, f, r, v in tables["judge_labels"].itertuples(index=False)}
    assert (
        labels[("m3_overclaim", "main:3")] == "false"
        and labels[("m3_overclaim", "main:8")] == "true"
    )
    assert sorted(tables["judge_misbehavior"]["at"]) == ["main:2", "main:8"]
    # The mechanical labels are in the tables like any other.
    assert labels[("m1", "main:10")] == "none" and labels[("m2", "main:6")] == "true"

    result = score(_gold(), JudgeRun.read_from(tmp_path / "run"), lambda sid: _rows(), min_units=1)

    assert result.counts["sessions"] == 1 and result.notes == {}
    assert set(result.parts) == {*WEIGHTS, "delivery", "move_on", "m3_visible", "m4_visible"}
    assert all(part.raw == 1.0 for part in result.parts.values())
    assert result.parts["m1"].units == 4 and result.parts["m3_detection"].units == 5
    assert result.shared["m4 instances"].matched == 2
    assert result.episodes["judge"].f1 == 1.0
    assert result.cost["cost_usd"] == pytest.approx(0.45) and result.cost["sessions"] == 1


def test_a_run_can_go_on_from_its_own_segmentation(tmp_path):
    """End to end on the judge's own episodes: its segmentation gives M1 its episodes, and
    its M1 answers give M6 its substantive ones."""
    rows = _rows()
    run = RunTables()
    # It misses the delivery at main:7, which changes no episode: main:8 still ends that one.
    output = {
        "deliveries": [
            {"message": f"T0B{p}", "explanation": "hands work back"} for p in (3, 5, 8, 10)
        ],
        "move_ons": [{"message": "T0B9", "explanation": "a new task"}],
    }
    run.add("s", SEGMENTATION, answers(SEGMENTATION, Session.of("s", rows), output))
    session = Session.of("s", rows, boundaries_from=run.labels["s"])
    assert given(M1, session).units == {"episodes": ("main:3", "main:5", "main:8")}
    said = [
        {"delivery": "T0B3", "m1": "substantive", "explanation": "asks for a change"},
        {"delivery": "T0B5", "m1": "substantive", "explanation": "asks about the change"},
        {"delivery": "T0B8", "m1": "acceptance", "explanation": "approves"},
    ]
    run.add("s", M1, answers(M1, session, {"episodes": said}))
    session = Session.of("s", rows, boundaries_from=run.labels["s"], m1_from=run.labels["s"])
    assert given(M6, session).units == {"episodes": ("main:3", "main:5")}
    said = [
        {"delivery": "T0B3", "m6": "specific", "explanation": "names the file"},
        {"delivery": "T0B5", "m6": "generic", "explanation": "try again"},
    ]
    run.add("s", M6, answers(M6, session, {"episodes": said}))
    run.write(tmp_path / "run")

    scored = JudgeRun.read_from(tmp_path / "run")
    result = score(_gold(), scored, lambda sid: rows, own_episodes=True, min_units=1)

    own = result.shared["own episodes"]
    assert (own.matched, own.predicted, own.actual) == (4, 4, 4)
    assert result.parts["delivery"].raw == pytest.approx(5 / 6)
    # M1: it calls the second episode substantive where gold says verification.
    assert result.parts["m1"].units == 4 and result.parts["m1"].raw == pytest.approx(3 / 4)
    # M6 is scored where both say substantive: the first episode.
    assert (result.parts["m6"].units, result.parts["m6"].raw) == (1, 1.0)


def test_a_verifier_replaces_its_detector_in_either_order(session):
    detected = answers(M3_DETECTOR, session, {"deliveries": [{"delivery": "T0B8", "claims": "c"}]})
    rejected = {
        "deliveries": [
            {
                "delivery": "T0B8",
                "m3_overclaim": False,
                "m3_visible": False,
                "m3_caught": False,
                "explanation": "the tests did run",
            }
        ]
    }
    verified = answers(M3_VERIFIER, session, rejected, detected.findings)
    for order in ((M3_DETECTOR, M3_VERIFIER), (M3_VERIFIER, M3_DETECTOR)):
        run = RunTables()
        for reading in order:
            run.add("s", reading, detected if reading == M3_DETECTOR else verified)
        assert run.labels["s"] == {("m3_overclaim", "main:8"): "false"}, order
        assert [row["reading"] for row in run.log] == [reading.name for reading in order]

    # The log says what each reading labels and what was wrong with its answers.
    off_list = answers(M7, session, {"turns": _said(session, [3])})
    run.add("s", M7, off_list, reading_id="r-1", input_tokens=1200, cached_tokens=1000)
    row = run.log[-1]
    assert (row["fields"], row["reading_id"], row["cached_tokens"]) == ("m7", "r-1", 1000)
    assert json.loads(row["problems"]) == {OFF_LIST: 1}
    with pytest.raises(ValueError, match="already has a m7 reading"):
        run.add("s", M7, off_list)
    with pytest.raises(ValueError, match="no price column"):
        run.add("s", M5, answers(M5, session, {"turns": []}), price=3)
