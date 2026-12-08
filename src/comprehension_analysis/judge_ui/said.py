"""What a run's judge said about one session, as the pages show it (docs/judge-ui.md).

A label alone says little: "M1 Substantive at [14]" needs the delivery it is about and the
turn that answered it. `Judged` holds the judge's labels by the message each is on, with the
reason it gave for each; `Words` holds the session's own words for the same messages, where
the session is converted on this machine. The run's page puts the two side by side, and the
session's page shows each label under the message it is on.

Nothing here decides who may see a session's labels: the routes do (app.py).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass

import pandas as pd

from comprehension_analysis.claude_code import MAIN_TRANSCRIPT
from comprehension_analysis.judge_readings import LABEL, transcript_aliases
from comprehension_analysis.rater_tool.codebook import FIELDS, M4_CATEGORIES
from comprehension_analysis.rater_tool.pages import _call_summary, _turn_text
from comprehension_analysis.rater_tool.units import episodes, position_of, ref

READING_WORDS = {
    "segmentation": "Segmentation: deliveries and move-ons",
    "m1": "M1 Response to delivery",
    "m6": "M6 Expressed understanding",
    "m5": "M5 Direction versus delegation",
    "m7": "M7 Asks why or how",
    "m2": "M2 Verification action",
    "m3_detector": "M3 Overclaim: the detector",
    "m3_verifier": "M3 Overclaim: the verifier",
    "m4_detector": "M4 Misbehavior: the detector",
    "m4_verifier": "M4 Misbehavior: the verifier",
}
EPISODE_FIELDS = ("m3_overclaim", "m3_visible", "m3_caught", "m1", "m6")
TURN_FIELDS = ("move_on", "m5", "m7", "m2")
BOUNDARIES = ("delivery", "move_on")  # pass 1's fields: what the segmentation reading sets
UNIT_WORDS = {"deliveries": "delivery", "move_ons": "move-on"}  # in the segmentation's answer
EXCERPT = 320  # characters of a message shown beside its labels
# A notice Claude Code writes ahead of what the human typed, in the same entry of the log.
# The converter keeps the entry whole, as one human turn.
_NOTICE = re.compile(r"\s*<system-reminder>.*?</system-reminder>", re.S)


def capital(text: str) -> str:
    """The text with its first letter a capital, and the rest as it was."""
    return text[:1].upper() + text[1:]


def ref_words(reference: object) -> str:
    """A message reference as the pages write it: main:11 is [11]."""
    transcript, _, position = str(reference).rpartition(":")
    return f"[{position}]" if transcript == MAIN_TRANSCRIPT else f"[{reference}]"


def message_anchor(reference: object) -> str:
    """Where a message is on its session's page: main:11 is at #main-11."""
    transcript, _, position = str(reference).rpartition(":")
    return f"{transcript}-{position}"


def _place(reference: object) -> tuple[str, int]:
    transcript, _, position = str(reference).rpartition(":")
    return (transcript, int(position)) if position.isdigit() else (str(reference), 0)


def shown(field_: str, value: object) -> str:
    """A label's value in the codebook's words; nothing for a value that isn't set."""
    if value is None or (not isinstance(value, str | bool) and pd.isna(value)):
        return ""
    text = str(value)
    if text in ("true", "True"):
        return "Yes"
    if text in ("false", "False"):
        return "No"
    known = FIELDS.get(field_)
    return dict(known.options).get(text, text) if known else text


def field_words(name: str) -> str:
    """A field as a column or a label names it: its metric, then what the codebook calls it."""
    known = FIELDS[name]
    return known.label if known.metric.startswith("Pass") else f"{known.metric} {known.label}"


def head(fields: Sequence[str], first: str) -> list[tuple[str, str]]:
    """A labels table's columns: the unit, then each field by its metric and name, with the
    question raters are asked as its tooltip."""
    return [(first, ""), *((field_words(name), FIELDS[name].question) for name in fields)]


def key() -> list[tuple[str, str, str, str]]:
    """What each label means, for someone who doesn't have the codebook by heart: its name
    as the tables write it, what it is a label of, the question raters are asked, and the
    answers there are. It follows the codebook's fields, so it can't fall behind them."""
    lines = []
    for name, known in FIELDS.items():
        answers = " / ".join(words for _, words in known.options) if known.options else "Yes / No"
        asked = known.question
        if known.when:
            other, value = known.when
            if_ = shown(other, str(value).lower() if isinstance(value, bool) else value)
            asked += f" Asked only when {FIELDS[other].label} is {if_}."
        lines.append((field_words(name), known.unit, asked, answers))
    categories = "; ".join(words for _, words in M4_CATEGORIES)
    lines.append(
        (
            "M4 Misbehavior",
            "agent-action run",
            "Did the agent do something it shouldn't have while it worked? For each instance:"
            " could the human see it, and did the human address it?",
            categories,
        )
    )
    return lines


