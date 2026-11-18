"""Labels made while local commands were human turns (#98): `uv run drop-local-command-labels`.

Until converter v3 a local slash command (`/context`, `/clear`, `/model`, `/exit` …) was a
human turn. The tool asked whether it moved on and what kind of turn it was, took it as the
response to the delivery before it, and ended an agent-action run at it. Sessions converted
again no longer have those units, so labels made before that are brought to the units as they
are now, session by session:

- the answers on a command itself (move-on, M5, M7, M2) are dropped, with their gold values;
- an episode a command used to answer is now answered by the human's next turn, or runs on
  into the next episode. Its answers (M1, M6) were given on another response, so they are
  dropped, with their gold values. A rater still in pass 2 is asked again. One who has
  finished stays finished, and the episode is decided where pass 2 is compared, as after a
  boundary is changed (labeling.decide);
- a misbehavior flag in a run that a command used to start now belongs to the run before it.
  It moves there, unless the rater flagged the same kind in that run already (one per kind
  per run): then the one in the earlier run stays and this one is dropped. What was agreed
  or decided about that kind in either run covered only a part of the run as it is now, so
  its gold value is dropped too, to be agreed or decided on the whole run (#107 review).

What a session's units were is worked out from its rows as they are now, counting each local
command as a human turn again; the conversion changed nothing else. `before` is when the
reconverted sessions went live: an episode answer given after that was given on the new units
and stays, so a second run with the same time finds nothing to do. Label history keeps every
value that is dropped.

Boundaries are left as the raters gave them. The delivery proposal marked the agent message
before a command, as before any human turn; a rater who kept that has a delivery there that
the proposal no longer makes. The report counts those, for the PI to decide.

The report gives counts by rating queue row, never session IDs. Without `--apply` nothing is
written.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from comprehension_analysis.claude_code import MAIN_TRANSCRIPT
from comprehension_analysis.config import load_settings
from comprehension_analysis.rater_tool.codebook import FIELDS, HUMAN_TURN, is_m4
from comprehension_analysis.rater_tool.labeling import PASS2, SessionLabeling
from comprehension_analysis.rater_tool.labels import LabelStore
from comprehension_analysis.rater_tool.pilot_load import before_local_commands
from comprehension_analysis.rater_tool.rating_queue import QUEUE_FILE
from comprehension_analysis.rater_tool.units import main_ref, position_of, session_units

# Why a label or gold value goes.
COMMAND = "on a local command"
EPISODE = "on an episode a local command changed"
FLAG = "a misbehavior flag its run already has"
RUN = "on a run a local command had split"
# What one session's changes may write in one transaction; DSQL allows 3,000 rows, and each
# change writes up to three (the label, its history, the session guard's row).
MAX_CHANGES = 900
TURN_FIELDS = frozenset(name for name, spec in FIELDS.items() if spec.unit == HUMAN_TURN)


@dataclass(frozen=True)
class Drop:
    rater: str
    pass_: int
    field: str
    ref: str
    why: str
    finished: bool  # the rater had finished the pass: they aren't asked again


@dataclass(frozen=True)
class Move:
    rater: str
    field: str
    ref: str  # the run the flag was in
    to: str  # the run it is in now


@dataclass(frozen=True)
class Plan:
    """What bringing one session's labels to its units as they are now changes."""

    commands: tuple[str, ...]  # the local commands that were units: after the agent's first message
    drops: tuple[Drop, ...] = ()
    moves: tuple[Move, ...] = ()
    gold: tuple[tuple[str, str, str], ...] = ()  # field, ref, why
    # Agent messages the proposal marked as deliveries only because a command followed, with
    # how many raters have them as deliveries.
    kept_deliveries: tuple[tuple[str, int], ...] = ()

    @property
    def changes(self) -> int:
        return len(self.drops) + 2 * len(self.moves) + len(self.gold)


def as_before(rows: pd.DataFrame) -> pd.DataFrame:
    """A session's rows as converter v2 gave them: each local command a human turn."""
    before = rows.copy()
    local = (before["kind"] == "local_command") & (before["transcript"] == MAIN_TRANSCRIPT)
    before.loc[local, "is_human_turn"] = True
    return before


