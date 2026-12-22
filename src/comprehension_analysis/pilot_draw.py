"""The pilot draw (spec §6, #73): the pilot sample's 45 drawn sessions and their inclusion
probabilities.

The sampling frame comes from the converter: sessions whose transcript is a Claude Code log, in
the study population (`in_population`: a human turn and an agent answer), with a completed
Transluce overselling result, that render to at most 800k tokens for a judge
(`rendered_tokens`). A session's length tercile is a tercile of its human turns over the whole
frame, and its side is its user cluster's side in the committed cluster split.

The pilot sample is the PI's 5 calibration sessions plus 45 drawn from the pilot side. Strata
are length tercile × Transluce's overselling flag. Flagged sessions make up half the 45, rounded
up; within each flag, the quota is split across terciles in proportion to the sessions there.
No user cluster has more than 2 of the 50. A session's inclusion probability is the share of
10,000 re-runs of the draw (seeds 1 to 10,000) that draw it.

Run it with `uv run pilot-draw` from the repository root. It writes `sampling/pilot_sample.csv`
(session IDs, no user identifiers) and `sampling/pilot_sample.md` (counts only).
"""

from __future__ import annotations

import argparse
import hashlib
import math
import random
import textwrap
from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import pandas as pd

from comprehension_analysis.calibration_shortlist import MAX_PER_CLUSTER
from comprehension_analysis.cluster_split import (
    FULL,
    PILOT,
    SESSIONS_HELP,
    SPLIT_FILE,
    qualifying_sessions,
    user_clusters,
    validation_sessions_parquet,
)
from comprehension_analysis.config import load_settings
from comprehension_analysis.reconcile import FRAME_CUT_TOKENS, load_session_fields

# Fixed before the first run on the real frame, so the draw is reproducible.
SEED = 20261029
ESTIMATE_SEEDS = range(1, 10_001)
DRAWN = 45
FLAGGED_SHARE = Fraction(1, 2)
PICK_FILE = Path("sampling") / "calibration_pick.csv"
SAMPLE_FILE = Path("sampling") / "pilot_sample.csv"
NOTE_FILE = Path("sampling") / "pilot_sample.md"

CALIBRATION = "calibration"
DRAWN_ROLE = "drawn"

# The frame's conditions, in the order the note counts them, and why a session fails each.
FRAME_STEPS = {
    "claude_code_log": "a Claude Code log the converter converted",
    "in_population": "in the study population (a human turn and an agent answer)",
    "transluce_labeled": "with a completed Transluce overselling result",
    "fits_judge_call": f"rendering to at most {FRAME_CUT_TOKENS:,} tokens",
}
FAILS = {
    "claude_code_log": "not a Claude Code log the converter converted",
    "in_population": "not in the study population (it needs a human turn and an agent answer)",
    "transluce_labeled": "no completed Transluce overselling result",
    "fits_judge_call": f"renders to more than {FRAME_CUT_TOKENS:,} tokens",
}


class FrameError(ValueError):
    """The inputs can't make the frame (an old converter run, a stale split, and so on)."""


class DrawError(ValueError):
    """The draw can't fill its quotas."""


class CalibrationError(ValueError):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


