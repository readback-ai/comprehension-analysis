"""Check that a judge's quotes are in the messages it cites (#185).

    uv run check-quotes data/judge-runs/gpt-6.1-sol-v0-20261201T101500Z

A judge backs each label with an explanation that cites the messages it rests on, and can
quote them: `[T0B42:<RANGE>the words quoted</RANGE>]` (docs/judge-readings.md). A run checks
that each label is on a unit the judge was given. It doesn't check the quote, so a made-up or
misplaced one would go unnoticed. This does, in plain code and with no model call. Every
citation in a run's explanations gets one of four results:

- `found`: the message cited holds the words quoted;
- `found in another message`: it doesn't, and another message of the session does;
- `not found`: no message of the session holds them;
- `no quote given`: the citation names a message and quotes nothing.

A message holds a quote when the words are in what the judge is shown of it: its text, its
reasoning, and its tool calls' names and inputs. Three differences are allowed for, because
a faithful quote can have them: white space, typographic quote marks, and JSON escapes (a
tool call's input is shown as JSON, where a new line is written `\\n`). Letter case and
punctuation have to match, and a quote shortened with an ellipsis isn't found.

This shows that the evidence exists. It doesn't show that the evidence supports the label.
The check only reports: no label is dropped for a quote that isn't found.

`run-judge` runs it when a run ends, and the command runs it on a run made before. Both
write `quotes.csv` in the run's folder, a row for each citation with no words of the session
in it, and say how many quotes were found, by reading, next to what the reading cost.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from comprehension_analysis.config import load_settings
from comprehension_analysis.judge_readings import READINGS, output_schema, transcript_aliases

FOUND = "found"
ELSEWHERE = "found in another message"
NOT_FOUND = "not found"
NO_QUOTE = "no quote given"
RESULTS = (FOUND, ELSEWHERE, NOT_FOUND, NO_QUOTE)

OUTPUTS = "outputs.jsonl"  # a run's outputs, as run-judge writes them
QUOTES = "quotes.csv"  # what this writes beside them
COLUMNS = ("session_id", "reading", "cited", "result", "found_at")
# What is counted for each reading, in the order the summary has it.
COUNTED = ("explanations", "uncited", *RESULTS, "cost_usd")

# A citation: a message's label in brackets, with or without the words quoted from it.
CITATION = re.compile(r"\[(T\d{1,9}B\d{1,9})(?::<RANGE>(.*?)</RANGE>)?\]", re.S)
LABEL = re.compile(r"^T(\d+)B(\d+)$")
# A typographic quote mark reads as the plain one.
MARKS = str.maketrans("“”„‟«»″‘’‚‛′", '"""""""\'\'\'\'\'')
ESCAPE = re.compile(r'\\(u[0-9a-fA-F]{4}|["\\/bfnrt])')
ESCAPED = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}


def _cited_fields() -> frozenset[str]:
    """The fields of the readings' items that hold citations, as their schemas mark them."""
    names: set[str] = set()
    for reading in READINGS.values():
        for listed in output_schema(reading)["properties"].values():
            properties = listed["items"]["properties"]
            names |= {name for name, kind in properties.items() if kind.get("citations")}
    return frozenset(names)


CITED = _cited_fields()


def _unescaped(text: str) -> str:
    """Text with each JSON escape read as what it stands for."""

    def read(found: re.Match) -> str:
        code = found[1]
        return chr(int(code[1:], 16)) if code.startswith("u") else ESCAPED[code]

    return ESCAPE.sub(read, text)


def _plain(text: str) -> str:
    """Text with a typographic quote mark as the plain one, and each run of white space as
    one space."""
    return " ".join(text.translate(MARKS).split())


def _forms(text: str) -> tuple[str, ...]:
    """The ways a text can be written that count as the same words: as it is, and with its
    JSON escapes read."""
    as_written, read = _plain(text), _plain(_unescaped(text))
    return (as_written,) if read == as_written else (as_written, read)


def holds(text: str, quote: str) -> bool:
    """Whether `text` holds the words of `quote`, allowing for white space, typographic
    quote marks and JSON escapes. Nothing holds an empty quote."""
    wanted = [form for form in _forms(quote) if form]
    return any(form in within for within in _forms(text) for form in wanted)


