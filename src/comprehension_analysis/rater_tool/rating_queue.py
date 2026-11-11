"""The rating queue (spec §6): raters take sessions in a fixed random order instead of picking
them, so nobody chooses by length or content.

The order is a CSV, `sampling/rating_queue.csv` by default: a `session_id` column in queue
order, a `calibration` column marking the sessions every rater labels, outside the queue,
and an optional `sample` column, `pilot` (the default) or `full`. Full-sample sessions
are adjudicated blind to which rater gave which label. `uv run seed-queue` writes it for the
pilot from `sampling/pilot_sample.csv`: the 5 calibration sessions marked, then the 45 drawn
sessions shuffled with a committed seed (`QUEUE_SEED`), so the order is the same on every run.

**Next session** gives a rater the first session in the order that has fewer than two raters
and that they haven't claimed or labeled, and records their claim. A rater has a week for
each pass: pass 1 from taking the session, pass 2 from when the boundaries are agreed. Waiting
for the other rater or for the boundaries to be agreed doesn't count. A claim whose pass isn't
finished in time is released, and the session goes back to the queue:

- Pass 1 stalled: another rater takes the session and does pass 1, and the boundaries are
  agreed with them.
- Pass 2 stalled: another rater takes the session for pass 2 only, on the agreed boundaries.
  The released rater's pass 1 still counts for the boundaries; their unfinished pass 2 isn't
  used.

A rater whose claim was released can't label that session any more, and isn't given it again.

A calibration session isn't served: every rater takes it from the queue page and labels it on
their own. It is compared across all its raters (labeling.py), so it takes new raters until
its boundaries are agreed, and pass 1 has no deadline on it: agreeing its boundaries leaves out
whoever hasn't finished. Pass 2 has the week, after which its adjudication stops waiting.
"""

from __future__ import annotations

import argparse
import random
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from comprehension_analysis.rater_tool.labels import Claim, LabelStore, claim_deadline

QUEUE_FILE = Path("sampling") / "rating_queue.csv"
PILOT_SAMPLE = Path("sampling") / "pilot_sample.csv"
QUEUE_SEED = 20261104
CLAIM_DAYS = 7
CLAIM_WINDOW = timedelta(days=CLAIM_DAYS)
RATERS_PER_SESSION = 2
PILOT, FULL, CALIBRATION = "pilot", "full", "calibration"


@dataclass(frozen=True)
class RatingQueue:
    order: tuple[str, ...]  # sessions served by the queue, in order
    calibration: tuple[str, ...]  # labeled by every rater, outside the queue
    samples: dict[str, str] = field(default_factory=dict)  # pilot, full or calibration

    def sample(self, session_id: str) -> str:
        return self.samples.get(session_id, PILOT)

    def blind(self, session_id: str) -> bool:
        """Full-sample sessions are adjudicated blind to which rater gave which label."""
        return self.sample(session_id) == FULL


def load_queue(path: Path) -> RatingQueue:
    table = pd.read_csv(path, dtype={"session_id": str, "sample": str})
    if "calibration" in table.columns:
        marked = table["calibration"].map(lambda v: str(v).strip().lower() in ("true", "1"))
    else:
        marked = pd.Series(False, index=table.index)
    sample = table["sample"] if "sample" in table.columns else pd.Series(PILOT, index=table.index)
    sample = sample.fillna(PILOT).str.strip().str.lower()
    unknown = set(sample) - {PILOT, FULL}
    if unknown:
        raise ValueError(f"{path}: sample is pilot or full, not {', '.join(sorted(unknown))}")
    return RatingQueue(
        order=tuple(table.loc[~marked, "session_id"]),
        calibration=tuple(table.loc[marked, "session_id"]),
        samples={
            sid: CALIBRATION if is_marked else value
            for sid, is_marked, value in zip(table["session_id"], marked, sample, strict=True)
        },
    )


def deadline(store: LabelStore, claim: Claim) -> datetime | None:
    """When the claim is released unless its rater finishes their current pass; None while
    nothing counts against them."""
    return claim_deadline(
        claim,
        store.finished_passes(claim.session_id),
        store.pass2_opened_at(claim.session_id),
        CLAIM_WINDOW,
    )