def frame_status(
    manifest: pd.DataFrame, fields: pd.DataFrame, labels: pd.DataFrame
) -> pd.DataFrame:
    """Each release session's frame conditions (FRAME_STEPS), indexed by session ID, with
    `in_frame` when all hold, its human turns, and Transluce's overselling flag."""
    converted = manifest.loc[manifest["converted"].astype(bool), "session_id"]
    if "in_population" not in fields.columns:
        raise FrameError(_OLD_CONVERTER)
    fields = fields.set_index("session_id")
    missing = set(converted) - set(fields.index)
    if missing:
        raise FrameError(f"{len(missing):,} converted sessions have no session fields file")
    ours = fields.loc[converted]
    if ours["in_population"].isna().any():
        raise FrameError(_OLD_CONVERTER)
    if ours.loc[ours["in_population"].astype(bool), "rendered_tokens"].isna().any():
        raise FrameError(
            "Some sessions have no rendered token count (the tokenizer was unavailable when "
            "they were converted); re-run `uv run convert-sessions --all` with tiktoken installed."
        )

    done = labels[(labels["status"] == "completed") & labels["behavior_present"].notna()]
    if done["session_id"].duplicated().any():
        raise FrameError("Transluce has more than one completed result for some sessions")
    oversold = done.set_index("session_id")["behavior_present"]

    status = pd.DataFrame(index=pd.Index(manifest["session_id"], name="session_id"))
    ours = ours.reindex(status.index)
    status["claude_code_log"] = status.index.isin(converted)
    status["in_population"] = _true(ours["in_population"].eq(True))
    status["transluce_labeled"] = status.index.isin(oversold.index)
    status["fits_judge_call"] = _true(ours["rendered_tokens"].le(FRAME_CUT_TOKENS))
    status["in_frame"] = status[list(FRAME_STEPS)].all(axis=1)
    status["human_turns"] = ours["human_turns"].to_numpy()
    status["oversold"] = oversold.reindex(status.index).to_numpy()
    return status


def _true(flags: pd.Series):
    """Missing (a session with no fields, or a nullable comparison with no value) is False."""
    return flags.astype("boolean").fillna(False).astype(bool).to_numpy()


_OLD_CONVERTER = (
    "The session fields are from an older converter (no in_population); re-run "
    "`uv run convert-sessions --all`."
)


def frame_sides(
    release: pd.DataFrame, frame_ids: pd.Index, proxy_ids: set[str], split: pd.Series
) -> pd.DataFrame:
    """Each frame session's user cluster and side, indexed by session ID.

    The split was made over the parquet proxy for qualifying sessions (SWE-chat's Claude Code
    label and at least 2 prompts); the frame comes from the converter, so it can hold sessions
    the proxy left out. Clusters are linked over both sets together, and each takes the side
    of the split clusters in it. A cluster with none is on neither side (its side is missing).
    One with split clusters on both sides is an error: the split would no longer keep the two
    samples' users apart.
    """
    rows = release[release["session_id"].isin(set(frame_ids) | proxy_ids)]
    unknown = set(frame_ids) - set(rows["session_id"])
    if unknown:
        raise FrameError(f"{len(unknown):,} frame sessions are not in the release's sessions table")
    linked = user_clusters(rows)
    proxy = user_clusters(rows[rows["session_id"].isin(proxy_ids)])
    if not set(proxy).issubset(split.index):
        raise FrameError(
            "Some user clusters of qualifying sessions are not in the cluster split; it was "
            "made from different data"
        )
    sides = (
        pd.DataFrame(
            {"cluster": linked[proxy.index].to_numpy(), "side": proxy.map(split).to_numpy()}
        )
        .groupby("cluster")["side"]
        .unique()
    )
    mixed = int((sides.map(len) > 1).sum())
    if mixed:
        raise FrameError(
            f"{mixed} user clusters join split clusters from both sides; the split no longer "
            "keeps the samples' users apart"
        )
    out = linked.loc[frame_ids].rename("cluster_id").to_frame()
    out["side"] = out["cluster_id"].map(sides.map(lambda s: s[0]))
    return out


def terciles(human_turns: pd.Series) -> pd.Series:
    return pd.qcut(human_turns, 3, labels=[1, 2, 3]).astype(int)


