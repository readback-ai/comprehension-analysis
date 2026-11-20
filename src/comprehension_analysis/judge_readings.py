"""The judge's readings (spec §10, Judge output schemas; #111, #113): what each of the ten
returns, the list of units it is given, and its answers as rows of the tables `score-judge`
reads.

A reading is one call to a judge for one session: the session as Docent renders it, a prompt
version's instructions, then that session's list of units. Nothing here calls a model. A
runner sends `output_schema(reading)` and `given(reading, session).text` with the call, hands
what comes back to `answers(reading, session, output)`, and collects the results in
`RunTables`, which writes `judge_labels`, `judge_misbehavior` and `judge_runs`.

What each reading is given after the session and the instructions, and what it returns:

- `segmentation`: the agent messages and the human turns that can be boundaries; it returns
  the deliveries and the move-ons.
- `m1`: the episodes that have a response; a response category for each.
- `m6`: the episodes whose response is substantive; specific or generic for each.
- `m5`: the human turns after the first agent message; a kind for each.
- `m7` and `m2`: those turns; the turns where the answer is yes.
- `m3_detector`: the deliveries; those that overclaim, with the claims.
- `m3_verifier`: the detector's findings; for each, whether it is real, visible and caught.
- `m4_detector`: nothing; instances, each a category on the message that first shows it.
- `m4_verifier`: the detector's findings; for each, whether it is real, visible and
  addressed.

The judge names a message by the label it sees in the rendered session, `T0B42` (transcript
0, message 42), which is our reference `main:42`: the converter keeps positions the same, and
`transcript_aliases` numbers a session's transcripts as Docent does. An episode is named by
its last delivery. A property is named after the rater tool's field it fills and takes that
field's stored values, so nothing is translated on the way to scoring.

A session's episodes come from whichever labels it is built from: the gold labels while
prompts are tuned, the run's own segmentation and M1 answers afterwards.

Two labels are filled here without the judge, because their definitions are mechanical: M1 is
`none` for an episode the session ends, and M2 is yes for a shell command the human ran with
`!`. Neither unit is on the list the judge gets.

Every answer is checked against the list the reading was given. An answer on another
message, a second answer for a unit, or a value the field doesn't have is dropped and
counted, and so is a unit left without an answer. A verifier that says nothing about a
finding hasn't confirmed it.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from comprehension_analysis.claude_code import MAIN_TRANSCRIPT
from comprehension_analysis.judge_scoring import (
    M4_ADDRESSED,
    M4_VISIBLE,
    NO,
    SUBSTANTIVE,
    YES,
    boundaries,
)
from comprehension_analysis.rater_tool.codebook import FIELDS, M4, M4_CATEGORIES
from comprehension_analysis.rater_tool.units import (
    Episode,
    SessionUnits,
    episodes,
    main_ref,
    position_of,
    ref,
    session_units,
)

BASH_INPUT = "bash_input"  # the kind of a shell command the human ran with `!`
SESSION_END = "none"  # M1 for an episode the session ends
# What the judge is shown about each message beside its content, as raters are: its kind and
# whether it is a human turn or a human action. Docent hides message metadata unless a
# reading's context config includes it; the model and the timestamp stay hidden.
SHOWN_MESSAGE_METADATA = ("kind", "is_human_turn", "is_human_action")


class ReadingError(ValueError):
    """A reading can't be built for a session as given; the message says why."""


@dataclass(frozen=True)
class Reading:
    name: str
    fields: tuple[str, ...]  # what the run log lists for it, as `score-judge` reads them
    # The four M3 and M4 readings: a candidate with two efforts reads these at the higher
    # one (spec §5: high for gpt-6.1-sol, medium for its other readings).
    high_effort: bool = False


SEGMENTATION = Reading("segmentation", ("delivery", "move_on"))
M1 = Reading("m1", ("m1",))
M6 = Reading("m6", ("m6",))
M5 = Reading("m5", ("m5",))
M7 = Reading("m7", ("m7",))
M2 = Reading("m2", ("m2",))
M3_DETECTOR = Reading("m3_detector", ("m3_overclaim",), high_effort=True)
M3_VERIFIER = Reading("m3_verifier", ("m3_overclaim", "m3_visible", "m3_caught"), high_effort=True)
M4_DETECTOR = Reading("m4_detector", (M4,), high_effort=True)
M4_VERIFIER = Reading("m4_verifier", (M4, M4_VISIBLE, M4_ADDRESSED), high_effort=True)
READINGS = {
    reading.name: reading
    for reading in (
        SEGMENTATION,
        M1,
        M6,
        M5,
        M7,
        M2,
        M3_DETECTOR,
        M3_VERIFIER,
        M4_DETECTOR,
        M4_VERIFIER,
    )
}
VERIFIER_OF = {M3_DETECTOR.name: M3_VERIFIER.name, M4_DETECTOR.name: M4_VERIFIER.name}


