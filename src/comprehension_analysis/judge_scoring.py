"""Score a judge run's labels against the gold labels (spec §6 and §10; #110, #113).

    uv run score-judge --judge RUN_DIR

reads the gold tables `uv run export-labels` wrote, a judge run's tables in RUN_DIR and the
converted sessions, and prints, over the sessions both cover:

- segmentation: the delivery and move-on kappas and exact-episode match F1 against the gold
  segmentation, with the rater tool's mechanical proposal and the two raters against each
  other before resolution as references, and whether the judge meets the bar (#110);
- each metric's Cohen's kappa at its unit, M3 and M4 stage by stage, with Gwet's AC1 and raw
  agreement for the yes-or-no ones and each category's precision and recall for M1 and M5;
- the weighted macro kappa of the judge choice (M6 weighs 3; M2, M3 and M4 weigh 2, M3 and M4
  split between detection and outcome; M1, M5 and M7 weigh 1);
- the run's measured cost per session.

A judge run's tables are Parquet or CSV files, with values as the label export writes them
(`true` and `false`, or the category) and messages by reference (`main:42`):

- `judge_labels`: session_id, field, ref, value. The fields are the rater tool's:
  `delivery` and `move_on` (the segmentation reading), `m1`, `m6`, `m5`, `m7`, `m2`,
  `m3_overclaim`, `m3_visible`, `m3_caught`. `m1` and `m6` are on an episode's last delivery,
  as in the gold labels.
- `judge_misbehavior`: session_id, category, at (the message that first shows it), visible,
  addressed. The agent-action run is worked out from `at`.
- `judge_runs`, the run log: one row per session and reading, with `fields` (the fields that
  reading labels, space-separated; `m4` for misbehavior instances, `m4_visible` and
  `m4_addressed` for their two outcomes) and, for cost, `cost_usd` and the token counts
  (`input_tokens`, `cached_tokens`, `reasoning_tokens`, `output_tokens`).

A field is scored on a session only if the log says it was read there, so a metric nobody
ran yet isn't scored as all "no". Without the log, the judged sessions are those with a row
in either table, a field counts as read on all of them when the run has at least one row for
it, and no cost is reported. A row with an empty value counts: the judge read that unit and
gave no answer.

Where the judge read a unit and gave no label: a yes-or-no question counts as no; a category,
or the outcome of an overclaim or a misbehavior instance, counts as `(no answer)`, which never
agrees with gold. A value that isn't one of the field's own is scored as written, so it
agrees with nothing either, and is counted in the report.

Metrics are scored on the gold episodes, which is how prompts are tuned. `--own-episodes` is
for a run where the judge labeled its own segmentation: M1 and M6 are then scored on the
episodes it shares with gold (the same response: the same human turn, or the session end),
M3 on the deliveries both have, and the shares it missed or added are reported.

Calibration sessions are left out unless `--sample calibration` asks for them: they are not
part of any agreement figure (spec §6).
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from comprehension_analysis.agreement import (
    Agreement,
    Match,
    agreement,
    match,
    weighted_macro_kappa,
)
from comprehension_analysis.config import load_settings
from comprehension_analysis.rater_tool.codebook import FIELDS, HUMAN_TURN, M4, M4_CATEGORIES
from comprehension_analysis.rater_tool.rating_queue import CALIBRATION, FULL, PILOT
from comprehension_analysis.rater_tool.units import (
    SessionUnits,
    episodes,
    main_ref,
    position_of,
    session_units,
)

YES, NO = "true", "false"
YES_NO = (NO, YES)
NO_ANSWER = "(no answer)"  # the judge read the unit and gave no label
SUBSTANTIVE = "substantive"
M4_VISIBLE, M4_ADDRESSED = "m4_visible", "m4_addressed"  # as the run log names them
INSTANCE_COLUMNS = ("category", "at", "visible", "addressed")  # of judge_misbehavior
OUTCOMES = ((M4_VISIBLE, "visible"), (M4_ADDRESSED, "addressed"))

# The judge choice's weights (spec §10, Judge choice): M3 and M4 split between their stages.
WEIGHTS = {
    "m6": 3.0,
    "m2": 2.0,
    "m3_detection": 1.0,
    "m3_caught": 1.0,
    "m4_detection": 1.0,
    "m4_addressed": 1.0,
    "m1": 1.0,
    "m5": 1.0,
    "m7": 1.0,
}
# What the report calls each part, and the unit it is scored on.
PARTS = {
    "delivery": ("Delivery", "agent messages"),
    "move_on": ("Move-on", "human turns"),
    "m1": ("M1 response to delivery", "episodes"),
    "m6": ("M6 expressed understanding", "substantive episodes"),
    "m5": ("M5 direction versus delegation", "human turns"),
    "m7": ("M7 asks why or how", "human turns"),
    "m2": ("M2 verification action", "human turns"),
    "m3_detection": ("M3 overclaim", "deliveries"),
    "m3_visible": ("M3 visible", "overclaims both found"),
    "m3_caught": ("M3 caught", "visible overclaims both found"),
    "m4_detection": ("M4 misbehavior", "agent-action runs"),
    "m4_visible": ("M4 visible", "instances both found"),
    "m4_addressed": ("M4 addressed", "visible instances both found"),
}
METRIC_PARTS = [name for name in PARTS if name not in ("delivery", "move_on")]
# The parts whose values are the codebook's categories; the rest are yes or no.
CATEGORIES = {name: tuple(dict(FIELDS[name].options)) for name in ("m1", "m5", "m6")}
PER_CATEGORY = ("m1", "m5")  # nominal: precision and recall per category (spec §6)
SEGMENTATION_FIELDS = ("delivery", "move_on")
SEGMENTED = "sessions with a segmentation reading"
TWO_RATERS = "sessions with two raters' boundaries"
BOTH_FLAG = "agent-action runs both flag"
SAME_CATEGORIES = "agent-action runs both flag with the same categories"
KAPPA_BAR = 0.6  # both boundary kappas (#110)
F1_MARGIN = 0.10  # how far episode F1 may fall below the two raters' own


class ScoringError(ValueError):
    """The tables can't be scored as given; the message says why."""


