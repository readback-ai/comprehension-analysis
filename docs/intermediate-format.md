# Intermediate format

The converter (`uv run convert-sessions`) writes one Parquet file per session to
`$CA_DATA_DIR/intermediate/messages/<session_id>.parquet`, outside git. Each row is one
message. Metrics and statistics read these files; the Docent adapter renders them as agent
runs, one Docent message per row at the same position.

The source is the session's raw Claude Code transcript (`transcripts/*.jsonl`) in the pinned
SWE-chat release. `src/comprehension_analysis/claude_code.py` holds the rules.

## Rows

Rows are in transcript order: the order of the raw file, not of timestamps, which run
backwards in places (parallel tool results finish out of order).

| Column | Type | Meaning |
| --- | --- | --- |
| `transcript` | string | Where the message ran: `main` for the main loop. Subagent transcripts (`subagent-N`) come with #66. |
| `position` | int | 0-based position in its transcript. A message reference is (`transcript`, `position`). |
| `role` | string | `user`, `assistant` or `tool`. |
| `kind` | string | What the message is; see Kinds below. |
| `is_human_turn` | bool | Whether the human typed it (spec §3). True only for the human-turn kinds below. |
| `is_interrupt` | bool | An interrupt notice (`[Request interrupted by user…]`). |
| `timestamp` | timestamp (UTC) | When the message was logged; for a merged response, its first entry. |
| `model` | string | Assistant rows: the model the log names, including `<synthetic>`. Empty otherwise. |
| `is_synthetic` | bool | Assistant rows whose model is `<synthetic>` (made by Claude Code, not a model). |
| `attributed_model` | string | The row's attributed model (spec §10, Model attribution). Empty when no real model precedes the row: those units go in the unknown group. |
| `api_message_id` | string | Assistant rows: the API response ID (`message.id`). |
| `text` | string | Text content. Tool rows: the result text. Images appear as `[image]`. |
| `reasoning` | string | Assistant rows: thinking text, if logged. |
| `tool_calls` | string (JSON) | Assistant rows: the tool calls, as a list of `{id, name, input}`. |
| `tool_use_id` | string | Tool rows: the call this result answers. |
| `tool_name` | string | Tool rows: the called tool's name. |
| `is_error` | bool | Tool rows: the result's `is_error` flag. Empty when the log leaves it out, which is most results. |
| `permission_mode` | string | The permission mode on the user entry the row came from, when the log records one. |
| `parent_tool_use_id` | string | Subagent rows: the main-loop tool call that started the subagent (#66). Empty in `main`. |
| `source_lines` | list of int | Line numbers in the raw transcript the row was built from. |

A field the log doesn't carry is left empty, not given a default.

## Messages and merging

- **Assistant responses.** Claude Code writes one log entry per content block (thinking,
  text, each tool call). Entries that share an API response ID (`message.id`) become one
  row, placed where the first one appears. Tool results that arrive between its parts follow
  it, so every tool result comes after the call it answers.
- **Tool results.** Each `tool_result` block is its own `tool` row.
- **Left out.** Subagent traffic (`progress` records, and `isSidechain` entries in older
  versions), system records, file snapshots, queue bookkeeping and other attachments. The
  one attachment kept is `queued_command`, a message delivered mid-turn.

## Kinds

User rows have one kind each. The human-turn kinds are the ones the human typed.

| Kind | Human turn | What it is |
| --- | --- | --- |
| `prompt` | yes | Text the human typed, with any pasted images or IDE context. |
| `slash_command` | yes | A slash command the human ran, such as `/clear` or a custom command. |
| `bash_input` | yes | A shell command the human ran with `!` (spec §4, M2). |
| `queued_prompt` | yes | A prompt typed while the agent worked, delivered mid-turn. |
| `interrupt` | no | An interrupt notice. M1 treats it and the next human turn as one turn. |
| `skill_body` | no | The text of a skill the agent loaded. |
| `compact_summary` | no | The summary Claude Code writes when it compacts the context. |
| `plan_approval` | no | `Implement the following plan:`, injected when the human approves a plan. |
| `task_notification` | no | A background task's notice. |
| `system_instruction` | no | Instructions an app injects, such as Conductor's `<system_instruction>`. |
| `command_output` | no | Output and caveats from local commands and `!` commands. |
| `injected` | no | Anything else the agent product adds: meta entries, hook feedback, notes beside tool results, IDE context on its own. |

Assistant rows have kind `response`; tool rows, `tool_result`.

## Docent runs

`--docent` uploads one agent run per session. Its main transcript is named `main` and holds
one message per row, in order. Message metadata carries `timestamp`, `model` (the attributed
model), `kind` and `is_human_turn`; judges don't see message metadata unless a reading asks
for it. Run metadata carries `session_id`, `swe_chat_revision` and the converter version.
