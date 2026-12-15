"""The oversight map codebook and the script list the same names, ranks and numbers."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import oversight_map_codebook as cb  # noqa: E402
import project_map as pm  # noqa: E402


def band_name(title: str) -> str:
    return title[:1].lower() + title[1:]


def test_kinds_and_ranks_match_the_script():
    kinds = cb.group("Kinds of evidence")
    assert {k.name: int(k.props["Rank"]) for k in kinds} == pm.RANK
    assert {k.name for k in kinds if k.props["Needs the work to exist"] == "yes"} == pm.AFTER
    assert {k.props["Needs the work to exist"] for k in kinds} == {"yes", "no"}


def test_band_names_match_the_script():
    banded = cb.group("Kinds of evidence") + cb.group("Bands with no credit")
    assert {int(s.props["Rank"]): band_name(s.title) for s in banded} == dict(enumerate(pm.BANDS))


def test_levels_match_the_script():
    banded = cb.group("Kinds of evidence") + cb.group("Bands with no credit")
    assert {s.name: s.props["Level"] for s in banded} == {s.name: pm.LEVELS[pm.level_of(int(s.props["Rank"]))] for s in banded}
    assert cb.number("levels", "Inspected by you") == pm.INSPECTED
    assert cb.number("levels", "Another AI only") == pm.RANK["ai_reviewed"]
    assert cb.number("levels", "Nobody") == pm.RANK["ai_reviewed"] - 1


def test_numbers_match_the_script():
    n = cb.number
    assert (n("placement", "Shortest run of matching lines"), n("placement", "Shortest single matching line, in characters")) == (pm.MIN_RUN, pm.MIN_LONE)
    assert [n("pasted_review", k) for k in (
        "Shortest turn considered, in characters", "Shortest turn for the style rule, in characters", "Window length, in characters",
        "Sample windows per turn", "Share of windows found in a Codex thread")] == [
        pm.PASTE_MIN, pm.PASTE_STYLE_MIN, pm.PASTE_WINDOW, pm.PASTE_WINDOWS, pm.PASTE_SHARE]
    assert n("runs", "Agent text after which an empty told answer is asked again, in characters") == pm.TOLD_RETRY
    assert [x.strip() for x in cb.codebook()["runs"].props["Runs"].split(",")] == pm.RUNS
    assert [n("judge_input", k) for k in (
        "Agent message, in characters", "Earlier human turn, in characters", "Line of tool calls, in characters", "Plan, in characters",
        "Everything since the previous human turn, in characters", "The human turn, in characters",
        "Start of the agent's reply, in characters", "Parts from other sessions")] == [
        pm.CAP["A"], pm.CAP["H"], pm.CAP["T"], pm.CAP_PLAN, pm.CAP_BEFORE, pm.CAP_TURN, pm.CAP_REPLY, pm.CAP_EARLIER]
    assert n("claim", "Asked") == pm.CLAIM_MIN
    assert tuple(x.strip() for x in cb.codebook()["session_lines"].props["File types"].split(",")) == pm.CODE_EXT


def test_every_definition_reaches_the_judge():
    book = cb.codebook()
    for name, prompt in (("part", pm.PARTS_PROMPT), ("claim", pm.CLAIMS_PROMPT), ("weight", pm.CLAIMS_PROMPT),
                         ("area", pm.AREAS_PROMPT), ("told", pm.TURN_PROMPT), ("evidence", pm.TURN_PROMPT)):
        assert book[name].definition and book[name].definition.lower() in " ".join(prompt.split()).lower(), name
    turn = " ".join(pm.TURN_PROMPT.split())
    for s in cb.group("Kinds of evidence"):
        assert f'- "{s.name}": {s.lower}' in turn, s.name
    for s in cb.group("Basis of a credit"):
        assert f'"{s.name}" {s.phrase}' in turn, s.name
    assert [s.name for s in cb.group("Basis of a credit")] == ["own_reading", "own_run", "agent_message", "relayed", "unclear"]
    assert cb.values("file_kind") == ["core_logic", "test", "config", "docs", "generated_or_data", "scratch", "other"]
    assert cb.values("support") == ["behaviour", "support"]


def test_no_section_is_empty_or_unknown():
    for s in cb.codebook().values():
        assert s.definition, s.name
    assert {s.group for s in cb.codebook().values()} == {
        "The judge's definitions", "Kinds of evidence", "Basis of a credit", "Bands with no credit", "Rules applied by the script"}