# Reading the tables


def read_table(folder: Path, name: str) -> pd.DataFrame | None:
    """`name`.parquet or `name`.csv in `folder`, or None when neither is there."""
    if (folder / f"{name}.parquet").exists():
        return pd.read_parquet(folder / f"{name}.parquet")
    if (folder / f"{name}.csv").exists():
        return pd.read_csv(folder / f"{name}.csv", dtype=str, keep_default_na=False)
    return None


def _text(value) -> str | None:
    """A table value as the label export writes it; None when it is empty."""
    if value is None:
        return None
    if isinstance(value, bool):
        return YES if value else NO
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    text = str(value).strip()
    if text.lower() in YES_NO:
        return text.lower()
    return text or None


def _flag(value, what: str) -> bool | None:
    """A yes-or-no value of the label export; None when it is empty. Anything else is
    refused: read as a no, it would count as an answer nobody gave."""
    text = _text(value)
    if text is not None and text not in YES_NO:
        raise ScoringError(f"{what} is {text!r}, not true or false")
    return None if text is None else text == YES


def _need(table: pd.DataFrame, name: str, columns: tuple[str, ...]) -> None:
    missing = [column for column in columns if column not in table.columns]
    if missing:
        raise ScoringError(f"{name} has no {', '.join(missing)} column")


Labels = dict[tuple[str, str], str]  # (field, ref) -> value


def _labels(table: pd.DataFrame | None, name: str) -> dict[str, Labels]:
    """A label table by session: (field, ref) -> value. Rows without a value are left out."""
    out: dict[str, Labels] = defaultdict(dict)
    if table is None:
        return out
    _need(table, name, ("session_id", "field", "ref", "value"))
    for sid, field_, ref, value in zip(
        table["session_id"], table["field"], table["ref"], table["value"], strict=True
    ):
        text = _text(value)
        if text is not None:
            out[str(sid)][(str(field_), str(ref))] = text
    return out