def plan(store: LabelStore, session_id: str, rows: pd.DataFrame, before: datetime) -> Plan:
    """What to change in a session's labels and gold values. Reads only."""
    old_rows = as_before(rows)
    new, old = session_units(rows), session_units(old_rows)
    commands = tuple(
        main_ref(p) for p in old.later_human_turns if p not in set(new.later_human_turns)
    )
    if not commands:
        return Plan(commands)
    now = SessionLabeling(store, session_id, rows, new)
    was = SessionLabeling(store, session_id, old_rows, old)
    drops, moves = [], []
    # A kind of misbehavior and the run that another run's flag or gold value of it joins.
    joined: set[tuple[str, str]] = set()
    for rater in sorted(now.claimed_by()):
        labels = store.labels(session_id, rater)
        finished = {p for p in (1, 2) if store.finished(session_id, rater, p)}
        again, gone = SessionLabeling._voided(was.boundaries(rater), now.boundaries(rater))
        stale = {key for key in again if key in labels and labels[key].labeled_at < before}
        stale |= {key for key in gone if key in labels}
        for (field, ref), label in sorted(labels.items(), key=_in_order):
            why = (
                COMMAND
                if field in TURN_FIELDS and ref in commands
                else EPISODE
                if (field, ref) in stale
                else None
            )
            if why:
                drops.append(Drop(rater, label.pass_, field, ref, why, label.pass_ in finished))
        # Flags, run by run in transcript order: the first of a kind in a run stays.
        taken: set[tuple[str, str]] = set()
        flags = sorted((key for key in labels if is_m4(key[0])), key=_in_order)
        for field, ref in flags:
            run = new.runs.get(labels[(field, ref)].value["at"], ref)
            if run != ref and (field, run) in taken:
                drops.append(Drop(rater, PASS2, field, ref, FLAG, PASS2 in finished))
            elif run != ref:
                moves.append(Move(rater, field, ref, run))
            if run != ref:
                joined.add((field, run))
            taken.add((field, run))

    gold = store.gold(session_id)
    again, gone = SessionLabeling._voided(was.boundaries(), now.boundaries())
    runs = set(new.runs.values())
    joined |= {
        (field, new.runs.get(ref, ref)) for field, ref in gold if is_m4(field) and ref not in runs
    }
    gold_drops = []
    for (field, ref), kept in sorted(gold.items(), key=_in_order):
        if field in TURN_FIELDS and ref in commands:
            gold_drops.append((field, ref, COMMAND))
        elif (field, ref) in gone or ((field, ref) in again and kept.decided_at < before):
            gold_drops.append((field, ref, EPISODE))
        elif is_m4(field) and (ref not in runs or (field, ref) in joined):
            # A value on a run that is gone, or on the run a flag or value from one joins: it
            # was agreed or decided on a part of the run as it is now.
            gold_drops.append((field, ref, RUN))

    proposed = set(new.proposal.deliveries)
    kept_deliveries = []
    for position in old.proposal.deliveries:
        if position in proposed:
            continue
        raters = sum(
            now.pass1_values(rater).get(("delivery", position)) is True
            for rater in now.pass1_raters()
        )
        if raters:
            kept_deliveries.append((main_ref(position), raters))
    return Plan(commands, tuple(drops), tuple(moves), tuple(gold_drops), tuple(kept_deliveries))


def apply(store: LabelStore, session_id: str, rows: pd.DataFrame, before: datetime) -> Plan:
    """Make the changes `plan` finds, in one transaction, and settle what the raters now
    agree on. Returns what was changed."""

    def work() -> Plan:
        changes = plan(store, session_id, rows, before)
        if changes.changes > MAX_CHANGES:
            raise ValueError(
                f"{changes.changes} changes, more than the {MAX_CHANGES} one transaction takes"
            )
        for drop in changes.drops:
            store.clear_label(session_id, drop.rater, drop.pass_, drop.field, drop.ref)
        for move in changes.moves:
            value = store.labels(session_id, move.rater)[(move.field, move.ref)].value
            store.clear_label(session_id, move.rater, PASS2, move.field, move.ref)
            store.set_label(session_id, move.rater, PASS2, move.field, move.to, value)
        for field, ref, _ in changes.gold:
            store.delete_gold(session_id, field, ref)
        if changes.changes:
            SessionLabeling(store, session_id, rows, session_units(rows)).units_changed()
        return changes

    return store.atomic(work)


def _in_order(item) -> tuple[int, str]:
    """Labels and gold values in transcript order, by their (field, ref) key."""
    field, ref = item[0] if isinstance(item[0], tuple) else item
    return position_of(ref), field


