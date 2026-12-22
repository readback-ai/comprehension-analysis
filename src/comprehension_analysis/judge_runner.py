"""Run a judge candidate's prompt version over a list of sessions (the runner of #113).

    uv run run-judge --candidate gpt-6.1-sol --prompts v0 --calibration --episodes own

For each reading in turn it sends, for every session, the session as Docent renders it, the
prompt version's instructions (`judge_prompts`), then the session's list of units
(`judge_readings.given`), with the reading's schema and the candidate's effort for it. What
comes back is checked against the list (`judge_readings.answers`) and collected into the
run's tables, which `score-judge` reads.

The calls go through hosted Docent as scripted readings (spec §10, Substrate): one Docent
reading per reading of ours, with one request per session. `Backend` is the one thing a run
needs from it, so tests can stand in for it. A candidate reached through Claude Code
(`via`) goes another way: `judge_claude_code` asks the model from this machine, under
Claude Code's own login, and Docent is sent nothing.

Where the episodes come from is the caller's choice (`--episodes`):

- `gold`: the gold labels' episodes, as prompts are tuned (spec §6), so a metric's error
  and the segmentation's stay apart. The segmentation reading still runs and is scored.
- `own`: the judge's own. Its segmentation gives M1 and the M3 detector their episodes and
  deliveries, and its M1 answers give M6 its substantive episodes.

Readings go one after another, each for all sessions at once. A detector's findings go to its
verifier. A reading with nothing to ask of a session isn't sent, but the labels that need no
judge (M1 none, M2 for a shell command) are still made and the log still says it was read.

Before anything is sent, the command sizes the run and asks. `--dry-run` stops there, and
`--check` only lists what Docent's catalog says about the candidate's model, or for a
candidate reached through Claude Code, whether Claude Code is here and signed in.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import pandas as pd

from comprehension_analysis.claude_code import mark_local_commands
from comprehension_analysis.config import Settings, add_release_option, settings_for
from comprehension_analysis.docent_runs import CONVERTER_VERSION, agent_run
from comprehension_analysis.judge_prompts import PromptError, instructions, version_hash
from comprehension_analysis.judge_readings import (
    LOG_COLUMNS,
    M1,
    M4_DETECTOR,
    READINGS,
    SEGMENTATION,
    SHOWN_MESSAGE_METADATA,
    VERIFIER_OF,
    Finding,
    Reading,
    ReadingError,
    RunTables,
    Session,
    answers,
    given,
    output_schema,
)
from comprehension_analysis.judge_scoring import Gold, ScoringError

REPO = Path(__file__).resolve().parents[2]
CALIBRATION_PICK = REPO / "sampling" / "calibration_pick.csv"
DETECTOR_OF = {verifier: detector for detector, verifier in VERIFIER_OF.items()}
# Room for a reading's answer and the model's reasoning. Docent's own default (8,192) is
# short for a long session read at high effort.
MAX_NEW_TOKENS = 32_000
RUN_ARGUMENT = "run"  # the name a request's session goes by in Docent's result rows
RUNS_FOLDER = "judge-runs"  # in the data folder: a folder per run
# How a failed call's error starts when its reading failed as a whole, with no reason of the
# session's own: what follows is Docent's word on the reading.
NOT_COMPLETED = "the reading wasn't completed"
# The plan a reading failed in, as the error Docent's SDK raises names it: "... failed in
# reading plan <ID>: ...", or "Reading plan <ID> failed: ..." when no one step did.
PLAN_ID = re.compile(r"(?i)\breading plan ([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\b")


class RunError(ValueError):
    """The run can't start, or can't go on; the message says why."""


# Candidates

# What a candidate is here for (spec §5 and §10, Judge choice).
JUDGE = "judge"  # one of the spec's candidates for the study's judge
CALIBRATION = "calibration"  # read on the pilot only: a Claude model can't judge Claude's sessions
TRIAL = "trial"  # not among the spec's candidates: here to be tried
ROLE_NOTES = {
    JUDGE: "",
    CALIBRATION: "calibration only: not eligible as the judge",
    TRIAL: "a trial: not one of the spec's candidates",
}
# How a candidate's calls reach its model (spec §10, Substrate).
DOCENT = "docent"  # hosted Docent asks the provider, with the key saved in its account
CLAUDE_CODE = "claude-code"  # Claude Code asks, on this machine and under its own login
VIA_NOTES = {DOCENT: "", CLAUDE_CODE: "through Claude Code"}


@dataclass(frozen=True)
class Candidate:
    """A judge candidate and its fixed settings (spec §5)."""

    name: str
    model: str  # as Docent's catalog names it: provider/model
    effort: str  # reasoning effort for most readings
    high_effort: str  # for the M3 and M4 detector and verifier
    # List prices, in USD per million tokens, for the estimates: Docent's results give
    # tokens, not cost.
    input_usd: float
    cached_usd: float
    cache_write_usd: float
    output_usd: float
    # A prompt of more tokens than this is billed at these multiples throughout.
    long_prompt: int | None = None
    long_input: float = 1.0
    long_output: float = 1.0
    role: str = JUDGE
    via: str = DOCENT

    @property
    def note(self) -> str:
        """What to say of the candidate wherever it is picked: how it is reached, when that
        isn't Docent, and what it is here for; empty for a spec candidate."""
        return "; ".join(part for part in (VIA_NOTES[self.via], ROLE_NOTES[self.role]) if part)

    def effort_for(self, reading: Reading) -> str:
        return self.high_effort if reading.high_effort else self.effort

    def cost(self, input_tokens: int, output_tokens: int, cached_tokens: int = 0) -> float:
        """What a call costs at list price. `cached_tokens` is the part of the input read
        from the provider's cache."""
        long = self.long_prompt is not None and input_tokens > self.long_prompt
        fresh = input_tokens - cached_tokens
        cost = (fresh * self.input_usd + cached_tokens * self.cached_usd) * (
            self.long_input if long else 1.0
        ) + output_tokens * self.output_usd * (self.long_output if long else 1.0)
        return cost / 1_000_000


