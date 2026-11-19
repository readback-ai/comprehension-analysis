"""The rater tool's first slice (#71): the delivery proposal, the coverage check, saving the
calibration pick, and the session page, on the converter's fixtures. No SWE-chat data."""

import re
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from comprehension_analysis.converter import convert_transcript
from comprehension_analysis.rater_tool.app import create_app
from comprehension_analysis.rater_tool.pages import session_view
from comprehension_analysis.rater_tool.pick import load_shortlist, save_pick, unmet
from comprehension_analysis.rater_tool.proposal import Proposal, propose

FIXTURES = Path(__file__).parent / "fixtures"
SESSIONS = ["claude_code_session", "claude_code_subagents", "claude_code_session_fields"]


def _rows(name: str) -> pd.DataFrame:
    return convert_transcript(FIXTURES / f"{name}.jsonl")[0]


@pytest.mark.parametrize(
    ("name", "deliveries", "move_ons"),
    [
        # main:12 is <synthetic>, so the delivery before the plan approval (main:16) is main:8.
        ("claude_code_session", [3, 8, 17], [7, 16, 18, 19]),
        ("claude_code_subagents", [1], [4]),  # subagent rows never count
        # main:2 declines the edit with feedback, a human turn since #92.
        ("claude_code_session_fields", [1, 6], [2, 3]),  # main:7 is /exit, not a turn (#98)
    ],
)
def test_delivery_proposal(name, deliveries, move_ons):
    assert propose(_rows(name)) == Proposal(deliveries, move_ons)


def test_delivery_proposal_on_the_table_worked_by_hand():
    # The table in #71 was worked before plan approvals counted as human turns (#87).
    rows = _rows("claude_code_session")
    rows.loc[(rows["transcript"] == "main") & (rows["position"] == 16), "is_human_turn"] = False
    assert propose(rows) == Proposal([3, 17], [7, 18, 19])
    # Ending on an agent message makes it a delivery.
    cut = _rows("claude_code_session_fields")
    assert propose(cut[cut["position"] <= 6]) == Proposal([1, 6], [2, 3])


def _shortlist(tmp_path: Path, ids: list[str]) -> Path:
    path = tmp_path / "sampling" / "calibration_shortlist.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(
        {
            "session_id": ids,
            "prompt_count": [2, 3, 6, 12, 40, 2],
            "tercile": [1, 1, 2, 3, 3, 1],
            "oversold": [True, False, True, False, False, True],
            "severe": [False] * 6,
            "permission_rejection": [False, True, False, False, False, False],
            "subagent": [False, False, False, True, False, False],
            "docent_url": ["https://docent.example/judge-reading"] * 6,
        }
    ).to_csv(path, index=False)
    return path


def test_coverage_check_names_what_is_missing(tmp_path):
    shortlist = load_shortlist(_shortlist(tmp_path, ["s1", "s2", "s3", "s4", "s5", "s6"]))

    def check(ids):
        return unmet(shortlist[shortlist["session_id"].isin(ids)])

    assert check(["s1", "s2", "s3", "s4", "s5"]) == []
    assert check(["s1", "s2", "s4", "s5", "s6"]) == ["a session in length tercile 2"]
    assert check(["s2", "s4", "s5", "s6"]) == [
        "5 sessions (4 picked)",
        "at least 2 overselling-flagged sessions (1 picked)",
        "a session in length tercile 2",
    ]


def test_saving_the_pick(tmp_path):
    shortlist = load_shortlist(_shortlist(tmp_path, ["s1", "s2", "s3", "s4", "s5", "s6"]))
    reasons = {sid: f"Covers {sid}\nand more" for sid in ["s5", "s1", "s2", "s3", "s4"]}
    path = tmp_path / "calibration_pick.csv"

    assert save_pick(shortlist, {**reasons, "s5": " "}, path) == [
        "a one-line reason for each pick (1 missing)"
    ]
    assert not path.exists()
    assert save_pick(shortlist, reasons, path) == []
    saved = pd.read_csv(path)
    assert list(saved.columns) == ["session_id", "reason"]
    assert list(saved["session_id"]) == ["s1", "s2", "s3", "s4", "s5"]  # shortlist order
    assert saved["reason"][0] == "Covers s1 and more"  # one line


