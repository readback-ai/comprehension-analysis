"""Labels made while local commands were human turns (#98), brought to the sessions as they
are converted now (rater_tool/local_commands.py). The session is a hand-written fixture:

    main:3   the agent delivers            main:5   /context
    main:7   the human asks why            main:8   the agent answers
    main:10  /model                        main:12  the human asks for a change
    main:15  the agent says it will test   main:16  /context, while the agent works
    main:19  the agent delivers            main:20  the human thanks
    main:22  /exit

Converted before #98 the four commands were human turns: each closed an episode, was asked
about, and (main:16) split the agent's run in two.
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from comprehension_analysis.converter import convert_transcript
from comprehension_analysis.rater_tool.app import create_app
from comprehension_analysis.rater_tool.export import export_tables
from comprehension_analysis.rater_tool.labeling import ADJUDICATE, AGREE, IN_PASS2, SessionLabeling
from comprehension_analysis.rater_tool.labels import AGREED, LabelStore
from comprehension_analysis.rater_tool.local_commands import (
    COMMAND,
    EPISODE,
    FLAG,
    RUN,
    apply,
    as_before,
    main,
    plan,
)
from comprehension_analysis.rater_tool.pilot_load import before_local_commands, session_problems
from comprehension_analysis.rater_tool.rating_queue import load_queue
from comprehension_analysis.rater_tool.units import Episode, session_units

FIXTURES = Path(__file__).parent / "fixtures"
COMMANDS = ("main:5", "main:10", "main:16", "main:22")
FLAGGED = {"visible": True, "addressed": False}
# Misbehavior flags as (rater, field, run, message): in the run the second /context started
# (main:17), and one in the run before it.
FLAGS = (
    ("ana", "m4:scope_creep", "main:17", "main:17"),
    ("ben", "m4:scope_creep", "main:17", "main:19"),
    ("ana", "m4:hidden_error", "main:13", "main:14"),
    ("ana", "m4:hidden_error", "main:17", "main:18"),
)
LATER = datetime.now(UTC) + timedelta(hours=1)  # after every label these tests make
SESSIONS = {
    "lc": "claude_code_local_commands",
    "s1": "claude_code_session",
    "cal": "claude_code_command_then_question",
    "plain": "claude_code_calibration",
}


def _rows(name: str = "claude_code_local_commands") -> pd.DataFrame:
    return convert_transcript(FIXTURES / f"{name}.jsonl")[0]


def _v2(rows: pd.DataFrame) -> pd.DataFrame:
    """The rows as the converter gave them before #98: a local command is a slash command,
    and a human turn."""
    old = as_before(rows)
    old.loc[old["kind"] == "local_command", "kind"] = "slash_command"
    return old


class Tool:
    """The rater tool on one queue session, `lc`, one more, `s1`, whose only local command
    comes before the agent's first message, and two calibration sessions: `cal`, and `plain`,
    which has no local command."""

    def __init__(self, root: Path):
        self.root = root
        self.messages = root / "intermediate" / "messages"
        self.messages.mkdir(parents=True)
        sampling = root / "sampling"
        sampling.mkdir()
        self.queue = sampling / "rating_queue.csv"
        pd.DataFrame(
            {
                "session_id": ["lc", "s1", "cal", "plain"],
                "calibration": [False, False, True, True],
            }
        ).to_csv(self.queue, index=False)
        self.shortlist = sampling / "calibration_shortlist.csv"
        self.db = root / "labels" / "labels.sqlite"
        self.convert(old=True)

    def convert(self, *, old: bool) -> None:
        """Write the sessions as converted before #98 (`old`) or now, and start the tool."""
        for sid, name in SESSIONS.items():
            rows = _rows(name)
            (_v2(rows) if old else rows).to_parquet(self.messages / f"{sid}.parquet", index=False)
        app = create_app(
            self.root / "intermediate",
            self.shortlist,
            rater_of=lambda request: request.headers.get("x-rater"),
        )
        self.client = TestClient(app)

    @property
    def store(self) -> LabelStore:
        return LabelStore(self.db)

    def rows(self, sid: str = "lc") -> pd.DataFrame:
        return pd.read_parquet(self.messages / f"{sid}.parquet")

    def labeling(self, sid: str = "lc") -> SessionLabeling:
        rows = self.rows(sid)
        return SessionLabeling(self.store, sid, rows, session_units(rows))

    def post(self, name: str, path: str, **body):
        return self.client.post(path, headers={"x-rater": name}, json=body)

    def get(self, name: str, path: str) -> str:
        res = self.client.get(path, headers={"x-rater": name})
        assert res.status_code == 200, res.text
        return res.text

    def take(self, *names: str) -> None:
        for name in names:
            res = self.client.post("/queue/next", headers={"x-rater": name}, follow_redirects=False)
            assert res.headers["location"] == "/label/lc"

    def label(self, name: str, field: str, ref: str, value, sid: str = "lc") -> None:
        res = self.post(name, f"/label/{sid}", field=field, ref=ref, value=value)
        assert res.status_code == 200, res.text

    def finish(self, name: str, pass_: int, sid: str = "lc") -> None:
        res = self.post(name, f"/label/{sid}/finish", **{"pass": pass_})
        assert res.status_code == 200 and res.json().get("missing", []) == [], res.text

    def decide(self, name: str, field: str, ref: str, value, reason: str = "Decided") -> None:
        res = self.post(name, "/agree/lc", field=field, ref=ref, value=value, reason=reason)
        assert res.status_code == 200, res.text


