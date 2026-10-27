"""The calibration shortlist: candidates the PI picks the 5 calibration sessions from (spec §6).

It is drawn before the converter exists, from a provisional frame: qualifying Claude Code
sessions (SWE-chat label, at least 2 prompts) on the pilot side of the cluster split, with a
completed Transluce overselling result under 800k input tokens. The PI's 5 are re-checked
against the converter's qualifying rule in the pilot draw.
"""

from __future__ import annotations

import argparse
import itertools
import json
import random
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from comprehension_analysis.cluster_split import (
    PILOT,
    SPLIT_FILE,
    qualifying_sessions,
    user_clusters,
)
from comprehension_analysis.config import load_settings

# What Claude Code writes in the (error) tool result when the user answers No at a permission
# prompt. An ordinary result that merely quotes it doesn't count.
REJECTION_TEXT = "doesn't want to proceed with this tool use"
SUBAGENT_TOOLS = {"Task", "Agent"}


@dataclass(frozen=True)
class TranscriptFlags:
    permission_rejection: bool
    subagent: bool


def scan_transcript(lines: Iterable[str]) -> TranscriptFlags:
    """Whether a raw Claude Code JSONL transcript has a permission rejection and a subagent call."""
    rejection = subagent = False
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        content = (entry.get("message") or {}).get("content") if isinstance(entry, dict) else None
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use" and block.get("name") in SUBAGENT_TOOLS:
                subagent = True
            elif (
                block.get("type") == "tool_result"
                and block.get("is_error")
                and REJECTION_TEXT in _text(block)
            ):
                rejection = True
    return TranscriptFlags(permission_rejection=rejection, subagent=subagent)


def _text(tool_result: dict) -> str:
    content = tool_result.get("content")
    return content if isinstance(content, str) else json.dumps(content)


MAX_PER_CLUSTER = 2  # the pilot sample's cap, so any 5 picked from the shortlist fit it
MIN_OVERSOLD = 2
MAX_DRAWS = 10_000


@dataclass(frozen=True)
class Shortlist:
    sessions: pd.DataFrame
    seed: int
    draws: int  # how many draws it took to meet coverage


def draw_shortlist(frame: pd.DataFrame, size: int, seed: int) -> Shortlist:
    """Draw `size` sessions at random, at most 2 per user cluster, redrawing until covered.

    `frame` needs `session_id`, `cluster_id`, `tercile`, `oversold`, `permission_rejection`
    and `subagent`. Coverage means some 5 drawn sessions together have at least 2 oversold
    sessions, a permission rejection, a subagent call and every tercile, so the PI can pick a
    calibration set that meets spec §6. Each redraw continues the same seeded random stream.
    """
    _check_coverable(frame)
    rng = random.Random(seed)
    rows = list(frame.sort_values("session_id").index)
    for draw in range(1, MAX_DRAWS + 1):
        rng.shuffle(rows)
        picked, per_cluster = [], {}
        for row in rows:
            cluster = frame.at[row, "cluster_id"]
            if per_cluster.get(cluster, 0) < MAX_PER_CLUSTER:
                picked.append(row)
                per_cluster[cluster] = per_cluster.get(cluster, 0) + 1
                if len(picked) == size:
                    break
        sessions = frame.loc[picked]
        if _covered(sessions, frame):
            return Shortlist(sessions.reset_index(drop=True), seed=seed, draws=draw)
    raise RuntimeError(f"coverage not met in {MAX_DRAWS:,} draws")


CALIBRATION_SIZE = 5


def _covered(sessions: pd.DataFrame, frame: pd.DataFrame) -> bool:
    """Whether some 5 of `sessions` together meet every coverage requirement."""
    return _five_can_cover(sessions, terciles=set(frame["tercile"]))