def _message(page: str, ref: str) -> str:
    """The HTML of one message on a session page, by its reference."""
    transcript, position = ref.split(":")
    match = re.search(
        rf'<div class="msg [a-z]+" id="{transcript}-{position}">.*?(?=<div class="msg |$)',
        page,
        re.S,
    )
    assert match, ref
    return match.group(0)


@pytest.fixture
def client(tmp_path):
    messages = tmp_path / "intermediate" / "messages"
    messages.mkdir(parents=True)
    for name in SESSIONS:
        _rows(name).to_parquet(messages / f"{name}.parquet", index=False)
    shortlist = _shortlist(tmp_path, [*SESSIONS, "s4", "s5", "s6"])
    return TestClient(create_app(tmp_path / "intermediate", shortlist))


def test_session_page(client):
    session = client.get("/session/claude_code_session").text
    assert "main:0" in session and "main:19" in session
    assert "proposed delivery" in _message(session, "main:3")
    assert "proposed move-on" in _message(session, "main:7")
    assert "interrupt" in _message(session, "main:6")
    assert "tool error" in _message(session, "main:5")
    assert 'href="#main-7"' in session  # the human-turn outline

    fields = client.get("/session/claude_code_session_fields").text
    assert "permission rejected" in fields
    assert ">Local command</span>" in _message(fields, "main:7")  # /exit stays visible (#98)

    subagents = client.get("/session/claude_code_subagents").text
    # Folded under the call that started it, a nested run inside its parent's run.
    assert subagents.index('<details class=subagent id="subagent-1">') > subagents.index("main:1")
    assert subagents.index('id="subagent-1"') < subagents.index('id="subagent-3"')
    assert "subagent-1:0" in subagents
    assert client.get("/session/not-converted").status_code == 404


def test_shortlist_page_and_pick(client, tmp_path):
    page = client.get("/").text
    assert "claude_code_session" in page
    assert "docent.example" not in page and "severe" not in page.lower()  # no judge output

    ids = [*SESSIONS, "s4", "s5"]
    assert client.post("/coverage", json={"session_ids": ids}).json() == {"unmet": []}
    refused = client.post("/pick", json={"picks": [{"session_id": sid} for sid in ids[:4]]})
    assert refused.status_code == 422
    assert "5 sessions (4 picked)" in refused.json()["missing"]
    saved = client.post("/pick", json={"picks": [{"session_id": s, "reason": "r"} for s in ids]})
    assert saved.status_code == 200
    assert (tmp_path / "sampling" / "calibration_pick.csv").exists()


def test_a_session_opens_below_the_shortlist(client):
    page = client.get("/").text
    assert 'data-open="claude_code_session"' in page and "<section id=viewer>" in page
    assert "<main id=list>" in page and "body.split" in page  # list and session share the screen

    view = client.get("/session/claude_code_session/view")
    assert view.status_code == 200
    assert "<html" not in view.text  # a part of the shortlist page, not a page of its own
    assert "data-close" in view.text and "main:19" in view.text
    assert "proposed delivery" in _message(view.text, "main:3")
    assert client.get("/session/not-converted/view").status_code == 404


def test_the_shortlist_counts_human_turns_and_actions(client, tmp_path):
    # SWE-chat's prompt count leaves out human input given through tool results; the
    # converter's human turns and human actions count it (#92).
    messages = tmp_path / "intermediate" / "messages"
    _rows("claude_code_human_input").to_parquet(messages / "s5.parquet", index=False)
    older = _rows("claude_code_session").drop(columns="is_human_action")  # before human actions
    older.to_parquet(messages / "claude_code_session.parquet", index=False)
    page = client.get("/").text

    def row(sid: str) -> str:
        return re.search(rf'<tr data-id="{sid}">.*?</tr>', page).group(0)

    def counts(sid: str) -> list[str]:  # SWE-chat prompts, human turns, human actions
        return re.findall(r"<td class=num>(\d+)</td>", row(sid))

    assert ">SWE-chat prompts</th>" in page and ">Prompts</th>" not in page
    assert ">Human turns</th>" in page and ">Human actions</th>" in page
    # main:2 declined with words; main:7 is /exit, a local command (#98).
    assert counts("claude_code_session_fields") == ["6", "3", "0"]
    assert counts("s5") == ["40", "8", "3"]  # answers, approvals; declined without a word
    assert counts("s4") == ["12"] and "<td></td><td></td>" in row("s4")  # not converted
    assert "convert again" in row("claude_code_session")