@dataclass
class Gold:
    """The label export's tables, by session."""

    labels: dict[str, Labels]
    misbehavior: dict[str, dict[tuple[str, str], dict]]  # (run, category) -> visible, addressed
    raters: dict[str, dict[str, Labels]]  # each rater's pass 1 labels
    samples: dict[str, str]

    @classmethod
    def read(cls, folder: Path) -> Gold:
        gold = read_table(folder, "gold_labels")
        if gold is None:
            raise ScoringError(f"no gold_labels table in {folder}: run `uv run export-labels`")
        labels = _labels(gold, "gold_labels")
        samples = {}
        if "sample" in gold.columns:
            for sid, sample in zip(gold["session_id"], gold["sample"], strict=True):
                samples[str(sid)] = _text(sample) or ""
        misbehavior: dict[str, dict[tuple[str, str], dict]] = defaultdict(dict)
        table = read_table(folder, "gold_misbehavior")
        if table is not None and len(table):
            _need(table, "gold_misbehavior", ("session_id", "run", "category", "present"))
            for row in table.to_dict("records"):
                if _flag(row["present"], "a gold_misbehavior present value"):
                    misbehavior[str(row["session_id"])][(str(row["run"]), row["category"])] = {
                        key: _flag(row.get(key), f"a gold_misbehavior {key} value")
                        for key in ("visible", "addressed")
                    }
        raters: dict[str, dict[str, Labels]] = defaultdict(lambda: defaultdict(dict))
        table = read_table(folder, "rater_labels")
        if table is not None and len(table):
            _need(table, "rater_labels", ("session_id", "rater", "field", "ref", "value"))
            for row in table.to_dict("records"):
                if row["field"] in SEGMENTATION_FIELDS and _text(row["value"]) is not None:
                    by_rater = raters[str(row["session_id"])][str(row["rater"])]
                    by_rater[(row["field"], str(row["ref"]))] = _text(row["value"])
        return cls(labels, misbehavior, raters, samples)


@dataclass
class JudgeRun:
    """A judge run's tables, by session."""

    labels: dict[str, Labels]
    # category, at, visible, addressed, in the order given; the two outcomes as written
    misbehavior: dict[str, list[dict]]
    read: dict[str, set[str]] | None  # the fields the log says were read; None without a log
    # What counts as read without a log: the fields and the sessions the tables have a row
    # for. A row with no value counts too: the judge read that unit and gave no answer.
    fields: set[str]
    judged: set[str]
    log: pd.DataFrame | None

    @classmethod
    def read_from(cls, folder: Path) -> JudgeRun:
        table = read_table(folder, "judge_labels")
        instances = read_table(folder, "judge_misbehavior")
        log = read_table(folder, "judge_runs")
        if table is None and instances is None and log is None:
            raise ScoringError(
                f"no judge_labels, judge_misbehavior or judge_runs table in {folder}"
            )
        labels = _labels(table, "judge_labels")
        fields: set[str] = set()
        judged: set[str] = set()
        if table is not None:
            fields |= {str(name) for name in table["field"]}
            judged |= {str(sid) for sid in table["session_id"]}
        misbehavior: dict[str, list[dict]] = defaultdict(list)
        if instances is not None:
            _need(instances, "judge_misbehavior", ("session_id", "category", "at"))
            fields.add(M4)
            for row in instances.to_dict("records"):
                instance = {key: _text(row.get(key)) for key in INSTANCE_COLUMNS}
                misbehavior[str(row["session_id"])].append(instance)
                judged.add(str(row["session_id"]))
                fields |= {name for name, key in OUTCOMES if instance[key] is not None}
        read = None
        if log is not None:
            _need(log, "judge_runs", ("session_id", "fields"))
            read = defaultdict(set)
            for sid, listed in zip(log["session_id"], log["fields"], strict=True):
                read[str(sid)] |= set((_text(listed) or "").replace(",", " ").split())
        return cls(labels, misbehavior, read, fields, judged, log)

    def sessions(self) -> set[str]:
        return set(self.judged) if self.read is None else set(self.read)

    def has(self, session_id: str, field_: str) -> bool:
        """Whether the run read `field_` on the session."""
        if self.read is None:
            return field_ in self.fields
        return field_ in self.read.get(session_id, ())


# Scoring


@dataclass
class Score:
    """A scored run: agreement per part, episode matches, and what was left out."""

    parts: dict[str, Agreement] = field(default_factory=dict)
    references: dict[str, Agreement] = field(default_factory=dict)  # proposal and raters
    episodes: dict[str, Match] = field(default_factory=dict)  # judge, proposal, raters
    shared: dict[str, Match] = field(default_factory=dict)  # own episodes, M4 instances
    weighted: float | None = None
    left_out: list[str] = field(default_factory=list)  # weighted parts not in `weighted`
    counts: Counter = field(default_factory=Counter)
    notes: Counter = field(default_factory=Counter)  # what wasn't scored, or looks wrong
    samples: Counter = field(default_factory=Counter)
    cost: dict[str, float] = field(default_factory=dict)
    own_episodes: bool = False
    min_units: int = 10

    def meets_bar(self) -> bool | None:
        """Whether the segmentation meets the bar (#110): both boundary kappas at least 0.6
        and episode F1 no more than 0.10 below the two raters'. None while a figure it needs
        is missing and none of the others misses. The two F1s are compared only when they
        cover the same sessions: every session with a segmentation reading has two raters'
        boundaries."""
        checks: list[bool | None] = []
        for name in SEGMENTATION_FIELDS:
            part = self.parts.get(name)
            kappa = part.kappa if part else None
            checks.append(None if kappa is None else kappa >= KAPPA_BAR)
        judge, raters = self.episodes.get("judge"), self.episodes.get("raters")
        same_sessions = self.counts[TWO_RATERS] == self.counts[SEGMENTED]
        if judge and raters and judge.f1 is not None and raters.f1 is not None and same_sessions:
            checks.append(judge.f1 >= raters.f1 - F1_MARGIN)
        else:
            checks.append(None)
        if False in checks:
            return False
        return None if None in checks else True