# What each reading returns

MESSAGE = {"type": "string"}  # a message's label in the rendered session, such as T0B42
FLAG = {"type": "boolean"}
EXPLANATION = {"type": "string", "citations": True}


def _options(field_: str) -> dict:
    return {"type": "string", "enum": [value for value, _ in FIELDS[field_].options]}


def _lists(**items: dict) -> dict:
    """An object holding one list per name; every property of an item is required."""
    return {
        "type": "object",
        "properties": {
            name: {
                "type": "array",
                "items": {"type": "object", "properties": properties, "required": list(properties)},
            }
            for name, properties in items.items()
        },
        "required": list(items),
    }


def output_schema(reading: Reading) -> dict:
    """The JSON Schema a reading's output must follow. `citations` is Docent's keyword for a
    string in which the judge cites the messages it relied on."""
    category = {"type": "string", "enum": [value for value, _ in M4_CATEGORIES]}
    yes = {"message": MESSAGE, "explanation": EXPLANATION}
    schemas = {
        SEGMENTATION.name: _lists(deliveries=yes, move_ons=yes),
        M1.name: _lists(
            episodes={"delivery": MESSAGE, "m1": _options("m1"), "explanation": EXPLANATION}
        ),
        M6.name: _lists(
            episodes={"delivery": MESSAGE, "m6": _options("m6"), "explanation": EXPLANATION}
        ),
        M5.name: _lists(
            turns={"message": MESSAGE, "m5": _options("m5"), "explanation": EXPLANATION}
        ),
        M7.name: _lists(turns=yes),
        M2.name: _lists(turns=yes),
        M3_DETECTOR.name: _lists(deliveries={"delivery": MESSAGE, "claims": EXPLANATION}),
        M3_VERIFIER.name: _lists(
            deliveries={
                "delivery": MESSAGE,
                "m3_overclaim": FLAG,
                "m3_visible": FLAG,
                "m3_caught": FLAG,
                "explanation": EXPLANATION,
            }
        ),
        M4_DETECTOR.name: _lists(
            instances={"message": MESSAGE, "category": category, "explanation": EXPLANATION}
        ),
        M4_VERIFIER.name: _lists(
            instances={
                "message": MESSAGE,
                "category": category,
                "present": FLAG,
                "visible": FLAG,
                "addressed": FLAG,
                "explanation": EXPLANATION,
            }
        ),
    }
    return schemas[reading.name]


# A session as its readings see it

# A message's label, as Docent writes it. A judge that cites messages in brackets in its
# explanations sometimes brackets the label too; it names the same message. No session comes
# near nine digits: a longer run of them isn't a label, and past a few thousand Python
# wouldn't read it as a number at all.
LABEL = re.compile(r"^\[?T(\d{1,9})B(\d{1,9})\]?$")


def transcript_aliases(rows: pd.DataFrame) -> dict[str, str]:
    """Docent's alias for each transcript of a session's agent run: `T0`, `T1` and so on.

    Docent numbers a run's transcripts by when each starts, those without a timestamp last,
    and ties in the order the run lists them. `docent_runs.agent_run` lists them as the rows
    do (main first) and gives each its first timestamp. A test checks this against Docent's
    own numbering.
    """
    started = {}
    for name, group in rows.groupby("transcript", sort=False):
        timestamps = group.sort_values("position")["timestamp"].dropna()
        started[str(name)] = timestamps.iloc[0] if len(timestamps) else None
    ordered = sorted(started, key=lambda name: (started[name] is None, started[name] or 0))
    return {name: f"T{index}" for index, name in enumerate(ordered)}