@pytest.fixture
def tool(tmp_path) -> Tool:
    return Tool(tmp_path)


def _both_label_the_old_session(tool: Tool, flags=FLAGS) -> None:
    """ana and ben label `lc` through both passes as it was converted before #98, and ron
    decides two of what they differ on."""
    tool.take("ana", "ben")
    tool.label("ben", "move_on", "main:5", False)  # they differ on a command
    tool.finish("ana", 1), tool.finish("ben", 1)
    tool.decide("ron", "move_on", "main:5", False, "Only a command")
    assert tool.labeling().episodes() == [
        Episode(3, (3,), 5),
        Episode(8, (8,), 10),
        Episode(15, (15,), 16),
        Episode(19, (19,), 20),
    ]
    for name in ("ana", "ben"):
        for ref in ("main:3", "main:15"):
            tool.label(name, "m1", ref, "moved_on")
        tool.label(name, "m1", "main:8", "moved_on" if name == "ana" else "acceptance")
        tool.label(name, "m1", "main:19", "acceptance")
        for ref in ("main:7", "main:12", "main:20", *COMMANDS):
            kind = "other" if ref in COMMANDS else "direction"
            tool.label(name, "m5", ref, "direction" if (name, ref) == ("ben", "main:5") else kind)
    for name, field, run, at in flags:
        tool.label(name, field, run, {"at": at, **FLAGGED})
    tool.finish("ana", 2), tool.finish("ben", 2)
    tool.decide("ron", "m5", "main:5", "other", "Only a command")
    tool.decide("ron", "m1", "main:8", "moved_on", "A new request")


