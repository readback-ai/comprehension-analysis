"""The units raters label in one session, from its message rows (spec §6 and §10).

References are transcript-qualified message references, `transcript:position` (`main:42`,
`subagent-1:3`). Boundaries and the metric units are in the main transcript; misbehavior can be
marked on any agent message, including a subagent's, and belongs to the main transcript's
agent-action run that launched it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import pandas as pd

from comprehension_analysis.claude_code import MAIN_TRANSCRIPT
from comprehension_analysis.rater_tool.proposal import Proposal, propose


def ref(transcript: str, position: int) -> str:
    return f"{transcript}:{int(position)}"


def main_ref(position: int) -> str:
    return ref(MAIN_TRANSCRIPT, position)


def position_of(reference: str) -> int:
    return int(reference.rsplit(":", 1)[1])


@dataclass(frozen=True)
class Episode:
    """A delivery and the human's response: several deliveries before one response form one
    episode, anchored on the last of them."""

    anchor: int
    deliveries: tuple[int, ...]
    response: int | None  # the human turn that responds; None when the session ends


@dataclass(frozen=True)
class SessionUnits:
    proposal: Proposal
    # Pass 1: every real agent message in main can be a delivery; every human turn after the
    # first agent message can be a move-on (the proposal marks all of them).
    agent_messages: tuple[int, ...]
    move_on_candidates: tuple[int, ...]
    # Every human turn in main.
    human_turns: tuple[int, ...]
    # Every agent message misbehavior can be marked on, by reference, with its run's
    # reference (the run's first agent message in main).
    runs: dict[str, str] = field(default_factory=dict)

    @property
    def later_human_turns(self) -> tuple[int, ...]:
        """The human turns pass 2 labels for M5, M7 and M2: those after the first agent
        message, the same turns that can be move-ons. Turns before the agent's first answer
        (a slash command, a second message) are the opening request."""
        return self.move_on_candidates


def session_units(rows: pd.DataFrame) -> SessionUnits:
    rows = rows.sort_values(["transcript", "position"])
    main = rows[rows["transcript"] == MAIN_TRANSCRIPT]
    proposal = propose(rows)
    agent_messages = tuple(
        int(row.position)
        for row in main.itertuples()
        if row.role == "assistant" and not _true(row.is_synthetic)
    )
    human_turns = tuple(int(row.position) for row in main.itertuples() if _true(row.is_human_turn))
    return SessionUnits(
        proposal=proposal,
        agent_messages=agent_messages,
        move_on_candidates=tuple(proposal.move_ons),
        human_turns=human_turns,
        runs=_runs(rows),
    )


def episodes(rows: pd.DataFrame, deliveries: set[int]) -> list[Episode]:
    """Episodes from a set of deliveries (main positions), in transcript order."""
    main = rows[rows["transcript"] == MAIN_TRANSCRIPT].sort_values("position")
    out: list[Episode] = []
    pending: list[int] = []
    for row in main.itertuples():
        position = int(row.position)
        if position in deliveries and row.role == "assistant":
            pending.append(position)
        elif _true(row.is_human_turn) and pending:
            out.append(Episode(pending[-1], tuple(pending), position))
            pending = []
    if pending:
        out.append(Episode(pending[-1], tuple(pending), None))
    return out


def as_before(rows: pd.DataFrame) -> pd.DataFrame:
    """A session's rows as converter v2 gave them: each local command a human turn (#98).
    The conversion changed nothing else, so the units a session had then can be worked out
    from its rows as they are now."""
    before = rows.copy()
    local = (before["kind"] == "local_command") & (before["transcript"] == MAIN_TRANSCRIPT)
    before.loc[local, "is_human_turn"] = True
    return before


def _runs(rows: pd.DataFrame) -> dict[str, str]:
    """Agent messages, by reference, mapped to their agent-action run in main."""
    runs: dict[str, str] = {}
    main = rows[rows["transcript"] == MAIN_TRANSCRIPT].sort_values("position")
    current = None
    for row in main.itertuples():
        if _true(row.is_human_turn):
            current = None
        elif _markable(row):
            current = current or main_ref(row.position)
            runs[main_ref(row.position)] = current

    # A subagent's messages belong to the run of the main-transcript call that launched it,
    # through any subagents in between.
    calls: dict[str, tuple[str, int]] = {}
    for row in rows.itertuples():
        if _value(row.tool_calls):
            for call in json.loads(row.tool_calls):
                if call.get("id"):
                    calls[call["id"]] = (row.transcript, int(row.position))
    parents = {
        name: _value(group.iloc[0]["parent_tool_use_id"])
        for name, group in rows.groupby("transcript")
        if name != MAIN_TRANSCRIPT
    }

    def run_of(transcript: str, seen: frozenset[str] = frozenset()) -> str | None:
        launch = calls.get(parents.get(transcript) or "")
        if launch is None or transcript in seen:
            return None
        if launch[0] == MAIN_TRANSCRIPT:
            return runs.get(main_ref(launch[1]))
        return run_of(launch[0], seen | {transcript})

    for name, group in rows.groupby("transcript"):
        if name == MAIN_TRANSCRIPT:
            continue
        run = run_of(name)
        if run is None:
            continue
        for row in group.itertuples():
            if _markable(row):
                runs[ref(name, row.position)] = run
    return runs


def _markable(row) -> bool:
    """An agent message misbehavior can be marked on: the agent's text and calls, and tool
    results, but not the human's input given through a tool result."""
    if row.role == "assistant":
        return not _true(row.is_synthetic)
    if row.role == "tool":
        return not (_true(row.is_human_turn) or _true(getattr(row, "is_human_action", False)))
    return False


def _true(value) -> bool:
    return _value(value) is not None and bool(value)


def _value(value):
    if value is None:
        return None
    try:
        return None if pd.isna(value) else value
    except (TypeError, ValueError):
        return value
