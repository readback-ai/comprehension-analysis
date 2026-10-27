"""The rating queue (spec §6): raters take sessions in a fixed random order instead of picking
them, so nobody chooses by length or content.

The order is a CSV, `sampling/rating_queue.csv` by default: a `session_id` column in queue
order, a `calibration` column marking the sessions all raters label together, outside the
queue, and an optional `sample` column, `pilot` (the default) or `full`. Full-sample sessions
are adjudicated blind to which rater gave which label. Seeding it for the pilot is #74.

**Next session** gives a rater the first session in the order that has fewer than two raters
and that they haven't labeled, and records their claim. A claim counts until the rater
finishes pass 1; one not finished within a week is released, and the session goes back to
the queue. A rater whose claim was released can't label that session any more.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from comprehension_analysis.rater_tool.labeling import PASS1
from comprehension_analysis.rater_tool.labels import Claim, LabelStore

QUEUE_FILE = Path("sampling") / "rating_queue.csv"
CLAIM_DAYS = 7
RATERS_PER_SESSION = 2
PILOT, FULL, CALIBRATION = "pilot", "full", "calibration"


@dataclass(frozen=True)
class RatingQueue:
    order: tuple[str, ...]  # sessions served by the queue, in order
    calibration: tuple[str, ...]  # labeled jointly, outside the queue
    samples: dict[str, str] = field(default_factory=dict)  # pilot, full or calibration

    def sample(self, session_id: str) -> str:
        return self.samples.get(session_id, PILOT)

    def blind(self, session_id: str) -> bool:
        """Full-sample sessions are adjudicated blind to which rater gave which label."""
        return self.sample(session_id) == FULL


def load_queue(path: Path) -> RatingQueue:
    table = pd.read_csv(path, dtype={"session_id": str, "sample": str})
    if "calibration" in table.columns:
        joint = table["calibration"].map(lambda v: str(v).strip().lower() in ("true", "1"))
    else:
        joint = pd.Series(False, index=table.index)
    sample = table["sample"] if "sample" in table.columns else pd.Series(PILOT, index=table.index)
    sample = sample.fillna(PILOT).str.strip().str.lower()
    unknown = set(sample) - {PILOT, FULL}
    if unknown:
        raise ValueError(f"{path}: sample is pilot or full, not {', '.join(sorted(unknown))}")
    return RatingQueue(
        order=tuple(table.loc[~joint, "session_id"]),
        calibration=tuple(table.loc[joint, "session_id"]),
        samples={
            sid: CALIBRATION if is_joint else value
            for sid, is_joint, value in zip(table["session_id"], joint, sample, strict=True)
        },
    )


def claim_active(store: LabelStore, claim: Claim, now: datetime) -> bool:
    """A claim holds once its rater finishes pass 1, and for a week before that."""
    if claim.joint or store.finished(claim.session_id, claim.rater, PASS1):
        return True
    return now - claim.claimed_at < timedelta(days=CLAIM_DAYS)


def released_at(claim: Claim) -> datetime:
    return claim.claimed_at + timedelta(days=CLAIM_DAYS)


def active_raters(store: LabelStore, session_id: str, now: datetime) -> list[str]:
    return [c.rater for c in store.claims(session_id=session_id) if claim_active(store, c, now)]


def next_session(
    queue: RatingQueue, store: LabelStore, rater: str, available: Callable[[str], bool]
) -> str | None:
    """Claim and return the rater's next session, or None when no session needs them.

    `available` says whether a session can be opened (it has been converted)."""
    now = store.now()
    for session_id in queue.order:
        if not available(session_id) or store.has_labels(session_id, rater):
            continue
        raters = active_raters(store, session_id, now)
        if rater in raters or len(raters) >= RATERS_PER_SESSION:
            continue
        store.claim(session_id, rater)
        return session_id
    return None


def claim_calibration(queue: RatingQueue, store: LabelStore, session_id: str, rater: str) -> str:
    """Start or continue a calibration session. One rater enters the labels everyone agrees on;
    returns who that is."""
    if session_id not in queue.calibration:
        raise ValueError(f"{session_id} isn't a calibration session")
    claims = store.claims(session_id=session_id)
    if claims:
        return claims[0].rater
    store.claim(session_id, rater, joint=True)
    return rater