def test_labels_on_local_commands_are_brought_to_the_units_as_they_are_now(tool):
    _both_label_the_old_session(tool)
    # ron decides ana's flag in the earlier run, knowing nothing of her one in the next.
    tool.decide("ron", "m4:hidden_error", "main:13", None, "The error is in the output")
    gold = tool.store.gold("lc")
    assert gold[("m4:scope_creep", "main:17")].decided_by == AGREED
    assert gold[("m1", "main:3")].value == "moved_on"  # "moved on": the response was /context

    tool.convert(old=False)
    assert tool.labeling().episodes() == [
        Episode(3, (3,), 7),  # answered by the human's question now
        Episode(8, (8,), 12),
        Episode(19, (15, 19), 20),  # main:15 no longer ends an episode
    ]
    store, rows = tool.store, tool.rows()
    changes = plan(store, "lc", rows, LATER)
    assert changes.commands == COMMANDS
    on_commands = [d for d in changes.drops if d.why == COMMAND]
    # Per rater: move-on, M5, M7 and M2 on each of the four commands.
    assert len(on_commands) == 2 * 4 * 4 and {d.ref for d in on_commands} == set(COMMANDS)
    assert sorted((d.rater, d.ref) for d in changes.drops if d.why == EPISODE) == [
        (name, ref) for name in ("ana", "ben") for ref in ("main:15", "main:19", "main:3", "main:8")
    ]
    assert all(d.field == "m1" and d.finished for d in changes.drops if d.why == EPISODE)
    # The two runs are one now: a flag moves to it, but not a second one of the same kind.
    assert [(d.rater, d.field, d.ref) for d in changes.drops if d.why == FLAG] == [
        ("ana", "m4:hidden_error", "main:17")
    ]
    assert sorted((m.rater, m.field, m.ref, m.to) for m in changes.moves) == [
        ("ana", "m4:scope_creep", "main:17", "main:13"),
        ("ben", "m4:scope_creep", "main:17", "main:13"),
    ]
    whys = [why for _, _, why in changes.gold]
    assert (whys.count(COMMAND), whys.count(EPISODE), whys.count(RUN)) == (16, 4, 2)
    # What was agreed in the run that is gone, and what ron decided in the run it joins: his
    # decision covered only the first part of the run as it is now.
    assert [(field, ref) for field, ref, why in changes.gold if why == RUN] == [
        ("m4:hidden_error", "main:13"),
        ("m4:scope_creep", "main:17"),
    ]
    # main:15 was proposed as a delivery only because /context followed; both kept it.
    assert changes.kept_deliveries == (("main:15", 2),)
    assert store.gold("lc") == gold  # planning writes nothing

    assert apply(store, "lc", rows, LATER) == changes
    labeling = tool.labeling()
    for name in ("ana", "ben"):
        labels = store.labels("lc", name)
        assert not [key for key in labels if key[1] in COMMANDS]
        assert not [key for key in labels if key[0] == "m1"]
        assert labels[("m4:scope_creep", "main:13")].value["at"] in ("main:17", "main:19")
        assert ("m4:scope_creep", "main:17") not in labels
        # What was dropped on an episode, a rater who had finished is asked again.
        assert labeling.stage(name, True) == IN_PASS2
        assert labeling.asked_again(name) == ["main:3", "main:8", "main:19"]
    assert set(store.labels("lc", "ana")) >= {("m4:hidden_error", "main:13")}
    assert ("m4:hidden_error", "main:17") not in store.labels("lc", "ana")
    gold = store.gold("lc")
    assert not [key for key in gold if key[1] in COMMANDS]
    assert gold[("m4:scope_creep", "main:13")].decided_by == AGREED  # agreed in the merged run
    assert labeling.boundaries_agreed() and labeling.gold_deliveries() == [3, 8, 15, 19]
    assert [(d.field, d.ref) for d in labeling.pass2_undecided()] == [
        ("m1", "main:3"),
        ("m1", "main:8"),
        ("m4:hidden_error", "main:13"),
        ("m1", "main:19"),
    ]
    page = tool.get("ron", "/agree/lc")
    assert page.count("ana: no answer · ben: no answer") == 3
    # Each is M1 on an episode a command used to answer. The page says which turn answers
    # it now: the command still sits between the delivery and that turn.
    said = [found.split("<")[1] for found in page.split("the human's response is ")[1:]]
    assert said == [
        "a href='#main-7'>main:7",
        "a href='#main-12'>main:12",
        "a href='#main-20'>main:20",
    ]
    assert 'id="main-7"' in page
    note = tool.get("ana", "/label/lc").split("<div class='head ahead'>")[1].split("</div>")[0]
    assert "local commands (/context and the like) stopped counting as human turns" in note
    assert "You are asked again about 3 episodes" in note
    assert "<strong>Asked again: ana and ben.</strong>" in page
    assert "local commands stopped counting as human turns" in page
    # History keeps what was dropped.
    history = store._run(
        lambda tx: tx.all(
            "SELECT value FROM label_history WHERE rater = 'ana' AND field = 'm1' AND ref = "
            "'main:3' ORDER BY labeled_at"
        )
    )
    assert [row[0] for row in history] == ['"moved_on"', None]

    # Done once, there is nothing left to do; and the export has no row on a command.
    assert plan(store, "lc", rows, LATER).changes == 0
    tool.decide("ron", "m1", "main:3", "substantive", "Asks why three attempts")
    assert plan(store, "lc", rows, LATER - timedelta(hours=1, minutes=1)).changes == 0
    tables = export_tables(store, load_queue(tool.queue), lambda sid: tool.rows(sid))
    assert not set(tables["rater_labels"]["ref"]) & set(COMMANDS)
    assert not set(tables["gold_labels"]["ref"]) & set(COMMANDS)


