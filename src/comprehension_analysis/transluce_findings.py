"""Transluce's overselling findings, shown to raters in the rater tool (#99).

Transluce's reasoning cites messages of its own Docent transcript, as `[T0B470]` or
`[T0B470:<RANGE>quoted text</RANGE>]`. Docent numbers messages differently from our converter
(it keeps each tool call of one API message apart, and merges a slash command with its skill
body), so a citation is mapped onto our main transcript by content:

- the export stores a key for each Docent message: its tool-call IDs, the ID of the call a
  tool result answers, and a short hash of its text, never the text itself (`message_keys`);
- a message with tool-call IDs maps to our row with the same IDs, exactly;
- a message without them maps to the row with the same text hash between its mapped
  neighbors;
- a quote is looked up in our text: it moves a citation to a nearby message that holds it
  when the block's own message doesn't, and places a citation whose block can't be placed
  when exactly one message holds it.

A citation that none of these place is shown as unmatched, never guessed. Only raters see the
findings; our judges never do.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

from comprehension_analysis.claude_code import MAIN_TRANSCRIPT

LABELS_FILE = "overselling_labels.parquet"
REASONING_FILE = "overselling_reasoning.jsonl"
KEYS_DIR = "message_keys"  # one JSON file per run: transcript ID to its keys
# A citation in Transluce's reasoning: transcript, block, and an optional quoted range.
CITATION = re.compile(r"\[T(\d+)B(\d+)(?::<RANGE>(.*?)</RANGE>)?\]", re.S)
HASHED_CHARS = 64  # a message's text is keyed by a hash of its first characters
# How far from its block's placement a quote may move a citation, in messages.
QUOTE_REACH = 5
# The Docent transcript Transluce's citations are to: the session's main transcript, its only
# keyed one. (Every citation in the export is to T0.)
CITED_TRANSCRIPT = "0"


def message_keys(messages: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The key the export stores for each message of a Docent transcript, in order."""
    keys = []
    for message in messages:
        key: dict[str, Any] = {"role": message.get("role")}
        calls = [call["id"] for call in message.get("tool_calls") or [] if call.get("id")]
        if calls:
            key["calls"] = calls
        # A tool message answers one call; Docent's user messages can carry a list, never used.
        if isinstance(message.get("tool_call_id"), str):
            key["result"] = message["tool_call_id"]
        digest = text_hash(_docent_text(message.get("content")))
        if digest:
            key["text"] = digest
        keys.append(key)
    return keys


def text_hash(text: str | None) -> str | None:
    """A short hash of a text's first characters, whitespace collapsed; None for no text."""
    normal = " ".join(str(text or "").split())[:HASHED_CHARS]
    return hashlib.sha1(normal.encode()).hexdigest()[:12] if normal else None


def _docent_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(
        part.get("text") or ""
        for part in content or []
        if isinstance(part, Mapping) and part.get("type") == "text"
    )


@dataclass(frozen=True)
class Citation:
    """One citation in Transluce's reasoning, placed on our main transcript."""

    start: int  # where its tag starts and ends in the reasoning text
    end: int
    block: int  # Docent's message number
    quote: str | None
    position: int | None  # our main-transcript position; None when unmatched


def cite(text: str, keys: list[Mapping[str, Any]], rows: pd.DataFrame) -> list[Citation]:
    """Transluce's citations in `text`, in order, each placed on our main transcript.

    `keys` are the message keys of the run's Docent transcript; `rows` are our converted
    session (any transcripts; only main is used)."""
    main = rows[rows["transcript"] == MAIN_TRANSCRIPT]
    placed = _place_blocks(keys, main)
    searchable = {int(row["position"]): _searchable(row) for row in main.to_dict("records")}
    citations = []
    for match in CITATION.finditer(text or ""):
        block, quote = int(match.group(2)), match.group(3)
        position = None
        if match.group(1) == CITED_TRANSCRIPT:
            position = placed.get(block)
            if quote:
                position = _placed_by_quote(quote, position, searchable)
        citations.append(Citation(match.start(), match.end(), block, quote, position))
    return citations


def _placed_by_quote(quote: str, position: int | None, searchable: dict[int, str]) -> int | None:
    """A quoted citation's position. With its block placed: the block's message if it holds
    the quote, else the nearest message within QUOTE_REACH that does, else the block's
    placement. With its block unplaced: the one message holding the quote; if none or
    several do, unmatched."""
    needle = " ".join(quote.split())
    holding = [p for p, text in searchable.items() if needle and needle in text]
    if position is None:
        return holding[0] if len(holding) == 1 else None
    near = [p for p in holding if abs(p - position) <= QUOTE_REACH]
    if not near or position in near:
        return position
    return min(near, key=lambda p: abs(p - position))


def _searchable(row: Mapping[str, Any]) -> str:
    """A message's text, reasoning and tool-call input, whitespace collapsed."""
    parts = [str(row.get("text") or ""), str(row.get("reasoning") or "")]
    if isinstance(row.get("tool_calls"), str):
        parts += _strings([call.get("input") for call in json.loads(row["tool_calls"])])
    return " ".join(" ".join(parts).split())


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, Mapping):
        value = list(value.values())
    if isinstance(value, list):
        return [s for item in value for s in _strings(item)]
    return []