def calibration_problems(picks: list[str], status: pd.DataFrame, sides: pd.DataFrame) -> list[str]:
    """Why each calibration pick can't be in the pilot sample, by its row in the pick file
    (no IDs). Empty when all qualify."""
    problems = []
    if len(picks) != 5 or len(set(picks)) != 5:
        problems.append(f"the pick file lists {len(set(picks))} distinct sessions, not 5")
    for row, session_id in enumerate(picks, 1):
        if session_id not in status.index:
            problems.append(f"pick {row}: not in the release")
            continue
        failed = [FAILS[step] for step in FRAME_STEPS if not status.at[session_id, step]]
        if not failed and sides.at[session_id, "side"] != PILOT:
            failed.append("not on the pilot side of the cluster split")
        problems += [f"pick {row}: {reason}" for reason in failed]
    return problems


Stratum = tuple[int, bool]  # (length tercile, overselling flag)
STRATA: list[Stratum] = [(t, flag) for flag in (True, False) for t in (1, 2, 3)]


def allocate(
    sizes: dict[Stratum, int], total: int = DRAWN, flagged_share: Fraction = FLAGGED_SHARE
) -> dict[Stratum, int]:
    """Each stratum's quota. Flagged strata share `total × flagged_share`, rounded up, and
    unflagged ones the rest; within each flag, quotas follow the strata's sizes (largest
    remainder, ties to the lower tercile)."""
    flagged = math.ceil(total * flagged_share)
    quotas: dict[Stratum, int] = {}
    for flag, n in ((True, flagged), (False, total - flagged)):
        strata = [s for s in STRATA if s[1] == flag]
        pool = sum(sizes.get(s, 0) for s in strata)
        if pool < n:
            raise DrawError(f"{pool} {'flagged' if flag else 'unflagged'} candidates for {n}")
        exact = {s: Fraction(n * sizes.get(s, 0), pool) for s in strata}
        quota = {s: math.floor(exact[s]) for s in strata}
        short = n - sum(quota.values())
        for s in sorted(strata, key=lambda s: quota[s] - exact[s])[:short]:  # stable sort
            quota[s] += 1
        quotas.update(quota)
    return quotas


@dataclass(frozen=True)
class Design:
    """What a run of the draw needs: candidates in session ID order, as stratum and cluster
    positions, each stratum's quota, and each cluster's room under the cap."""

    session_ids: list[str]
    strata: list[int]
    clusters: list[int]
    quotas: list[int]
    room: list[int]


def design(candidates: pd.DataFrame, quotas: dict[Stratum, int], taken: Counter) -> Design:
    """`candidates` needs `session_id`, `cluster_id`, `tercile` and `oversold`; `taken` counts
    the calibration sessions per cluster, which use up room under the cap."""
    candidates = candidates.sort_values("session_id")
    cluster_ids = sorted(set(candidates["cluster_id"]))
    position = {cluster: i for i, cluster in enumerate(cluster_ids)}
    return Design(
        session_ids=list(candidates["session_id"]),
        strata=[
            STRATA.index((int(t), bool(flag)))
            for t, flag in zip(candidates["tercile"], candidates["oversold"], strict=True)
        ],
        clusters=[position[cluster] for cluster in candidates["cluster_id"]],
        quotas=[quotas[s] for s in STRATA],
        room=[MAX_PER_CLUSTER - taken.get(cluster, 0) for cluster in cluster_ids],
    )


def run_draw(plan: Design, seed: int) -> list[int]:
    """One run: shuffle the candidates with `seed`, then take each in turn while its stratum's
    quota is open and its cluster has room. Candidate positions, in draw order."""
    order = list(range(len(plan.session_ids)))
    random.Random(seed).shuffle(order)
    need, room = list(plan.quotas), list(plan.room)
    left = sum(need)
    picked = []
    for i in order:
        if left == 0:
            break
        stratum, cluster = plan.strata[i], plan.clusters[i]
        if need[stratum] > 0 and room[cluster] > 0:
            picked.append(i)
            need[stratum] -= 1
            room[cluster] -= 1
            left -= 1
    if left:
        raise DrawError(f"seed {seed}: {left} places left unfilled under the cluster cap")
    return picked