def shown(row: Mapping) -> str:
    """What a judge is shown of a message and can quote: its text, its reasoning, and each
    tool call's name and input. An input is there as the JSON it is shown in. `holds` reads
    that JSON's escapes too, so a quote of what the JSON holds is held as well."""
    parts = [row.get("text"), row.get("reasoning")]
    calls = row.get("tool_calls")
    if isinstance(calls, str) and calls:
        for call in json.loads(calls):
            parts += [call.get("name"), json.dumps(call.get("input"), ensure_ascii=False)]
    return "\n".join(part for part in parts if isinstance(part, str) and part)


class Messages:
    """A session's messages, by the label a judge gives each (`T0B42`), as it is shown
    them."""

    def __init__(self, rows: pd.DataFrame) -> None:
        aliases = transcript_aliases(rows)
        self._rows = {
            f"{aliases[str(row['transcript'])]}B{int(row['position'])}": row
            for row in rows.to_dict("records")
        }
        self._forms: dict[str, tuple[str, ...]] = {}  # read as they are asked for

    def __contains__(self, label: str) -> bool:
        return label in self._rows

    def holds(self, label: str, quote: str) -> bool:
        """Whether the message of this label holds the quote. No message, no quote."""
        if label not in self._rows:
            return False
        if label not in self._forms:
            self._forms[label] = _forms(shown(self._rows[label]))
        wanted = [form for form in _forms(quote) if form]
        return any(form in within for within in self._forms[label] for form in wanted)

    def where(self, cited: str, quote: str) -> str | None:
        """The label of the message that holds a quote: the one cited if it does, else the
        nearest message of the same transcript that does, else the first of another
        transcript. None if no message of the session holds it."""
        if self.holds(cited, quote):
            return cited
        at = LABEL.match(cited)
        transcript, position = (int(at[1]), int(at[2])) if at else (-1, 0)

        def distance(label: str) -> tuple:
            other = LABEL.match(label)
            there, place = int(other[1]), int(other[2])
            if there == transcript:
                return (0, abs(place - position), place)
            return (1, there, place)

        for label in sorted(self._rows, key=distance):
            if label != cited and self.holds(label, quote):
                return label
        return None


@dataclass(frozen=True)
class Checked:
    """One citation of an explanation: the message cited, as the judge labels it, what the
    check found, and where the quote is when it isn't in the message cited."""

    cited: str
    result: str
    found_at: str = ""


def check(explanation: str, messages: Messages) -> list[Checked]:
    """Each citation in an explanation, in order, with what was found of its quote."""
    checked = []
    for found in CITATION.finditer(explanation or ""):
        cited, quote = found[1], found[2]
        if quote is None or not _plain(quote):
            checked.append(Checked(cited, NO_QUOTE))
            continue
        at = messages.where(cited, quote)
        if at == cited:
            checked.append(Checked(cited, FOUND))
        elif at is None:
            checked.append(Checked(cited, NOT_FOUND))
        else:
            checked.append(Checked(cited, ELSEWHERE, at))
    return checked


def explanations(output: object) -> Iterator[str]:
    """Every string of a reading's output that cites: each item's explanation, or the claims
    of the M3 detector's. Docent can hand such a string back as an object that holds the
    text and the citations it read from it."""
    if isinstance(output, Mapping):
        for name, value in output.items():
            if name in CITED:
                text = value.get("text") if isinstance(value, Mapping) else value
                if isinstance(text, str):
                    yield text
            else:
                yield from explanations(value)
    elif isinstance(output, list):
        for item in output:
            yield from explanations(item)