CANDIDATES = {
    candidate.name: candidate
    for candidate in (
        # Prices as OpenAI lists them (read Nov 25, 2026): $2 input, $0.10 cached input,
        # $2.50 cache writes and $10 output per million tokens, and twice the input and
        # 1.5 times the output rate for a prompt above 272,000 tokens.
        Candidate(
            "gpt-6.1-sol",
            "openai/gpt-6.1-sol",
            effort="medium",
            high_effort="high",
            input_usd=2.00,
            cached_usd=0.10,
            cache_write_usd=2.50,
            output_usd=10.00,
            long_prompt=272_000,
            long_input=2.0,
            long_output=1.5,
        ),
        # The other candidates, each under the name Docent's catalog gave it on Dec 3, 2026
        # (#109), with list prices read that day. The models reached through OpenRouter are
        # paid with the OpenRouter key saved in Docent.
        #
        # GPT-6.1 Terra, the fallback cheap challenger: medium effort throughout (spec §5).
        # OpenAI lists $1 input, $0.05 cached input, $1.25 cache writes and $5 output, and
        # above 272,000 tokens $2 and $7.50.
        Candidate(
            "gpt-6.1-terra",
            "openai/gpt-6.1-terra",
            effort="medium",
            high_effort="medium",
            input_usd=1.00,
            cached_usd=0.05,
            cache_write_usd=1.25,
            output_usd=5.00,
            long_prompt=272_000,
            long_input=2.0,
            long_output=1.5,
        ),
        # Muse Ember, the first cheap challenger. The spec sets it at max effort, and Docent's
        # catalog offers it at low, medium and high only: high is the nearest, until the PI
        # says whether that will do or MiMo-V2.6-Pro takes its place (#109). OpenRouter lists
        # $0.10 input, $0.004 cache reads, $0.125 cache writes and $0.50 output.
        Candidate(
            "muse-ember",
            "openrouter/meta/muse-ember",
            effort="high",
            high_effort="high",
            input_usd=0.10,
            cached_usd=0.004,
            cache_write_usd=0.125,
            output_usd=0.50,
        ),
        # Amazon Ergo 1.0, released Dec 1, 2026 and not in the spec: gpt-6.1-sol's efforts
        # until the PI sets its own. OpenRouter lists $1 input, $0.03 cache reads and $3
        # output, and no price for cache writes, which are counted as input here. It also
        # says the model doesn't take a response format there, so an answer's shape isn't
        # enforced: expect answers that don't parse.
        Candidate(
            "ergo-1.0",
            "openrouter/amazon/ergo-1.0",
            effort="medium",
            high_effort="high",
            input_usd=1.00,
            cached_usd=0.03,
            cache_write_usd=1.00,
            output_usd=3.00,
            role=TRIAL,
        ),
        # The two Claude models, read on the pilot as calibration at gpt-6.1-sol's efforts
        # (spec §5). Anthropic lists $2 input, $0.10 cache reads, $2.50 cache writes and $10
        # output for Sonnet 5.5, and twice each for Opus 5.5.
        Candidate(
            "claude-sonnet-5.5",
            "openrouter/anthropic/claude-sonnet-5.5",
            effort="medium",
            high_effort="high",
            input_usd=2.00,
            cached_usd=0.10,
            cache_write_usd=2.50,
            output_usd=10.00,
            role=CALIBRATION,
        ),
        Candidate(
            "claude-opus-5.5",
            "openrouter/anthropic/claude-opus-5.5",
            effort="medium",
            high_effort="high",
            input_usd=4.00,
            cached_usd=0.20,
            cache_write_usd=5.00,
            output_usd=20.00,
            role=CALIBRATION,
        ),
        # Claude Haiku 5.5, the small Claude model: not in the spec, here as a cheap read to
        # try, at gpt-6.1-sol's efforts. A Claude model isn't eligible as the judge (spec §5).
        # Anthropic lists (read Dec 7, 2026) $0.10 input, $0.01 cache reads, $0.125 cache
        # writes and $0.50 output, and five times each for a request whose prompt is over
        # 100,000 tokens, cache reads and writes counted in.
        Candidate(
            "claude-haiku-5.5",
            "openrouter/anthropic/claude-haiku-5.5",
            effort="medium",
            high_effort="high",
            input_usd=0.10,
            cached_usd=0.01,
            cache_write_usd=0.125,
            output_usd=0.50,
            long_prompt=100_000,
            long_input=5.0,
            long_output=5.0,
            role=TRIAL,
        ),
        # GPT-6 Luna, OpenAI's small model: not in the spec, here as a cheap read to try that
        # isn't a Claude model, at gpt-6.1-sol's efforts. OpenAI lists (read Dec 7, 2026) $0.10
        # input, $0.01 cached input, $0.125 cache writes and $0.50 output, and above 272,000
        # tokens twice the input and 1.5 times the output rate, as for its larger models.
        Candidate(
            "gpt-6-luna",
            "openai/gpt-6-luna",
            effort="medium",
            high_effort="high",
            input_usd=0.10,
            cached_usd=0.01,
            cache_write_usd=0.125,
            output_usd=0.50,
            long_prompt=272_000,
            long_input=2.0,
            long_output=1.5,
            role=TRIAL,
        ),
        # The same two Claude models reached through Claude Code on this machine
        # (`judge_claude_code`), each by the model's own ID so that a moved alias can't change
        # which one answers. Under a Claude plan a call isn't charged: it draws on the plan's
        # usage, and these list prices only say what the same tokens cost through the API.
        # Within a plan's usage Claude Code asks for the one-hour cache, whose writes
        # Anthropic lists at $0.20 for Haiku 5.5 and $4 for Sonnet 5.5.
        Candidate(
            "claude-code-haiku-5.5",
            "claude-code/claude-haiku-5-5",
            effort="medium",
            high_effort="high",
            input_usd=0.10,
            cached_usd=0.01,
            cache_write_usd=0.20,
            output_usd=0.50,
            long_prompt=100_000,
            long_input=5.0,
            long_output=5.0,
            role=TRIAL,
            via=CLAUDE_CODE,
        ),
        Candidate(
            "claude-code-sonnet-5.5",
            "claude-code/claude-sonnet-5-5",
            effort="medium",
            high_effort="high",
            input_usd=2.00,
            cached_usd=0.10,
            cache_write_usd=4.00,
            output_usd=10.00,
            role=CALIBRATION,
            via=CLAUDE_CODE,
        ),
    )
}


