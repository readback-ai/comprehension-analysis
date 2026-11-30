"""Render a session's intermediate rows as one Docent agent run (spec §10, Ingest path).

Each row becomes one Docent message at the same position, so a message reference
(transcript, position) means the same thing in the intermediate files and in Docent: the rater
tool's `main:3` is a judge's `T0B3` (`block_refs`). Adjacent user messages are kept apart
rather than merged; Docent only warns about them.
"""

from __future__ import annotations

import json
from typing import Any

import pandas as pd
from docent.data_models import AgentRun, Transcript
from docent.data_models.chat import (
    AssistantMessage,
    ContentReasoning,
    ContentText,
    ToolCall,
    ToolMessage,
    UserMessage,
)

CONVERTER_VERSION = "comprehension-analysis/claude-code-v3"  # v3: local commands (#98)


def agent_run(
    session_id: str, rows: pd.DataFrame, revision: str, session: dict[str, Any] | None = None
) -> AgentRun:
    """One agent run for a session: the main transcript, then one per subagent run.

    A subagent transcript's metadata links it to the tool call that launched it: the call's
    ID, and the message that made it as a Docent block reference (`T0B3`: transcript 0,
    message 3). It also says whether the run's result came back to that transcript
    (`relayed`), and the launching call's `subagent_type` and `description`. Run metadata
    carries the session fields, when given.
    """
    groups = _transcripts(rows)
    index = {name: i for i, (name, _) in enumerate(groups)}
    calls = _calls(groups, index)
    transcripts = []
    for name, ordered in groups:
        records = ordered.to_dict("records")
        transcripts.append(
            Transcript(
                name=name,
                created_at=_first_timestamp(ordered),
                messages=[_message(row) for row in records],
                metadata=_subagent_metadata(records[0], calls) if name != "main" else {},
            )
        )
    return AgentRun(
        transcripts=transcripts,
        metadata={
            **_session_metadata(session or {}),
            "session_id": session_id,
            "swe_chat_revision": revision,
            "converter": CONVERTER_VERSION,
        },
    )


def block_refs(rows: pd.DataFrame) -> dict[str, str]:
    """Each message's reference in the rater tool (`transcript:position`, as `main:3`) and in
    the session's Docent run, as a judge cites it (`T<transcript index>B<position>`)."""
    return {
        f"{name}:{int(position)}": _block(index, position)
        for index, (name, ordered) in enumerate(_transcripts(rows))
        for position in ordered["position"]
    }


def _transcripts(rows: pd.DataFrame) -> list[tuple[str, pd.DataFrame]]:
    """The run's transcripts in order (as each first appears: the main one, then each subagent
    run), each with its rows in position order."""
    return [
        (str(name), group.sort_values("position"))
        for name, group in rows.groupby("transcript", sort=False)
    ]


def _block(transcript_index: int, position: int) -> str:
    return f"T{transcript_index}B{int(position)}"


def _message(row: dict[str, Any]):
    # Parquet hands back missing values as NA, NaN or NaT; Docent wants None.
    row = {key: None if _missing(value) else value for key, value in row.items()}
    metadata = {
        "timestamp": None if row["timestamp"] is None else row["timestamp"].isoformat(),
        "model": row["attributed_model"],
        "kind": row["kind"],
        "is_human_turn": bool(row["is_human_turn"]),
        "is_human_action": bool(row["is_human_action"]),
    }
    if row["role"] == "assistant":
        content = []
        if _present(row["reasoning"]):
            content.append(ContentReasoning(reasoning=row["reasoning"]))
        if _present(row["text"]):
            content.append(ContentText(text=row["text"]))
        calls = json.loads(row["tool_calls"]) if _present(row["tool_calls"]) else []
        return AssistantMessage(
            content=content or "",
            model=row["model"],
            tool_calls=[
                ToolCall(
                    id=call["id"] or "",
                    function=call["name"] or "",
                    arguments=call["input"] if isinstance(call["input"], dict) else {},
                    type="function",
                )
                for call in calls
            ]
            or None,
            metadata=metadata,
        )
    if row["role"] == "tool":
        return ToolMessage(
            content=row["text"] or "",
            tool_call_id=row["tool_use_id"],
            function=row["tool_name"],
            error={"message": "tool reported an error"} if row["is_error"] is True else None,
            metadata=metadata,
        )
    return UserMessage(content=row["text"] or "", metadata=metadata)


def add_session_metadata(run: AgentRun, session: dict[str, Any]) -> None:
    """Put a session's fields into an existing run's metadata."""
    run.metadata.update(_session_metadata(session))


def _session_metadata(session: dict[str, Any]) -> dict[str, Any]:
    """Session fields as JSON-ready values: timestamps as ISO text, the mode mix as a dict."""
    metadata = {}
    for key, value in session.items():
        if isinstance(value, pd.Timestamp):
            value = None if pd.isna(value) else value.isoformat()
        elif key == "permission_mode_mix" and isinstance(value, str):
            value = json.loads(value)
        metadata[key] = value
    return metadata


def _calls(groups, index) -> dict[str, dict[str, Any]]:
    """Each tool call: where it was made, its input, and whether a result came back."""
    calls: dict[str, dict[str, Any]] = {}
    for name, ordered in groups:
        for row in ordered.to_dict("records"):
            if row["role"] == "assistant" and _present(row["tool_calls"]):
                for call in json.loads(row["tool_calls"]):
                    calls[call["id"]] = {
                        "block": _block(index[name], row["position"]),
                        "input": call["input"] if isinstance(call["input"], dict) else {},
                        "transcript": name,
                        "relayed": False,
                    }
    for name, ordered in groups:
        for tool_use_id in ordered.loc[ordered["role"] == "tool", "tool_use_id"].dropna():
            if tool_use_id in calls and calls[tool_use_id]["transcript"] == name:
                calls[tool_use_id]["relayed"] = True
    return calls


def _subagent_metadata(first_row: dict[str, Any], calls: dict[str, dict]) -> dict[str, Any]:
    parent = first_row["parent_tool_use_id"]
    call = calls.get(parent) if isinstance(parent, str) else None
    return {
        "parent_tool_use_id": parent if isinstance(parent, str) else None,
        "started_by": call["block"] if call else None,
        "relayed": call["relayed"] if call else False,
        "agent_id": None if _missing(first_row["agent_id"]) else first_row["agent_id"],
        "subagent_type": (call or {}).get("input", {}).get("subagent_type"),
        "description": (call or {}).get("input", {}).get("description"),
    }


def _missing(value: Any) -> bool:
    return value is None or (pd.api.types.is_scalar(value) and bool(pd.isna(value)))


def _present(value: Any) -> bool:
    return isinstance(value, str) and value != ""


def _first_timestamp(rows: pd.DataFrame):
    timestamps = rows["timestamp"].dropna()
    return timestamps.iloc[0].to_pydatetime() if len(timestamps) else None