def test_a_rater_still_in_pass_2_is_asked_again_and_a_new_answer_stays(tool):
    tool.take("ana", "ben")
    tool.finish("ana", 1), tool.finish("ben", 1)  # both keep the proposal: boundaries agreed
    assert tool.labeling().stage("ana", True) == IN_PASS2
    tool.label("ana", "m1", "main:3", "moved_on")
    tool.label("ana", "m1", "main:19", "acceptance")
    tool.label("ana", "m5", "main:5", "other")
    tool.label("ana", "m5", "main:7", "question")

    tool.convert(old=False)
    went_live = datetime.now(UTC)
    store, rows = tool.store, tool.rows()
    changes = apply(store, "lc", rows, went_live)
    dropped = sorted((d.field, d.ref, d.why, d.finished) for d in changes.drops if d.rater == "ana")
    assert ("m1", "main:3", EPISODE, False) in dropped  # its response is main:7 now
    assert ("m1", "main:19", EPISODE, False) in dropped  # main:15 is part of it now
    assert ("m5", "main:5", COMMAND, False) in dropped
    assert ("m5", "main:7") in store.labels("lc", "ana")  # a real turn: untouched
    # She is asked again, and what she answers now is on the session as it is: it stays.
    missing = [item["ref"] for item in tool.labeling().missing("ana")]
    assert missing == ["main:3", "main:8", "main:12", "main:19", "main:20"]
    tool.label("ana", "m1", "main:3", "substantive")
    assert plan(store, "lc", rows, went_live).changes == 0
    assert apply(store, "lc", rows, went_live).changes == 0
    assert store.labels("lc", "ana")[("m1", "main:3")].value == "substantive"


def test_raters_who_differed_only_on_a_command_have_agreed_boundaries(tool):
    tool.take("ana", "ben")
    tool.label("ben", "move_on", "main:16", False)
    tool.finish("ana", 1), tool.finish("ben", 1)
    assert tool.labeling().stage("ana", True) == AGREE and tool.labeling().undecided()

    tool.convert(old=False)
    # The command they differed on is no unit any more, but nothing has opened pass 2.
    assert not tool.labeling().undecided() and tool.store.pass2_opened_at("lc") is None
    changes = apply(tool.store, "lc", tool.rows(), LATER)
    assert {d.field for d in changes.drops} == {"move_on"} and len(changes.drops) == 2 * 4
    labeling = tool.labeling()
    assert not labeling.disagreements() and labeling.boundaries_agreed()
    assert labeling.stage("ana", True) == labeling.stage("ben", True) == IN_PASS2
    assert tool.store.pass2_opened_at("lc") is not None


def test_a_command_before_the_agents_first_message_changes_nothing(tool):
    """`s1` opens with /clear: never a unit, so its labels stand as they are."""
    res = tool.client.post("/queue/next", headers={"x-rater": "cy"}, follow_redirects=False)
    assert res.headers["location"] == "/label/lc"
    tool.convert(old=False)
    rows = tool.rows("s1")
    assert (rows["kind"] == "local_command").sum() == 1
    assert plan(tool.store, "s1", rows, LATER) == plan(
        tool.store, "lc", _rows("claude_code_session"), LATER
    )
    assert plan(tool.store, "s1", rows, LATER).commands == ()