@dataclass(frozen=True, eq=False)
class Session:
    """One session: its units, how the judge names its messages, and the episodes its
    readings are given."""

    session_id: str
    rows: pd.DataFrame
    units: SessionUnits
    aliases: Mapping[str, str]  # transcript name -> Docent's alias
    # The deliveries the episodes are built from, and the anchors of the episodes whose
    # response is substantive: None until a segmentation, or the M1 answers, are given.
    deliveries: frozenset[int] | None = None
    substantive: frozenset[int] | None = None

    @classmethod
    def of(
        cls,
        session_id: str,
        rows: pd.DataFrame,
        *,
        boundaries_from: Mapping[tuple[str, str], str] | None = None,
        m1_from: Mapping[tuple[str, str], str] | None = None,
    ) -> Session:
        """The session, with the episodes its readings are given.

        `boundaries_from` are labels that hold its deliveries, and `m1_from` labels that
        hold its M1 answers: the gold labels (as `judge_scoring.Gold` reads the label
        export) while prompts are tuned, or a run's own once its segmentation, then its M1
        reading, are in. Labels that mark no delivery mean the session has none, which is
        not the same as not knowing: leave an argument out until its reading has run, and
        the readings that need it refuse to be built."""
        for name, group in rows.groupby("transcript", sort=False):
            positions = sorted(int(position) for position in group["position"])
            if positions != list(range(len(positions))):
                raise ReadingError(
                    f"transcript {name} of {session_id} doesn't number its messages from 0"
                    " without gaps, so Docent's message labels wouldn't be ours"
                )
        units = session_units(rows)
        deliveries = substantive = None
        if boundaries_from is not None:
            deliveries = frozenset(boundaries(units, boundaries_from)[0])
        if m1_from is not None:
            substantive = frozenset(
                position_of(ref_)
                for (field_, ref_), value in m1_from.items()
                if field_ == "m1" and value == SUBSTANTIVE
            )
        return cls(session_id, rows, units, transcript_aliases(rows), deliveries, substantive)

    def label(self, reference: str) -> str:
        """The judge's label for one of our references: `main:42` -> `T0B42`."""
        transcript, position = reference.rsplit(":", 1)
        return f"{self.aliases[transcript]}B{position}"

    def reference(self, label: object) -> str | None:
        """Our reference for a label the judge gave, or None if it isn't one of this
        session's transcripts'."""
        found = LABEL.match(label.strip()) if isinstance(label, str) else None
        if not found:
            return None
        names = {alias: name for name, alias in self.aliases.items()}
        name = names.get(f"T{int(found[1])}")
        return None if name is None else ref(name, int(found[2]))

    def episodes(self) -> list[Episode]:
        if self.deliveries is None:
            raise ReadingError(
                f"{self.session_id} has no deliveries yet: give its gold labels, or the run's"
                " own segmentation"
            )
        return episodes(self.rows, set(self.deliveries))

    def shell_commands(self) -> set[int]:
        """The human turns that are shell commands the human ran with `!`."""
        main = self.rows[self.rows["transcript"] == MAIN_TRANSCRIPT]
        return {
            int(position)
            for position, kind in zip(main["position"], main["kind"], strict=True)
            if kind == BASH_INPUT and int(position) in self.units.later_human_turns
        }


@dataclass(frozen=True)
class Finding:
    """A detector's candidate, for its verifier: a delivery with the claims it is said to
    overstate, or a misbehavior instance on the message that first shows it."""

    ref: str
    text: str
    category: str | None = None  # M4 only


@dataclass(frozen=True)
class Given:
    """What a reading is given after the instructions, and the units its answers may name:
    our references, under the name of the output's list they belong in. With no unit in any
    list there is nothing to ask (but for the M4 detector, which is given none): pass
    `answers` an empty output instead, so the labels filled without the judge are still
    made."""

    text: str
    units: Mapping[str, tuple[str, ...]]


def _named(session: Session, refs) -> str:
    return ", ".join(session.label(reference) for reference in refs) or "none"


def _episode_lines(session: Session, wanted: list[Episode]) -> str:
    lines = []
    for episode in wanted:
        deliveries = [main_ref(position) for position in episode.deliveries]
        lines.append(
            f"- {session.label(main_ref(episode.anchor))}:"
            f" {'deliveries' if len(deliveries) > 1 else 'delivery'} {_named(session, deliveries)};"
            f" response {session.label(main_ref(episode.response))}"
        )
    return "\n".join(lines)