# A reading's calls


@dataclass(frozen=True)
class Call:
    """One reading of one session, as it is sent."""

    session_id: str
    reading: Reading
    instructions: str
    units: str  # the list that follows the instructions; empty for the M4 detector
    schema: dict
    effort: str


@dataclass(frozen=True)
class Reply:
    """What came back for a call: the parsed output, or why there is none, and what the
    backend knows about the call (any of `LOG_COLUMNS`)."""

    output: object | None
    error: str | None = None
    record: Mapping[str, Any] = field(default_factory=dict)


class Backend(Protocol):
    def read(self, calls: Sequence[Call]) -> list[Reply]:
        """Send one reading's calls, one per session, and return their replies in order."""
        ...


# Sessions


def session_ids_from(path: Path) -> list[str]:
    """Session IDs from a file: one per line, or a CSV with a `session_id` column."""
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]
    lines = [line for line in lines if line]
    if lines and "session_id" in next(csv.reader([lines[0]])):
        return [row["session_id"].strip() for row in csv.DictReader(lines)]
    return lines


def load_sessions(messages: Path, session_ids: Sequence[str]) -> dict[str, pd.DataFrame]:
    """Each session's converted messages. Sessions are named by their place in the list, so
    a message about one can be passed on without its ID."""
    if len(set(session_ids)) != len(session_ids):
        raise RunError("the list names a session twice")
    sessions = {}
    for number, session_id in enumerate(session_ids, 1):
        path = messages / f"{session_id}.parquet"
        if not path.exists():
            raise RunError(f"session {number} of the list isn't converted in {messages}")
        rows = pd.read_parquet(path)
        if _marked_before_the_current_rule(rows):
            raise RunError(
                f"session {number} of the list was converted before local commands stopped"
                " being human turns: convert it again (uv run convert-sessions)"
            )
        sessions[session_id] = rows
    return sessions


def _marked_before_the_current_rule(rows: pd.DataFrame) -> bool:
    """Whether the converter's rule on local commands would change the rows, which means
    they were written before it and their units aren't the ones the labels are on."""
    for _, group in rows.groupby("transcript", sort=False):
        ordered = group.sort_values("position").to_dict("records")
        before = [(row["kind"], bool(row["is_human_turn"])) for row in ordered]
        mark_local_commands(ordered)
        if before != [(row["kind"], bool(row["is_human_turn"])) for row in ordered]:
            return True
    return False


# The run


@dataclass
class Outcome:
    """A run: its tables, each call's raw output, and what wasn't read."""

    tables: RunTables = field(default_factory=RunTables)
    outputs: list[dict] = field(default_factory=list)
    skipped: Counter = field(default_factory=Counter)  # why a reading wasn't sent, counted
    failed: list[tuple[int, str, str]] = field(default_factory=list)  # session number, reading

    @property
    def calls(self) -> int:
        return len(self.outputs)


def _empty(reading: Reading) -> dict:
    """The output of a reading that had nothing to list."""
    return {name: [] for name in output_schema(reading)["properties"]}


def _plain(value: object) -> object:
    """A reading's output with each cited string as the string alone. Docent can hand a
    string it parsed citations from back as an object holding the text and the citations."""
    if isinstance(value, dict):
        if isinstance(value.get("text"), str) and "citations" in value and len(value) <= 2:
            return value["text"]
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_plain(item) for item in value]
    return value


def run_judge(
    sessions: Mapping[str, pd.DataFrame],
    candidate: Candidate,
    version: str,
    backend: Backend,
    *,
    gold: Mapping[str, Mapping[tuple[str, str], str]] | None = None,
    readings: Sequence[str] | None = None,
    prompts: Path | None = None,
    outcome: Outcome | None = None,
    say=lambda line: None,
) -> Outcome:
    """Read `sessions` with a candidate's prompt version. `gold` holds each session's gold
    labels when the episodes are gold's; without it they are the judge's own. A caller that
    passes its own `outcome` still has what was read if the run is interrupted."""
    wanted = [reading for reading in READINGS.values() if not readings or reading.name in readings]
    texts = {
        reading.name: instructions(candidate.name, version, reading, prompts) for reading in wanted
    }
    numbers = {session_id: number for number, session_id in enumerate(sessions, 1)}
    current = {session_id: _session(session_id, sessions, gold, numbers) for session_id in sessions}
    findings: dict[tuple[str, str], list[Finding]] = {}
    outcome = Outcome() if outcome is None else outcome

    def record(reading: Reading, session_id: str, output: object, more: Mapping[str, Any]) -> None:
        session = current[session_id]
        before = findings.get((session_id, DETECTOR_OF.get(reading.name, "")))
        found = answers(reading, session, output, before)
        log = {"candidate": candidate.name, "prompt_version": version, **more}
        outcome.tables.add(session_id, reading, found, **log)
        if reading.name in VERIFIER_OF:
            findings[(session_id, reading.name)] = found.findings
        if gold is None and reading in (SEGMENTATION, M1):
            own = outcome.tables.labels[session_id]
            current[session_id] = Session.of(
                session_id,
                sessions[session_id],
                boundaries_from=own,
                m1_from=own if reading == M1 else None,
            )

    for reading in wanted:
        calls = []
        for session_id in sessions:
            detector = DETECTOR_OF.get(reading.name)
            before = findings.get((session_id, detector)) if detector else None
            if detector and before is None:
                outcome.skipped[f"{reading.name}: no {detector} answer to check"] += 1
                continue
            try:
                listed = given(reading, current[session_id], before)
            except ReadingError as error:
                outcome.skipped[f"{reading.name}: {_unnamed(str(error), session_id)}"] += 1
                continue
            if reading != M4_DETECTOR and not any(listed.units.values()):
                record(reading, session_id, _empty(reading), {})
                continue
            calls.append(
                Call(
                    session_id,
                    reading,
                    texts[reading.name],
                    listed.text,
                    output_schema(reading),
                    candidate.effort_for(reading),
                )
            )
        if not calls:
            continue
        say(f"{reading.name}: reading {len(calls)} of {len(sessions)} sessions")
        try:
            replies = backend.read(calls)
        except Exception as error:  # one reading that fails doesn't take the others with it
            replies = [Reply(None, f"{NOT_COMPLETED}: {_brief(error)}")] * len(calls)
        if len(replies) != len(calls):
            raise RunError(f"{reading.name}: {len(replies)} replies for {len(calls)} calls")
        for call, reply in zip(calls, replies, strict=True):
            more = {"model": candidate.model, "reasoning_effort": call.effort, **reply.record}
            if more.get("cost_usd") is None and more.get("input_tokens") is not None:
                more["cost_usd"] = candidate.cost(
                    int(more["input_tokens"]),
                    int(more.get("output_tokens") or 0),
                    int(more.get("cached_tokens") or 0),
                )
            # The same record as the log's row, so an output can be read on its own.
            logged = {"candidate": candidate.name, "prompt_version": version, **more}
            outcome.outputs.append(
                {
                    "session_id": call.session_id,
                    "reading": reading.name,
                    "output": reply.output,
                    "error": reply.error,
                    **{column: logged.get(column) for column in LOG_COLUMNS},
                }
            )
            if reply.output is None:
                error = reply.error or "no output"
                outcome.failed.append((numbers[call.session_id], reading.name, error))
                continue
            record(reading, call.session_id, _plain(reply.output), more)
    return outcome


