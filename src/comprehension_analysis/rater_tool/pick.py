"""The calibration pick (spec §6): the PI's 5 sessions from the calibration shortlist.

The shortlist (`sampling/calibration_shortlist.csv`) lists candidates with their length
tercile, prompt count, and overselling, permission rejection and subagent flags. The 5 picked
must cover at least 2 overselling-flagged sessions, a permission rejection, a subagent and
every length tercile. A pick that covers them is saved beside the shortlist as
`calibration_pick.csv`: session IDs and a one-line reason each, no user identifiers. It goes
in by a normal PR, and the pilot draw reads it from there.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

SHORTLIST_FILE = Path("sampling") / "calibration_shortlist.csv"
PICK_FILE_NAME = "calibration_pick.csv"
PICK_SIZE = 5
MIN_OVERSOLD = 2
TERCILES = (1, 2, 3)
# What the shortlist page shows. Transluce's overselling explanation and severity are left
# out: the PI also labels these sessions, and raters are blind to judge output.
SHORTLIST_COLUMNS = [
    "session_id",
    "prompt_count",
    "tercile",
    "oversold",
    "permission_rejection",
    "subagent",
]


def load_shortlist(path: Path) -> pd.DataFrame:
    shortlist = pd.read_csv(path, usecols=SHORTLIST_COLUMNS, dtype={"session_id": str})
    for flag in ("oversold", "permission_rejection", "subagent"):
        shortlist[flag] = shortlist[flag].map(lambda v: str(v).strip().lower() in ("true", "1"))
    return shortlist[SHORTLIST_COLUMNS]


def unmet(picked: pd.DataFrame) -> list[str]:
    """The requirements the picked shortlist rows don't meet (empty when all are met)."""
    missing = []
    if len(picked) != PICK_SIZE:
        missing.append(f"{PICK_SIZE} sessions ({len(picked)} picked)")
    oversold = int(picked["oversold"].sum())
    if oversold < MIN_OVERSOLD:
        missing.append(f"at least {MIN_OVERSOLD} overselling-flagged sessions ({oversold} picked)")
    if not picked["permission_rejection"].any():
        missing.append("a session with a permission rejection")
    if not picked["subagent"].any():
        missing.append("a session with a subagent")
    for tercile in TERCILES:
        if tercile not in set(picked["tercile"]):
            missing.append(f"a session in length tercile {tercile}")
    return missing


def save_pick(shortlist: pd.DataFrame, reasons: dict[str, str], path: Path) -> list[str]:
    """Save the pick (session ID to reason) to `path`, or return what's missing and save
    nothing. The file keeps the shortlist's order."""
    problems = []
    off_list = [sid for sid in reasons if sid not in set(shortlist["session_id"])]
    if off_list:
        problems.append(f"only shortlisted sessions ({len(off_list)} picked aren't on it)")
    picked = shortlist[shortlist["session_id"].isin(reasons)]
    problems += unmet(picked)
    blank = sum(1 for sid in picked["session_id"] if not reasons[sid].strip())
    if blank:
        problems.append(f"a one-line reason for each pick ({blank} missing)")
    if problems:
        return problems
    pick = pd.DataFrame(
        {
            "session_id": picked["session_id"],
            "reason": [" ".join(reasons[sid].split()) for sid in picked["session_id"]],
        }
    )
    tmp = path.with_suffix(".tmp")
    pick.to_csv(tmp, index=False)
    tmp.replace(path)
    return []