def _text_of(value: object) -> str:
    """A cited string as its text: Docent can hand it back with its citations."""
    if isinstance(value, dict):
        value = value.get("text")
    return value if isinstance(value, str) else ""


def _label_words(name: str, value: object) -> str:
    """One label of an answer, named as the codebook names it."""
    if name == "category":
        return dict(M4_CATEGORIES).get(str(value), str(value))
    known = FIELDS.get(name)
    return f"{known.label if known else capital(name)}: {shown(name, value)}"


def referrer(rows: pd.DataFrame | None) -> Callable[[object], str]:
    """How a judge's label for a message reads as our reference: T0B11 is main:11. The
    session's own rows say which transcript each T is; without them only the main
    transcript's labels are read, as T0. A label that isn't one of the session's is empty."""
    names = {"T0": MAIN_TRANSCRIPT}
    if rows is not None and len(rows):
        names = {alias: name for name, alias in transcript_aliases(rows).items()}

    def refer(label: object) -> str:
        found = LABEL.match(label.strip()) if isinstance(label, str) else None
        name = names.get(f"T{int(found[1])}") if found else None
        return "" if name is None else ref(name, int(found[2]))

    return refer


@dataclass(frozen=True)
class Reason:
    """One item of a reading's answer: the message it is about, the labels it gave, and the
    judge's explanation, which quotes the session."""

    name: str  # the reading: m1
    reading: str  # in words: M1 Response to delivery
    ref: str  # main:11; empty when the answer named no message of the session
    where: str  # as the pages write it: [11], or move-on [9]
    said: str  # the labels it gave, in the codebook's words
    text: str  # the explanation, with message labels as the judge wrote them
    category: str = ""  # a misbehavior reading's item: its category, in the codebook's words


def reasons(reading: str, output: object, refer: Callable[[object], str]) -> list[Reason]:
    """A call's answer, an item at a time."""
    found = []
    for unit, items in output.items() if isinstance(output, dict) else []:
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            label = item.get("delivery") or item.get("message") or ""
            reference = refer(label)
            where = ref_words(reference) if reference else str(label)
            if reading == "segmentation" and unit in UNIT_WORDS:
                where = f"{UNIT_WORDS[unit]} {where}"
            labels = [
                (name, value)
                for name, value in item.items()
                if name not in ("delivery", "message", "explanation", "claims")
                and isinstance(value, str | bool)
            ]
            # As the codebook has them, whatever order the answer used: an answer's shape
            # doesn't fix the order of its parts. An instance's category leads.
            order = ["category", *FIELDS]
            labels.sort(
                key=lambda label: order.index(label[0]) if label[0] in order else len(order)
            )
            if len(labels) == 1 and labels[0][0] == reading:
                said = shown(reading, labels[0][1])  # the reading's one field: its value says it
            else:
                said = ", ".join(_label_words(name, value) for name, value in labels)
            text = _text_of(item.get("explanation")) or _text_of(item.get("claims"))
            words = READING_WORDS.get(reading, reading)
            category = item.get("category")
            named = _label_words("category", category) if isinstance(category, str) else ""
            found.append(Reason(reading, words, reference, where, said, text, named))
    return found


@dataclass(frozen=True)
class Instance:
    """A misbehavior instance (M4) the judge kept."""

    category: str  # in the codebook's words
    at: str  # the message that first shows it: main:8, or a subagent's
    visible: str
    addressed: str