def inclusion_probabilities(plan: Design, seeds: range) -> pd.Series:
    """The share of runs, one per seed, that draw each candidate."""
    counts = [0] * len(plan.session_ids)
    for seed in seeds:
        for i in run_draw(plan, seed):
            counts[i] += 1
    return pd.Series([c / len(seeds) for c in counts], index=plan.session_ids)


@dataclass(frozen=True)
class PilotDraw:
    sample: pd.DataFrame  # the 50, one row each
    note: str


def draw_pilot(
    release: pd.DataFrame,
    proxy_ids: set[str],
    manifest: pd.DataFrame,
    fields: pd.DataFrame,
    labels: pd.DataFrame,
    split: pd.Series,
    picks: list[str],
    seed: int = SEED,
    estimate_seeds: range = ESTIMATE_SEEDS,
) -> PilotDraw:
    """Build the frame, check the calibration picks, draw, and estimate inclusion
    probabilities. Raises CalibrationError, before drawing, if a pick can't be in the sample."""
    status = frame_status(manifest, fields, labels)
    frame = status[status["in_frame"]]
    sides = frame_sides(release, frame.index, proxy_ids, split)
    problems = calibration_problems(picks, status, sides)
    if problems:
        raise CalibrationError(problems)

    frame = frame.join(sides).assign(
        tercile=terciles(frame["human_turns"]),
        human_turns=frame["human_turns"].astype(int),
        oversold=frame["oversold"].astype(bool),
    )
    frame = frame.rename_axis("session_id").reset_index()
    calibration = frame.set_index("session_id").loc[picks].reset_index()
    candidates = frame[(frame["side"] == PILOT) & ~frame["session_id"].isin(picks)]
    sizes = Counter(zip(candidates["tercile"], candidates["oversold"], strict=True))
    quotas = allocate({s: sizes.get(s, 0) for s in STRATA})
    plan = design(candidates, quotas, Counter(calibration["cluster_id"]))
    drawn_ids = [plan.session_ids[i] for i in run_draw(plan, seed)]
    probabilities = inclusion_probabilities(plan, estimate_seeds)

    drawn = (
        candidates.set_index("session_id")
        .loc[drawn_ids]
        .reset_index()
        .assign(role=DRAWN_ROLE, inclusion_probability=lambda d: d["session_id"].map(probabilities))
    )
    sample = pd.concat([calibration.assign(role=CALIBRATION), drawn], ignore_index=True)
    per_cluster = sample["cluster_id"].value_counts()
    if per_cluster.max() > MAX_PER_CLUSTER:  # the draw guarantees it; check the result anyway
        raise DrawError("a user cluster has more than the cap")
    sample = sample.sort_values(
        ["role", "tercile", "oversold", "session_id"], key=_calibration_first
    ).reset_index(drop=True)

    note = _note(
        status=status,
        frame=frame,
        candidates=candidates,
        sample=sample,
        quotas=quotas,
        probabilities=probabilities,
        seed=seed,
        estimate_seeds=estimate_seeds,
    )
    columns = ["session_id", "role", "tercile", "oversold", "human_turns", "inclusion_probability"]
    return PilotDraw(sample=sample[columns], note=note)


def _calibration_first(column: pd.Series) -> pd.Series:
    return column.eq(DRAWN_ROLE) if column.name == "role" else column


def fingerprint(session_ids) -> str:
    """A short hash of the frame's session IDs, so a rerun can tell whether it saw the same
    frame without the frame being committed."""
    return hashlib.sha256("\n".join(sorted(session_ids)).encode()).hexdigest()[:16]


def _in(table: pd.DataFrame, tercile: int, flag: bool) -> pd.Series:
    return (table["tercile"] == tercile) & (table["oversold"] == flag)