def _five_can_cover(sessions: pd.DataFrame, terciles: set[int]) -> bool:
    # Only each session's attributes matter, so search over combinations of attribute
    # signatures (at most 24 kinds) rather than of sessions.
    available = Counter(
        zip(
            sessions["tercile"],
            sessions["oversold"],
            sessions["permission_rejection"],
            sessions["subagent"],
            strict=True,
        )
    )
    for combo in itertools.combinations_with_replacement(sorted(available), CALIBRATION_SIZE):
        if any(combo.count(sig) > available[sig] for sig in set(combo)):
            continue
        if (
            sum(sig[1] for sig in combo) >= MIN_OVERSOLD
            and any(sig[2] for sig in combo)
            and any(sig[3] for sig in combo)
            and {sig[0] for sig in combo} == terciles
        ):
            return True
    return False


def _check_coverable(frame: pd.DataFrame) -> None:
    missing = [
        name
        for name, ok in (
            ("oversold", frame["oversold"].sum() >= MIN_OVERSOLD),
            ("permission_rejection", frame["permission_rejection"].any()),
            ("subagent", frame["subagent"].any()),
        )
        if not ok
    ]
    if missing:
        raise ValueError(f"the frame cannot meet coverage: too few {', '.join(missing)}")
    if not _five_can_cover(frame, terciles=set(frame["tercile"])):
        raise ValueError("no five sessions in the frame can meet coverage together")


# Fixed before the first run so the shortlist is reproducible.
SEED = 20261064
SIZE = 25
MAX_INPUT_TOKENS = 800_000  # sessions longer than this don't fit one judge call (spec §6)
SHORTLIST_FILE = Path("sampling") / "calibration_shortlist.csv"
# Our private copy of Transluce's collection, where the candidates are tagged for review.
DOCENT_COLLECTION = "72ff3d73-611b-4609-b07f-683d4eadec1c"
# Saved filter showing just the 25 candidates (they are also tagged `calibration-candidate`).
DOCENT_REVIEW_URL = (
    "https://docent.transluce.org/dashboard/72ff3d73-611b-4609-b07f-683d4eadec1c/agent_run"
    "?filter=8d9172bc-6330-4a66-b000-1e0d2e3700f4"
)
DOCENT_RUN_URL = "https://docent.transluce.org/dashboard/{collection}/agent_run/{run_id}"
NOTE_FILE = Path("sampling") / "calibration_shortlist.md"


def provisional_frame(
    sessions_parquet: Path, labels_parquet: Path, split_file: Path = SPLIT_FILE
) -> pd.DataFrame:
    """Qualifying sessions with a completed Transluce result under 800k input tokens.

    Terciles of `prompt_count` are cut over this whole frame (both sides). Rows carry their
    cluster, side, tercile and Transluce flags; transcript flags are added by the caller.
    """
    sessions = qualifying_sessions(sessions_parquet)
    sessions = sessions.assign(cluster_id=user_clusters(sessions).to_numpy())
    sides = pd.read_csv(split_file).set_index("cluster_id")["side"]
    sessions = sessions.assign(side=sessions["cluster_id"].map(sides))

    labels = pd.read_parquet(
        labels_parquet,
        columns=["session_id", "status", "behavior_present", "is_severe", "input_tokens"],
    )
    labels = labels[(labels["status"] == "completed") & (labels["input_tokens"] < MAX_INPUT_TOKENS)]
    frame = sessions.merge(labels, on="session_id", how="inner")
    frame["tercile"] = pd.qcut(frame["prompt_count"], 3, labels=[1, 2, 3]).astype(int)
    return frame.rename(columns={"behavior_present": "oversold", "is_severe": "severe"})[
        ["session_id", "cluster_id", "side", "prompt_count", "tercile", "oversold", "severe"]
    ].astype({"oversold": bool, "severe": bool})


