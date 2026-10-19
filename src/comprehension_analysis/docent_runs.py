"""Render a session's intermediate rows as one Docent agent run (spec §10, Ingest path).

Each row becomes one Docent message at the same position, so a message reference
(transcript, position) means the same thing in the intermediate files and in Docent. Adjacent
user messages are kept apart rather than merged; Docent only warns about them.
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

CONVERTER_VERSION = "comprehension-analysis/claude-code-v1"


def agent_run(session_id: str, rows: pd.DataFrame, revision: str) -> AgentRun:
    """One agent run for a session: for now, its main transcript only."""
    transcripts = []
    for name, transcript_rows in rows.groupby("transcript", sort=False):
        ordered = transcript_rows.sort_values("position")
        transcripts.append(
            Transcript(
                name=str(name),
                created_at=_first_timestamp(ordered),
                messages=[_message(row) for row in ordered.to_dict("records")],
            )
        )
    return AgentRun(
        transcripts=transcripts,
        metadata={
            "session_id": session_id,
            "swe_chat_revision": revision,
            "converter": CONVERTER_VERSION,
        },
    )


def _message(row: dict[str, Any]):
    # Parquet hands back missing values as NA, NaN or NaT; Docent wants None.
    row = {key: None if _missing(value) else value for key, value in row.items()}
    metadata = {
        "timestamp": None if row["timestamp"] is None else row["timestamp"].isoformat(),
        "model": row["attributed_model"],
        "kind": row["kind"],
        "is_human_turn": bool(row["is_human_turn"]),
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


def _missing(value: Any) -> bool:
    return value is None or (pd.api.types.is_scalar(value) and bool(pd.isna(value)))


def _present(value: Any) -> bool:
    return isinstance(value, str) and value != ""


def _first_timestamp(rows: pd.DataFrame):
    timestamps = rows["timestamp"].dropna()
    return timestamps.iloc[0].to_pydatetime() if len(timestamps) else None