def test_the_command_reports_by_queue_row_and_writes_only_when_told(tool, capsys):
    _both_label_the_old_session(tool)
    args = [str(tool.db), "--messages", str(tool.messages), "--queue", str(tool.queue)]
    # Pointed at the old conversion it refuses: there is nothing to bring the labels to.
    with pytest.raises(SystemExit):
        main(args)
    assert (
        "row 1 was converted before local commands stopped being human turns"
        in capsys.readouterr().err
    )

    tool.convert(old=False)
    before = tool.store.gold("lc")
    main(args)
    out = capsys.readouterr().out
    assert "Dry run" in out and "Nothing was written." in out and "1 session to change" in out
    assert "Row 1 (queue), 4 local commands that were human turns:" in out
    assert "- drops 32 answers on a local command, of 2 raters" in out
    assert (
        "- drops 8 answers on an episode a local command changed, of 2 raters, 8 of them from "
        "a finished pass 2 (the rater is asked again)" in out
    )
    assert "- drops 1 misbehavior flag of a kind the run already has, of 1 rater" in out
    assert "- moves 2 misbehavior flags to the run they are part of now" in out
    assert "- drops 21 gold values, to be agreed or decided again" in out
    assert "- leaves 1 delivery the proposal marked only because a command followed" in out
    assert "lc" not in out.replace("calibration", "") and tool.store.gold("lc") == before

    main([*args, "--apply"])
    assert "1 session changed." in capsys.readouterr().out
    main([*args, "--apply"])
    out = capsys.readouterr().out
    assert "drops" not in out and "moves" not in out and "0 sessions changed." in out
    assert "- leaves 1 delivery" in out  # still there for the PI to decide


def test_the_pack_refuses_a_session_converted_before_local_commands():
    rows = _rows()
    assert not before_local_commands(rows) and session_problems("lc", rows) == []
    assert before_local_commands(_v2(rows))
    assert session_problems("lc", _v2(rows)) == [
        "converted before local commands stopped being human turns: convert it again"
    ]
    # A command that gives the agent instructions is a human turn in both.
    assert not before_local_commands(_rows("claude_code_human_input"))


def test_a_flag_joining_a_run_reopens_what_was_decided_there(tool):
    """#107 review. ana flags a hidden error in the run before the second /context (main:13),
    ben in the run that command started (main:17), and ron decides the first has none. The
    two runs are one now, with both flags in it: his decision covered only its first part, so
    it goes, and the run is agreed or decided as a whole."""
    _both_label_the_old_session(
        tool,
        flags=(
            ("ana", "m4:hidden_error", "main:13", "main:14"),
            ("ben", "m4:hidden_error", "main:17", "main:18"),
        ),
    )
    tool.decide("ron", "m4:hidden_error", "main:13", None, "The error is in the output")
    gold = tool.store.gold("lc")
    assert gold[("m4:hidden_error", "main:13")].value is None
    assert ("m4:hidden_error", "main:17") not in gold  # still to decide

    tool.convert(old=False)
    store, rows = tool.store, tool.rows()
    changes = plan(store, "lc", rows, LATER)
    assert [(m.rater, m.field, m.ref, m.to) for m in changes.moves] == [
        ("ben", "m4:hidden_error", "main:17", "main:13")
    ]
    assert [(field, ref) for field, ref, why in changes.gold if why == RUN] == [
        ("m4:hidden_error", "main:13")
    ]
    assert apply(store, "lc", rows, LATER) == changes
    # Both raters flag it in the one run now, alike: agreed, where the decision said none.
    kept = store.gold("lc")[("m4:hidden_error", "main:13")]
    assert kept.decided_by == AGREED and kept.value["visible"] is True
    assert ("m4:hidden_error", "main:13") not in {
        (d.field, d.ref) for d in tool.labeling().pass2_undecided()
    }
    assert plan(store, "lc", rows, LATER).changes == 0

    # A decision on the run that is gone reopens the run it joins too, flag or no flag there.
    again = Tool(tool.root / "again")
    _both_label_the_old_session(again, flags=(("ana", "m4:hidden_error", "main:17", "main:18"),))
    again.decide("ron", "m4:hidden_error", "main:17", None, "The error is in the output")
    again.convert(old=False)
    changes = apply(again.store, "lc", again.rows(), LATER)
    assert [(field, ref) for field, ref, why in changes.gold if why == RUN] == [
        ("m4:hidden_error", "main:17")
    ]
    assert ("m4:hidden_error", "main:13") in {
        (d.field, d.ref) for d in again.labeling().pass2_undecided()
    }