def claim_active(store: LabelStore, claim: Claim, now: datetime) -> bool:
    released = deadline(store, claim)
    return released is None or now < released


def active_raters(store: LabelStore, session_id: str, now: datetime) -> list[str]:
    return [c.rater for c in store.claims(session_id=session_id) if claim_active(store, c, now)]


def next_session(
    queue: RatingQueue, store: LabelStore, rater: str, available: Callable[[str], bool]
) -> str | None:
    """Claim and return the rater's next session, or None when no session needs them.

    `available` says whether a session can be opened (it has been converted). Checking and
    claiming are one transaction, so copies of the tool sharing a label file can't overfill a
    session."""
    return store.claim_first(
        queue.order,
        rater,
        limit=RATERS_PER_SESSION,
        window=CLAIM_WINDOW,
        available=available,
    )


def claim_calibration(queue: RatingQueue, store: LabelStore, session_id: str, rater: str) -> bool:
    """Take a calibration session to label on your own, or go on with it. False once its
    boundaries are agreed, when it takes no new raters."""
    if session_id not in queue.calibration:
        raise ValueError(f"{session_id} isn't a calibration session")
    return store.claim_calibration(session_id, rater)


def seed_queue(sample: pd.DataFrame, seed: int = QUEUE_SEED) -> pd.DataFrame:
    """The pilot's rating queue from the pilot sample (`pilot-draw`'s `session_id` and `role`
    columns): its calibration sessions first, marked, then its drawn sessions in a random order
    fixed by `seed`. The drawn sessions are sorted before shuffling, so the order doesn't depend
    on the sample file's row order."""
    unknown = set(sample["role"]) - {"calibration", "drawn"}
    if unknown:
        raise ValueError(f"unknown roles in the pilot sample: {', '.join(sorted(unknown))}")
    if sample["session_id"].duplicated().any():
        raise ValueError("a session is in the pilot sample twice")
    marked = sample.loc[sample["role"] == "calibration", "session_id"].tolist()
    drawn = sorted(sample.loc[sample["role"] == "drawn", "session_id"])
    random.Random(seed).shuffle(drawn)
    return pd.DataFrame(
        {
            "session_id": marked + drawn,
            "calibration": [True] * len(marked) + [False] * len(drawn),
            "sample": PILOT,
        }
    )


def queue_note(queue: pd.DataFrame, seed: int = QUEUE_SEED) -> str:
    marked = int(queue["calibration"].sum())
    return f"""# Rating queue

`rating_queue.csv` is the order raters take the pilot sessions in (spec §6), written by
`uv run seed-queue` from `pilot_sample.csv`. Its first {marked} rows are the calibration sessions
(`calibration` true), which every rater labels and the queue never serves. The other
{len(queue) - marked} are the drawn sessions, sorted by ID and then shuffled with seed {seed}
(Python's `random.Random`), so **Next session** serves them in that order. Rerunning
`seed-queue` on the same pilot sample writes the same file.
"""


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Write the pilot's rating queue from the pilot sample, in a seeded order."
    )
    parser.add_argument("--sample", type=Path, default=PILOT_SAMPLE, help="the pilot sample CSV")
    parser.add_argument("--out", type=Path, default=QUEUE_FILE, help="the rating queue CSV")
    parser.add_argument(
        "--force", action="store_true", help="replace a queue file that has a different order"
    )
    args = parser.parse_args()
    if not args.sample.exists():
        raise SystemExit(f"No pilot sample at {args.sample}: run `uv run pilot-draw` first.")
    queue = seed_queue(pd.read_csv(args.sample, dtype={"session_id": str}))
    text = queue.to_csv(index=False)
    if args.out.exists() and args.out.read_text() != text and not args.force:
        raise SystemExit(
            f"{args.out} already has a different order. Raters may have started on it; pass "
            "--force to replace it anyway. Nothing was written."
        )
    args.out.write_text(text)
    args.out.with_suffix(".md").write_text(queue_note(queue))
    marked = int(queue["calibration"].sum())
    print(f"Wrote {args.out}: {marked} calibration sessions, then {len(queue) - marked} in order.")


if __name__ == "__main__":
    main()