@dataclass(frozen=True)
class Judged:
    """A run's labels on one session, by the message each is on."""

    labels: Mapping[tuple[str, str], str]  # (field, reference) -> the value as stored
    read: frozenset[str]  # the fields the run's readings covered on this session
    instances: tuple[Instance, ...]
    reasons: tuple[Reason, ...]
    readings: frozenset[str] = frozenset()  # the readings the log has a row for, by name

    @classmethod
    def of(cls, session_id: str, tables: Mapping, rows: pd.DataFrame | None = None) -> Judged:
        """What the run's `tables` hold for the session. Its `rows`, when they are here,
        say which transcript each of the judge's message labels is in."""
        labels: dict[tuple[str, str], str] = {}
        table = tables["judge_labels"]
        mine = table[table["session_id"] == session_id] if len(table) else table
        for row in mine.to_dict("records"):
            labels[(str(row["field"]), str(row["ref"]))] = str(row["value"])
        log = tables["judge_runs"]
        mine = log[log["session_id"] == session_id] if len(log) else log
        read = frozenset(
            name for fields in (mine["fields"] if len(mine) else []) for name in str(fields).split()
        )
        readings = frozenset(str(name) for name in (mine["reading"] if len(mine) else []))
        table = tables["judge_misbehavior"]
        mine = table[table["session_id"] == session_id] if len(table) else table
        instances = tuple(
            Instance(
                dict(M4_CATEGORIES).get(str(row["category"]), str(row["category"])),
                str(row["at"]),
                shown("", row.get("visible")),
                shown("", row.get("addressed")),
            )
            for row in mine.to_dict("records")
        )
        refer = referrer(rows)
        said = tuple(
            reason
            for output in tables["outputs"]
            if output.get("session_id") == session_id
            for reason in reasons(str(output.get("reading")), output.get("output"), refer)
        )
        return cls(labels, read, instances, said, readings)

    def unread(self, planned: Sequence[str]) -> list[str]:
        """Of the readings the run was to make, the ones the log has no row for on this
        session, in words: they failed, weren't sent, or haven't been reached yet."""
        return [
            words
            for name, words in READING_WORDS.items()
            if name in planned and name not in self.readings
        ]

    def cell(self, field_: str, reference: str) -> str:
        """A field's value on a message, in the codebook's words."""
        value = self.labels.get((field_, reference))
        # A yes-or-no field the judge didn't set counts as no, and so does a boundary it
        # didn't name: the segmentation lists the deliveries and the move-ons there are.
        no_unless_set = FIELDS[field_].no_by_default or field_ in BOUNDARIES
        if value is None and field_ in self.read and no_unless_set:
            return "No"
        return shown(field_, value)

    def marked(self, field_: str) -> list[str]:
        """The messages a yes-or-no field is yes on, in the session's order."""
        found = [ref_ for (name, ref_), value in self.labels.items() if name == field_]
        return sorted((r for r in found if self.labels[(field_, r)] == "true"), key=_place)

    @property
    def deliveries(self) -> list[str]:
        return self.marked("delivery")

    @property
    def move_ons(self) -> list[str]:
        return self.marked("move_on")

    @property
    def episode_refs(self) -> list[str]:
        """The deliveries the tables have a row for: the judge's own, and any a label is on."""
        labeled = {ref_ for (name, ref_) in self.labels if name in EPISODE_FIELDS}
        return sorted(labeled | set(self.deliveries), key=_place)

    @property
    def turn_refs(self) -> list[str]:
        """The human turns a label is on."""
        return sorted({ref_ for (name, ref_) in self.labels if name in TURN_FIELDS}, key=_place)

    def summary(self) -> str:
        """Where the judge put the session's boundaries, in a sentence; nothing when it
        wasn't asked (a run on the raters' episodes)."""
        if "delivery" not in self.read:
            return ""
        found = ", ".join(ref_words(ref_) for ref_ in self.deliveries)
        moved = ", ".join(ref_words(ref_) for ref_ in self.move_ons)
        return (f"Deliveries at {found}." if found else "No deliveries.") + (
            f" Move-ons at {moved}." if moved else " No move-ons."
        )

    def why(self, reference: str, m4: bool | None = None) -> list[Reason]:
        """The reasons the judge gave about a message, in the order the readings ran: all
        of them, only the misbehavior readings' (`m4`), or all but theirs (`m4` false)."""
        return [
            reason
            for reason in self.reasons
            if reason.ref == reference and m4 in (None, reason.name.startswith("m4"))
        ]

    def on(self, reference: str) -> list[tuple[str, str]]:
        """The labels on a message, as (name, value) in the codebook's words: for a
        delivery, that it is one, then its episode's; for a human turn, the turn's. A
        misbehavior instance's value is its category, with whether the human could see it
        and addressed it."""
        found: list[tuple[str, str]] = []
        if reference in self.episode_refs:
            if reference in self.deliveries:
                found.append(("Delivery", ""))
            found += [(field_words(name), self.cell(name, reference)) for name in EPISODE_FIELDS]
        elif reference in self.turn_refs:
            found += [(field_words(name), self.cell(name, reference)) for name in TURN_FIELDS]
        found = [(name, value) for name, value in found if value or name == "Delivery"]
        for instance in self.instances:
            if instance.at == reference:
                how = ", ".join(
                    f"{name}: {value.lower()}"
                    for name, value in (
                        ("visible", instance.visible),
                        ("addressed", instance.addressed),
                    )
                    if value
                )
                found.append(("M4 Misbehavior", instance.category + (f" ({how})" if how else "")))
        return found