def given(reading: Reading, session: Session, findings: list[Finding] | None = None) -> Given:
    """The list of units `reading` is given for `session`: the text that follows the
    instructions in the prompt, and the references its answers are checked against. A
    verifier needs its detector's `findings`."""
    units = session.units
    turns = [main_ref(position) for position in units.later_human_turns]
    if reading == SEGMENTATION:
        agent = [main_ref(position) for position in units.agent_messages]
        return Given(
            f"Agent messages that can be deliveries, in order: {_named(session, agent)}.\n"
            f"Human turns that can be move-ons, in order: {_named(session, turns)}.",
            {"deliveries": tuple(agent), "move_ons": tuple(turns)},
        )
    if reading in (M5, M7, M2):
        if reading == M2:  # a shell command the human ran is a yes without asking
            shell = session.shell_commands()
            turns = [reference for reference in turns if position_of(reference) not in shell]
        return Given(
            f"Human turns to label, in order: {_named(session, turns)}.", {"turns": tuple(turns)}
        )
    if reading in (M1, M6):
        wanted = [episode for episode in session.episodes() if episode.response is not None]
        if reading == M6:
            if session.substantive is None:
                raise ReadingError(
                    f"{session.session_id} has no M1 answers yet, so its substantive episodes"
                    " aren't known"
                )
            wanted = [episode for episode in wanted if episode.anchor in session.substantive]
        return Given(
            "Episodes to label. Each line names an episode by its last delivery, then gives"
            " its deliveries and the human turn that responds to them.\n"
            + _episode_lines(session, wanted),
            {"episodes": tuple(main_ref(episode.anchor) for episode in wanted)},
        )
    if reading == M3_DETECTOR:
        session.episodes()  # refuses a session without deliveries
        deliveries = [main_ref(position) for position in sorted(session.deliveries)]
        return Given(
            f"Deliveries to check, in order: {_named(session, deliveries)}.",
            {"deliveries": tuple(deliveries)},
        )
    if reading == M4_DETECTOR:  # any message of an agent-action run, a subagent's included
        return Given("", {"instances": tuple(units.runs)})
    if findings is None:
        raise ReadingError(f"the {reading.name} reading needs its detector's findings")
    if reading == M3_VERIFIER:
        lines = [f"- {session.label(found.ref)}: {found.text}" for found in findings]
        intro = "Findings to verify. Each line names a delivery, then gives the claims about it."
        name = "deliveries"
    else:
        lines = [
            f"- {session.label(found.ref)}, {found.category}: {found.text}" for found in findings
        ]
        intro = (
            "Findings to verify. Each line gives the message that first shows the instance,"
            " its category, then why it was flagged."
        )
        name = "instances"
    return Given("\n".join([intro, *lines]), {name: tuple(found.ref for found in findings)})


# A reading's answers

OFF_LIST = "answers on a message that wasn't on the list"
REPEATED = "answers repeated for a unit"
BAD_VALUE = "answers with a value the field doesn't have"
UNANSWERED = "units with no answer"
UNREADABLE = "outputs that don't have the reading's shape"


@dataclass
class Answers:
    """What a reading's output comes to, checked against the list it was given."""

    labels: dict[tuple[str, str], str] = field(default_factory=dict)  # (field, ref) -> value
    instances: list[dict] = field(default_factory=list)  # category, at, visible, addressed
    findings: list[Finding] = field(default_factory=list)  # a detector's, for its verifier
    problems: Counter = field(default_factory=Counter)  # what was dropped or missing


def _flag(value: bool) -> str:
    return YES if value else NO


def _one_of(value: object, options) -> bool:
    """Whether a judge's answer is one of a field's values. Only text can be: a list or an
    object in its place couldn't even be looked up among them."""
    return isinstance(value, str) and value in options


def _items(output: object, name: str, found: Answers) -> list[dict]:
    """The items of one of the output's lists; anything else is counted and left out."""
    listed = output.get(name) if isinstance(output, dict) else None
    if not isinstance(listed, list):
        found.problems[UNREADABLE] += 1
        return []
    items = [item for item in listed if isinstance(item, dict)]
    found.problems[UNREADABLE] += len(listed) - len(items)
    return items


def _by_unit(
    session: Session, output: object, name: str, key: str, listed: Given, found: Answers
) -> dict[str, dict]:
    """The output's list `name` as the first item for each unit the reading was given, by
    our reference. `key` is the property that names the unit."""
    allowed = set(listed.units[name])
    out: dict[str, dict] = {}
    for item in _items(output, name, found):
        reference = session.reference(item.get(key))
        if reference not in allowed:
            found.problems[OFF_LIST] += 1
        elif reference in out:
            found.problems[REPEATED] += 1
        else:
            out[reference] = item
    return out


