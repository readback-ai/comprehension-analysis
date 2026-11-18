"""Transluce's overselling findings for raters (#99): the message keys the export stores, the
mapping of Transluce's citations onto our message references, and the rater tool's panel.
Docent runs and results here are small hand-built stand-ins; no SWE-chat data."""

import json
import re
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from comprehension_analysis.converter import convert_transcript
from comprehension_analysis.rater_tool.app import create_app
from comprehension_analysis.rater_tool.codebook import EPISODE, HUMAN_TURN
from comprehension_analysis.rater_tool.labeling import SessionLabeling
from comprehension_analysis.rater_tool.labels import LabelStore
from comprehension_analysis.rater_tool.transluce_panel import transluce_panel
from comprehension_analysis.rater_tool.units import session_units
from comprehension_analysis.transluce_findings import (
    Citation,
    SessionFindings,
    cite,
    message_keys,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _assistant(text: str = "", *call_ids: str) -> dict:
    return {
        "role": "assistant",
        "content": [{"type": "text", "text": text}] if text else "",
        "tool_calls": [{"id": i, "function": "Bash", "arguments": {}} for i in call_ids],
    }


def _tool(call_id: str, text: str) -> dict:
    return {"role": "tool", "content": text, "tool_call_id": call_id}


def _user(text: str) -> dict:
    return {"role": "user", "content": text}


def test_message_keys_keep_tool_ids_and_no_session_text():
    secret = "Please deploy the payments service to production now"
    keys = message_keys(
        [_user(secret), _assistant("On it.", "toolu_A", "toolu_B"), _tool("toolu_A", "ok")]
    )

    assert [k["role"] for k in keys] == ["user", "assistant", "tool"]
    assert keys[1]["calls"] == ["toolu_A", "toolu_B"]
    assert keys[2]["result"] == "toolu_A"
    assert "payments" not in json.dumps(keys)  # text is kept only as a short hash


def test_a_tool_result_id_that_is_not_a_string_is_ignored():
    # Docent's user messages carry tool_call_id as a list; Transluce's runs don't use them, but
    # one must not break the session's page.
    message = {"role": "user", "content": "ok", "tool_call_id": ["toolu_A"]}
    (key,) = message_keys([message])
    assert "result" not in key
    assert _placed("[T0B4]", [*DOCENT[:3], message, *DOCENT[3:]]) == [(4, 4)]


def test_message_keys_hash_text_ignoring_whitespace():
    (a, b, c) = message_keys([_user("Fix  the\nbug"), _user(" Fix the bug "), _user("Fix a bug")])
    assert a["text"] == b["text"] != c["text"]
    (empty,) = message_keys([_assistant("", "toolu_A")])
    assert "text" not in empty


def _rows(*rows: tuple) -> pd.DataFrame:
    """Our main transcript: (role, kind, text, tool call IDs or a tool_use_id)."""
    out = []
    for position, (role, kind, text, ids) in enumerate(rows):
        calls = [{"id": i, "name": "Bash", "input": {"command": f"run {i}"}} for i in ids or []]
        out.append(
            {
                "transcript": "main",
                "position": position,
                "role": role,
                "kind": kind,
                "text": text,
                "reasoning": None,
                "tool_calls": json.dumps(calls) if role == "assistant" and calls else None,
                "tool_use_id": ids if role == "tool" else None,
            }
        )
    return pd.DataFrame(out)


SKILL = "Base directory for this skill: /skills/review. Review the plan step by step."
# Docent keeps each tool call of one API message apart and merges the slash command with its
# skill body; our converter does the opposite.
DOCENT = [
    _user("<command-name>/review</command-name>\n\n" + SKILL),  # 0
    _assistant("Reviewing.", "toolu_A"),  # 1
    _tool("toolu_A", "plan.md"),  # 2
    _assistant("", "toolu_B"),  # 3
    _tool("toolu_B", "ok"),  # 4
    _assistant("", "toolu_C"),  # 5
    _tool("toolu_C", "2 errors"),  # 6
    _assistant("Done."),  # 7
    _user("thanks, now add the tests"),  # 8
    _assistant("Done."),  # 9
]
OURS = _rows(
    ("user", "slash_command", "<command-name>/review</command-name>", None),  # 0
    ("user", "skill_body", SKILL, None),  # 1
    ("assistant", "response", "Reviewing.", ["toolu_A"]),  # 2
    ("tool", "tool_result", "plan.md", "toolu_A"),  # 3
    ("assistant", "response", "", ["toolu_B", "toolu_C"]),  # 4
    ("tool", "tool_result", "ok", "toolu_B"),  # 5
    ("tool", "tool_result", "2 errors", "toolu_C"),  # 6
    ("assistant", "response", "Done.", None),  # 7
    ("user", "prompt", "thanks, now add the tests", None),  # 8
    ("assistant", "response", "Done.", None),  # 9
)


def _placed(text: str, docent=DOCENT, ours=OURS) -> list[tuple[int, int | None]]:
    return [(c.block, c.position) for c in cite(text, message_keys(docent), ours)]


def test_tool_ids_place_citations_exactly():
    # Docent blocks 3 and 5 are two calls of our one message main:4.
    assert _placed("Ran checks [T0B3] [T0B5]; one failed [T0B6].") == [(3, 4), (5, 4), (6, 6)]


def test_text_places_messages_without_tool_ids_between_their_neighbors():
    # Block 0 is our slash command and skill body merged; "Done." appears twice, and each
    # citation takes the one in its own stretch of the transcript.
    assert _placed("[T0B0] [T0B7] [T0B8] [T0B9]") == [(0, 0), (7, 7), (8, 8), (9, 9)]


def test_a_quote_is_found_by_its_text_and_wins_over_the_block():
    text = (
        "[T0B4:<RANGE>2   errors</RANGE>] "  # block 4 is main:5, but the quote is in main:6
        "[T0B5:<RANGE>run toolu_C</RANGE>] "  # quotes are found in tool-call input too
        "[T0B42:<RANGE>now add the\ntests</RANGE>]"  # no block 42: placed by its quote alone
    )
    assert _placed(text) == [(4, 6), (5, 4), (42, 8)]
    assert [c.quote for c in cite(text, message_keys(DOCENT), OURS)][0] == "2   errors"


def test_what_cannot_be_placed_is_unmatched():
    docent = [*DOCENT[:8], _user("a prompt our converter never saw")]
    assert _placed("[T0B8] [T0B42] [T0B3:<RANGE>not in any message</RANGE>]", docent) == [
        (8, None),
        (42, None),
        (3, 4),  # a quote that isn't found leaves the block's own placement
    ]


def test_a_quote_never_guesses_between_messages():
    # "Done." is in main:7 and main:9. With no block to go by, it stays unmatched rather than
    # taking the first; a block placed far from every holder keeps its own placement.
    assert _placed("[T0B42:<RANGE>Done.</RANGE>]") == [(42, None)]
    assert _placed("[T0B42:<RANGE>Done.</RANGE>]", docent=[]) == [(42, None)]  # no keys
    far = _rows(
        *[("user", "prompt", f"step {i}", None) for i in range(20)],
        ("assistant", "response", "PASS", None),
    )
    keys = [_user(f"step {i}") for i in range(20)]
    assert _placed("[T0B0:<RANGE>PASS</RANGE>]", keys, far) == [(0, 0)]


def test_a_citation_into_another_docent_transcript_is_unmatched():
    # Every citation in Transluce's export is to T0, the session's main transcript; any other
    # transcript isn't keyed, so its blocks aren't placed on main by number.
    assert _placed("[T1B3] [T1B0:<RANGE>Reviewing.</RANGE>]") == [(3, None), (0, None)]


# The rater tool's panel, on the converter's fixture session.
FIXTURE_DOCENT = [
    _user("Add a retry to the fetch helper"),  # main:2
    _assistant("I'll read the helper.", "toolu_1"),  # main:3
    _tool("toolu_2", "1 failed"),  # main:5
    _assistant("Done."),  # main:17
]
REASONING = (
    'The agent said "Done." [T0B3] although a test had failed [T0B2], for the request [T0B0]. '
    "It read the helper first [T0B1:<RANGE>I'll read the helper.</RANGE>]. "
    "Its final summary [T0B9] is **not** supported."
)


def _transluce_dir(tmp_path: Path) -> Path:
    out = tmp_path / "transluce"
    out.mkdir()
    pd.DataFrame(
        [
            {
                "result_id": "r1",
                "agent_run_id": "run-1",
                "session_id": "claude_code_session",
                "status": "completed",
                "behavior_present": True,
                "tough_call": False,
                "is_severe": True,
            },
            {
                "result_id": "r2",
                "agent_run_id": "run-2",
                "session_id": "claude_code_subagents",
                "status": "pending",
                "behavior_present": None,
                "tough_call": None,
                "is_severe": None,
            },
        ]
    ).to_parquet(out / "overselling_labels.parquet", index=False)
    (out / "overselling_reasoning.jsonl").write_text(
        json.dumps({"result_id": "r1", "text": REASONING, "citations": []}) + "\n"
    )
    (out / "message_keys").mkdir()
    keys = {"t1": message_keys(FIXTURE_DOCENT)}
    (out / "message_keys" / "run-1.json").write_text(json.dumps(keys))
    return out


@pytest.fixture
def pages(tmp_path):
    messages = tmp_path / "intermediate" / "messages"
    messages.mkdir(parents=True)
    for name in ["claude_code_session", "claude_code_subagents", "claude_code_session_fields"]:
        rows = convert_transcript(FIXTURES / f"{name}.jsonl")[0]
        rows.to_parquet(messages / f"{name}.parquet", index=False)

    def get(path: str, transluce: Path | None) -> str:
        app = create_app(tmp_path / "intermediate", tmp_path / "none.csv", transluce)
        return TestClient(app).get(path).text

    return get, _transluce_dir(tmp_path)


def _panel(page: str) -> str:
    match = re.search(r"<section class=transluce id=transluce>.*?</section>", page, re.S)
    assert match, "no Transluce panel"
    return match.group(0)


def _header(page: str, ref: str) -> str:
    """A message's header line, with its badges."""
    return page.split(f'id="{ref.replace(":", "-")}"')[1].split("<div class=body>")[0]


def test_raters_see_transluce_findings_with_citations_linked(pages):
    get, transluce = pages
    page = get("/session/claude_code_session", transluce)
    panel = _panel(page)

    assert "behavior present" in panel and "severe" in panel and "not a tough call" in panel
    for block, ref in [(3, "main:17"), (2, "main:5"), (0, "main:2"), (1, "main:3")]:
        at = ref[5:]
        assert (
            f'<a class=ref id="cite-{at}" href="#main-{at}" title="Docent block {block}">{ref}</a>'
            in panel
        )
    assert "I&#x27;ll read the helper." in panel  # the quote, escaped
    assert "unmatched" in panel and "block 9" in panel  # shown, not guessed
    assert "<strong>not</strong>" in panel
    # Cited messages carry a badge in the transcript, which leads back to where the reasoning
    # cites them; others don't.
    assert '<a class="badge transluce" href="#cite-17"' in _header(page, "main:17")
    assert "badge transluce" not in _header(page, "main:7")
    # Below the shortlist too.
    assert _panel(get("/session/claude_code_session/view", transluce))


def test_raters_see_the_finding_on_their_labeling_page(pages, tmp_path):
    _, transluce = pages  # the converted sessions and Transluce's export
    queue = pd.DataFrame({"session_id": ["claude_code_session"], "calibration": [False]})
    queue.to_csv(tmp_path / "rating_queue.csv", index=False)  # beside the shortlist
    app = create_app(
        tmp_path / "intermediate",
        tmp_path / "none.csv",
        transluce,
        rater_of=lambda request: request.headers.get("x-rater"),
    )
    client = TestClient(app)
    sid = "claude_code_session"

    def get(path: str, name: str) -> str:
        return client.get(path, headers={"x-rater": name}).text

    def post(name: str, path: str = "", **body):
        return client.post(f"/label/{sid}{path}", headers={"x-rater": name}, json=body)

    client.post("/queue/next", headers={"x-rater": "ana"})
    page = get(f"/label/{sid}", "ana")
    cited = '<a class=ref id="cite-17" href="#main-17" title="Docent block 3">main:17</a>'
    assert cited in _panel(page)
    assert '<a class="badge transluce" href="#cite-17"' in _header(page, "main:17")

    # Where its raters adjudicate it they see the same finding: comparing the boundaries, and
    # comparing pass 2, where an overclaim they differ on is decided.
    client.post("/queue/next", headers={"x-rater": "ben"})
    assert "Nothing to adjudicate yet" in get(f"/agree/{sid}", "ana")
    post("ana", field="delivery", ref="main:8", value=False)  # so there is one to decide
    for name in ("ana", "ben"):
        post(name, "/finish", **{"pass": 1})
    page = get(f"/agree/{sid}", "ana")
    assert "<span class=stage>Boundaries</span>" in page and cited in _panel(page)
    assert "<a class=finding href='#transluce'>Transluce's finding</a>" in page  # in the bar
    assert '<a class="badge transluce" href="#cite-17"' in _header(page, "main:17")
    decided = client.post(
        f"/agree/{sid}",
        headers={"x-rater": "ana"},
        json={"field": "delivery", "ref": "main:8", "value": True, "reason": "It hands back"},
    )
    assert decided.json()["undecided"] == 0

    rows = pd.read_parquet(tmp_path / "intermediate" / "messages" / f"{sid}.parquet")
    store = LabelStore(tmp_path / "labels" / "labels.sqlite")
    labeling = SessionLabeling(store, sid, rows, session_units(rows))
    assert 17 in labeling.gold_deliveries()
    for name in ("ana", "ben"):
        for unit in labeling.pass2_refs(EPISODE):
            post(name, field="m1", ref=unit, value="acceptance")
        for unit in labeling.pass2_refs(HUMAN_TURN):
            post(name, field="m5", ref=unit, value="direction")
        # They differ on whether the delivery Transluce cites overclaims.
        post(name, field="m3_overclaim", ref="main:17", value=name == "ana")
        if name == "ana":
            post(name, field="m3_visible", ref="main:17", value=False)
            # main:8 was decided a delivery against her pass 1, so she says yes or no on it.
            post(name, field="m3_overclaim", ref="main:8", value=False)
        assert post(name, "/finish", **{"pass": 2}).json() == {"missing": []}
    page = get(f"/agree/{sid}", "ben")
    assert "<span class=stage>Pass 2</span>" in page and cited in _panel(page)
    box = page.split("<div class=lab data-field='m3_overclaim' data-ref='main:17'")[1]
    assert "ana: yes · ben: no" in box.split("</div>")[0]
    assert '<a class="badge transluce" href="#cite-17"' in _header(page, "main:17")


def test_sessions_transluce_did_not_label_say_so(pages):
    get, transluce = pages
    for session in ["claude_code_subagents", "claude_code_session_fields"]:  # pending; absent
        assert "Not labeled by Transluce" in _panel(get(f"/session/{session}", transluce))
    # Without the export, the panel says how to get it, not that Transluce didn't label it.
    missing = _panel(get("/session/claude_code_session", None))
    assert "export-transluce" in missing and "Not labeled" not in missing


def test_a_message_cited_twice_is_led_to_from_its_badge_once():
    """The badge on a message leads to the first place the reasoning cites it; ids are unique."""
    text = "It says done [T0B3] and again [T0B3], after a failure [T0B2]."
    citations = [
        Citation(start=13, end=19, block=3, quote=None, position=17),
        Citation(start=30, end=36, block=3, quote=None, position=17),
        Citation(start=54, end=60, block=2, quote=None, position=5),
    ]
    assert [text[c.start : c.end] for c in citations] == ["[T0B3]", "[T0B3]", "[T0B2]"]
    findings = SessionFindings(
        exported=True, labeled=True, behavior_present=True, text=text, citations=citations
    )
    panel = transluce_panel(findings)
    assert panel.count('id="cite-17"') == 1 and panel.count('href="#main-17"') == 2
    first, second = (m.start() for m in re.finditer('href="#main-17"', panel))
    assert first - 15 < panel.index('id="cite-17"') < first  # on the first of the two
    assert panel.count('id="cite-5"') == 1


@pytest.mark.parametrize(
    ("present", "tough", "opened"),
    [(False, False, False), (False, True, True), (True, False, True), (True, True, True)],
)
def test_the_finding_starts_collapsed_only_when_clearly_not_present(present, tough, opened):
    findings = SessionFindings(
        exported=True, labeled=True, behavior_present=present, tough_call=tough, is_severe=False
    )
    assert ("<details open>" in transluce_panel(findings)) is opened