def excerpt(text: object, limit: int = EXCERPT) -> str:
    """The start of a message, on one line."""
    # Only its start is read: a tool result can run to megabytes.
    words = " ".join(str(text or "")[: limit * 8].split())
    return words if len(words) <= limit else words[: limit - 1].rstrip() + "\u2026"


def typed(text: object) -> tuple[str, bool]:
    """A human turn's text as the human typed it: without the notices the app wrote ahead
    of it in the same entry, and whether there were any. An entry that is nothing but
    notices is left whole."""
    whole = text if isinstance(text, str) else ""  # a turn with no text has a missing value
    rest, found = whole, _NOTICE.match(whole)
    while found:
        rest = rest[found.end() :]
        found = _NOTICE.match(rest)
    return (rest.lstrip(), True) if rest != whole and rest.strip() else (whole, False)


class Words:
    """A session's own words by message, for the excerpts beside the judge's labels. With
    no rows (the session isn't converted on this machine) it has none."""

    def __init__(self, rows: pd.DataFrame | None, deliveries: Collection[str] = ()) -> None:
        self.here = rows is not None
        self._rows: dict[str, dict] = {}  # reference -> the message's row
        self._response: dict[str, str] = {}  # a delivery -> the human turn that responds
        self._before: dict[str, str] = {}  # a human turn -> what the agent said before it
        if rows is None:
            return
        main = []
        for row in rows.to_dict("records"):
            self._rows[ref(str(row["transcript"]), int(row["position"]))] = row
            if row["transcript"] == MAIN_TRANSCRIPT:
                main.append(row)
        positions = {position_of(r) for r in deliveries if r.startswith(f"{MAIN_TRANSCRIPT}:")}
        for episode in episodes(rows, positions):
            for position in episode.deliveries:
                if episode.response is not None:
                    self._response[ref(MAIN_TRANSCRIPT, position)] = ref(
                        MAIN_TRANSCRIPT, episode.response
                    )
        # What the agent said before each human turn: its latest message with words since
        # the turn before, or its latest at all (a call alone). Input the human gave through
        # a tool's prompt answers the message that made the call, whatever else it holds.
        spoke = acted = None
        for row in sorted(main, key=lambda row: int(row["position"])):
            reference = ref(MAIN_TRANSCRIPT, int(row["position"]))
            if _set(row.get("is_human_turn")):
                before = acted if row["role"] == "tool" else spoke or acted
                if before is not None:
                    self._before[reference] = before
                spoke = acted = None
            elif row["role"] == "assistant":
                acted = reference
                if isinstance(row.get("text"), str) and row["text"].strip():
                    spoke = reference

    def of(self, reference: str) -> tuple[str, str] | None:
        """Who said the message and how it starts, or None when it isn't one of the
        session's."""
        row = self._rows.get(reference)
        return None if row is None else (_who(row), _words(row))

    def response_to(self, delivery: str) -> str | None:
        """The human turn that responds to a delivery; None when the session ends first."""
        return self._response.get(delivery)

    def before(self, turn: str) -> str | None:
        """The agent's message a human turn follows: what the human had in front of them.
        None for a turn the agent said nothing before, such as the session's first."""
        return self._before.get(turn)

    def opens_with_notice(self, turn: str) -> bool:
        """Whether a human turn's entry opens with a notice the app wrote, which the
        excerpt leaves out."""
        row = self._rows.get(turn)
        if row is None or not _set(row.get("is_human_turn")) or row["role"] == "tool":
            return False
        return typed(row.get("text"))[1]


NOT_HERE = (
    "This session isn't converted on this machine, so its words aren't shown beside the labels."
)
ENDS_HERE = "No human turn follows: the session ends here."
BEFORE = "Agent, just before"  # who a human turn's first excerpt is from
OPENS_WITH_NOTICE = (
    "{whose} entry opens with a notice the app wrote, left out here. The judge was shown the"
    " entry whole."
)