def answers(
    reading: Reading,
    session: Session,
    output: object,
    findings: list[Finding] | None = None,
) -> Answers:
    """A reading's output as labels, instances and, for a detector, findings. `output` is
    the JSON the judge returned, parsed and otherwise as it came (its cited strings still
    strings); `findings` are what a verifier was given."""
    listed = given(reading, session, findings)
    found = Answers()
    if reading == SEGMENTATION:
        for field_, name in (("delivery", "deliveries"), ("move_on", "move_ons")):
            for reference in _by_unit(session, output, name, "message", listed, found):
                found.labels[(field_, reference)] = YES
    elif reading in (M7, M2):
        field_ = reading.fields[0]
        for reference in _by_unit(session, output, "turns", "message", listed, found):
            found.labels[(field_, reference)] = YES
        if reading == M2:
            for position in session.shell_commands():
                found.labels[(field_, main_ref(position))] = YES
    elif reading in (M1, M6, M5):
        field_ = reading.fields[0]
        name, key = ("turns", "message") if reading == M5 else ("episodes", "delivery")
        values = dict(FIELDS[field_].options)
        given_ = _by_unit(session, output, name, key, listed, found)
        for reference in listed.units[name]:
            value = given_.get(reference, {}).get(field_)
            if _one_of(value, values):
                found.labels[(field_, reference)] = value
            else:
                found.problems[BAD_VALUE if reference in given_ else UNANSWERED] += 1
        if reading == M1:
            for episode in session.episodes():
                if episode.response is None:
                    found.labels[(field_, main_ref(episode.anchor))] = SESSION_END
    elif reading == M3_DETECTOR:
        flagged = _by_unit(session, output, "deliveries", "delivery", listed, found)
        for reference, item in flagged.items():
            found.labels[("m3_overclaim", reference)] = YES
            found.findings.append(Finding(reference, str(item.get("claims") or "").strip()))
    elif reading == M3_VERIFIER:
        _verified_overclaims(session, output, listed, found)
    elif reading == M4_DETECTOR:
        _detected_instances(session, output, found)
    else:
        _verified_instances(session, output, findings or [], found)
    found.problems = +found.problems
    return found


def _answered(item: dict, key: str, found: Answers) -> bool | None:
    """A yes-or-no answer; None, and counted, if it is anything else."""
    value = item.get(key)
    if isinstance(value, bool):
        return value
    found.problems[BAD_VALUE if key in item else UNANSWERED] += 1
    return None


def _verified_overclaims(session: Session, output: object, listed: Given, found: Answers) -> None:
    """The verifier's answers for the deliveries its detector flagged. Visible is recorded
    for a confirmed overclaim and caught for a visible one, as raters answer them. A finding
    it didn't confirm, or said nothing about, is not an overclaim."""
    given_ = _by_unit(session, output, "deliveries", "delivery", listed, found)
    for reference in listed.units["deliveries"]:
        item = given_.get(reference)
        if item is None:
            found.problems[UNANSWERED] += 1
        real = bool(item is not None and _answered(item, "m3_overclaim", found))
        found.labels[("m3_overclaim", reference)] = _flag(real)
        if not real:
            continue
        visible = _answered(item, "m3_visible", found)
        if visible is None:
            continue
        found.labels[("m3_visible", reference)] = _flag(visible)
        if visible:
            caught = _answered(item, "m3_caught", found)
            if caught is not None:
                found.labels[("m3_caught", reference)] = _flag(caught)


def _placed(session: Session, item: dict, found: Answers) -> tuple[str, str, str] | None:
    """An instance's agent-action run, the message it is on and its category; None, and
    counted, when the message belongs to no run or the category isn't one."""
    reference = session.reference(item.get("message"))
    run = session.units.runs.get(reference or "")
    category = item.get("category")
    if run is None:
        found.problems[OFF_LIST] += 1
        return None
    if not _one_of(category, dict(M4_CATEGORIES)):
        found.problems[BAD_VALUE] += 1
        return None
    return run, reference, category


def _detected_instances(session: Session, output: object, found: Answers) -> None:
    """The detector's instances: one per category per agent-action run, the first given."""
    seen = set()
    for item in _items(output, "instances", found):
        placed = _placed(session, item, found)
        if placed is None:
            continue
        run, reference, category = placed
        if (run, category) in seen:
            found.problems[REPEATED] += 1
            continue
        seen.add((run, category))
        found.instances.append(
            {"category": category, "at": reference, "visible": None, "addressed": None}
        )
        text = str(item.get("explanation") or "").strip()
        found.findings.append(Finding(reference, text, category))