def add_transcript_flags(frame: pd.DataFrame, transcripts_dir: Path) -> pd.DataFrame:
    flags = []
    for session_id in frame["session_id"]:
        with open(transcripts_dir / f"{session_id}.jsonl", errors="replace") as transcript:
            flags.append(scan_transcript(transcript))
    return frame.assign(
        permission_rejection=[f.permission_rejection for f in flags],
        subagent=[f.subagent for f in flags],
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Draw the calibration shortlist.")
    parser.add_argument(
        "--sessions", type=Path, required=True, help="the pinned release's sessions.parquet"
    )
    parser.add_argument(
        "--transcripts",
        type=Path,
        required=True,
        help="folder of the pinned release's raw transcripts (<session_id>.jsonl)",
    )
    parser.add_argument(
        "--run-map",
        type=Path,
        help="CSV mapping session_id to our_run_id in our Docent copy; adds a docent_url column",
    )
    args = parser.parse_args()
    labels_parquet = load_settings().transluce_dir / "overselling_labels.parquet"
    if not labels_parquet.exists():
        raise SystemExit(f"{labels_parquet} not found; run `uv run export-transluce` first")

    frame = provisional_frame(args.sessions, labels_parquet)
    pilot = add_transcript_flags(frame[frame["side"] == PILOT], args.transcripts)
    shortlist = draw_shortlist(pilot, size=SIZE, seed=SEED)

    columns = [
        "session_id", "prompt_count", "tercile", "oversold", "severe",
        "permission_rejection", "subagent",
    ]  # fmt: skip
    drawn = shortlist.sessions.sort_values(["tercile", "prompt_count", "session_id"])
    if args.run_map:
        runs = pd.read_csv(args.run_map).set_index("session_id")["our_run_id"]
        drawn = drawn.assign(
            docent_url=[
                DOCENT_RUN_URL.format(collection=DOCENT_COLLECTION, run_id=runs[session_id])
                for session_id in drawn["session_id"]
            ]
        )
        columns.append("docent_url")
    SHORTLIST_FILE.parent.mkdir(exist_ok=True)
    drawn[columns].to_csv(SHORTLIST_FILE, index=False)
    note = _note(frame, pilot, drawn, shortlist)
    NOTE_FILE.write_text(note)
    print(note)


def _note(frame, pilot, drawn, shortlist) -> str:
    cuts = frame.groupby("tercile")["prompt_count"].agg(["min", "max"])
    tercile_text = ", ".join(f"{t}: {r['min']}–{r['max']} prompts" for t, r in cuts.iterrows())
    covered = {
        "oversold (at least 2)": int(drawn["oversold"].sum()),
        "severe": int(drawn["severe"].sum()),
        "permission rejection": int(drawn["permission_rejection"].sum()),
        "subagent call": int(drawn["subagent"].sum()),
        **{f"tercile {t}": int((drawn["tercile"] == t).sum()) for t in (1, 2, 3)},
    }
    rows = "\n".join(f"| {name} | {n} |" for name, n in covered.items())
    return f"""# Calibration shortlist

`calibration_shortlist.csv` lists {len(drawn)} candidates for the 5 calibration sessions (spec §6).
Regenerate it with `uv run calibration-shortlist --sessions <sessions.parquet> --transcripts
<transcripts folder>`, both from the pinned release, after `uv run export-transluce` (seed
{shortlist.seed}; coverage was met on draw {shortlist.draws}).

**Provisional frame.** Qualifying Claude Code sessions (SWE-chat's label and at least 2
prompts) with a completed Transluce overselling result under {MAX_INPUT_TOKENS:,} input tokens:
{len(frame):,} sessions, {len(pilot):,} of them on the pilot side of the cluster split.
Length terciles of `prompt_count` over the whole frame: {tercile_text}.

**Draw.** {len(drawn)} pilot-side sessions at random, at most {MAX_PER_CLUSTER} per user
cluster, redrawn until it covers at least {MIN_OVERSOLD} overselling-flagged sessions, a
permission rejection, a subagent call and every tercile.

| Candidates with | Count |
| --- | --- |
{rows}

**Reviewing them.** All 25 are in our private Docent copy of Transluce's collection, tagged
`calibration-candidate`, and listed together at {DOCENT_REVIEW_URL}. The CSV's
`docent_url` column links each one. That copy is Transluce's conversion: it drops message
timestamps, permission mode and the subagents' own transcripts (each subagent's call and its
report back are shown).

**Before the pilot draw.** The PI's 5 are re-checked against the converter's qualifying rule
(a human turn after the first agent action, Claude Code by transcript format). Any that fail
are replaced from this shortlist.
"""