def _unnamed(reason: str, session_id: str) -> str:
    """Why a reading couldn't be built, without the session's ID, so the counts of a run
    can be passed on."""
    if reason.startswith(f"{session_id} "):
        return "the session" + reason[len(session_id) :]
    return reason.replace(session_id, "the session") if len(session_id) >= 8 else reason


def _session(session_id: str, sessions, gold, numbers) -> Session:
    if gold is None:
        return Session.of(session_id, sessions[session_id])
    if session_id not in gold:
        raise RunError(f"session {numbers[session_id]} of the list has no gold labels")
    labels = gold[session_id]
    return Session.of(session_id, sessions[session_id], boundaries_from=labels, m1_from=labels)


# Sizing a run before it is sent


def _context(session_id: str, rows: pd.DataFrame, revision: str):
    from docent.data_models.context_config import AgentRunContextConfig
    from docent.data_models.metadata_util import GlobFilter
    from docent.sdk.llm_context import LLMContext

    context = LLMContext(items=[agent_run(session_id, rows, revision)])
    shown = AgentRunContextConfig(message_metadata=GlobFilter(include=SHOWN_MESSAGE_METADATA))
    context.spec.set_context_config("R0", shown)
    return context


def rendered(session_id: str, rows: pd.DataFrame, revision: str) -> str:
    """The session as a judge is shown it, by Docent's own renderer."""
    return _context(session_id, rows, revision).to_str()


def request_text(
    session_id: str, rows: pd.DataFrame, revision: str, instructions_: str, units: str
) -> str:
    """One request as the judge reads it, by Docent's own renderer: the session, then the
    instructions, then the list of units."""
    parts = [{"alias": "R0"}, instructions_, *([units] if units.strip() else [])]
    return _context(session_id, rows, revision).render_segments(parts)


def write_previews(
    folder: Path,
    session_id: str,
    rows: pd.DataFrame,
    candidate: Candidate,
    version: str,
    revision: str,
    *,
    gold: Mapping[str, Mapping[tuple[str, str], str]] | None = None,
    readings: Sequence[str] | None = None,
    prompts: Path | None = None,
) -> list[str]:
    """Write a session's request for each reading that can be built before the run, one
    text file per reading, and return their names. A verifier's can't: its list is its
    detector's findings."""
    session = _session(session_id, {session_id: rows}, gold, {session_id: 1})
    folder.mkdir(parents=True, exist_ok=True)
    written = []
    for reading in READINGS.values():
        if (readings and reading.name not in readings) or reading.name in DETECTOR_OF:
            continue
        try:
            listed = given(reading, session)
        except ReadingError:
            continue  # its episodes come from an earlier reading of the run
        said = instructions(candidate.name, version, reading, prompts)
        text = request_text(session_id, rows, revision, said, listed.text)
        (folder / f"{reading.name}.txt").write_text(text, encoding="utf-8")
        written.append(reading.name)
    return written


