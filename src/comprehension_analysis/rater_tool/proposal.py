"""The mechanical delivery and move-on proposal raters correct in Pass 1 (spec §6).

It is over-inclusive on purpose. Judges segment episodes themselves; the proposal is scored
against the gold segmentation as a reference only. In the main transcript only:

- Deliveries: the last agent message before each human turn, plus the last agent message
  before the session ends. Messages Claude Code writes itself (`<synthetic>`, such as "No
  response requested.") are skipped in favor of the last real one. A human turn with no new
  agent message since the previous human turn adds no delivery.
- Move-ons: every human turn after the first agent message.

Positions are message positions in `main`, so a reference is `main:<position>`.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from comprehension_analysis.claude_code import MAIN_TRANSCRIPT


@dataclass(frozen=True)
class Proposal:
    deliveries: list[int]
    move_ons: list[int]


def propose(rows: pd.DataFrame) -> Proposal:
    """The proposal for one session, from its message rows (all transcripts or just main)."""
    main = rows[rows["transcript"] == MAIN_TRANSCRIPT].sort_values("position")
    deliveries: list[int] = []
    move_ons: list[int] = []
    pending = None  # the last real agent message since the previous human turn
    agent_seen = False
    for row in main.itertuples():
        if row.role == "assistant":
            if not row.is_synthetic:
                pending, agent_seen = int(row.position), True
        elif row.is_human_turn:
            if agent_seen:
                move_ons.append(int(row.position))
            if pending is not None:
                deliveries.append(pending)
                pending = None
    if pending is not None:
        deliveries.append(pending)
    return Proposal(deliveries, move_ons)
