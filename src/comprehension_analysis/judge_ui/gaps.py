"""What a run was to read and didn't, as its page says it (docs/judge-ui.md).

A run reaches its end even when some of its readings don't come back: a call can fail, and a
reading that builds on another's answer isn't sent when that answer isn't there. The run's
record lists the failed calls, each with its error, and counts the readings that weren't
sent, by the runner's reason. Here they are put in words a reader can act on: which reading,
on which session, what Docent said, and what each unsent reading was waiting for.

Nothing here quotes a session: an error is Docent's or the provider's one line, cut short by
the runner, and a session goes by the name the pages give it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from comprehension_analysis.judge_runner import NOT_COMPLETED, PLAN_ID
from comprehension_analysis.judge_ui.said import READING_WORDS, capital

# A call that failed with its reading, as the runner records it: the reading's name in
# Docent, the plan, Docent's word on it, and the way to the plan, which the runner's cut can
# leave unfinished.
_PLAN_FAILURE = re.compile(
    rf"^{re.escape(NOT_COMPLETED)}: (?:.*?\bfailed in reading plan \S+|Reading plan \S+ failed):"
    r" (?P<said>.*?)(?:\.?\s*Open plan:.*)?$",
    re.S,
)
_NO_REASON = re.compile(r"^All \d+ reading result\(s\) failed\.?$")
# Why a reading wasn't sent, as the runner writes it after the reading's name.
_NO_DELIVERIES = "has no deliveries yet"
_NO_M1 = "has no M1 answers yet"
_NO_FINDINGS = re.compile(r"^no (\w+) answer to check$")


@dataclass(frozen=True)
class Trouble:
    """A line under "What didn't go through", with a way to more where there is one."""

    text: str
    link: tuple[str, str] | None = None  # the words of the link, and its address


def reading_words(name: object) -> str:
    """A reading as the pages name it."""
    return READING_WORDS.get(str(name), str(name))


def _listed(names: Sequence[str]) -> str:
    """Names in a row: A; A and B; A, B and C."""
    if len(names) <= 2:
        return " and ".join(names)
    return f"{', '.join(names[:-1])} and {names[-1]}"


def _sessions(count: int) -> str:
    return "1 session" if count == 1 else f"{count:,} sessions"


def _some(sessions: Sequence[str], most: int = 8) -> str:
    """Sessions by name, and past the first few by how many more there are."""
    if len(sessions) <= most:
        return _listed(sessions)
    return _listed([*sessions[:most], f"{len(sessions) - most:,} more"])


def plan_address(error: object, collection_url: str) -> str:
    """Docent's page for the plan a failed call's error names: under the run's collection.
    Empty when the error names none, or the collection has no page to give."""
    found = PLAN_ID.search(str(error))
    if not found or not collection_url.startswith("https://"):
        return ""
    return f"{collection_url.rstrip('/')}/analysis-plan/{found.group(1)}"


def failure_words(error: object) -> str:
    """A failed call's error as a sentence. One that failed with its whole reading says what
    Docent said of the reading, without the runner's wrapping or a cut-off address."""
    text = " ".join(str(error or "no reason given").split())
    found = _PLAN_FAILURE.match(text)
    if found is None:
        return capital(text if text.endswith((".", "!", "?")) else f"{text}.")
    said = found.group("said").strip().rstrip(".")
    if _NO_REASON.match(said):
        return f"Docent said the reading failed, and not why (“{said}”)."
    return f"Docent said the reading failed: “{said}”."


def _why_not_sent(reason: str, readings: Sequence[str], planned: Sequence[str]) -> str:
    """What the readings were waiting for, in a sentence; the runner's reason when it is one
    this page doesn't know."""
    each = "It" if len(readings) == 1 else "Each"
    if _NO_DELIVERIES in reason:
        missing = (
            "gave no answer" if "segmentation" in planned else "wasn't one of this run's readings"
        )
        return (
            f"{each} reads the session's deliveries, and the segmentation, which finds them,"
            f" {missing}."
        )
    if _NO_M1 in reason:
        return f"{each} reads the episodes M1 marked Substantive, and M1 gave no answer."
    if _NO_FINDINGS.match(reason):
        return f"{each} checks what its detector found, and the detector gave no answer."
    return reason if reason.endswith(".") else f"{reason}."