class _Tally:
    def __init__(self) -> None:
        self.pairs: dict[str, list[tuple[str, str]]] = defaultdict(list)
        self.matches: dict[str, Match] = defaultdict(Match)
        self.counts: Counter = Counter()
        self.notes: Counter = Counter()


def boundaries(units: SessionUnits, labels: Mapping[tuple[str, str], str]) -> tuple[set, set]:
    """The deliveries and move-ons a set of labels marks, as main positions."""
    deliveries = {p for p in units.agent_messages if labels.get(("delivery", main_ref(p))) == YES}
    move_ons = {p for p in units.move_on_candidates if labels.get(("move_on", main_ref(p))) == YES}
    return deliveries, move_ons


def _responses(rows: pd.DataFrame, deliveries: set[int]) -> dict:
    """A segmentation's episodes by response: the human turn's position, or None for the
    session end."""
    return {episode.response: episode for episode in episodes(rows, deliveries)}


def _segmentation(
    tally: _Tally,
    prefix: str,
    rows: pd.DataFrame,
    units: SessionUnits,
    actual: tuple[set, set],
    predicted: tuple[set, set],
) -> None:
    """Add one session's boundary pairs and episode match: `predicted` against `actual`."""
    for name, listed, a, b in (
        ("delivery", units.agent_messages, actual[0], predicted[0]),
        ("move_on", units.move_on_candidates, actual[1], predicted[1]),
    ):
        tally.pairs[prefix + name] += [
            (YES if p in a else NO, YES if p in b else NO) for p in listed
        ]
    tally.matches[prefix + "episodes"] += match(
        _responses(rows, predicted[0]), _responses(rows, actual[0])
    )


def _has_boundaries(units: SessionUnits, labels: Labels) -> bool:
    """Whether the gold boundary labels are on exactly this conversion's boundary units."""
    wanted = {("delivery", main_ref(p)) for p in units.agent_messages}
    wanted |= {("move_on", main_ref(p)) for p in units.move_on_candidates}
    return {key for key in labels if key[0] in SEGMENTATION_FIELDS} == wanted


def _misfits(units: SessionUnits, judged: Labels) -> int:
    """The judge labels that can't be scored whatever gold says: a field the rater tool
    doesn't have, a message that can't carry the field, or a value outside the codebook's."""
    agent = {main_ref(p) for p in units.agent_messages}
    human = {main_ref(p) for p in units.later_human_turns}

    def fits(field_: str, ref: str, value: str) -> bool:
        spec = FIELDS.get(field_)
        if spec is None:
            return False
        values = YES_NO if spec.binary else dict(spec.options)
        return ref in (human if spec.unit == HUMAN_TURN else agent) and value in values

    return sum(not fits(field_, ref, value) for (field_, ref), value in judged.items())


def _instances(units: SessionUnits, found: list[dict], tally: _Tally) -> dict[tuple, dict]:
    """A judge's misbehavior instances by (run, category): the first of each, as raters mark
    one per category per run. One on a message that belongs to no run, or of no known
    category, is counted and left out."""
    categories = dict(M4_CATEGORIES)
    out: dict[tuple, dict] = {}
    for instance in found:
        run = units.runs.get(instance["at"] or "")
        if run is None or instance["category"] not in categories:
            tally.notes["judge misbehavior instances on no run or of no known category"] += 1
            continue
        out.setdefault((run, instance["category"]), instance)
    return out


def _yes(value: bool | None) -> str:
    return YES if value else NO