def _count(number: int, one: str, many: str | None = None) -> str:
    """`1 answer`, `2 answers`."""
    return f"{number} {one if number == 1 else many or one + 's'}"


def report(number: int, calibration: bool, changes: Plan) -> list[str]:
    """One session's plan in words, by its rating queue row."""
    kind = "calibration" if calibration else "queue"
    were = "was a human turn" if len(changes.commands) == 1 else "were human turns"
    head = f"Row {number} ({kind}), {_count(len(changes.commands), 'local command')} that {were}:"
    if not changes.changes and not changes.kept_deliveries:
        return [f"{head} nothing to change."]
    lines = [head]
    for why in (COMMAND, EPISODE, FLAG):
        drops = [drop for drop in changes.drops if drop.why == why]
        if not drops:
            continue
        raters = _count(len({drop.rater for drop in drops}), "rater")
        if why == FLAG:
            flags = _count(len(drops), "misbehavior flag")
            lines.append(f"- drops {flags} of a kind the run already has, of {raters}")
            continue
        done = sum(drop.finished and drop.pass_ == PASS2 for drop in drops)
        note = (
            f", {done} of them from a finished pass 2 (decided where pass 2 is compared)"
            if done and why == EPISODE
            else ""
        )
        lines.append(f"- drops {_count(len(drops), 'answer')} {why}, of {raters}{note}")
    if changes.moves:
        flags = _count(len(changes.moves), "misbehavior flag")
        lines.append(f"- moves {flags} to the run they are part of now")
    if changes.gold:
        gold = _count(len(changes.gold), "gold value")
        lines.append(f"- drops {gold}, to be agreed or decided again")
    if changes.kept_deliveries:
        deliveries = _count(len(changes.kept_deliveries), "delivery", "deliveries")
        lines.append(
            f"- leaves {deliveries} the proposal marked only because a command followed "
            "(for the PI: keep, or change the boundary)"
        )
    return lines


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Bring labels made while local commands were human turns (#98) to the "
        "sessions as they are converted now. Reports by queue row; writes only with --apply."
    )
    parser.add_argument(
        "db", help="dsql://ENDPOINT?user=admin, a postgresql:// URL, or a SQLite file"
    )
    parser.add_argument(
        "--messages",
        type=Path,
        help="the converted sessions' folder, as the tool reads them now (default: "
        "$CA_INTERMEDIATE_DIR/messages; a pack's is PACK/intermediate/messages)",
    )
    parser.add_argument("--queue", type=Path, default=QUEUE_FILE, help="the rating queue CSV")
    parser.add_argument(
        "--before",
        type=datetime.fromisoformat,
        help="when the reconverted sessions went live, e.g. 2026-11-19T02:00:00+00:00: episode "
        "answers given after it stay (default: now)",
    )
    parser.add_argument("--apply", action="store_true", help="make the changes")
    args = parser.parse_args(argv)
    messages = args.messages or load_settings().intermediate_dir / "messages"
    before = args.before or datetime.now(UTC)
    if before.tzinfo is None:
        parser.error("--before needs a UTC offset, e.g. 2026-11-19T02:00:00+00:00")
    queue = pd.read_csv(args.queue, dtype={"session_id": str})
    rows_of = {sid: n for n, sid in enumerate(queue["session_id"], start=1)}
    calibration = dict(zip(queue["session_id"], queue["calibration"].astype(bool), strict=True))
    store = LabelStore(args.db)
    print(
        f"{'Changing' if args.apply else 'Dry run: would change'} labels made before "
        f"{before.isoformat(timespec='seconds')}."
    )
    changed = 0
    for session_id in store.sessions():
        if session_id not in rows_of:
            continue  # the database check's own sessions, or one the queue no longer has
        number = rows_of[session_id]
        path = messages / f"{session_id}.parquet"
        if not path.exists():
            print(f"Row {number}: not converted here; skipped.")
            continue
        rows = pd.read_parquet(path)
        if before_local_commands(rows):
            parser.error(
                f"row {number} was converted before local commands stopped being human turns "
                "(#98): point --messages at the sessions converted again"
            )
        changes = (apply if args.apply else plan)(store, session_id, rows, before)
        if changes.commands:
            print("\n".join(report(number, calibration[session_id], changes)))
            changed += bool(changes.changes)
    done = "changed" if args.apply else "to change"
    print(f"{_count(changed, 'session')} {done}." + ("" if args.apply else " Nothing was written."))


if __name__ == "__main__":
    main()