def troubles(about: Mapping, names: Mapping[int, str], collection_url: str = "") -> list[Trouble]:
    """The run's failed calls and unsent readings, a line for each kind. `names` is what
    the pages call each session, by its place in the run's list; `collection_url` is the
    run's collection in Docent, for someone who may open it (empty: no links)."""
    lines = []
    # Failed calls: one line for a reading's sessions that failed the same way.
    failed: dict[tuple[str, str], list[str]] = {}
    links: dict[tuple[str, str], str] = {}
    for failure in about.get("failed") or []:
        if not isinstance(failure, Mapping):
            continue
        key = (str(failure.get("reading")), failure_words(failure.get("error")))
        failed.setdefault(key, []).append(names.get(failure.get("session"), "a session"))
        links.setdefault(key, plan_address(failure.get("error"), collection_url))
    for (reading, said), sessions in failed.items():
        link = ("Open its plan in Docent", links[reading, said]) if links[reading, said] else None
        lines.append(
            Trouble(f"Failed: {reading_words(reading)}, on {_some(sessions)}. {said}", link)
        )
    # Unsent readings: one line for the readings that waited for the same thing, on as
    # many sessions.
    waiting: dict[tuple[str, int], list[tuple[str, str]]] = {}
    planned = [str(name) for name in about.get("readings") or []]
    for entry, count in _not_sent(about).items():
        reading, _, reason = entry.partition(": ")
        kind = next(
            (known for known in (_NO_DELIVERIES, _NO_M1) if known in reason),
            "findings" if _NO_FINDINGS.match(reason) else reason,
        )
        waiting.setdefault((kind, count), []).append((reading, reason))
    order = list(READING_WORDS)
    for (_, count), found in waiting.items():
        # As the readings run, whatever order the record lists them in.
        found.sort(key=lambda item: order.index(item[0]) if item[0] in order else len(order))
        readings = [reading for reading, _ in found]
        why = _why_not_sent(found[0][1], readings, planned)
        lines.append(
            Trouble(
                f"Not sent, for {_sessions(count)}:"
                f" {_listed([reading_words(reading) for reading in readings])}. {why}"
            )
        )
    return lines


def _not_sent(about: Mapping) -> dict[str, int]:
    """The run's unsent readings: the runner's reason, which starts with the reading's
    name, and on how many sessions."""
    counts = about.get("not_sent")
    found = {}
    for entry, count in counts.items() if isinstance(counts, Mapping) else []:
        try:
            found[str(entry)] = int(count)
        except (TypeError, ValueError):
            continue
    return found


NOT_ALL_READ = "Not everything was read."  # what the notice opens with


def notice(about: Mapping, done: int, sessions: int, *, can_go_on: bool) -> str:
    """What to say, after `NOT_ALL_READ`, at the top of a run that reached its end without
    all of its readings; empty when it has them all. `done` is how many readings the log
    has a row for, and `can_go_on` whether the page offers to run the same again in the same
    collection."""
    failures = about.get("failed")
    failed = len(failures) if isinstance(failures, list) else 0
    not_sent = sum(_not_sent(about).values())
    if not failed and not not_sent:
        return ""
    readings = len(about.get("readings") or [])
    planned = readings * sessions
    of = f"{done:,} of the run's {planned:,} readings came back"
    if sessions > 1:
        of += f" ({readings} on each of {sessions:,} sessions)"
    parts = []
    if failed:
        parts.append(f"{failed:,} failed")
    if not_sent:
        if not_sent == 1:
            parts.append("1 wasn't sent, because what it builds on wasn't there")
        else:
            parts.append(f"{not_sent:,} weren't sent, because what they build on wasn't there")
    said = (
        f"{of[0].upper()}{of[1:]}: {', and '.join(parts)}. A label that is missing below wasn't"
        " read, which isn't a No."
    )
    if can_go_on:
        said += (
            " Running these again in the same collection asks for what is missing: what was"
            " answered isn't asked or paid for again."
        )
    if failed:
        said += (
            " The cost here counts the calls that were answered: the provider may have charged"
            " for the failed ones too."
        )
    return said