def check_outputs(
    outputs: Iterable[Mapping], sessions: Mapping[str, pd.DataFrame]
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Check every citation in a run's outputs (the rows of `outputs.jsonl`) against the
    sessions' messages.

    Returns a row for each citation (COLUMNS: no words of the session are in it), and a
    row for each reading in the run with what was counted (COUNTED): its explanations, how
    many of them cite nothing, the four results, and what the reading cost. A call that
    failed has no explanations. A session whose messages aren't in `sessions` can't be
    checked: its explanations aren't counted, and the summary's `unchecked` says how many of
    the reading's calls that left out."""
    rows = []
    counts: dict[str, Counter] = {}
    read: dict[str, Messages] = {}
    for call in outputs:
        reading, session_id = str(call["reading"]), str(call["session_id"])
        count = counts.setdefault(reading, Counter())
        cost = pd.to_numeric(call.get("cost_usd"), errors="coerce")
        count["cost_usd"] += 0.0 if pd.isna(cost) else float(cost)
        if call.get("output") is None:
            continue
        if session_id not in sessions:
            count["unchecked"] += 1
            continue
        if session_id not in read:
            read[session_id] = Messages(sessions[session_id])
        for explanation in explanations(call["output"]):
            found = check(explanation, read[session_id])
            count["explanations"] += 1
            count["uncited"] += not found
            for one in found:
                count[one.result] += 1
                rows.append((session_id, reading, one.cited, one.result, one.found_at))
    order = [name for name in READINGS if name in counts]
    order += sorted(set(counts) - set(order))
    summary = pd.DataFrame(
        [
            {"reading": name, **{key: counts[name][key] for key in (*COUNTED, "unchecked")}}
            for name in order
        ],
        columns=["reading", *COUNTED, "unchecked"],
    )
    return pd.DataFrame(rows, columns=list(COLUMNS)), summary


def _n(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def lines(summary: pd.DataFrame) -> list[str]:
    """What the check found, a line for each reading that has an explanation, then one for
    the run. Counts only."""
    if summary.empty or not int(summary["explanations"].sum()):
        return ["Quotes: no explanation to check."]
    out = ["Quotes in the explanations, checked against the messages they cite:"]
    rows = [row for row in summary.to_dict("records") if row["explanations"]]
    if len(rows) > 1:
        total = {key: sum(row[key] for row in rows) for key in (*COUNTED, "unchecked")}
        rows.append({"reading": "all", **total})
    for row in rows:
        quotes = row[FOUND] + row[ELSEWHERE] + row[NOT_FOUND]
        line = (
            f"  {row['reading']}: {_n(quotes, 'quote')}, {row[FOUND]} found,"
            f" {row[ELSEWHERE]} in another message, {row[NOT_FOUND]} not found;"
            f" {_n(row[NO_QUOTE], 'citation')} with no quote;"
            f" {row['uncited']} of {row['explanations']} explanations cite nothing;"
            f" ${row['cost_usd']:,.2f}"
        )
        out.append(line)
    unchecked = int(summary["unchecked"].sum())
    if unchecked:
        out.append(f"  not checked, the session's messages aren't here: {_n(unchecked, 'call')}")
    return out


def write_quotes(
    folder: Path, outputs: Iterable[Mapping], sessions: Mapping[str, pd.DataFrame]
) -> pd.DataFrame:
    """Check a run's outputs, write `quotes.csv` in its folder and return the summary."""
    checked, summary = check_outputs(outputs, sessions)
    checked.to_csv(folder / QUOTES, index=False)
    return summary


def read_outputs(folder: Path) -> list[dict]:
    """A run's outputs, as `run-judge` wrote them."""
    path = folder / OUTPUTS
    if not path.exists():
        raise SystemExit(f"{folder} has no {OUTPUTS}: it isn't a run's folder")
    with path.open(encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Check that the quotes in a judge run's explanations are in the messages"
        " they cite. No model is called."
    )
    parser.add_argument("runs", nargs="+", type=Path, help="run folders, as run-judge writes them")
    parser.add_argument("--messages", type=Path, help="the converted sessions' message files")
    args = parser.parse_args()
    messages = args.messages or load_settings().intermediate_dir / "messages"
    for folder in args.runs:
        outputs = read_outputs(folder)
        sessions = {}
        for session_id in sorted({str(call["session_id"]) for call in outputs}):
            path = messages / f"{session_id}.parquet"
            if path.exists():
                sessions[session_id] = pd.read_parquet(path)
        summary = write_quotes(folder, outputs, sessions)
        named = {
            (str(call.get("candidate") or "?"), str(call.get("prompt_version") or "?"))
            for call in outputs
        }
        who = "; ".join(f"{candidate}, prompts {version}" for candidate, version in sorted(named))
        print(f"{folder}: {who}" if who else str(folder))
        for line in lines(summary):
            print(line)
        print(f"  each citation's result is in {folder / QUOTES}")


if __name__ == "__main__":
    main()
