"""Session fields (spec §3 and §4's session-level descriptors): one row per session.

Built from the session's intermediate rows and SWE-chat's checkpoints table. Counts come from
the main transcript. Rows are already one per API response, so each response counts once.
A field SWE-chat doesn't carry is left empty, not defaulted: human turns logged without a
permission mode are counted apart from the mix, and without the checkpoints table the commit
links are empty rather than zero.
"""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any

import pandas as pd

from comprehension_analysis.claude_code import MAIN_TRANSCRIPT

SESSION_COLUMNS = [
    "session_id",
    "in_population",
    "first_agent_action",
    "human_turns",
    "human_turns_after_first_action",
    "first_agent_message",
    "human_turns_after_first_message",
    "human_actions",
    "messages",
    "agent_messages",
    "agent_actions",
    "subagent_runs",
    "nested_subagent_runs",
    "unlinked_subagent_runs",
    "started_at",
    "ended_at",
    "models",
    "permission_mode_mix",
    "human_turns_without_permission_mode",
    "permission_rejections",
    "interrupts",
    "tool_errors",
    "tool_results_without_error_flag",
    "pr_links",
    "checkpoints",
    "commit_shas",
    "sidechain_entries",
    "untimestamped_subagent_messages",
    "untimestamped_main_entries",
    "repaired_lines",
    "unreadable_lines",
    "rendered_chars",
    "rendered_tokens",
]


def commit_links(checkpoints: pd.DataFrame) -> dict[str, tuple[list[str], list[str]]]:
    """Each session's checkpoints and commits, from checkpoints.parquet.

    A checkpoint lists the sessions it belongs to (`session_pks`) and the commits it saved
    (`commit_shas`), both as JSON lists.
    """
    links: dict[str, tuple[set, set]] = defaultdict(lambda: (set(), set()))
    for checkpoint, sessions, shas in zip(
        checkpoints["checkpoint_pk"],
        checkpoints["session_pks"],
        checkpoints["commit_shas"],
        strict=True,
    ):
        for session_id in json.loads(sessions):
            linked_checkpoints, linked_commits = links[session_id]
            linked_checkpoints.add(checkpoint)
            linked_commits.update(json.loads(shas))
    return {sid: (sorted(cps), sorted(shas)) for sid, (cps, shas) in links.items()}


def session_fields(
    session_id: str,
    rows: pd.DataFrame,
    skipped: dict[str, int],
    links: dict[str, tuple[list[str], list[str]]] | None,
    rendered: tuple[int, int | None] = (None, None),
) -> dict[str, Any]:
    """One session's fields.

    `skipped` is the record counts from session_rows(), `links` is commit_links() output (or
    None without the table), and `rendered` is the length of the run as Docent renders it for
    a judge: characters, and tokens when a tokenizer was available.
    """
    main = rows[rows["transcript"] == MAIN_TRANSCRIPT]
    agent = main[main["role"] == "assistant"]
    tools = main[main["role"] == "tool"]
    calls = agent["tool_calls"].map(lambda calls: len(json.loads(calls)) if _present(calls) else 0)
    calls = calls.astype(int)  # with no assistant rows, the empty map would keep the text type
    actions = agent.loc[calls > 0, "position"]
    first_action = int(actions.min()) if len(actions) else None
    human = main[main["is_human_turn"]]
    after = human[human["position"] > first_action] if first_action is not None else human[:0]
    first_message = int(agent["position"].min()) if len(agent) else None
    after_message = human[human["position"] > first_message] if len(agent) else human[:0]
    real = agent.loc[~agent["is_synthetic"], "model"].dropna()
    modes = human["permission_mode"].dropna()
    checkpoints, commits = (None, None) if links is None else links.get(session_id, ([], []))
    subagents = rows.loc[rows["transcript"] != MAIN_TRANSCRIPT, "transcript"]
    nested, unlinked = _subagent_links(rows)

    return {
        "session_id": session_id,
        # Spec §3 (revised Oct 23): a human gave input and the agent answered. A session the
        # human leaves after the agent's work is in; its last delivery's M1 response is none.
        "in_population": len(human) > 0 and bool((~agent["is_synthetic"]).any()),
        "first_agent_action": first_action,
        "human_turns": len(human),
        "human_turns_after_first_action": len(after),
        "first_agent_message": first_message,
        "human_turns_after_first_message": len(after_message),
        # Tool calls declined without a word and the like (#92): not turns.
        "human_actions": int(main["is_human_action"].sum()),
        "messages": len(rows),
        "agent_messages": int((~agent["is_synthetic"]).sum()),
        "agent_actions": int(calls.sum()),
        "subagent_runs": int(subagents.nunique()),
        "nested_subagent_runs": nested,
        "unlinked_subagent_runs": unlinked,
        "started_at": main["timestamp"].min(),
        "ended_at": main["timestamp"].max(),
        "models": list(real.value_counts().index),
        "permission_mode_mix": json.dumps(modes.value_counts().to_dict(), sort_keys=True),
        "human_turns_without_permission_mode": int(human["permission_mode"].isna().sum()),
        "permission_rejections": int(tools["is_permission_rejection"].sum()),
        "interrupts": int(main["is_interrupt"].sum()),
        "tool_errors": int((tools["is_error"] == True).sum()),  # noqa: E712 (nullable boolean)
        "tool_results_without_error_flag": int(tools["is_error"].isna().sum()),
        "pr_links": int(skipped.get("pr-link", 0)),
        "checkpoints": checkpoints,
        "commit_shas": commits,
        "sidechain_entries": int(skipped.get("quirk: sidechain entry", 0)),
        "untimestamped_subagent_messages": int(
            skipped.get("quirk: subagent message without its own timestamp", 0)
        ),
        "untimestamped_main_entries": int(skipped.get("quirk: main entry without a timestamp", 0)),
        "repaired_lines": int(skipped.get("quirk: repaired line", 0)),
        "unreadable_lines": int(skipped.get("quirk: unreadable line", 0)),
        "rendered_chars": rendered[0],
        "rendered_tokens": rendered[1],
    }


def _subagent_links(rows: pd.DataFrame) -> tuple[int, int]:
    """Subagent runs launched from inside another subagent, and runs with no launching call."""
    where: dict[str, str] = {}
    for transcript, calls in zip(rows["transcript"], rows["tool_calls"], strict=True):
        if _present(calls):
            for call in json.loads(calls):
                where[call["id"]] = transcript
    firsts = rows[(rows["transcript"] != MAIN_TRANSCRIPT) & (rows["position"] == 0)]
    parents = [where.get(parent) for parent in firsts["parent_tool_use_id"]]
    nested = sum(1 for p in parents if p is not None and p != MAIN_TRANSCRIPT)
    return nested, sum(1 for p in parents if p is None)


def _present(value: Any) -> bool:
    return isinstance(value, str) and value != ""
