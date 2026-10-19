"""Turn a raw Claude Code transcript (SWE-chat's JSONL) into one row per message.

docs/intermediate-format.md describes the rows. This module does no I/O beyond reading the
transcript file, so the rules below can be tested on small fixtures:

- Each API response is one message. Claude Code writes one entry per content block, so
  assistant entries that share a `message.id` merge into one row, placed where the first one
  appears; tool results that arrive between the parts follow it.
- A human turn is a top-level user entry the human typed (spec §3). Tool results, subagent
  relays, interrupt notices, and text the agent product injects (skill bodies, caveats,
  compaction summaries, plan approvals, task notifications, Conductor instructions) are not.
  Every user row records its `kind`; HUMAN_TURN_KINDS says which kinds are human turns.
- Each row carries its attributed model (spec §10, Model attribution). An assistant row takes
  its own model; any other row takes the model of the nearest earlier assistant row. A
  `<synthetic>` message is never attributed: it and the rows after it take the nearest
  earlier real model.

Only the main transcript is built here. Subagent traffic (`progress` records, and sidechain
entries in older versions) is left out; system records, snapshots and queue bookkeeping are
not messages.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

MAIN_TRANSCRIPT = "main"
SYNTHETIC_MODEL = "<synthetic>"

# User-row kinds that count as human turns. The rest are injected or not typed by the human.
HUMAN_TURN_KINDS = frozenset({"prompt", "slash_command", "bash_input", "queued_prompt"})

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
}
_LEADING_TAG = re.compile(r"<[A-Za-z_-]+>")
# Editor context an IDE extension adds to a prompt; a prompt that is only this is injected.
_IDE_CONTEXT = re.compile(r"<(ide_[a-z_]+)>.*?</\1>", re.DOTALL)

ROW_COLUMNS = [
    "transcript",
    "position",
    "role",
    "kind",
    "is_human_turn",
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
    "permission_mode",
    "parent_tool_use_id",
    "source_lines",
]


def read_records(path: Path) -> list[tuple[int, dict[str, Any]]]:
    """Parse a JSONL transcript into (line number, record) pairs, skipping blank lines."""
    records = []
    with path.open(encoding="utf-8") as f:
        for line_no, line in enumerate(f, 1):
            if line.strip():
                records.append((line_no, json.loads(line)))
    return records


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
    if match and match.group(0) in _LEADING_TAG_KINDS:
        return _LEADING_TAG_KINDS[match.group(0)]
    if stripped.startswith("Implement the following plan:"):
        return "plan_approval"
    if not _IDE_CONTEXT.sub("", stripped).strip():
        return "injected"
    return "prompt"


def main_transcript_rows(records: list[tuple[int, dict[str, Any]]]) -> tuple[list[dict], Counter]:
    """Rows for the main transcript, in order, plus counts of the records left out."""
    rows: list[dict] = []
    skipped: Counter = Counter()
    by_message_id: dict[str, dict] = {}
    tool_names: dict[str, str] = {}

    for line_no, record in records:
        rtype = record.get("type")
        if record.get("isSidechain"):
            skipped["sidechain"] += 1
        elif rtype == "assistant":
            _add_assistant(rows, by_message_id, tool_names, line_no, record)
        elif rtype == "user":
            if not _add_user(rows, tool_names, line_no, record):
                skipped["empty user entry"] += 1
        elif (
            rtype == "attachment"
            and (record.get("attachment") or {}).get("type") == "queued_command"
        ):
            _add_queued_command(rows, line_no, record)
        else:
            skipped[rtype or "untyped"] += 1

    for position, row in enumerate(rows):
        row["position"] = position
    _attribute_models(rows)
    return rows, skipped


def _row(role: str, kind: str, line_no: int, record: dict[str, Any]) -> dict:
    return {
        "transcript": MAIN_TRANSCRIPT,
        "position": None,
        "role": role,
        "kind": kind,
        "is_human_turn": False,
        "is_interrupt": False,
        "timestamp": record.get("timestamp"),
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
        "permission_mode": record.get("permissionMode"),
        "parent_tool_use_id": None,
        "source_lines": [line_no],
    }


def _add_assistant(rows, by_message_id, tool_names, line_no, record) -> None:
    message = record.get("message") or {}
    message_id = message.get("id")
    row = by_message_id.get(message_id) if message_id else None
    if row is None:
        row = _row("assistant", "response", line_no, record)
        row["model"] = message.get("model")
        row["is_synthetic"] = row["model"] == SYNTHETIC_MODEL
        row["api_message_id"] = message_id
        row["tool_calls"] = []
        rows.append(row)
        if message_id:
            by_message_id[message_id] = row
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
            call = {"id": block.get("id"), "name": block.get("name"), "input": block.get("input")}
            row["tool_calls"].append(call)
            tool_names[call["id"]] = call["name"]


def _add_user(rows, tool_names, line_no, record) -> bool:
    content = (record.get("message") or {}).get("content")
    blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content or []
    blocks = [b for b in blocks if isinstance(b, dict)]
    texts = [b.get("text") or "" for b in blocks if b.get("type") == "text"]
    images = sum(1 for b in blocks if b.get("type") == "image")
    tool_results = [b for b in blocks if b.get("type") == "tool_result"]

    for block in tool_results:
        row = _row("tool", "tool_result", line_no, record)
        row["tool_use_id"] = block.get("tool_use_id")
        row["tool_name"] = tool_names.get(row["tool_use_id"])
        row["text"] = _tool_result_text(block.get("content"))
        row["is_error"] = block.get("is_error")  # None when the log leaves it out
        rows.append(row)
    if tool_results:
        # Text riding along with tool results is the agent product's (e.g. "Tool loaded.").
        if any(t.strip() for t in texts):
            row = _row("user", "injected", line_no, record)
            row["text"] = "\n".join(texts)
            rows.append(row)
        return True

    text = "\n".join(texts + ["[image]"] * images)
    if not text.strip():
        return False
    kind = classify_user_text("\n".join(texts) or text, record)
    row = _row("user", kind, line_no, record)
    row["text"] = text
    row["is_human_turn"] = kind in HUMAN_TURN_KINDS
    row["is_interrupt"] = kind == "interrupt"
    rows.append(row)
    return True


def _add_queued_command(rows, line_no, record) -> None:
    """A prompt typed while the agent was working, delivered mid-turn as an attachment."""
    attachment = record["attachment"]
    prompt = attachment.get("prompt")
    if isinstance(prompt, list):
        prompt = "\n".join(b.get("text") or "" for b in prompt if isinstance(b, dict))
    mode = attachment.get("commandMode")
    kind = {"prompt": "queued_prompt", "task-notification": "task_notification"}.get(
        mode, "injected"
    )
    row = _row("user", kind, line_no, record)
    row["text"] = prompt or ""
    row["is_human_turn"] = kind in HUMAN_TURN_KINDS
    rows.append(row)


def _attribute_models(rows: list[dict]) -> None:
    last_real: str | None = None
    for row in rows:
        if row["role"] == "assistant" and row["model"] and not row["is_synthetic"]:
            last_real = row["model"]
        row["attributed_model"] = last_real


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