def _counter():
    """Counts a text's tokens with the tokenizer of recent OpenAI models, or by four
    characters a token when it can't be loaded. The second value says which."""
    try:
        import tiktoken

        encoding = tiktoken.get_encoding("o200k_base")
        return (lambda text: len(encoding.encode(text, disallowed_special=()))), True
    except Exception:
        return (lambda text: len(text) // 4), False


@dataclass
class Sizes:
    """What a run would send: each session's size, and each call's input."""

    sessions: list[int]  # tokens of each session as rendered, in list order
    calls: list[tuple[int, str, int, int]]  # session number, reading, session tokens, the rest
    nothing_to_ask: int
    exact: bool  # whether tokens were counted with the tokenizer

    def cost(self, candidate: Candidate, max_new_tokens: int) -> dict[str, float]:
        """Three figures in USD: the input at list price; the input if a session is read
        from the provider's cache after its first reading; the most the output can cost."""
        plain = cached = 0.0
        seen: set[int] = set()
        for number, _, session, rest in self.calls:
            total = session + rest
            plain += candidate.cost(total, 0)
            if number in seen:
                cached += candidate.cost(total, 0, cached_tokens=session)
            else:  # the first reading of a session writes it to the cache
                long = candidate.long_prompt is not None and total > candidate.long_prompt
                write = candidate.cache_write_usd * (candidate.long_input if long else 1.0)
                cached += total * write / 1_000_000
                seen.add(number)
        long_calls = sum(
            1
            for _, _, session, rest in self.calls
            if candidate.long_prompt is not None and session + rest > candidate.long_prompt
        )
        output = (
            (len(self.calls) - long_calls + long_calls * candidate.long_output)
            * max_new_tokens
            * candidate.output_usd
            / 1_000_000
        )
        return {"input": plain, "input_cached": cached, "output_at_most": output}


def size_run(
    sessions: Mapping[str, pd.DataFrame],
    candidate: Candidate,
    version: str,
    revision: str,
    *,
    gold: Mapping[str, Mapping[tuple[str, str], str]] | None = None,
    readings: Sequence[str] | None = None,
    prompts: Path | None = None,
) -> Sizes:
    """What `run_judge` would send, without sending it. A reading that waits for another's
    answers (a verifier, or M1, M6 and the M3 detector on the judge's own episodes) is
    counted as a call, with its list of units, which is short, left out of its size."""
    count, exact = _counter()
    wanted = [reading for reading in READINGS.values() if not readings or reading.name in readings]
    numbers = {session_id: number for number, session_id in enumerate(sessions, 1)}
    sizes = Sizes([], [], 0, exact)
    for session_id, rows in sessions.items():
        session = _session(session_id, sessions, gold, numbers)
        shown = count(rendered(session_id, rows, revision))
        sizes.sessions.append(shown)
        quiet: set[str] = set()  # this session's readings with nothing to ask
        for reading in wanted:
            rest = count(instructions(candidate.name, version, reading, prompts))
            if reading.name in DETECTOR_OF:
                if DETECTOR_OF[reading.name] in quiet:
                    sizes.nothing_to_ask += 1
                    continue
            else:
                try:
                    listed = given(reading, session)
                except ReadingError:
                    listed = None  # its episodes come from an earlier reading of this run
                if listed is not None:
                    if reading != M4_DETECTOR and not any(listed.units.values()):
                        sizes.nothing_to_ask += 1
                        quiet.add(reading.name)
                        continue
                    rest += count(listed.text)
            sizes.calls.append((numbers[session_id], reading.name, shown, rest))
    return sizes


# Hosted Docent


class DocentBackend:
    """Sends a reading through hosted Docent as one scripted reading, a request per session:
    the session's agent run, then the instructions, then the list of units."""

    def __init__(
        self,
        client,
        collection_id: str,
        candidate: Candidate,
        version: str,
        *,
        max_new_tokens: int = MAX_NEW_TOKENS,
    ) -> None:
        self.client, self.collection_id = client, collection_id
        self.candidate, self.version, self.max_new_tokens = candidate, version, max_new_tokens
        self.run_ids: dict[str, str] = {}

    @classmethod
    def connect(
        cls,
        settings: Settings,
        candidate: Candidate,
        version: str,
        *,
        collection_id: str | None = None,
        name: str = "",
        max_new_tokens: int = MAX_NEW_TOKENS,
    ) -> DocentBackend:
        if not settings.docent_api_key:
            raise RunError("the run needs DOCENT_API_KEY in your .env")
        from docent import Docent  # imported here because the SDK is slow to import

        # The SDK previews results as it goes, transcript text included: keep that off the
        # terminal, which gets pasted into issues.
        client = Docent(api_key=settings.docent_api_key, log_stream=io.StringIO())
        if collection_id is None:
            collection_id = client.create_collection(
                name=name or f"Judge run: {candidate.name} {version}",
                description="Sessions read by comprehension-analysis's run-judge.",
            )
        return cls(client, collection_id, candidate, version, max_new_tokens=max_new_tokens)

    @property
    def url(self) -> str:
        return f"{self.client.frontend_url}/dashboard/{self.collection_id}"

    def catalog(self) -> list[dict]:
        """What Docent's catalog says about the candidate's model: its entries, each with
        the reasoning effort, the context window, and whether our own key pays for it."""
        provider, model = self.candidate.model.split("/", 1)
        return [
            entry
            for entry in self.client.get_reading_models()
            if entry.get("provider") == provider and entry.get("model_name") == model
        ]

    def upload(self, sessions: Mapping[str, pd.DataFrame], revision: str) -> int:
        """Put each session's agent run in the collection, unless one converted from this
        release by this converter version is already there. Returns how many were uploaded."""
        there = self._runs_there(revision)
        missing = [session_id for session_id in sessions if session_id not in there]
        runs = [agent_run(session_id, sessions[session_id], revision) for session_id in missing]
        if runs:
            self.client.add_agent_runs(self.collection_id, runs)
            # What the first lookup found stays, whatever the second one returns.
            uploaded = dict(zip(missing, (run.id for run in runs), strict=True))
            there = {**there, **uploaded, **self._runs_there(revision)}
        self.run_ids = {session_id: there[session_id] for session_id in sessions}
        return len(runs)

    def _runs_there(self, revision: str) -> dict[str, str]:
        """The collection's agent runs of this converter version, by session ID: only those of
        this release, as a session can read differently in another."""
        query = (
            "SELECT agent_runs.id AS id, agent_runs.metadata_json->>'session_id' AS session_id,"
            " agent_runs.metadata_json->>'converter' AS converter,"
            " agent_runs.metadata_json->>'swe_chat_revision' AS revision FROM agent_runs"
        )
        try:
            result = self.client.execute_dql(self.collection_id, query, ensure_latest_results=True)
            rows = self.client.dql_result_to_dicts(result)
        except Exception:
            return {}  # a query that fails only costs an upload of what may be there
        return {
            str(row["session_id"]): str(row["id"])
            for row in rows
            if row.get("session_id")
            and row.get("converter") == CONVERTER_VERSION
            and row.get("revision") == revision
        }

    def read(self, calls: Sequence[Call]) -> list[Reply]:
        from docent.data_models.context_config import AgentRunContextConfig
        from docent.data_models.metadata_util import GlobFilter
        from docent.sdk.llm_context import AgentRunRef

        reading, schema, effort = calls[0].reading, calls[0].schema, calls[0].effort
        if any((call.reading, call.effort) != (reading, effort) for call in calls):
            raise RunError("one Docent reading takes one reading's calls, at one effort")
        shown = AgentRunContextConfig(message_metadata=GlobFilter(include=SHOWN_MESSAGE_METADATA))
        prompts = []
        for call in calls:
            run = AgentRunRef(
                id=self.run_ids[call.session_id],
                collection_id=self.collection_id,
                context_config=shown,
            ).label(RUN_ARGUMENT)
            # The session first, so a provider can reuse it between readings.
            prompts.append([run, call.instructions, *([call.units] if call.units.strip() else [])])
        handle = self.client.read(
            prompts_list=prompts,
            model=self.candidate.model,
            output_schema=schema,
            collection_id=self.collection_id,
            name=f"{self.candidate.name} {self.version} {reading.name}",
            reasoning_effort=effort,
            max_new_tokens=self.max_new_tokens,
            user_metadata={
                "candidate": self.candidate.name,
                "prompt_version": self.version,
                "reading": reading.name,
            },
        )
        failure = None
        try:
            self.client.flush(open_in_browser=False, auto_approve=True)
        except RuntimeError as error:
            # Docent fails a reading as a whole when every result in it failed, and what its
            # SDK raises then says how many did, not why: each result says why (the first
            # run on an uploaded session, Dec 3). So where the reading has an ID, its
            # results are read all the same.
            reading_id = self._failed_reading(handle, error)
            if reading_id is None:
                raise
            failure = f"{NOT_COMPLETED}: {_brief(error)}"
        else:
            reading_id = handle.id
        try:
            results = self.client.get_reading_results(self.collection_id, reading_id)
        except Exception:
            if failure is None:
                raise
            results = []  # the reading's failure is what there is to say
        by_run: dict[str, dict] = {}
        for row in results:
            argument = (row.get("arguments_dict") or {}).get(RUN_ARGUMENT)
            run_id = argument.get("id") if isinstance(argument, dict) else argument
            by_run.setdefault(str(run_id), row)
        return [
            self._reply(by_run.get(self.run_ids[call.session_id]), reading_id, failure)
            for call in calls
        ]

    def _failed_reading(self, handle, error: Exception) -> str | None:
        """The ID of a reading that failed as a whole, where Docent gives it one: the one
        its handle already holds, or the one its step holds in the plan the error names.
        The handle's own `id` isn't asked: it waits on the reading again, and raises."""
        held = getattr(handle, "_reading_id", None)
        if held:
            return str(held)
        plan, alias = PLAN_ID.search(str(error)), getattr(handle, "alias", None)
        if plan is None or alias is None:
            return None
        try:
            steps = self.client.get_reading_plan(self.collection_id, plan.group(1)).get("steps")
        except Exception:
            return None  # the reading's failure stands as it was raised
        for step in steps if isinstance(steps, list) else []:
            if isinstance(step, dict) and step.get("alias") == alias and step.get("reading_id"):
                return str(step["reading_id"])
        return None

    def _reply(self, row: dict | None, reading_id: str, failure: str | None = None) -> Reply:
        """A session's result as a reply. `failure` is why the reading failed as a whole,
        when it did: what a result that gives no reason of its own failed with."""
        if row is None:
            return Reply(None, failure or "Docent returned no result for this session")
        record = {column: row.get(column) for column in LOG_COLUMNS if row.get(column) is not None}
        record["reading_id"] = reading_id
        served = record.get("model")
        if isinstance(served, dict):
            # Docent names the model it used as an object: the log holds provider/model.
            named = "/".join(
                str(served[key]) for key in ("provider", "model_name") if served.get(key)
            )
            record["model"] = named or self.candidate.model
            if served.get("reasoning_effort"):
                record.setdefault("reasoning_effort", served["reasoning_effort"])
        record.setdefault(
            "provider", row.get("served_provider") or self.candidate.model.split("/")[0]
        )
        output, error = row.get("output"), row.get("error")
        if error or not isinstance(output, dict):
            return Reply(None, _brief(error) or failure or "no output", record)
        return Reply(output, None, record)


def _brief(error: object) -> str | None:
    """An error as one short line. Docent's holds a message; the rest can quote the prompt."""
    if not error:
        return None
    if isinstance(error, dict):
        error = error.get("message") or error.get("type") or error.get("code") or "error"
    return " ".join(str(error).split())[:200]


# A run, planned and then sent


@dataclass
class Plan:
    """A run before it is sent: the sessions as converted, and what to read them with."""

    candidate: Candidate
    version: str
    episodes: str  # gold, or own
    session_ids: list[str]
    sessions: dict[str, pd.DataFrame]
    gold: Mapping[str, Mapping[tuple[str, str], str]] | None = None
    readings: list[str] | None = None  # None: all of them
    max_new_tokens: int = MAX_NEW_TOKENS

    def sizes(self, revision: str) -> Sizes:
        return size_run(
            self.sessions,
            self.candidate,
            self.version,
            revision,
            gold=self.gold,
            readings=self.readings,
        )


def plan_run(
    settings: Settings,
    candidate: Candidate,
    version: str,
    session_ids: Sequence[str],
    episodes: str | None,
    *,
    readings: Sequence[str] | None = None,
    messages: Path | None = None,
    gold_dir: Path | None = None,
    max_new_tokens: int = MAX_NEW_TOKENS,
) -> Plan:
    """Check what a run is asked to read and load it. Nothing is sent. An error says what is
    missing, in the command's words."""
    session_ids = list(dict.fromkeys(session_ids))
    if not session_ids:
        raise RunError("name at least one session, or pass --sessions or --calibration")
    if episodes not in ("gold", "own"):
        raise RunError("say where the episodes come from: --episodes gold, or --episodes own")
    readings = list(readings) if readings else None
    unknown = sorted(set(readings or []) - set(READINGS))
    if unknown:
        raise RunError(f"no reading called {', '.join(unknown)}: there are {', '.join(READINGS)}")
    for reading in READINGS.values():
        if not readings or reading.name in readings:
            instructions(candidate.name, version, reading)
    sessions = load_sessions(messages or settings.intermediate_dir / "messages", session_ids)
    gold = None
    if episodes == "gold":
        gold = Gold.read(gold_dir or settings.data_dir / "labels" / "export").labels
    return Plan(candidate, version, episodes, session_ids, sessions, gold, readings, max_new_tokens)


def run_folder(settings: Settings, candidate: Candidate, version: str) -> Path:
    """A new run's folder under the data folder, named for the candidate, the prompt version
    and the time."""
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return settings.data_dir / RUNS_FOLDER / f"{candidate.name}-{version}-{stamp}"


def send_run(
    plan: Plan,
    settings: Settings,
    *,
    collection_id: str | None = None,
    folder: Path | None = None,
    say=print,
    outcome: Outcome | None = None,
) -> tuple[Outcome, Path]:
    """Send a planned run and write it to `folder` (default: a new one, `run_folder`):
    through Docent, or for a candidate reached through Claude Code, from this machine
    (`judge_claude_code`). `say` is told each step. What has been read is written before
    each reading starts and when the run ends, however it ends: a run that stops early keeps
    it, and Docent keeps the answers too. A caller that passes its own `outcome` can look at
    what has been read from `say`, and stop the run there by raising: the run is written as
    cut short."""
    candidate, version = plan.candidate, plan.version
    started = datetime.now(UTC)
    direct = candidate.via == CLAUDE_CODE
    folder = folder or run_folder(settings, candidate, version)
    if direct:
        if collection_id:
            raise RunError(f"{candidate.name} is reached through Claude Code, not through Docent")
        from comprehension_analysis.judge_claude_code import ClaudeCodeBackend

        # The sessions are written for Claude Code under the run's own folder, and taken
        # away again when the run ends.
        backend = ClaudeCodeBackend.connect(
            settings,
            candidate,
            version,
            folder=folder / ".claude-code",
            max_new_tokens=plan.max_new_tokens,
        )
    else:
        backend = DocentBackend.connect(
            settings,
            candidate,
            version,
            collection_id=collection_id,
            name=f"Judge run: {candidate.name} {version}, {len(plan.sessions)} sessions",
            max_new_tokens=plan.max_new_tokens,
        )
    folder.mkdir(parents=True, exist_ok=True)
    about = {
        "candidate": candidate.name,
        "model": candidate.model,
        "via": candidate.via,
        "prompt_version": version,
        "prompts": version_hash(candidate.name, version),
        "episodes": plan.episodes,
        "readings": plan.readings or list(READINGS),
        "sessions": plan.session_ids,
        "release": settings.swe_chat_revision,
        "converter": CONVERTER_VERSION,
        "collection_id": backend.collection_id,
        "collection_url": backend.url,
        "max_new_tokens": plan.max_new_tokens,
        "started": started.isoformat(timespec="seconds"),
    }
    if direct:
        about["claude_code"] = backend.about()
    outcome = Outcome() if outcome is None else outcome
    _write(folder, outcome, about)  # the run is there, with nothing read yet
    if direct:
        say(f"{backend.login.words} Nothing is uploaded to Docent.")
    else:
        say(f"Docent collection {backend.collection_id}: {backend.url}")

    def heard(line: str) -> None:
        _write(folder, outcome, about)  # what has been read so far
        say(line)

    try:
        uploaded = backend.upload(plan.sessions, settings.swe_chat_revision)
        if direct:
            say(f"{uploaded} sessions written for Claude Code to read.")
        else:
            say(f"{uploaded} sessions uploaded, {len(plan.sessions) - uploaded} already there.")
        run_judge(
            plan.sessions,
            candidate,
            version,
            backend,
            gold=plan.gold,
            readings=plan.readings,
            outcome=outcome,
            say=heard,
        )
    except BaseException as error:  # also an interrupt: the record says the run was cut short
        about["error"] = settings.redact(_brief(error) or type(error).__name__)
        raise
    finally:
        about["finished"] = datetime.now(UTC).isoformat(timespec="seconds")
        about["calls"] = outcome.calls
        about["not_sent"] = dict(sorted(outcome.skipped.items()))
        about["failed"] = [
            {"session": number, "reading": reading, "error": settings.redact(error)}
            for number, reading, error in outcome.failed
        ]
        if direct:
            backend.close()  # the sessions written for Claude Code go, however the run ended
        _write(folder, outcome, about)
    return outcome, folder


# The command


def _write(folder: Path, outcome: Outcome, about: dict) -> None:
    """Write the run as it stands. Each file is written beside its place and then moved into
    it, so whoever reads the folder while the run goes never finds half a file."""
    scratch = folder / ".writing"
    outcome.tables.write(scratch)
    with (scratch / "outputs.jsonl").open("w", encoding="utf-8") as file:
        for row in outcome.outputs:
            file.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    (scratch / "run.json").write_text(json.dumps(about, indent=2) + "\n", encoding="utf-8")
    for path in scratch.iterdir():
        os.replace(path, folder / path.name)
    scratch.rmdir()


def _report_sizes(sizes: Sizes, candidate: Candidate, max_new_tokens: int) -> None:
    how = "" if sizes.exact else " (about: four characters a token, the tokenizer didn't load)"
    print(f"Sessions, in tokens as a judge is shown them{how}:")
    for number, tokens in enumerate(sizes.sessions, 1):
        over = ""
        if candidate.long_prompt is not None and tokens > candidate.long_prompt:
            over = f"  (over {candidate.long_prompt:,}: billed at the long-prompt rates)"
        print(f"  {number}: {tokens:,}{over}")
    total = sum(session + rest for _, _, session, rest in sizes.calls)
    print(
        f"{len(sizes.calls)} calls, {total:,} input tokens in all;"
        f" {sizes.nothing_to_ask} readings have nothing to ask and aren't sent."
    )
    cost = sizes.cost(candidate, max_new_tokens)
    if candidate.via == CLAUDE_CODE:
        print(
            "Through Claude Code a Claude plan isn't charged by the call: the run draws on the"
            " plan's usage. What follows is what the same tokens cost at the API's list prices."
        )
    print(
        f"Input at list price: ${cost['input']:,.2f}, or about ${cost['input_cached']:,.2f} if"
        " each session is read from the provider's cache after its first reading."
    )
    print(
        f"Output: at most ${cost['output_at_most']:,.2f}, if every call used all"
        f" {max_new_tokens:,} tokens it may. Reasoning is billed as output."
    )


def _report(outcome: Outcome, folder: Path, episodes: str, redact=str) -> None:
    log = outcome.tables.tables()["judge_runs"]
    tokens = {
        column: int(pd.to_numeric(log[column], errors="coerce").fillna(0).sum())
        for column in ("input_tokens", "output_tokens")
    }
    cost = float(pd.to_numeric(log["cost_usd"], errors="coerce").fillna(0).sum())
    print(f"{outcome.calls} calls made; {len(log)} readings in the log.")
    print(
        f"Tokens: {tokens['input_tokens']:,} in, {tokens['output_tokens']:,} out."
        f" At list price that is ${cost:,.2f}: an upper bound, since cached input is priced"
        " as fresh unless Docent reports it. For a judge reached through Claude Code it is"
        " Claude Code's own figure."
    )
    problems: Counter = Counter()
    for found in log["problems"]:
        problems.update(json.loads(found))
    for what, count in sorted(problems.items()):
        print(f"  dropped or missing: {count} {what}")
    for reason, count in sorted(outcome.skipped.items()):
        print(f"  not sent, {count} sessions: {reason}")
    for number, reading, error in outcome.failed:
        print(f"  failed: {reading} on session {number} of the list: {redact(error)}")
    own = " --own-episodes" if episodes == "own" else ""
    print(f"Tables written to {folder}")
    print(f"Score it with: uv run score-judge --judge {folder}{own}")
    print("  (add --sample calibration for calibration sessions)")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run a judge candidate's prompt version over sessions: through Docent, or"
        " for a candidate reached through Claude Code, from this machine"
    )
    parser.add_argument("session_ids", nargs="*", help="SWE-chat session IDs to read")
    parser.add_argument("--sessions", type=Path, help="a file of session IDs (lines, or a CSV)")
    parser.add_argument("--calibration", action="store_true", help="the five calibration sessions")
    parser.add_argument("--candidate", required=True, choices=sorted(CANDIDATES))
    parser.add_argument("--prompts", required=True, help="the prompt version, such as v0")
    parser.add_argument(
        "--episodes",
        choices=("gold", "own"),
        help="read the metrics on the gold labels' episodes, or on the judge's own",
    )
    parser.add_argument("--gold", type=Path, help="the label export (default: the data folder's)")
    parser.add_argument("--readings", help="only these readings, separated by commas")
    parser.add_argument("--messages", type=Path, help="the converted sessions' message files")
    parser.add_argument("--collection", help="a Docent collection to use (default: a new one)")
    parser.add_argument("--out", type=Path, help="where to write the run (default: a new folder)")
    parser.add_argument("--max-new-tokens", type=int, default=MAX_NEW_TOKENS)
    parser.add_argument("--dry-run", action="store_true", help="size the run and stop")
    parser.add_argument(
        "--preview",
        type=Path,
        help="also write the first session's requests, as the judge reads them, to this folder",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="list Docent's catalog entries for the model, or say whether Claude Code is"
        " signed in, and stop",
    )
    parser.add_argument("--yes", action="store_true", help="don't ask before sending")
    add_release_option(parser, default="april")
    args = parser.parse_args()
    if args.release != "april" and (args.calibration or args.episodes == "gold"):
        parser.error("the calibration sessions and the gold labels are on the april release")

    settings = settings_for(args.release)
    candidate = CANDIDATES[args.candidate]
    try:
        if args.check and candidate.via == CLAUDE_CODE:
            from comprehension_analysis.judge_claude_code import login

            found = login()
            print(found.problem or found.words)
            return
        if args.check:
            backend = DocentBackend.connect(
                settings, candidate, args.prompts, collection_id=args.collection or ""
            )
            entries = backend.catalog()
            print(f"Docent's catalog has {len(entries)} entries for {candidate.model}:")
            for entry in entries:
                print(f"  {json.dumps(entry, sort_keys=True)}")
            return
        _run(args, settings, candidate)
    except (RunError, PromptError, ScoringError) as error:
        raise SystemExit(str(error)) from error


