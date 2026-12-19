"""Turn a raw Claude Code transcript (SWE-chat's JSONL) into one row per message.

docs/intermediate-format.md describes the rows. This module does no I/O beyond reading the
transcript file, so the rules below can be tested on small fixtures:

- Each API response is one message. Claude Code writes one entry per content block, so
  assistant entries that share a `message.id` merge into one row, placed where the first one
  appears; tool results that arrive between the parts follow it.
- A human turn is a top-level user entry the human typed (spec §3), or a plan the human
  approved (Claude Code sends it as `Implement the following plan:`; the PI counts the
  approval as a turn). Subagent relays, interrupt notices, messages from other agents in an
  agent team, and text the agent product injects (skill bodies, caveats, compaction
  summaries, task notifications, Conductor instructions) are not. Conductor writes its
  instructions at the start of the human's own message, so text typed after them is still a
  human turn.
- A slash command is a human turn only if it is a prompt command, one that expands into
  instructions for the agent (`/commit`, a custom or plugin command). A local command
  (`/context`, `/model`, `/clear`, `/compact`, `/exit` …) runs inside Claude Code and gives
  the agent no work: it is kept as `local_command`, not a human turn (PI decision, Oct 27,
  #98). They are told apart by what follows, not by name, since plugins add their own:
  a prompt command's expanded text comes right after it.
- A local command with words for the agent typed after it is a human turn all the same (PI
  decision, Nov 19): `/compact` with instructions for the summary, `/plan` with a task. It
  keeps the kind `slash_command`. What is typed after another local command sets something
  (`/model opus`, `/effort high`, `/rename`, `/add-dir`), and the command stays local.
- Tool results are not human turns, except the ones where the human gave explicit feedback
  or approval (spec §3, revised Oct 26, #92): answers to the agent's questions
  (AskUserQuestion, or Conductor's question tool), feedback the human typed when declining a
  permission prompt, and plan approvals (ExitPlanMode). A message the human typed while a
  tool ran reaches the log as text beside that tool's result, and is a human turn too.
- A human action is something the human did through a tool's prompt without words of their
  own: declining a tool call, choosing "Chat about this" instead of answering the agent's
  questions, or submitting an empty answer. Raters see it and it counts as oversight, but it
  is not a human turn (PI decision, Oct 26, #92).
  Every row records its `kind`; HUMAN_TURN_KINDS and HUMAN_ACTION_KINDS say which kinds are
  human turns and human actions.
- Each row carries its attributed model (spec §10, Model attribution). An assistant row takes
  its own model; any other row takes the model of the nearest earlier assistant row. A
  `<synthetic>` message is never attributed: it and the rows after it take the nearest
  earlier real model.

Each subagent run becomes its own transcript, `subagent-N`, numbered in order of first
appearance (spec §10, Ingest path). In this release a subagent's messages arrive as `progress`
records (`agent_progress`) whose `parentToolUseID` names the tool call that launched the run;
the run's first message is the prompt that call sent. A run launched by a call inside another
subagent is linked to that call the same way. Older Claude Code versions logged a subagent run
as a chain of sidechain entries in the main log instead; each chain becomes a subagent
transcript too, linked to the launching call whose prompt it starts with. Subagent rows are
never human turns. System records, snapshots and queue bookkeeping, which are not messages,
are left out and counted.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

MAIN_TRANSCRIPT = "main"
CLAUDE_CODE_FORMAT = "claude_code"
SYNTHETIC_MODEL = "<synthetic>"
# The tool result Claude Code writes when the human declines a permission prompt. Denials by
# settings or hooks ("Permission to use … has been denied") are not the human's and don't match.
PERMISSION_REJECTION = "The user doesn't want to proceed with this tool use"
# What follows it when the human typed feedback with the rejection.
REJECTION_FEEDBACK = "To tell you how to proceed, the user said:"
# What Claude Code puts there when the human picks "Chat about this" on the agent's questions:
# a template, not the human's words.
CHAT_ABOUT_THIS = "The user wants to clarify these questions"
# ExitPlanMode's result when the human edited the plan before approving it.
EDITED_PLAN = "## Approved Plan (edited by user)"
# Claude Code's own notices beside a tool result; any other text there is the human's.
TOOL_RESULT_NOTICES = frozenset({"Tool loaded."})

# Kinds that count as human turns: typed by the human, answers and feedback the human gave
# through a tool result, or (plan_approval) a plan the human approved. The rest are injected
# or not the human's. A slash command starts as `slash_command` and becomes `local_command`,
# not a turn, once the transcript shows nothing expanded it and the human typed no words for
# the agent after it (mark_local_commands).
HUMAN_TURN_KINDS = frozenset(
    {
        "prompt",
        "slash_command",
        "bash_input",
        "queued_prompt",
        "plan_approval",
        "question_answer",
        "rejection_feedback",
        "edited_plan_approval",
    }
)
# Tool-row kinds that are human actions: the human acted through a tool's prompt without
# words of their own. Not human turns.
HUMAN_ACTION_KINDS = frozenset({"rejection", "chat_about_this", "empty_answer"})
# Claude Code's own local commands that hand what the human types after them to the agent:
# instructions for the summary, a task to plan. A plugin's command of the same name
# (`/tools:plan`) is not one of them.
WORDS_FOR_THE_AGENT = frozenset({"/compact", "/plan"})
_COMMAND_NAME = re.compile(r"<command-name>(.*?)</command-name>", re.DOTALL)
_COMMAND_ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.DOTALL)

# Injected wrappers recognized by their leading tag.
_LEADING_TAG_KINDS = {
    "<command-name>": "slash_command",
    "<command-message>": "slash_command",
    "<command-args>": "slash_command",
    "<bash-input>": "bash_input",
    "<local-command-caveat>": "command_output",
    "<local-command-stdout>": "command_output",
    "<local-command-stderr>": "command_output",
    "<bash-stdout>": "command_output",
    "<bash-stderr>": "command_output",
    "<task-notification>": "task_notification",
    "<system_instruction>": "system_instruction",
    "<system-instruction>": "system_instruction",
    "<teammate-message>": "teammate_message",
    "<ci-monitor-event>": "injected",
}
_LEADING_TAG = re.compile(r"<([A-Za-z_-]+)[\s>]")
# Conductor's instructions, written at the start of an entry that may go on with the human's
# own message.
_SYSTEM_INSTRUCTION = re.compile(r"\s*<(system[_-]instruction)>.*?</\1>", re.DOTALL)
# Editor context an IDE extension adds to a prompt; a prompt that is only this is injected.
_IDE_CONTEXT = re.compile(r"<(ide_[a-z_]+)>.*?</\1>", re.DOTALL)

ROW_COLUMNS = [
    "transcript",
    "position",
    "role",
    "kind",
    "is_human_turn",
    "is_human_action",
    "is_interrupt",
    "timestamp",
    "model",
    "is_synthetic",
    "attributed_model",
    "api_message_id",
    "text",
    "reasoning",
    "tool_calls",
    "tool_use_id",
    "tool_name",
    "is_error",
    "is_permission_rejection",
    "tool_interrupted",
    "permission_mode",
    "parent_tool_use_id",
    "agent_id",
    "source_lines",
]


def read_records(path: Path, quirks: Counter | None = None) -> list[tuple[int, dict[str, Any]]]:
    """Parse a JSONL transcript into (line number, record) pairs, skipping blank lines.

    A few logs in the release are damaged: two records share a line (the newline between
    them is missing), NUL bytes pad a line, or a line is cut off, garbled or partly
    overwritten with NUL bytes. Records sharing a line are split and padding is skipped,
    which counts as a repaired line in `quirks`. A record that can't be read whole is left
    out, never patched, and its line counts as unreadable (records read before it on the
    same line are kept).
    """
    quirks = Counter() if quirks is None else quirks
    records = []
    with path.open(encoding="utf-8") as f:
        for line_no, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                values, repaired, damaged = [json.loads(line)], False, False
            except ValueError:
                values, damaged = _decode_line(line)
                repaired = not damaged
            records += [(line_no, value) for value in values if isinstance(value, dict)]
            if damaged or not values or not all(isinstance(value, dict) for value in values):
                quirks["quirk: unreadable line"] += 1
            elif repaired:
                quirks["quirk: repaired line"] += 1
    return records


_PADDING = " \t\r\n\x00"  # NUL bytes between records are padding; inside one they are damage


def _decode_line(line: str) -> tuple[list[Any], bool]:
    """The JSON values on one line, read left to right, and whether some of it was unreadable."""
    decoder = json.JSONDecoder()
    values: list[Any] = []
    pos = 0
    while True:
        while pos < len(line) and line[pos] in _PADDING:
            pos += 1
        if pos == len(line):
            return values, False
        try:
            value, pos = decoder.raw_decode(line, pos)
        except ValueError:
            return values, True
        values.append(value)


def line_values(line: str) -> list[Any]:
    """The JSON values on one line of a log, read as `read_records` reads it: the line
    whole, or, of a damaged line, each value that can be read whole."""
    try:
        return [json.loads(line)]
    except ValueError:
        return _decode_line(line)[0]


def transcript_format(path: Path) -> str:
    """`claude_code` if the file is a Claude Code JSONL log, else `other` (or `empty`).

    Spec §3 identifies a Claude Code session by its transcript format, not SWE-chat's agent
    label. A Claude Code log has user or assistant entries with a `uuid`, a `sessionId` and a
    `message`; other agents' logs (Codex rollouts, OpenCode and Gemini JSON documents, Cursor
    and Copilot captures) have none.
    """
    lines = 0
    with path.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            if not line.strip():
                continue
            lines += 1
            try:
                values = [json.loads(line)]
            except ValueError:
                # A damaged line reads as read_records() reads it. A line of a pretty-printed
                # JSON document (another agent's format) yields no entry.
                values, _ = _decode_line(line)
            if any(_is_claude_code_entry(value) for value in values):
                return CLAUDE_CODE_FORMAT
    return "other" if lines else "empty"


def _is_claude_code_entry(record: Any) -> bool:
    return (
        isinstance(record, dict)
        and record.get("type") in ("user", "assistant")
        and "uuid" in record
        and "sessionId" in record
        and isinstance(record.get("message"), dict)
    )


def classify_user_text(text: str, record: dict[str, Any]) -> str:
    """The kind of a user entry that is not a tool result."""
    stripped = text.lstrip()
    if record.get("isCompactSummary") or stripped.startswith(
        "This session is being continued from a previous conversation"
    ):
        return "compact_summary"
    if stripped.startswith("[Request interrupted by user"):
        return "interrupt"
    if record.get("isMeta"):
        if record.get("sourceToolUseID") or stripped.startswith("Base directory for this skill"):
            return "skill_body"
        return "injected"
    match = _LEADING_TAG.match(stripped)
    kind = _LEADING_TAG_KINDS.get(f"<{match.group(1)}>") if match else None
    if kind == "system_instruction":
        rest = stripped
        while block := _SYSTEM_INSTRUCTION.match(rest):
            rest = rest[block.end() :]
        if rest != stripped and _IDE_CONTEXT.sub("", rest).strip():
            return classify_user_text(rest, record)  # what the human typed after them
    if kind:
        return kind
    if stripped.startswith("Implement the following plan:"):
        return "plan_approval"
    if not _IDE_CONTEXT.sub("", stripped).strip():
        return "injected"
    return "prompt"


_EMPTY_ANSWER = re.compile(r"User has answered your questions:\s*\.?\s*(You can now|$)")


def classify_tool_result(text: str, tool_name: str | None) -> str:
    """The kind of a tool row: `tool_result`, or the human input the result carries (#92)."""
    if text.startswith("User has answered your questions"):
        # AskUserQuestion: the human picked or typed the answers, or submitted none.
        return "empty_answer" if _EMPTY_ANSWER.match(text) else "question_answer"
    if (tool_name or "").endswith("AskUserQuestion") and text.startswith("User responses:"):
        return "question_answer"  # Conductor's own question tool
    if text.startswith(PERMISSION_REJECTION):
        if REJECTION_FEEDBACK not in text:
            return "rejection"  # declined without a word
        said = text.split(REJECTION_FEEDBACK, 1)[1].lstrip()
        return "chat_about_this" if said.startswith(CHAT_ABOUT_THIS) else "rejection_feedback"
    if text.startswith(("User has approved your plan", "User has approved exiting plan mode")):
        # ExitPlanMode, approved in the session: as written, or after the human edited it.
        return "edited_plan_approval" if EDITED_PLAN in text else "plan_approval"
    return "tool_result"


def mark_local_commands(rows: list[dict]) -> None:
    """Make each slash command that nothing expanded a `local_command`, not a human turn (#98).

    `rows` is one transcript's rows in order. A prompt command (`/commit`, a custom or plugin
    command) is followed at once by its expanded text: a meta entry, `skill_body` or
    `injected`. A local command runs inside Claude Code and gives the agent no work, so
    something else follows: its output, the caveat before the next local command, the next
    message (the agent's reply already under way, for a `/context` run mid-task), or nothing.
    On the pinned release this misreads 3 of 7,060 slash commands (docs/intermediate-format.md).

    A local command with words for the agent typed after it stays as it is, a human turn (PI
    decision, Nov 19): `/compact` with instructions, `/plan` with a task.
    """
    for i, row in enumerate(rows):
        following = rows[i + 1] if i + 1 < len(rows) else None
        if row["kind"] != "slash_command" or (following and _expands(following)):
            continue
        if _has_words_for_the_agent(row):
            continue
        row["kind"] = "local_command"
        row["is_human_turn"] = False


def _has_words_for_the_agent(row: dict) -> bool:
    """Whether a slash command is `/compact` or `/plan` with something typed after it."""
    text = row["text"] or ""
    name, args = _COMMAND_NAME.search(text), _COMMAND_ARGS.search(text)
    if not (name and args):
        return False
    return name.group(1).strip() in WORDS_FOR_THE_AGENT and bool(args.group(1).strip())


def _expands(row: dict) -> bool:
    """Whether the row is a slash command's expanded text."""
    if row["kind"] == "skill_body":
        return True
    caveat = (row["text"] or "").lstrip().startswith("<local-command-caveat>")
    return row["kind"] == "injected" and not caveat


def session_rows(records: list[tuple[int, dict[str, Any]]]) -> tuple[list[dict], Counter]:
    """Rows for every transcript in a session, plus counts of records left out and quirks.

    The counts are keyed by record type for records left out, and by a description for
    data quirks (entries with no timestamp of their own).

    The main transcript's rows come first, then each subagent transcript's, in order of first
    appearance. Positions count from 0 within each transcript.
    """
    tool_names: dict[str, str] = {}
    main = _Transcript(MAIN_TRANSCRIPT)
    subagents: dict[Any, _Transcript] = {}
    skipped: Counter = Counter()
    launches: dict[str, list[str]] = {}  # a launching call's prompt -> its call IDs, in order
    chain_root: dict[str, str] = {}  # a sidechain entry's uuid -> the uuid its chain starts at

    for line_no, record in records:
        rtype = record.get("type")
        data = record.get("data") or {}
        if record.get("isSidechain"):
            # Older Claude Code logged each subagent run in the main log as a chain of sidechain
            # entries. The chain starts at the prompt its launching call sent, which links it.
            skipped["quirk: sidechain entry"] += 1
            root = chain_root.get(record.get("parentUuid")) or record.get("uuid")
            chain_root[record.get("uuid")] = root
            if ("sidechain", root) not in subagents:
                prompt = _text((record.get("message") or {}).get("content"))
                parent = (launches.get(prompt) or [None]).pop(0)
                subagents[("sidechain", root)] = _Transcript(
                    f"subagent-{len(subagents) + 1}", parent
                )
            subagents[("sidechain", root)].add(line_no, record, tool_names)
        elif rtype == "progress" and data.get("type") == "agent_progress":
            parent = record.get("parentToolUseID")
            if parent not in subagents:
                subagents[parent] = _Transcript(
                    f"subagent-{len(subagents) + 1}", parent, data.get("agentId")
                )
            message = data.get("message") or {}
            if not message.get("timestamp"):
                skipped["quirk: subagent message without its own timestamp"] += 1
            entry = {**message, "timestamp": message.get("timestamp") or record.get("timestamp")}
            subagents[parent].add(line_no, entry, tool_names)
        elif rtype in ("assistant", "user"):
            if not record.get("timestamp"):
                skipped["quirk: main entry without a timestamp"] += 1
            for call in _launching_calls(record):
                launches.setdefault(_text(call["input"].get("prompt")), []).append(call["id"])
            if not main.add(line_no, record, tool_names):
                skipped["empty user entry"] += 1
        elif (
            rtype == "attachment"
            and (record.get("attachment") or {}).get("type") == "queued_command"
        ):
            main.add_queued_command(line_no, record)
        else:
            skipped[rtype or "untyped"] += 1

    rows = main.finish(parent_model=None)
    call_rows = _call_rows(rows)
    for sub in subagents.values():
        parent_row = call_rows.get(sub.parent_tool_use_id)
        sub_rows = sub.finish(parent_model=parent_row["attributed_model"] if parent_row else None)
        call_rows.update(_call_rows(sub_rows))
        rows += sub_rows
    return rows, skipped


def main_transcript_rows(records: list[tuple[int, dict[str, Any]]]) -> tuple[list[dict], Counter]:
    """Rows for the main transcript only, plus counts of the records left out."""
    rows, skipped = session_rows(records)
    return [row for row in rows if row["transcript"] == MAIN_TRANSCRIPT], skipped


class _Transcript:
    """Rows for one transcript, built entry by entry."""

    def __init__(self, name: str, parent_tool_use_id: str | None = None, agent_id=None):
        self.name = name
        self.parent_tool_use_id = parent_tool_use_id
        self.agent_id = agent_id
        self.is_subagent = name != MAIN_TRANSCRIPT
        self.rows: list[dict] = []
        self.by_message_id: dict[str, dict] = {}

    def add(self, line_no: int, entry: dict[str, Any], tool_names: dict[str, str]) -> bool:
        """Add a user or assistant entry. False if it was an empty user entry."""
        if entry.get("type") == "assistant":
            self._add_assistant(line_no, entry, tool_names)
            return True
        if entry.get("type") == "user":
            return self._add_user(line_no, entry, tool_names)
        return True

    def finish(self, parent_model: str | None) -> list[dict]:
        """Mark local commands (#98), number the rows and attribute models (spec §10).

        An assistant row takes its own model; any other row takes the nearest earlier real
        model in this transcript. A subagent's rows before its first real model (its prompt)
        take the model of the main-loop row that launched it.
        """
        mark_local_commands(self.rows)
        last_real = parent_model
        for position, row in enumerate(self.rows):
            row["position"] = position
            if row["role"] == "assistant" and row["model"] and not row["is_synthetic"]:
                last_real = row["model"]
            row["attributed_model"] = last_real
        return self.rows

    def _row(self, role: str, kind: str, line_no: int, entry: dict[str, Any]) -> dict:
        row = {
            "transcript": self.name,
            "position": None,
            "role": role,
            "kind": kind,
            "is_human_turn": False,
            "is_human_action": False,
            "is_interrupt": False,
            "timestamp": entry.get("timestamp"),
            "model": None,
            "is_synthetic": False,
            "attributed_model": None,
            "api_message_id": None,
            "text": "",
            "reasoning": None,
            "tool_calls": None,
            "tool_use_id": None,
            "tool_name": None,
            "is_error": None,
            "is_permission_rejection": False,
            "tool_interrupted": None,
            "permission_mode": entry.get("permissionMode"),
            "parent_tool_use_id": self.parent_tool_use_id,
            "agent_id": self.agent_id,
            "source_lines": [line_no],
        }
        self.rows.append(row)
        return row

    def _add_assistant(self, line_no, entry, tool_names) -> None:
        message = entry.get("message") or {}
        message_id = message.get("id")
        row = self.by_message_id.get(message_id) if message_id else None
        if row is None:
            row = self._row("assistant", "response", line_no, entry)
            row["model"] = message.get("model")
            row["is_synthetic"] = row["model"] == SYNTHETIC_MODEL
            row["api_message_id"] = message_id
            row["tool_calls"] = []
            if message_id:
                self.by_message_id[message_id] = row
        else:
            row["source_lines"].append(line_no)

        content = message.get("content")
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content or []
        for block in blocks:
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "text" and block.get("text"):
                row["text"] = _join(row["text"], block["text"])
            elif btype == "thinking" and block.get("thinking"):
                row["reasoning"] = _join(row["reasoning"], block["thinking"])
            elif btype == "tool_use":
                call = {key: block.get(key) for key in ("id", "name", "input")}
                row["tool_calls"].append(call)
                tool_names[call["id"]] = call["name"]

    def _add_user(self, line_no, entry, tool_names) -> bool:
        content = (entry.get("message") or {}).get("content")
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content or []
        blocks = [b for b in blocks if isinstance(b, dict)]
        texts = [b.get("text") or "" for b in blocks if b.get("type") == "text"]
        images = sum(1 for b in blocks if b.get("type") == "image")
        tool_results = [b for b in blocks if b.get("type") == "tool_result"]

        for block in tool_results:
            row = self._row("tool", "tool_result", line_no, entry)
            row["tool_use_id"] = block.get("tool_use_id")
            row["tool_name"] = tool_names.get(row["tool_use_id"])
            row["text"] = _tool_result_text(block.get("content"))
            row["kind"] = classify_tool_result(row["text"], row["tool_name"])
            row["is_human_turn"] = row["kind"] in HUMAN_TURN_KINDS and not self.is_subagent
            row["is_human_action"] = row["kind"] in HUMAN_ACTION_KINDS and not self.is_subagent
            row["is_error"] = block.get("is_error")  # None when the log leaves it out
            row["is_permission_rejection"] = row["text"].startswith(PERMISSION_REJECTION)
            result = entry.get("toolUseResult")
            if isinstance(result, dict) and isinstance(result.get("interrupted"), bool):
                row["tool_interrupted"] = result["interrupted"]
        if tool_results:
            # Text beside tool results: Claude Code's notices ("Tool loaded."), or a message the
            # human typed while the tool ran, which Claude Code delivers with its result (#92).
            text = "\n".join(texts)
            if text.strip():
                if text.strip() in TOOL_RESULT_NOTICES:
                    kind = "injected"
                else:
                    kind = classify_user_text(text, entry)
                    kind = "queued_prompt" if kind == "prompt" else kind
                row = self._row("user", kind, line_no, entry)
                row["text"] = text
                row["is_human_turn"] = kind in HUMAN_TURN_KINDS and not self.is_subagent
                row["is_interrupt"] = kind == "interrupt"
            return True

        text = "\n".join(texts + ["[image]"] * images)
        if not text.strip():
            return False
        if self.is_subagent and not self.rows:
            kind = "subagent_prompt"  # the prompt the launching call sent
        else:
            kind = classify_user_text("\n".join(texts) or text, entry)
        row = self._row("user", kind, line_no, entry)
        row["text"] = text
        row["is_human_turn"] = kind in HUMAN_TURN_KINDS and not self.is_subagent
        row["is_interrupt"] = kind == "interrupt"
        return True

    def add_queued_command(self, line_no, record) -> None:
        """A message delivered mid-turn as an attachment: a queued prompt or a notification."""
        attachment = record["attachment"]
        prompt = attachment.get("prompt")
        if isinstance(prompt, list):
            prompt = "\n".join(b.get("text") or "" for b in prompt if isinstance(b, dict))
        mode = attachment.get("commandMode")
        kind = {"prompt": "queued_prompt", "task-notification": "task_notification"}.get(
            mode, "injected"
        )
        row = self._row("user", kind, line_no, record)
        row["text"] = prompt or ""
        row["is_human_turn"] = kind in HUMAN_TURN_KINDS


def _launching_calls(record: dict[str, Any]) -> list[dict]:
    """The subagent-launching tool calls (Task or Agent) in an assistant entry."""
    content = (record.get("message") or {}).get("content")
    if record.get("type") != "assistant" or not isinstance(content, list):
        return []
    return [
        block
        for block in content
        if isinstance(block, dict)
        and block.get("type") == "tool_use"
        and block.get("name") in ("Task", "Agent")
        and isinstance(block.get("input"), dict)
        and block.get("id")
    ]


def _text(content: Any) -> str:
    """A message's text: the string itself, or its text blocks joined."""
    if isinstance(content, str):
        return content
    blocks = content if isinstance(content, list) else []
    return "\n".join(
        b.get("text") or "" for b in blocks if isinstance(b, dict) and b.get("type") == "text"
    )


def _call_rows(rows: list[dict]) -> dict[str, dict]:
    """Each tool call's ID, mapped to the assistant row that made it."""
    return {
        call["id"]: row
        for row in rows
        if row["role"] == "assistant"
        for call in row["tool_calls"] or []
        if call.get("id")
    }


def _tool_result_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    parts = []
    for block in content or []:
        if isinstance(block, dict):
            if block.get("type") == "text":
                parts.append(block.get("text") or "")
            elif block.get("type") == "image":
                parts.append("[image]")
    return "\n".join(parts)


def _join(existing: str | None, new: str) -> str:
    return f"{existing}\n\n{new}" if existing else new