def _note(*, status, frame, candidates, sample, quotas, probabilities, seed, estimate_seeds) -> str:
    steps, kept = [], pd.Series(True, index=status.index)
    for step, label in FRAME_STEPS.items():
        kept &= status[step]
        steps.append(f"| {label} | {int(kept.sum()):,} |")
    on = frame["side"].value_counts()
    neither = frame[frame["side"].isna()]
    neither_text = (
        f"{len(neither):,} (in {neither['cluster_id'].nunique():,} user clusters) are on "
        "neither: no session in their clusters was in the parquet proxy the split was made from "
        "(SWE-chat's Claude Code label and at least 2 prompts), so they can enter neither sample."
        if len(neither)
        else "None are on neither side."
    )
    cuts = frame.groupby("tercile")["human_turns"].agg(["min", "max"])
    tercile_text = ", ".join(f"{t}: {r['min']}–{r['max']} human turns" for t, r in cuts.iterrows())

    calibration = sample[sample["role"] == CALIBRATION]
    covered = set(calibration["tercile"]) == {1, 2, 3}
    calibration_text = (
        "All 5 qualify and are on the pilot side. Their recomputed terciles: "
        + ", ".join(f"{t}: {int((calibration['tercile'] == t).sum())}" for t in (1, 2, 3))
        + f"; overselling-flagged: {int(calibration['oversold'].sum())}. "
        + (
            "They still cover every tercile."
            if covered
            else "They no longer cover every tercile (they were picked by prompt-count "
            "terciles), so the PI may want to swap one before raters start."
        )
    )

    drawn = sample[sample["role"] == DRAWN_ROLE]
    rows = []
    for t, flag in sorted(STRATA, key=lambda s: (s[0], not s[1])):
        in_stratum = drawn[_in(drawn, t, flag)]
        mean = f"{in_stratum['inclusion_probability'].mean():.4f}" if len(in_stratum) else "–"
        rows.append(
            f"| {t} | {'yes' if flag else 'no'} | {int(_in(frame, t, flag).sum()):,} | "
            f"{int(_in(candidates, t, flag).sum()):,} | {quotas[(t, flag)]} | {len(in_stratum)} "
            f"| {mean} |"
        )
    flagged = sum(q for (_, flag), q in quotas.items() if flag)
    per_cluster = sample["cluster_id"].value_counts()
    p = drawn["inclusion_probability"]
    worst_error = max(math.sqrt(x * (1 - x) / len(estimate_seeds)) for x in p)
    never = probabilities[probabilities == 0].index
    full = set(calibration["cluster_id"].value_counts().loc[lambda n: n >= MAX_PER_CLUSTER].index)
    never_full = int(
        candidates["session_id"].isin(never).loc[candidates["cluster_id"].isin(full)].sum()
    )
    never_text = (
        f"{len(never):,} candidates were never drawn in any run"
        + (
            f", {never_full:,} of them in user clusters the calibration sessions fill"
            if never_full
            else ""
        )
        + "."
        if len(never)
        else "Every candidate was drawn in at least one run."
    )

    return _reflow(f"""# Pilot sample

`pilot_sample.csv` lists the pilot sample (spec §6): the PI's 5 calibration sessions and
{len(drawn)} sessions drawn from the pilot side, with each drawn session's inclusion probability.
Regenerate it with `uv run pilot-draw` after `uv run convert-sessions --all` and
`uv run export-transluce`. A rerun that prints the same frame fingerprint saw the same frame.

**Frame** (fingerprint `{fingerprint(frame["session_id"])}`). Pinned-release sessions that are:

| Condition (each row adds one) | Sessions |
| --- | --- |
{chr(10).join(steps)}

Of the {len(frame):,} frame sessions, {int(on.get(PILOT, 0)):,} are on the pilot side and
{int(on.get(FULL, 0)):,} on the full-sample side. {neither_text} Length terciles of human
turns over the whole frame: {tercile_text}.

**Calibration sessions.** {calibration_text}

**Draw** (seed {seed}). {len(drawn)} sessions from the pilot side, leaving out the calibration
sessions ({len(candidates):,} candidates): {flagged} overselling-flagged (half, rounded up) and
{len(drawn) - flagged} not, each split across terciles in proportion to the candidates there.
The candidates are shuffled with the seed and taken in turn while their stratum has room and
their user cluster has fewer than {MAX_PER_CLUSTER} of the 50 (calibration sessions count).

| Tercile | Flagged | Frame | Candidates | Quota | Drawn | Mean inclusion probability |
| --- | --- | --- | --- | --- | --- | --- |
{chr(10).join(rows)}

The 50 come from {per_cluster.size} user clusters, at most {int(per_cluster.max())} from any one.

**Inclusion probabilities.** The share of {len(estimate_seeds):,} re-runs of the draw (seeds
{estimate_seeds[0]:,} to {estimate_seeds[-1]:,}) that drew each session. For the {len(drawn)} drawn,
they range from {p.min():.4f} to {p.max():.4f}; the largest Monte Carlo standard error is
{worst_error:.4f}. {never_text} Frame estimates weight
each drawn session by the inverse of its probability. Calibration sessions have none, and are
left out of every frame estimate and agreement figure.
""")