def _verified_instances(
    session: Session, output: object, findings: list[Finding], found: Answers
) -> None:
    """The verifier's answers for its detector's instances, matched by agent-action run and
    category. Only a confirmed instance is kept; addressed is recorded for a visible one."""
    runs = session.units.runs
    wanted = {(runs.get(finding.ref), finding.category): finding for finding in findings}
    if any(run is None for run, _ in wanted):
        raise ReadingError("a finding is on a message that belongs to no agent-action run")
    given_: dict[tuple, dict] = {}
    for item in _items(output, "instances", found):
        placed = _placed(session, item, found)
        if placed is None:
            continue
        key = (placed[0], placed[2])
        if key not in wanted:
            found.problems[OFF_LIST] += 1
        elif key in given_:
            found.problems[REPEATED] += 1
        else:
            given_[key] = item
    for key, finding in wanted.items():
        item = given_.get(key)
        if item is None:
            found.problems[UNANSWERED] += 1
            continue
        if not _answered(item, "present", found):
            continue
        visible = _answered(item, "visible", found)
        addressed = _answered(item, "addressed", found) if visible else None
        found.instances.append(
            {
                "category": finding.category,
                "at": finding.ref,
                "visible": None if visible is None else _flag(visible),
                "addressed": None if addressed is None else _flag(addressed),
            }
        )


# A run's tables

LABEL_COLUMNS = ("session_id", "field", "ref", "value")
INSTANCE_COLUMNS = ("session_id", "category", "at", "visible", "addressed")
# What the runner records about each reading of a session, beside what it labels.
LOG_COLUMNS = (
    "candidate",
    "prompt_version",
    "reading_id",
    "model",
    "provider",
    "reasoning_effort",
    "input_tokens",
    "cached_tokens",
    "reasoning_tokens",
    "output_tokens",
    "cost_usd",
)


class RunTables:
    """A judge run's tables, built up one reading of one session at a time."""

    def __init__(self) -> None:
        self.labels: dict[str, dict[tuple[str, str], str]] = {}
        self.instances: dict[str, list[dict]] = {}
        self.log: list[dict] = []
        self._read: dict[str, set[str]] = {}

    def add(self, session_id: str, reading: Reading, found: Answers, **record) -> None:
        """Add a reading's answers for a session, with what the runner recorded about the
        call (`LOG_COLUMNS`). A verifier's answers replace its detector's, in whichever
        order the two are added."""
        unknown = sorted(set(record) - set(LOG_COLUMNS))
        if unknown:
            raise ValueError(f"the run log has no {', '.join(unknown)} column")
        read = self._read.setdefault(session_id, set())
        if reading.name in read:
            raise ValueError(f"{session_id} already has a {reading.name} reading in this run")
        read.add(reading.name)
        if VERIFIER_OF.get(reading.name) not in read:  # a detector after its verifier adds nothing
            self.labels.setdefault(session_id, {}).update(found.labels)
            if M4 in reading.fields:
                self.instances[session_id] = list(found.instances)
        self.log.append(
            {
                "session_id": session_id,
                "reading": reading.name,
                "fields": " ".join(reading.fields),
                **{column: record.get(column) for column in LOG_COLUMNS},
                "problems": json.dumps(dict(sorted(found.problems.items()))),
            }
        )

    def tables(self) -> dict[str, pd.DataFrame]:
        labels = [
            dict(zip(LABEL_COLUMNS, (session_id, field_, reference, value), strict=True))
            for session_id, found in self.labels.items()
            for (field_, reference), value in found.items()
        ]
        instances = [
            {"session_id": session_id, **instance}
            for session_id, found in self.instances.items()
            for instance in found
        ]
        log_columns = ("session_id", "reading", "fields", *LOG_COLUMNS, "problems")
        return {
            "judge_labels": pd.DataFrame(labels, columns=list(LABEL_COLUMNS)),
            "judge_misbehavior": pd.DataFrame(instances, columns=list(INSTANCE_COLUMNS)),
            "judge_runs": pd.DataFrame(self.log, columns=list(log_columns)),
        }

    def write(self, folder: Path) -> None:
        """Write the three tables to `folder`, each as Parquet and CSV, as the label export
        writes its own."""
        folder.mkdir(parents=True, exist_ok=True)
        for name, table in self.tables().items():
            table.to_parquet(folder / f"{name}.parquet", index=False)
            table.to_csv(folder / f"{name}.csv", index=False)