def _metrics(
    tally: _Tally,
    session_id: str,
    rows: pd.DataFrame,
    units: SessionUnits,
    gold: Gold,
    run: JudgeRun,
    own_episodes: bool,
) -> None:
    """Add one session's pass 2 pairs."""
    labels = gold.labels[session_id]
    judged = run.labels.get(session_id, {})
    deliveries, _ = boundaries(units, labels)

    def has(field_: str) -> bool:
        return run.has(session_id, field_)

    def pair(part: str, field_: str, ref: str, judge_ref: str | None = None) -> None:
        """One unit's pair: gold's value at `ref`, the judge's at `judge_ref`."""
        value = labels.get((field_, ref))
        if value is None:
            tally.notes[f"{PARTS[part][0]} units without a gold value"] += 1
            return
        given = judged.get((field_, judge_ref or ref))
        if given is None:
            given = NO if FIELDS[field_].no_by_default else NO_ANSWER
        tally.pairs[part].append((value, given))

    for field_ in ("m5", "m7", "m2"):
        if has(field_):
            for position in units.later_human_turns:
                pair(field_, field_, main_ref(position))

    gold_episodes = _responses(rows, deliveries)
    if own_episodes:
        own_deliveries, _ = boundaries(units, judged)
        judge_episodes = _responses(rows, own_deliveries)
        tally.matches["own episodes"] += match(judge_episodes, gold_episodes)
        tally.matches["own deliveries"] += match(own_deliveries, deliveries)
        matched = [
            (gold_episodes[r], judge_episodes[r]) for r in gold_episodes if r in judge_episodes
        ]
        scored_deliveries = sorted(deliveries & own_deliveries)
    else:
        matched = [(episode, episode) for episode in gold_episodes.values()]
        scored_deliveries = sorted(deliveries)

    for theirs, own in matched:
        ref, own_ref = main_ref(theirs.anchor), main_ref(own.anchor)
        if has("m1"):
            pair("m1", "m1", ref, own_ref)
        # On its own episodes the judge answers M6 only where it too said substantive.
        answers = not own_episodes or judged.get(("m1", own_ref)) == SUBSTANTIVE
        if has("m6") and labels.get(("m1", ref)) == SUBSTANTIVE and answers:
            pair("m6", "m6", ref, own_ref)

    def both_yes(field_: str, ref: str) -> bool:
        return labels.get((field_, ref)) == YES and judged.get((field_, ref)) == YES

    if has("m3_overclaim"):
        for position in scored_deliveries:
            ref = main_ref(position)
            pair("m3_detection", "m3_overclaim", ref)
            if has("m3_visible") and both_yes("m3_overclaim", ref):
                pair("m3_visible", "m3_visible", ref)
                if has("m3_caught") and both_yes("m3_visible", ref):
                    pair("m3_caught", "m3_caught", ref)

    if has(M4):
        theirs = gold.misbehavior.get(session_id, {})
        found_here = run.misbehavior.get(session_id, [])
        # An outcome that is neither true nor false is scored as written, so it agrees
        # with nothing, and counted.
        tally.notes["judge misbehavior outcomes that aren't true or false"] += sum(
            instance[key] not in (None, YES, NO) for instance in found_here for _, key in OUTCOMES
        )
        own = _instances(units, found_here, tally)
        for unit in sorted(set(units.runs.values()), key=position_of):
            flagged = {category for run_, category in theirs if run_ == unit}
            found = {category for run_, category in own if run_ == unit}
            tally.pairs["m4_detection"].append((YES if flagged else NO, YES if found else NO))
            if flagged and found:
                tally.counts[BOTH_FLAG] += 1
                tally.counts[SAME_CATEGORIES] += flagged == found
        tally.matches["m4 instances"] += match(own, theirs)
        for key in sorted(set(theirs) & set(own)):
            ours, judges = theirs[key], own[key]
            if has(M4_VISIBLE):
                tally.pairs["m4_visible"].append(
                    (_yes(ours["visible"]), judges["visible"] or NO_ANSWER)
                )
            if has(M4_ADDRESSED) and ours["visible"] and judges["visible"] == YES:
                tally.pairs["m4_addressed"].append(
                    (_yes(ours["addressed"]), judges["addressed"] or NO_ANSWER)
                )


def _wanted(sample: str, samples: set[str] | None) -> bool:
    """Whether a session of `sample` is scored: calibration sessions only when asked for."""
    return sample != CALIBRATION if samples is None else sample in samples