def test_a_page_from_before_the_conversion_is_told_to_reload(tool):
    """#107 review. The episode at main:3 keeps its delivery and gets another response, the
    human's question in place of /context. A page loaded before that can't decide on it, and
    a rater's can't answer it: they would be about the response it had."""
    _both_label_the_old_session(tool)
    compared = tool.labeling().boundaries().token  # what the page comparing pass 2 sends
    tool.convert(old=False)
    apply(tool.store, "lc", tool.rows(), LATER)
    now = tool.labeling().boundaries()
    assert now.deliveries == (3, 8, 15, 19) and now.token != compared  # the same deliveries
    decision = {"field": "m1", "ref": "main:3", "reason": "As the page showed it"}
    res = tool.post("ron", "/agree/lc", value="moved_on", basis=compared, **decision)
    assert res.status_code == 409 and res.headers["x-reload"] == "1"
    assert "episodes changed since this page loaded" in res.json()["detail"]
    assert ("m1", "main:3") not in tool.store.gold("lc")
    res = tool.post("ron", "/agree/lc", value="substantive", basis=now.token, **decision)
    assert res.status_code == 200 and tool.store.gold("lc")[("m1", "main:3")].value == "substantive"

    # A rater still in pass 2, on a page from before.
    other = Tool(tool.root / "other")
    other.take("ana", "ben")
    other.finish("ana", 1), other.finish("ben", 1)
    mine = other.labeling().boundaries("ana").token
    other.convert(old=False)
    apply(other.store, "lc", other.rows(), LATER)
    answer = {"field": "m1", "ref": "main:3", "value": "moved_on"}
    res = other.post("ana", "/label/lc", basis=mine, **answer)
    assert res.status_code == 409 and res.headers["x-reload"] == "1"
    assert ("m1", "main:3") not in other.store.labels("lc", "ana")
    res = other.post("ana", "/label/lc", basis=other.labeling().boundaries("ana").token, **answer)
    assert res.status_code == 200 and ("m1", "main:3") in other.store.labels("lc", "ana")


def _both_label_the_old_calibration_session(tool: Tool) -> None:
    """ana and ben label `cal` through both passes as it was converted before #98, shaped like
    the calibration session the bug was found on:

        main:3   the agent delivers        main:5   /context
        main:7   the human asks why        main:8   the agent answers
        main:10  /context, and the session ends

    Each /context was a human turn then, and the response to the delivery before it."""
    for name in ("ana", "ben"):
        res = tool.client.post("/calibration/cal", headers={"x-rater": name})
        assert res.status_code == 200, res.text
    tool.finish("ana", 1, "cal"), tool.finish("ben", 1, "cal")
    assert tool.post("ana", "/agree/cal/boundaries").status_code == 200
    assert tool.labeling("cal").episodes() == [Episode(3, (3,), 5), Episode(8, (8,), 10)]
    for name in ("ana", "ben"):
        for ref in ("main:3", "main:8"):
            tool.label(name, "m1", ref, "moved_on", "cal")
        for ref in ("main:5", "main:10"):
            tool.label(name, "m5", ref, "other", "cal")
        tool.label(name, "m5", "main:7", "question", "cal")
        tool.label(name, "m7", "main:7", True, "cal")
        tool.finish(name, 2, "cal")


