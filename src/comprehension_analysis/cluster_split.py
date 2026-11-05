"""User clusters and the size-paired cluster split (spec §6 and §10, Sampling design).

A user cluster is a group of sessions linked by a shared user ID or repository owner ID;
sessions with no user ID join their owner's cluster. Before any sample is drawn, clusters are
sorted by size, neighbors are paired, and one of each pair goes to the pilot side and the other
to the full-sample side.

Clusters are identified by a hash, never by a raw user or owner ID.
"""

from __future__ import annotations

import argparse
import hashlib
import random
from pathlib import Path

import pandas as pd

from comprehension_analysis.config import SWE_CHAT_REPO_ID, SWE_CHAT_REVISION, load_settings
from comprehension_analysis.swe_chat import CLAUDE_CODE_LABEL, fetch_sessions_parquet

PILOT = "pilot"
FULL = "full"


def user_clusters(sessions: pd.DataFrame) -> pd.Series:
    """Each session's cluster ID, indexed by `session_id`.

    `sessions` needs `session_id`, `user_id` (may be missing) and `owner_id`. A cluster's ID is
    the truncated SHA-256 of its smallest owner ID, so it never shows a raw ID.
    """
    parent: dict[str, str] = {}

    def root(key: str) -> str:
        parent.setdefault(key, key)
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    def link(a: str, b: str) -> None:
        parent[root(a)] = root(b)

    for user, owner in zip(sessions["user_id"], sessions["owner_id"], strict=True):
        root(f"owner:{owner}")
        if pd.notna(user):
            link(f"user:{user}", f"owner:{owner}")

    owners_by_root: dict[str, list[str]] = {}
    for owner in sessions["owner_id"].unique():
        owners_by_root.setdefault(root(f"owner:{owner}"), []).append(owner)
    cluster_id = {r: _hash(min(owners)) for r, owners in owners_by_root.items()}

    return pd.Series(
        [cluster_id[root(f"owner:{owner}")] for owner in sessions["owner_id"]],
        index=sessions["session_id"],
        name="cluster_id",
    )


def _hash(owner_id: str) -> str:
    return hashlib.sha256(owner_id.encode()).hexdigest()[:16]


def split_clusters(sizes: pd.Series, seed: int) -> pd.Series:
    """Each cluster's side, PILOT or FULL, indexed like `sizes` (cluster ID to session count).

    Clusters are sorted largest first, ties broken by cluster ID, and paired with their
    neighbor; a coin flip from `seed` sends one of each pair to each side. With an odd number
    of clusters, the last (smallest) one goes to the pilot side.
    """
    order = sorted(sizes.index, key=lambda cluster: (-sizes[cluster], cluster))
    rng = random.Random(seed)
    sides: dict[str, str] = {}
    for i in range(0, len(order) - 1, 2):
        first, second = order[i], order[i + 1]
        if rng.random() < 0.5:
            sides[first], sides[second] = PILOT, FULL
        else:
            sides[first], sides[second] = FULL, PILOT
    if len(order) % 2:
        sides[order[-1]] = PILOT
    return pd.Series(sides, name="side").reindex(sizes.index)


# Fixed so the split is reproducible; changing it changes which users the pilot sees.
SEED = 20261019
SPLIT_FILE = Path("sampling") / "cluster_split.csv"
QUALIFYING_MIN_PROMPTS = 2  # before the converter's human-turn rule (spec §10, Validation scope)


def qualifying_sessions(sessions_parquet: Path) -> pd.DataFrame:
    """Claude Code sessions (SWE-chat's label) with at least two prompts."""
    columns = ["session_id", "user_id", "owner_id", "agent", "prompt_count"]
    sessions = pd.read_parquet(sessions_parquet, columns=columns)
    keep = (sessions["agent"] == CLAUDE_CODE_LABEL) & (
        sessions["prompt_count"] >= QUALIFYING_MIN_PROMPTS
    )
    return sessions[keep]


def report(sizes: pd.Series, sides: pd.Series) -> str:
    """Counts per side and where the four largest clusters fell. No IDs."""
    total = int(sizes.sum())
    lines = ["| Side | Clusters | Qualifying sessions |", "| --- | --- | --- |"]
    for side in (PILOT, FULL):
        on_side = sides[sides == side].index
        n = int(sizes[on_side].sum())
        lines.append(f"| {side} | {len(on_side)} | {n:,} ({100 * n / total:.1f}%) |")
    lines += ["", "| Largest clusters | Share of sessions | Side |", "| --- | --- | --- |"]
    largest = sorted(sizes.index, key=lambda cluster: (-sizes[cluster], cluster))[:4]
    for rank, cluster in enumerate(largest, 1):
        lines.append(f"| {rank} | {100 * sizes[cluster] / total:.1f}% | {sides[cluster]} |")
    return "\n".join(lines)


SESSIONS_HELP = (
    "a local copy of the pinned release's sessions.parquet (default: download it); "
    "the caller vouches that it is the pinned file"
)


def pinned_sessions_parquet(local: Path | None, purpose: str) -> Path:
    """The pinned release's sessions.parquet: `local` if given, else downloaded. Refuses to
    download from another configured release, since `purpose` must use the pinned one."""
    if local:
        return local
    settings = load_settings()
    if not settings.is_pinned_release:
        raise SystemExit(
            f"Refusing to {purpose} from {settings.swe_chat_repo_id} @ "
            f"{settings.swe_chat_revision[:8]}: it must come from the pinned release "
            f"({SWE_CHAT_REPO_ID} @ {SWE_CHAT_REVISION[:8]}). Unset SWE_CHAT_REPO_ID and "
            "SWE_CHAT_REVISION, or pass --sessions with a copy of the pinned file."
        )
    return fetch_sessions_parquet(settings)


def main() -> None:
    parser = argparse.ArgumentParser(description="Split user clusters into pilot and full sides.")
    parser.add_argument("--sessions", type=Path, help=SESSIONS_HELP)
    args = parser.parse_args()
    sessions_parquet = pinned_sessions_parquet(args.sessions, "rebuild the split")

    sessions = qualifying_sessions(sessions_parquet)
    sizes = user_clusters(sessions).value_counts()
    sides = split_clusters(sizes, SEED)

    SPLIT_FILE.parent.mkdir(exist_ok=True)
    split = sides.rename_axis("cluster_id").reset_index().sort_values("cluster_id")
    split.to_csv(SPLIT_FILE, index=False)
    print(f"Wrote {len(split)} clusters to {SPLIT_FILE} (seed {SEED})\n")
    print(report(sizes, sides))