def _place_blocks(keys: list[Mapping[str, Any]], main: pd.DataFrame) -> dict[int, int]:
    """Docent block number to our main position, for the blocks that can be placed."""
    by_call: dict[str, int] = {}
    by_result: dict[str, int] = {}
    for row in main.to_dict("records"):
        position = int(row["position"])
        if row["role"] == "assistant" and isinstance(row.get("tool_calls"), str):
            for call in json.loads(row["tool_calls"]):
                by_call[call.get("id")] = position
        if row["role"] == "tool" and isinstance(row.get("tool_use_id"), str):
            by_result[row["tool_use_id"]] = position
    anchored = {}
    for block, key in enumerate(keys):
        for call in key.get("calls", []):
            if call in by_call:
                anchored[block] = by_call[call]
                break
        else:
            if isinstance(key.get("result"), str) and key["result"] in by_result:
                anchored[block] = by_result[key["result"]]

    # The rest by text, within the stretch between the placed blocks either side of them.
    by_text = _text_hashes(main)
    end = int(main["position"].max()) if len(main) else -1
    ceilings, ceiling = [end] * len(keys), end
    for block in range(len(keys) - 1, -1, -1):
        ceilings[block] = ceiling
        ceiling = anchored.get(block, ceiling)
    placed, floor = {}, -1
    for block, key in enumerate(keys):
        if block in anchored:
            placed[block] = floor = anchored[block]
            continue
        candidates = [
            position
            for position in by_text.get((key.get("role"), key.get("text")), [])
            if floor <= position <= ceilings[block]
        ]
        later = [position for position in candidates if position > floor]
        if later or candidates:
            placed[block] = floor = (later or candidates)[0]
    return placed


def _text_hashes(main: pd.DataFrame) -> dict[tuple[str, str], list[int]]:
    """(role, text hash) to our main positions, in order. A run of consecutive user rows is
    also hashed as one text, from each of its rows on, since Docent can merge them (a slash
    command with its skill body)."""
    rows = main.sort_values("position").to_dict("records")
    hashes: dict[tuple[str, str], list[int]] = {}
    for index, row in enumerate(rows):
        texts = [str(row.get("text") or "")]
        if row["role"] == "user":
            following = []
            for later in rows[index + 1 :]:
                if later["role"] != "user":
                    break
                following.append(str(later.get("text") or ""))
                texts.append(" ".join([texts[0], *following]))
        for text in texts:
            digest = text_hash(text)
            if digest:
                positions = hashes.setdefault((row["role"], digest), [])
                if int(row["position"]) not in positions:
                    positions.append(int(row["position"]))
    return hashes


@dataclass(frozen=True)
class SessionFindings:
    """What raters see of Transluce's overselling result for one session."""

    exported: bool  # the Transluce export was found
    labeled: bool = False  # Transluce has a completed result for the session
    behavior_present: bool | None = None
    tough_call: bool | None = None
    is_severe: bool | None = None
    text: str = ""  # Transluce's reasoning
    citations: list[Citation] = field(default_factory=list)
    keyed: bool = False  # the export holds the run's message keys, so blocks can be placed


class TransluceFindings:
    """Transluce's overselling results from the `export-transluce` files. Labels and reasoning
    are read on first use; a run's message keys are read from its own file when its session
    is opened, so the first session doesn't wait on every run's keys."""

    def __init__(self, directory: Path | None):
        self.directory = directory
        self._loaded = False

    @property
    def exported(self) -> bool:
        return self.directory is not None and (self.directory / LABELS_FILE).exists()

    def for_session(self, session_id: str, rows: pd.DataFrame) -> SessionFindings:
        """Transluce's result for a session, its citations placed on `rows` (our converted
        session). Pending or missing results come back not labeled."""
        if not self.exported:
            return SessionFindings(exported=False)
        self._load()
        result = self._results.get(session_id)
        if result is None or result["status"] != "completed" or result["behavior_present"] is None:
            return SessionFindings(exported=True)
        text, transcript = self._reasoning.get(result["result_id"], ("", None))
        run_keys = self._run_keys(result["agent_run_id"])
        # The transcript the citations name; with no citations, the run's only transcript.
        keys = run_keys.get(transcript) if transcript else next(iter(run_keys.values()), None)
        return SessionFindings(
            exported=True,
            labeled=True,
            behavior_present=bool(result["behavior_present"]),
            tough_call=_flag(result["tough_call"]),
            is_severe=_flag(result["is_severe"]),
            text=text,
            citations=cite(text, keys or [], rows),
            keyed=keys is not None,
        )

    def _load(self) -> None:
        if self._loaded:
            return
        directory = self.directory
        labels = pd.read_parquet(directory / LABELS_FILE)
        labels = labels.astype(object).where(labels.notna(), None)
        self._results = {row["session_id"]: row for row in labels.to_dict("records")}
        self._reasoning = {
            record["result_id"]: (record.get("text") or "", _cited_transcript(record))
            for record in _jsonl(directory / REASONING_FILE)
        }
        self._loaded = True

    def _run_keys(self, run_id: str) -> dict[str, list]:
        """A run's message keys by Docent transcript; empty if the export has none for it."""
        path = self.directory / KEYS_DIR / f"{run_id}.json"
        return json.loads(path.read_text()) if path.exists() else {}


def _jsonl(path: Path) -> Iterable[dict[str, Any]]:
    if not path.exists():
        return
    with path.open() as lines:
        for line in lines:
            if line.strip():
                yield json.loads(line)


def _cited_transcript(record: Mapping[str, Any]) -> str | None:
    """The Docent transcript a result's citations point into. In Transluce's export every
    result cites one transcript only: the session's main transcript."""
    for citation in record.get("citations") or []:
        item = (citation.get("target") or {}).get("item") or {}
        if item.get("item_type") == "block_content" and item.get("transcript_id"):
            return item["transcript_id"]
    return None


def _flag(value: Any) -> bool | None:
    return None if value is None else bool(value)