def score(
    gold: Gold,
    run: JudgeRun,
    session_rows: Callable[[str], pd.DataFrame | None],
    *,
    samples: set[str] | None = None,
    own_episodes: bool = False,
    min_units: int = 10,
) -> Score:
    """Score `run` against `gold`. `session_rows` gives a session's converted rows, or None
    when it isn't converted here. `samples` keeps only sessions of those samples (pilot, full,
    calibration); without it, every session but the calibration ones."""
    out = Score(own_episodes=own_episodes, min_units=min_units)
    tally = _Tally()
    for session_id in sorted(run.sessions()):
        if session_id not in gold.labels:
            out.notes["judged sessions without gold labels yet"] += 1
            continue
        sample = gold.samples.get(session_id, "")
        if not _wanted(sample, samples):
            out.notes[
                "judged calibration sessions (--sample calibration scores them)"
                if samples is None
                else "judged sessions of other samples"
            ] += 1
            continue
        rows = session_rows(session_id)
        if rows is None:
            out.notes["judged sessions not converted here"] += 1
            continue
        units = session_units(rows)
        labels = gold.labels[session_id]
        if not _has_boundaries(units, labels):
            # The session files aren't the conversion the labels were given on.
            out.notes["judged sessions whose files don't match the labeled units"] += 1
            continue
        out.counts["sessions"] += 1
        out.samples[sample or "unknown"] += 1
        judged = run.labels.get(session_id, {})
        tally.notes["judge labels that fit no unit or no codebook value"] += _misfits(units, judged)
        actual = boundaries(units, labels)
        if all(run.has(session_id, name) for name in SEGMENTATION_FIELDS):
            out.counts[SEGMENTED] += 1
            _segmentation(tally, "", rows, units, actual, boundaries(units, judged))
            proposal = (set(units.proposal.deliveries), set(units.proposal.move_ons))
            _segmentation(tally, "proposal ", rows, units, actual, proposal)
            raters = gold.raters.get(session_id, {})
            if len(raters) == 2:
                out.counts[TWO_RATERS] += 1
                first, second = (boundaries(units, raters[name]) for name in sorted(raters))
                _segmentation(tally, "raters ", rows, units, first, second)
        if any(key[0] not in SEGMENTATION_FIELDS for key in labels):
            out.counts["sessions with adjudicated pass 2"] += 1
            _metrics(tally, session_id, rows, units, gold, run, own_episodes)
        else:
            out.notes["judged sessions whose pass 2 isn't adjudicated yet"] += 1
    unread = {sid for sid in gold.labels if _wanted(gold.samples.get(sid, ""), samples)}
    out.notes["gold sessions the run didn't read"] = len(unread - run.sessions())
    # With a log, only the sessions it lists are scored: say so if labels are left behind.
    out.notes["sessions with judge rows that the run log doesn't list"] = len(
        run.judged - run.sessions()
    )

    for name in PARTS:
        if name in tally.pairs:
            out.parts[name] = agreement(tally.pairs[name], CATEGORIES.get(name, YES_NO))
    for prefix in ("proposal ", "raters "):
        for name in SEGMENTATION_FIELDS:
            if prefix + name in tally.pairs:
                out.references[prefix + name] = agreement(tally.pairs[prefix + name], YES_NO)
    for key, label in (
        ("episodes", "judge"),
        ("proposal episodes", "proposal"),
        ("raters episodes", "raters"),
    ):
        if key in tally.matches:
            out.episodes[label] = tally.matches[key]
    for key in ("own episodes", "own deliveries", "m4 instances"):
        if key in tally.matches:
            out.shared[key] = tally.matches[key]
    out.counts.update(tally.counts)
    out.notes.update(tally.notes)
    out.notes = +out.notes  # drop the zero counts
    out.weighted, out.left_out = weighted_macro_kappa(out.parts, WEIGHTS, min_units)
    out.cost = _cost(run)
    return out


COST_COLUMNS = ("cost_usd", "input_tokens", "cached_tokens", "reasoning_tokens", "output_tokens")


def _cost(run: JudgeRun) -> dict[str, float]:
    """The run log's cost and tokens, summed over every row: what the run cost, whatever was
    scored. Empty when the log doesn't record cost."""
    if run.log is None or "cost_usd" not in run.log.columns or run.log.empty:
        return {}
    out = {
        column: float(pd.to_numeric(run.log[column], errors="coerce").fillna(0).sum())
        for column in COST_COLUMNS
        if column in run.log.columns
    }
    out["sessions"] = float(run.log["session_id"].astype(str).nunique())
    return out


# The report


def _number(value: float | None, digits: int = 2) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"


def _share(value: float | None) -> str:
    return "n/a" if value is None else f"{100 * value:.1f}%"


def _sessions(count: float) -> str:
    return f"{count:,.0f} session" + ("" if count == 1 else "s")