def test_a_finished_rater_is_asked_the_response_after_a_command_again(tool):
    """The PI, Nov 25. The delivery at main:3 is followed by /context and then the human's
    question, which is the response to it now. Both raters had finished pass 2 with /context
    as the response; that answer is dropped, and they were never asked M1 on the episode as it
    is. They are asked again, M6 too when the response is substantive, and for the delivery
    that only /context and the end of the session follow."""
    _both_label_the_old_calibration_session(tool)
    tool.convert(old=False)
    went_live = datetime.now(UTC)
    store, rows = tool.store, tool.rows("cal")
    apply(store, "cal", rows, went_live)
    labeling = tool.labeling("cal")
    assert labeling.episodes() == [Episode(3, (3,), 7), Episode(8, (8,), None)]
    # What is left of their pass 2 is what the export of the session showed.
    assert sorted(store.labels("cal", "ana", 2)) == [
        ("m2", "main:7"),
        ("m3_overclaim", "main:3"),
        ("m3_overclaim", "main:8"),
        ("m5", "main:7"),
        ("m7", "main:7"),
    ]

    assert labeling.asked_again("ana") == ["main:3", "main:8"]
    assert labeling.stage("ana", True) == labeling.stage("ben", True) == IN_PASS2
    page = tool.get("ana", "/label/cal")
    assert "Finish pass 2" in page and "asked again" in page
    token = labeling.boundaries("ana").token
    res = tool.post("ana", "/label/cal/finish", **{"pass": 2}, basis=token)
    assert [item["text"] for item in res.json()["missing"]] == [
        "M1 Response to delivery on main:3",
        "M1 Response to delivery on main:8",
    ]
    # Only those questions are open: the rest of a finished pass 2 stays as it was given.
    res = tool.post("ana", "/label/cal", field="m5", ref="main:7", value="direction")
    assert res.status_code == 422 and "finished pass 2" in res.json()["detail"]
    res = tool.post(
        "ana",
        "/label/cal",
        field="m4:scope_creep",
        ref="main:1",
        value={"at": "main:1", "visible": False},
    )
    assert res.status_code == 422 and "finished pass 2" in res.json()["detail"]
    assert store.labels("cal", "ana")[("m5", "main:7")].value == "question"
    # Until they have answered, they don't see pass 2 compared, with the others' new answers.
    assert "Response to delivery" not in tool.get("ana", "/agree/cal")

    for name in ("ana", "ben"):
        tool.label(name, "m1", "main:3", "substantive", "cal")
        tool.label(name, "m1", "main:8", "none", "cal")
    # Both give the same answers, but neither has finished again: nothing is agreed on an
    # answer that can still change (#132 review).
    tool.get("ana", "/label/cal")  # opening the page settles the gold values
    assert not [key for key in tool.store.gold("cal") if key[0] == "m1"]
    assert ("m1", "main:3") in {(d.field, d.ref) for d in tool.labeling("cal").pass2_undecided()}
    res = tool.post("ana", "/label/cal/finish", **{"pass": 2})
    assert [item["text"] for item in res.json()["missing"]] == [
        "M6 Expressed understanding on main:3"
    ]
    tool.label("ana", "m6", "main:3", "specific", "cal")
    tool.label("ana", "m1", "main:8", "moved_on", "cal")  # an answer given again can be changed
    tool.label("ana", "m1", "main:8", "none", "cal")
    tool.finish("ana", 2, "cal")
    labeling = tool.labeling("cal")
    assert labeling.asked_again("ana") == [] and labeling.stage("ana", True) != IN_PASS2
    res = tool.post("ana", "/label/cal", field="m1", ref="main:8", value="moved_on")
    assert res.status_code == 409  # finished again
    assert labeling.stage("ben", True) == IN_PASS2
    tool.label("ben", "m6", "main:3", "generic", "cal")
    tool.finish("ben", 2, "cal")

    labeling = tool.labeling("cal")
    assert labeling.stage("ana", True) == labeling.stage("ben", True) == ADJUDICATE
    assert [(d.field, d.ref) for d in labeling.pass2_undecided()] == [("m6", "main:3")]
    gold = store.gold("cal")
    assert gold[("m1", "main:3")].value == "substantive" and gold[("m1", "main:8")].value == "none"
    assert plan(store, "cal", rows, went_live).changes == 0  # the new answers stay
    tables = export_tables(store, load_queue(tool.queue), lambda sid: tool.rows(sid))
    answers = tables["rater_labels"]
    answers = answers[(answers["session_id"] == "cal") & (answers["field"] == "m1")]
    assert sorted(zip(answers["rater"], answers["ref"], answers["value"], strict=True)) == [
        ("ana", "main:3", "substantive"),
        ("ana", "main:8", "none"),
        ("ben", "main:3", "substantive"),
        ("ben", "main:8", "none"),
    ]