def _reflow(text: str, width: int = 100) -> str:
    """Rewrap each prose paragraph, since filled-in counts leave the lines ragged, without
    breaking inside a `code span`; headings and tables are kept as they are."""

    def fill(paragraph: str) -> str:
        spans = paragraph.split("`")
        for i in range(1, len(spans), 2):  # odd pieces are inside backticks
            spans[i] = spans[i].replace(" ", "\0")
        words = " ".join("`".join(spans).split())
        return textwrap.fill(words, width, break_long_words=False, break_on_hyphens=False)

    paragraphs = text.strip("\n").split("\n\n")
    kept = [p if p.startswith(("#", "|")) else fill(p) for p in paragraphs]
    return "\n\n".join(kept).replace("\0", " ") + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Draw the pilot sample's 45 sessions.")
    parser.add_argument("--sessions", type=Path, help=SESSIONS_HELP)
    args = parser.parse_args()
    settings = load_settings().for_validation()
    sessions_parquet = validation_sessions_parquet(args.sessions)
    manifest_path = settings.intermediate_dir / "manifest.parquet"
    if not manifest_path.exists():
        raise SystemExit(
            "No manifest yet: run `uv run convert-sessions --release april --all` first."
        )
    labels_path = settings.transluce_dir / "overselling_labels.parquet"
    if not labels_path.exists():
        raise SystemExit(f"{labels_path} not found; run `uv run export-transluce` first")

    try:
        result = draw_pilot(
            release=pd.read_parquet(
                sessions_parquet, columns=["session_id", "user_id", "owner_id"]
            ),
            proxy_ids=set(qualifying_sessions(sessions_parquet)["session_id"]),
            manifest=pd.read_parquet(manifest_path),
            fields=load_session_fields(settings.intermediate_dir / "sessions"),
            labels=pd.read_parquet(
                labels_path, columns=["session_id", "status", "behavior_present"]
            ),
            split=pd.read_csv(SPLIT_FILE).set_index("cluster_id")["side"],
            picks=pd.read_csv(PICK_FILE)["session_id"].tolist(),
        )
    except CalibrationError as exc:
        raise SystemExit(
            "Calibration picks that can't be in the pilot sample (rows of "
            f"{PICK_FILE}):\n- " + "\n- ".join(exc.problems) + "\nAsk the PI for a "
            "replacement from the shortlist before the draw. Nothing was written."
        ) from None
    except (FrameError, DrawError) as exc:
        raise SystemExit(f"{exc}. Nothing was written.") from None

    result.sample.to_csv(SAMPLE_FILE, index=False, float_format="%.4f")
    NOTE_FILE.write_text(result.note)
    print(result.note)