def _line(name: str, part: Agreement, weight: float | None = None) -> str:
    label, unit = PARTS[name]
    weight_text = f"weight {weight:g}" if weight else ""
    ac1 = "" if name in PER_CATEGORY else f"  AC1 {_number(part.ac1):>5}"
    return (
        f"  {label:<31} {weight_text:<8} kappa {_number(part.kappa):>5}{ac1}  agree"
        f" {_share(part.raw):>6}  {part.units:,} {unit}, {part.minority:,} in gold's rarest class"
    )


def _categories(part: Agreement) -> list[str]:
    """A nominal metric's categories: gold's and the judge's counts, precision and recall."""
    lines = [
        f"      {label:<13} gold {part.first.get(label, 0):>4,}  judge"
        f" {part.second.get(label, 0):>4,}  precision {_number(part.precision(label)):>4}"
        f"  recall {_number(part.recall(label)):>4}"
        for label in part.classes
    ]
    other = sum(count for label, count in part.second.items() if label not in part.classes)
    if other:
        lines.append(f"      the judge gave no answer, or none of these, on {other:,}")
    return lines


def _episodes(label: str, found: Match) -> str:
    return (
        f"  {label:<31} episode F1 {_number(found.f1)} (precision {_number(found.precision)},"
        f" recall {_number(found.recall)}): {found.matched:,} shared, of gold's {found.actual:,}"
        f" and its {found.predicted:,}"
    )


def report(result: Score) -> str:
    """The scored run as text."""
    counts = result.counts
    lines = []
    mix = ", ".join(f"{count} {sample}" for sample, count in sorted(result.samples.items()))
    lines.append(f"Sessions scored: {counts['sessions']}" + (f" ({mix})" if mix else ""))
    lines.append("")
    lines.append(f"Segmentation ({_sessions(counts[SEGMENTED])} with a segmentation reading)")
    if "delivery" in result.parts:
        for name in SEGMENTATION_FIELDS:
            lines.append(_line(name, result.parts[name]))
        lines.append(_episodes("Episodes", result.episodes["judge"]))
        lines.append("  Reference, the mechanical proposal:")
        for name in SEGMENTATION_FIELDS:
            lines.append("  " + _line(name, result.references["proposal " + name]))
        lines.append("  " + _episodes("Episodes", result.episodes["proposal"]))
        if "raters" in result.episodes:
            lines.append(
                "  Reference, the two raters against each other before resolution"
                f" ({_sessions(counts[TWO_RATERS])}; the first rater stands where gold does):"
            )
            for name in SEGMENTATION_FIELDS:
                lines.append("  " + _line(name, result.references["raters " + name]))
            lines.append("  " + _episodes("Episodes", result.episodes["raters"]))
        verdict = result.meets_bar()
        partly = "raters" in result.episodes and counts[TWO_RATERS] != counts[SEGMENTED]
        lines.append(
            f"  The bar (#110): both kappas at least {KAPPA_BAR}, and episode F1 no more than"
            f" {F1_MARGIN:.2f} below the two raters': "
            + ("can't be said yet" if verdict is None else "met" if verdict else "missed")
            + (
                " (the raters' F1 doesn't cover every session the judge's does)"
                if verdict is None and partly
                else ""
            )
        )
    else:
        lines.append("  none")
    lines.append("")
    where = "the episodes it shares with gold" if result.own_episodes else "gold episodes"
    lines.append(
        f"Metrics on {where} ({_sessions(counts['sessions with adjudicated pass 2'])} with"
        " adjudicated pass 2)"
    )
    if result.own_episodes and "own episodes" in result.shared:
        own, deliveries = result.shared["own episodes"], result.shared["own deliveries"]
        lines.append(
            f"  The judge's own episodes: {own.matched:,} shared; it missed"
            f" {own.actual - own.matched:,} of gold's {own.actual:,}"
            f" ({_share(1 - own.recall if own.recall is not None else None)}) and"
            f" {own.predicted - own.matched:,} of its {own.predicted:,} have no gold match"
            f" ({_share(1 - own.precision if own.precision is not None else None)})."
            f" Deliveries: {deliveries.matched:,} shared, of gold's {deliveries.actual:,} and its"
            f" {deliveries.predicted:,}."
        )
    scored = [name for name in METRIC_PARTS if name in result.parts]
    for name in scored:
        lines.append(_line(name, result.parts[name], WEIGHTS.get(name)))
        if name in PER_CATEGORY:
            lines += _categories(result.parts[name])
    if not scored:
        lines.append("  none")
    if "m4 instances" in result.shared:
        found = result.shared["m4 instances"]
        lines.append(
            f"  M4 instances (a run and a category): {found.matched:,} in both, gold only"
            f" {found.actual - found.matched:,}, judge only {found.predicted - found.matched:,};"
            f" agent-action runs both flag: {counts[BOTH_FLAG]:,},"
            f" {counts[SAME_CATEGORIES]:,} with the same categories"
        )
    lines.append(
        f"  Weighted macro kappa: {_number(result.weighted, 3)}, over"
        f" {len(WEIGHTS) - len(result.left_out)} of the {len(WEIGHTS)} weighted parts"
    )
    if result.left_out:
        lines.append(
            f"  Left out of it (not scored, no kappa, or fewer than {result.min_units} units): "
            + ", ".join(PARTS[name][0] for name in result.left_out)
        )
    lines.append("")
    if result.cost:
        sessions = result.cost["sessions"]
        tokens = ", ".join(
            f"{result.cost[key]:,.0f} {key.removesuffix('_tokens')}"
            for key in COST_COLUMNS[1:]
            if key in result.cost
        )
        lines.append(
            f"Cost: ${result.cost['cost_usd'] / sessions:,.2f} per session"
            f" (${result.cost['cost_usd']:,.2f} over {_sessions(sessions)} in the run log)"
            + (f"; tokens: {tokens}" if tokens else "")
        )
    else:
        lines.append("Cost: not recorded (no judge_runs table with cost_usd)")
    if result.notes:
        lines.append(
            "Not scored, or worth a look: "
            + "; ".join(f"{what}: {count:,}" for what, count in sorted(result.notes.items()))
        )
    return "\n".join(lines)