def test_human_input_in_a_tool_result_shows_as_a_human_turn():
    # The human declined the edit and said what to do instead (#92).
    rows = _rows("claude_code_session_fields")

    view = session_view("s", rows, propose(rows))
    message = _message(view, "main:2")
    assert message.startswith('<div class="msg human"')
    assert ">Human</span>" in message and "proposed move-on" in message
    assert "Edit: declined a tool call, with feedback" in message
    assert "permission rejected" in message and "tool error" not in message
    assert '<a class=ref href="#main-2">main:2</a> Declined: use snake_case</li>' in view


def test_a_local_command_shows_under_its_own_tag_not_as_the_humans():
    # /exit ran in Claude Code and gave the agent no work (#98): it isn't a turn, and it doesn't
    # show under the Human tag, where raters read it as one.
    rows = _rows("claude_code_session_fields")

    view = session_view("s", rows, propose(rows))
    message = _message(view, "main:7")
    assert message.startswith('<div class="msg injected"')
    assert '<span class="role local">Local command</span>' in message
    assert ">Human</span>" not in message and "not a human turn" in message
    assert "/exit" in message and "proposed move-on" not in message
    assert 'href="#main-7"' not in view  # not in the outline of human turns
    # The legend says what the tag means.
    legend = view.split("<div class=legend>")[1].split("</div>")[0]
    assert '<span class="role local">Local command</span> a command that only manages' in legend


def test_human_actions_are_flagged_but_are_not_turns():
    # Converted as is: a rejection without words (main:6), "Chat about this" (main:23) and an
    # empty answer (main:25) are human actions; plan approvals (main:10, and main:21 after the
    # human edited the plan) are human turns (#92).
    rows = _rows("claude_code_human_input")
    view = session_view("s", rows, propose(rows))

    for ref in ("main:6", "main:23", "main:25"):
        message = _message(view, ref)
        assert message.startswith('<div class="msg action"') and "human action" in message
        assert "proposed move-on" not in message and "tool error" not in message
    for ref in ("main:10", "main:21"):
        message = _message(view, ref)
        assert message.startswith('<div class="msg human"') and "proposed move-on" in message
        assert "human turn" in message
    outline = view.split("<nav class=outline>")[1].split("</nav>")[0]
    assert "main:10</a> Approved the plan" in outline
    assert "main:21</a> Edited the plan and approved it" in outline
    assert ">main:6<" not in outline and ">main:23<" not in outline


def test_long_collapsed_parts_load_when_opened(tmp_path):
    rows = _rows("claude_code_session")
    long = "Read 3 files\n" + "\n".join(f"line {i}: " + "x" * 60 for i in range(200))
    rows.loc[(rows["transcript"] == "main") & (rows["position"] == 4), "text"] = long
    messages = tmp_path / "intermediate" / "messages"
    messages.mkdir(parents=True)
    rows.to_parquet(messages / "big.parquet", index=False)
    client = TestClient(create_app(tmp_path / "intermediate", _shortlist(tmp_path, ["big"] * 6)))

    page = client.get("/session/big")
    message = _message(page.text, "main:4")
    assert "line 199" not in page.text  # not sent with the page
    assert "data-src='/session/big/part?ref=main:4&amp;part=text'" in message
    assert "<summary>Read 3 files</summary>" in message
    assert page.headers["content-encoding"] == "gzip"

    part = client.get("/session/big/part", params={"ref": "main:4", "part": "text"})
    assert part.status_code == 200 and part.text == long
    call = client.get("/session/big/part", params={"ref": "main:3", "part": "call-0"})
    assert call.status_code == 200 and call.text.startswith("{")
    for ref, name in (("main:99", "text"), ("main:4", "call-0"), ("main:4", "owner")):
        assert client.get("/session/big/part", params={"ref": ref, "part": name}).status_code == 404
    # Short collapsed parts stay in the page, where the browser's find can reach them.
    assert "<pre>" in _message(page.text, "main:5") or "<div class=text>" in _message(
        page.text, "main:5"
    )