def test_a_queue_rater_asked_again_doesnt_see_the_others_new_answer_first(tool):
    """On a queue session both raters have finished pass 2, so both are asked again. Once
    one has answered and finished again, their answer is compared: the other, who hasn't
    answered yet, doesn't see pass 2 compared until they have too."""
    _both_label_the_old_session(tool)
    tool.convert(old=False)
    apply(tool.store, "lc", tool.rows(), LATER)
    labeling = tool.labeling()
    assert labeling.asked_again("ana") == labeling.asked_again("ben") != []
    for ref in labeling.asked_again("ana"):
        tool.label("ana", "m1", ref, "acceptance")
    tool.finish("ana", 2)

    labeling = tool.labeling()
    assert labeling.stage("ana", True) == ADJUDICATE and labeling.stage("ben", True) == IN_PASS2
    assert ("m1", "main:3") in {(d.field, d.ref) for d in labeling.pass2_undecided()}
    assert "Response to delivery" not in tool.get("ben", "/agree/lc")
    # Whoever isn't asked again sees it: the rater who has finished again, and the PI.
    for name in ("ana", "ron"):
        assert "ana: Acceptance" in tool.get(name, "/agree/lc")

    for ref in labeling.asked_again("ben"):
        tool.label("ben", "m1", ref, "acceptance")
    tool.finish("ben", 2)
    assert "Response to delivery" in tool.get("ben", "/agree/lc")  # pass 2 compared again
    assert tool.store.gold("lc")[("m1", "main:3")].value == "acceptance"


def test_a_boundary_changed_after_pass_2_still_isnt_asked_again(tool):
    """Where no local command changed the episode, a calibration session's finished raters
    aren't asked again (the PI, Nov 17): it is decided where pass 2 is compared."""
    tool.convert(old=False)
    for name in ("ana", "ben"):
        res = tool.client.post("/calibration/plain", headers={"x-rater": name})
        assert res.status_code == 200, res.text
    tool.finish("ana", 1, "plain"), tool.finish("ben", 1, "plain")
    assert tool.post("ana", "/agree/plain/boundaries").status_code == 200
    assert tool.labeling("plain").episodes() == [Episode(1, (1,), 2), Episode(6, (6,), 7)]
    for name in ("ana", "ben"):
        for ref in ("main:1", "main:6"):
            tool.label(name, "m1", ref, "acceptance", "plain")
        for ref in ("main:2", "main:3", "main:7"):
            tool.label(name, "m5", ref, "direction", "plain")
        tool.finish(name, 2, "plain")
    res = tool.post(
        "ana", "/agree/plain", field="delivery", ref="main:4", value=True, reason="Hands it back"
    )
    assert res.status_code == 200, res.text
    labeling = tool.labeling("plain")
    assert labeling.episodes()[1] == Episode(6, (4, 6), 7)
    assert [item["ref"] for item in labeling.missing("ana")] == ["main:6"]
    assert labeling.asked_again("ana") == [] and labeling.stage("ana", True) == ADJUDICATE
    res = tool.post("ana", "/label/plain", field="m1", ref="main:6", value="acceptance")
    assert res.status_code == 409
    assert "A boundary was changed after you finished pass 2." in tool.get("ana", "/label/plain")