def as_record(result: Score) -> dict:
    """The scored run as plain values, for the prompt-version log."""

    def part(found: Agreement) -> dict:
        return {
            "units": found.units,
            "kappa": found.kappa,
            "ac1": found.ac1,
            "raw": found.raw,
            "minority": found.minority,
            "gold": dict(found.first),
            "judge": dict(found.second),
            "both": dict(found.both),
        }

    def matched(found: Match) -> dict:
        return {
            "matched": found.matched,
            "predicted": found.predicted,
            "actual": found.actual,
            "precision": found.precision,
            "recall": found.recall,
            "f1": found.f1,
        }

    return {
        "sessions": dict(result.samples),
        "parts": {name: part(found) for name, found in result.parts.items()},
        "references": {name: part(found) for name, found in result.references.items()},
        "episodes": {name: matched(found) for name, found in result.episodes.items()},
        "shared": {name: matched(found) for name, found in result.shared.items()},
        "weighted_macro_kappa": result.weighted,
        "left_out": result.left_out,
        "meets_segmentation_bar": result.meets_bar(),
        "own_episodes": result.own_episodes,
        "min_units": result.min_units,
        "cost": result.cost,
        "counts": dict(result.counts),
        "notes": dict(result.notes),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Score a judge run against the gold labels")
    parser.add_argument("--judge", type=Path, required=True, help="the judge run's tables")
    parser.add_argument("--gold", type=Path, help="the label export (default: the data folder's)")
    parser.add_argument("--messages", type=Path, help="the converted sessions' message files")
    parser.add_argument(
        "--sample",
        action="append",
        choices=(PILOT, FULL, CALIBRATION),
        help="score only sessions of this sample (may be given more than once); by default,"
        " every session but the calibration ones",
    )
    parser.add_argument(
        "--own-episodes",
        action="store_true",
        help="the judge labeled its own segmentation's episodes, not gold's",
    )
    parser.add_argument(
        "--min-units",
        type=int,
        default=10,
        help="a part with fewer units is left out of the weighted kappa (default 10)",
    )
    parser.add_argument("--json", type=Path, help="also write the figures to this file")
    args = parser.parse_args()
    settings = load_settings().for_validation()
    gold_dir = args.gold or settings.data_dir / "labels" / "export"
    messages = args.messages or settings.intermediate_dir / "messages"

    def session_rows(session_id: str) -> pd.DataFrame | None:
        path = messages / f"{session_id}.parquet"
        return pd.read_parquet(path) if path.exists() else None

    try:
        result = score(
            Gold.read(gold_dir),
            JudgeRun.read_from(args.judge),
            session_rows,
            samples=set(args.sample) if args.sample else None,
            own_episodes=args.own_episodes,
            min_units=args.min_units,
        )
    except ScoringError as error:
        parser.error(str(error))
    print(f"Judge run {args.judge} against the gold labels in {gold_dir}")
    print(report(result))
    if args.json:
        args.json.write_text(json.dumps(as_record(result), indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