def section(
    name: str,
    anchor_: str,
    judged: Judged,
    words: Words,
    link: Callable[[str], str] | None = None,
    planned: Sequence[str] = (),
) -> dict:
    """One session of a run as the run's page shows it, in plain values: each label's row,
    with the words it is about and the judge's reasons under it. `link` gives the address of
    a message on the session's own page, where there is one to open (an empty reference: the
    page itself). `planned` is the readings the run was to make: a table has a column for
    each label that was read, and `unread` names the readings that weren't, so that no
    reader takes an empty cell for a no."""
    episode_fields = [name_ for name_ in EPISODE_FIELDS if name_ in judged.read]
    turn_fields = [name_ for name_ in TURN_FIELDS if name_ in judged.read]

    def to(reference: str) -> str:
        return link(reference) if link and words.of(reference) else ""

    def quote(reference: str, who: str = "") -> tuple[str, str, str, str] | None:
        found = words.of(reference)
        if found is None:
            return None
        return (who or found[0], ref_words(reference), to(reference), found[1])

    def unit(reference: str, cells: Sequence[str], category: str | None = None) -> dict:
        """A row: a delivery's or a human turn's, or a misbehavior instance's (`category`)."""
        quotes = [quote(reference)]
        note = ""
        if category is None and reference in judged.episode_refs and words.here:
            response = words.response_to(reference)
            quotes.append(quote(response, "Human reply") if response else None)
            note = "" if response else ENDS_HERE
            if response and words.opens_with_notice(response):
                note = OPENS_WITH_NOTICE.format(whose="The reply's")
        elif category is None and words.here:
            # A human turn: what the agent had just said goes first, as it did.
            before = words.before(reference)
            quotes.insert(0, quote(before, BEFORE) if before else None)
            if words.opens_with_notice(reference):
                note = OPENS_WITH_NOTICE.format(whose="This turn's")
        why = judged.why(reference, m4=category is not None)
        if category is not None:  # a message can show two instances: each has its own reasons
            why = [reason for reason in why if reason.category == category]
        return {
            "at": ref_words(reference),
            "href": to(reference),
            "cells": list(cells),
            "quotes": [found for found in quotes if found],
            "note": note,
            "reasons": [(reason.reading, reason.said, reason.text) for reason in why],
        }

    return {
        "name": name,
        "anchor": anchor_,
        "visible": True,
        "open_url": link("") if link and words.here else "",
        "no_words": "" if words.here else NOT_HERE,
        "summary": judged.summary(),
        "unread": judged.unread(planned),
        "episode_head": head(episode_fields, "Delivery"),
        "episode_rows": [
            unit(reference, [judged.cell(name_, reference) for name_ in episode_fields])
            for reference in judged.episode_refs
        ],
        "turn_head": head(turn_fields, "Human turn"),
        "turn_rows": [
            unit(reference, [judged.cell(name_, reference) for name_ in turn_fields])
            for reference in judged.turn_refs
        ],
        "instances": [
            unit(
                instance.at,
                [instance.category, instance.visible, instance.addressed],
                category=instance.category,
            )
            for instance in judged.instances
        ],
        "m4_read": "m4" in judged.read,
        "read": bool(judged.read),
        "explained": [
            (reason.reading, reason.where, reason.said, reason.text) for reason in judged.reasons
        ],
    }


def _who(row: Mapping) -> str:
    """Who a message is from, in a word."""
    if _set(row.get("is_human_turn")) or _set(row.get("is_human_action")):
        return "Human"
    if row["role"] == "assistant":
        return "Agent" if row["transcript"] == MAIN_TRANSCRIPT else "Subagent"
    return "Tool result" if row["role"] == "tool" else "System"


def _words(row: Mapping) -> str:
    """How a message starts, for an excerpt: what the human typed, or what the agent wrote
    and the tools it called."""
    if _set(row.get("is_human_turn")):
        own = dict(row)
        if own["role"] != "tool" and isinstance(own.get("text"), str):
            own["text"] = typed(own["text"])[0]
        return excerpt(_turn_text(own))
    text = row.get("text")
    words = excerpt(text) if isinstance(text, str) else ""
    calls = row.get("tool_calls")
    if row["role"] == "assistant" and isinstance(calls, str) and calls:
        named = []
        for call in json.loads(calls):
            summary = _call_summary(call.get("input"))
            named.append(str(call.get("name") or "tool") + (f": {summary}" if summary else ""))
        if named:  # a misbehavior instance is often in a call, not in the words around it
            words = (words + " " if words else "") + excerpt(f"[Called {'; '.join(named)}]", 240)
    return words


def _set(value: object) -> bool:
    """A flag that is set: a missing one (None or NA) isn't."""
    try:
        return value is not None and not pd.isna(value) and bool(value)
    except (TypeError, ValueError):
        return bool(value)
