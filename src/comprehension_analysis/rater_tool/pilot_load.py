"""Load the pilot into the rater tool (#74): check that every session in the rating queue opens
as raters and judges will see it, then pack the files a hosted copy of the tool reads.

A session passes when:

- it was converted by the current converter: its messages have `is_human_action` (#92), and
  no local slash command is still a human turn (#98);
- its message references are the judge collection's: `--docent` uploads each transcript in
  the order it first appears, the main one first, one message per row in position order, so
  the rater tool's `transcript:position` is Docent's `T<i>B<position>` only if every
  transcript's positions run 0, 1, 2, … with no gaps. The check builds the Docent run the way
  `--docent` does and compares it message by message;
- the tool can work out its units and its mechanical delivery proposal;
- finishing its pass 1 fits in one DSQL transaction (at most 3,000 rows): it writes up to
  three rows per pass-1 question (the label, its history, the gold value), so a session may
  have at most `MAX_UNITS` of them. Pass 2 has no such limit: what finishing it writes goes
  in transactions of a bounded size (label_routes.py).

The pack is one folder: the sessions' message files under `intermediate/messages/` and their
part of the Transluce export under `transluce/`, laid out as the tool reads them. Problems are
reported by queue row, not session ID, so the output can be shared.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from comprehension_analysis.claude_code import MAIN_TRANSCRIPT, mark_local_commands
from comprehension_analysis.config import load_settings
from comprehension_analysis.rater_tool.rating_queue import QUEUE_FILE
from comprehension_analysis.rater_tool.units import ref, session_units
from comprehension_analysis.transluce_findings import KEYS_DIR, LABELS_FILE, REASONING_FILE

PACK_MANIFEST = "pack.json"
MAX_UNITS = 900  # pass-1 questions a session may have: 3 rows each, under DSQL's 3,000
CURRENT_COLUMNS = ("is_human_turn", "is_human_action")
DOCENT_ROLES = {"assistant": "assistant", "tool": "tool", "user": "user"}


@dataclass(frozen=True)
class Checked:
    rows: int  # queue rows checked
    problems: list[str]  # "row N: what's wrong", in queue order


def before_local_commands(rows: pd.DataFrame) -> bool:
    """Whether the session was converted before local commands stopped being human turns
    (#98): a slash command that nothing expanded is still one."""
    for _, group in rows.groupby("transcript", sort=False):
        ordered = [
            {
                "kind": row.kind,
                "text": row.text if isinstance(row.text, str) else "",
                "is_human_turn": bool(row.is_human_turn),
            }
            for row in group.sort_values("position").itertuples()
        ]
        kinds = [row["kind"] for row in ordered]
        mark_local_commands(ordered)
        if kinds != [row["kind"] for row in ordered]:
            return True
    return False


def session_problems(session_id: str, rows: pd.DataFrame) -> list[str]:
    """What keeps a converted session from opening in the tool with the judge's references."""
    missing = [column for column in CURRENT_COLUMNS if column not in rows.columns]
    if missing:
        return ["converted by an older converter (no human actions): convert it again"]
    if before_local_commands(rows):
        return ["converted before local commands stopped being human turns: convert it again"]
    problems = []
    names = list(dict.fromkeys(rows["transcript"]))
    if not names or names[0] != MAIN_TRANSCRIPT:
        problems.append("the main transcript isn't the first one")
    for name in names:
        positions = sorted(rows.loc[rows["transcript"] == name, "position"].astype(int))
        if positions != list(range(len(positions))):
            problems.append(f"transcript {name}'s positions skip or repeat")
    if problems:
        return problems
    from comprehension_analysis.docent_runs import agent_run, block_refs  # imports Docent

    run = agent_run(session_id, rows, revision="check")
    blocks = block_refs(rows)
    for index, (name, transcript) in enumerate(zip(names, run.transcripts, strict=True)):
        ordered = rows[rows["transcript"] == name].sort_values("position")
        if transcript.name != name or len(transcript.messages) != len(ordered):
            problems.append(f"transcript {name} isn't Docent transcript {index}")
            continue
        for row, message in zip(ordered.itertuples(), transcript.messages, strict=True):
            if DOCENT_ROLES.get(row.role) != message.role:
                problems.append(f"{ref(name, row.position)} is a {message.role} message in Docent")
            if blocks[ref(name, row.position)] != f"T{index}B{row.position}":
                problems.append(f"{ref(name, row.position)} has the wrong Docent reference")
    try:
        units = session_units(rows)
    except Exception as error:  # the page would fail the same way
        problems.append(f"the tool can't work out its units: {type(error).__name__}: {error}")
        return problems
    questions = len(units.agent_messages) + len(units.move_on_candidates)
    if questions > MAX_UNITS:
        problems.append(
            f"{questions} pass-1 questions, more than {MAX_UNITS}: finishing pass 1 wouldn't "
            "fit in one database transaction"
        )
    return problems


def check_queue(queue: pd.DataFrame, messages_dir: Path) -> Checked:
    problems = []
    for number, session_id in enumerate(queue["session_id"], start=1):
        path = messages_dir / f"{session_id}.parquet"
        if not path.exists():
            problems.append(f"row {number}: not converted")
            continue
        problems += [
            f"row {number}: {problem}"
            for problem in session_problems(session_id, pd.read_parquet(path))
        ]
    return Checked(rows=len(queue), problems=problems)


def pack(queue: pd.DataFrame, intermediate_dir: Path, transluce_dir: Path, out: Path) -> dict:
    """Copy what the tool reads for the queue's sessions into `out`, replacing an earlier pack,
    and write a manifest of the files with their SHA-256. Returns the manifest."""
    sessions = list(queue["session_id"])
    if out.exists():
        shutil.rmtree(out)
    messages = out / "intermediate" / "messages"
    messages.mkdir(parents=True)
    for session_id in sessions:
        name = f"{session_id}.parquet"
        shutil.copy2(intermediate_dir / "messages" / name, messages / name)
    if (transluce_dir / LABELS_FILE).exists():
        _pack_transluce(set(sessions), transluce_dir, out / "transluce")
    files = {
        str(path.relative_to(out)): _sha256(path)
        for path in sorted(out.rglob("*"))
        if path.is_file()
    }
    manifest = {"sessions": len(sessions), "files": files}
    (out / PACK_MANIFEST).write_text(json.dumps(manifest, indent=1) + "\n")
    return manifest


def verify_pack(directory: Path) -> list[str]:
    """Files in a pack that are missing or differ from its manifest."""
    manifest_path = directory / PACK_MANIFEST
    if not manifest_path.exists():
        return [f"no {PACK_MANIFEST}"]
    files = json.loads(manifest_path.read_text())["files"]
    return [
        name
        for name, digest in files.items()
        if not (directory / name).exists() or _sha256(directory / name) != digest
    ]


def _pack_transluce(sessions: set[str], source: Path, out: Path) -> None:
    (out / KEYS_DIR).mkdir(parents=True)
    labels = pd.read_parquet(source / LABELS_FILE)
    labels = labels[labels["session_id"].isin(sessions)]
    labels.to_parquet(out / LABELS_FILE, index=False)
    results = set(labels["result_id"].dropna())
    reasoning = source / REASONING_FILE
    if reasoning.exists():
        with reasoning.open() as lines, (out / REASONING_FILE).open("w") as kept:
            for line in lines:
                if line.strip() and json.loads(line).get("result_id") in results:
                    kept.write(line)
    for run_id in labels["agent_run_id"].dropna():
        keys = source / KEYS_DIR / f"{run_id}.json"
        if keys.exists():
            shutil.copy2(keys, out / KEYS_DIR / keys.name)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as data:
        for chunk in iter(lambda: data.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Check the rating queue's sessions and pack them for the hosted rater tool."
    )
    parser.add_argument("--queue", type=Path, default=QUEUE_FILE, help="the rating queue CSV")
    parser.add_argument(
        "--out", type=Path, help="the pack folder (default: $CA_DATA_DIR/pilot-pack/)"
    )
    args = parser.parse_args()
    settings = load_settings()
    if not args.queue.exists():
        raise SystemExit(f"No rating queue at {args.queue}: run `uv run seed-queue` first.")
    queue = pd.read_csv(args.queue, dtype={"session_id": str})
    checked = check_queue(queue, settings.intermediate_dir / "messages")
    if checked.problems:
        raise SystemExit(
            f"{len(checked.problems)} problems in {args.queue} (by row, not counting the "
            "header):\n- " + "\n- ".join(checked.problems) + "\nNothing was packed."
        )
    out = args.out or settings.data_dir / "pilot-pack"
    manifest = pack(queue, settings.intermediate_dir, settings.transluce_dir, out)
    print(
        f"All {checked.rows} sessions open with the judge collection's references. Packed "
        f"{len(manifest['files'])} files into {out}."
    )


if __name__ == "__main__":
    main()