def _run(args, settings: Settings, candidate: Candidate) -> None:
    session_ids = list(args.session_ids)
    if args.sessions:
        session_ids += session_ids_from(args.sessions)
    if args.calibration:
        session_ids += session_ids_from(CALIBRATION_PICK)
    readings = [name.strip() for name in args.readings.split(",")] if args.readings else None
    plan = plan_run(
        settings,
        candidate,
        args.prompts,
        session_ids,
        args.episodes,
        readings=readings,
        messages=args.messages,
        gold_dir=args.gold,
        max_new_tokens=args.max_new_tokens,
    )

    print(
        f"{candidate.name}, prompts {args.prompts} ({version_hash(candidate.name, args.prompts)}),"
        f" {len(plan.sessions)} sessions, episodes: {args.episodes}"
    )
    _report_sizes(plan.sizes(settings.swe_chat_revision), candidate, args.max_new_tokens)
    if args.preview:
        first = plan.session_ids[0]
        written = write_previews(
            args.preview,
            first,
            plan.sessions[first],
            candidate,
            args.prompts,
            settings.swe_chat_revision,
            gold=plan.gold,
            readings=plan.readings,
        )
        print(f"Session 1's requests for {', '.join(written)} written to {args.preview}")
    if args.dry_run:
        return
    if not args.yes:
        if not sys.stdin.isatty():
            raise RunError("nothing was sent: pass --yes to send without being asked")
        if input("Send it? [y/N] ").strip().lower() not in ("y", "yes"):
            raise RunError("nothing was sent")

    outcome, folder = send_run(plan, settings, collection_id=args.collection, folder=args.out)
    _report(outcome, folder, args.episodes, settings.redact)
