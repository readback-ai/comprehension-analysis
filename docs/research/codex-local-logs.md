# Codex local session logs: what they record

Research note for #135 (map #134). It describes formats only: key names, entry types, value
types and counts. No transcript content is quoted; every example value is an invented
placeholder.

## Sources

- **Inspection** of the session owner's local files on Nov 30, 2026: 154 rollout files under
  `~/.codex/sessions/YYYY/MM/` (127) and `~/.codex/archived_sessions/` (27), 52,914 lines,
  written by Codex versions 0.46.0 to 0.162.1 (originators `Codex Desktop`, `codex-tui`,
  `codex_cli_rs`). Everything below marked *inspected* comes from these.
- **Source code** of `openai/codex` at commit `31d8ed6d` (Nov 30, 2026). Marked *source*.
  - Persistence policy: [`codex-rs/rollout/src/policy.rs`](https://github.com/openai/codex/blob/31d8ed6d0fa087fad0bb3adf0b7882449ec8bd4a/codex-rs/rollout/src/policy.rs)
  - Item types: [`codex-rs/protocol/src/items.rs`](https://github.com/openai/codex/blob/31d8ed6d0fa087fad0bb3adf0b7882449ec8bd4a/codex-rs/protocol/src/items.rs), [`codex-rs/protocol/src/protocol.rs`](https://github.com/openai/codex/blob/31d8ed6d0fa087fad0bb3adf0b7882449ec8bd4a/codex-rs/protocol/src/protocol.rs)
  - Approval outcomes: [`codex-rs/core/src/tools/approvals.rs`](https://github.com/openai/codex/blob/31d8ed6d0fa087fad0bb3adf0b7882449ec8bd4a/codex-rs/core/src/tools/approvals.rs), [`codex-rs/core/src/tools/events.rs`](https://github.com/openai/codex/blob/31d8ed6d0fa087fad0bb3adf0b7882449ec8bd4a/codex-rs/core/src/tools/events.rs)
  - Compression: [`codex-rs/rollout/src/compression.rs`](https://github.com/openai/codex/blob/31d8ed6d0fa087fad0bb3adf0b7882449ec8bd4a/codex-rs/rollout/src/compression.rs)
- The repo's `docs/` has no page on the rollout file format (it covers config, sandbox,
  exec, skills and slash commands), so the source code is the only first-party description.

## Answer in short

A Codex session file records almost everything the intermediate format needs except
**approval decisions**. Timestamps, the human's typed messages, tool calls and results, plan
updates, interrupts and subagent traffic are all recorded. The model is recorded per turn,
not per message. Approval requests and the human's answers to them are not written to the
file at all (*source*); a rejection survives only as the text of the tool's result, and none
occurs in these 154 files, so that path is unverified here.

Since June 1, 2026 there are 92 files, of which 47 are human-started sessions; **20** of
those have at least one human-typed message after the first agent action.

## File layout (*inspected*, compression confirmed in *source*)

- One file per thread: `rollout-YYYY-MM-DDTHH-MM-SS-<thread uuid>.jsonl.zst`, zstd-compressed
  JSONL. The source says a file may also be plain `.jsonl` (it is decompressed to append);
  all 154 here are `.zst`. The date in the name is local time; line timestamps are UTC.
- Every line is `{timestamp, ordinal, type, payload}`, and 704 lines also carry `metadata`.
  `timestamp` is an ISO string with milliseconds (`2026-01-01T00:00:00.000Z`). `ordinal`
  starts at 0 and rises by line in every file; timestamps never run backwards in any file.
- All files have `history_mode: "paginated"`, including those first written by old versions
  (0.46.0), so they have been migrated. The source keeps a `legacy` mode that stores
  different event types (`user_message`, `agent_message`, `patch_apply_end` and others);
  none is present here. A third party's machine may hold legacy files.
- A subagent is its own file, not part of its parent's.

### Line types

| `type` | `payload.type` | Lines | Files | What it is |
| --- | --- | --- | --- | --- |
| `session_meta` | | 183 | 154 | Thread header: `id`, `session_id`, `timestamp`, `cwd`, `originator`, `cli_version`, `source`, `thread_source`, `model_provider`, `git`, `base_instructions`, and for subagents `parent_thread_id`, `agent_path`, `agent_nickname`, `forked_from_id`, `subagent_history_start_ordinal`. |
| `turn_context` | | 1,088 | 150 | Per-turn settings: `turn_id`, `model`, `effort`, `approval_policy`, `approvals_reviewer`, `sandbox_policy`, `collaboration_mode`, `cwd`. |
| `response_item` | `message` | 4,019 | 153 | A model-visible message: `role` (`user`, `assistant`, `developer`), `content` (list of `input_text`, `output_text`, `input_image`), `phase` (`commentary` or `final_answer` on assistant rows). |
| `response_item` | `reasoning` | 8,255 | 144 | `summary` (list, non-empty in 1,352), `encrypted_content`; plain `content` is always null. |
| `response_item` | `function_call` / `function_call_output` | 4,464 / 4,458 | 115 | `name`, `namespace`, `arguments` (JSON string), `call_id`; output is a string or a list of `input_text` / `input_image`. |
| `response_item` | `custom_tool_call` / `custom_tool_call_output` | 4,321 / 4,321 | 110 | `name`, `input` (string), `call_id`, `status`; output as above. |
| `response_item` | `web_search_call` | 418 | 36 | `action` (`search`, `open_page`, `find_in_page`), `status`. No separate output line. |
| `response_item` | `tool_search_call` / `tool_search_output` | 70 / 70 | 44 | `call_id`, `arguments`, `tools`. |
| `response_item` | `image_generation_call` | 19 | 2 | `status`, `revised_prompt`, `result`. |
| `response_item` | `agent_message` | 218 | 49 | A message between agents: `author`, `recipient` (agent paths), `content`. |
| `inter_agent_communication_metadata` | | 218 | 49 | `trigger_turn` (bool), one per `agent_message`. |
| `event_msg` | `item_completed` | 8,976 | 150 | A finished turn item, `payload.item`, with `thread_id`, `turn_id`, `completed_at_ms`. See below. |
| `event_msg` | `task_started` / `task_complete` | 704 / 644 | 152 / 143 | Turn boundaries: `turn_id`, `started_at`, `completed_at`, `duration_ms`, `last_agent_message`, `error`. |
| `event_msg` | `turn_aborted` | 15 | 7 | `turn_id`, `reason` (only `interrupted` seen; source also has `replaced`, `review_ended`, `budget_limited`). |
| `event_msg` | `token_count` | 9,098 | 146 | Token usage and rate limits. |
| `event_msg` | `thread_settings_applied` | 249 | 56 | A settings change: `model`, `approval_policy`, `approvals_reviewer`, `permission_profile`, `collaboration_mode`. |
| `event_msg` | `thread_goal_updated` | 1 | 1 | `goal`. |
| `compacted` | | 49 | 14 | Context compaction: `replacement_history`, `window_id`; `message` is always empty. |
| `world_state` | | 307 | 77 | Snapshot of injected context (`agents_md`, `environments`, `permissions`, skills). |
| `token_usage_record` | | 749 | 45 | Per-response usage with `response_id`, `turn_id`. |

`item_completed` item types: `Reasoning` 2,759, `AgentMessage` 2,675, `McpToolCall` 762,
`CommandExecution` 650, `UserMessage` 612, `WebSearch` 594, `FileChange` 367,
`SubAgentActivity` 227, `Extension` 205 (web search, image generation), `ImageView` 72,
`ContextCompaction` 49, `DynamicToolCall` 3, `CollabAgentToolCall` 1. The source also defines
`Plan`, `HookPrompt`, `EnteredReviewMode` and `ExitedReviewMode`; none is present here.

The same work is therefore logged twice in different shapes: once as `response_item` lines
(what the model saw and said) and once as `item_completed` items (what the client displays).
An adapter should take one as primary. The `response_item` stream is complete for calls and
results; the `item_completed` stream is the only one that separates the human's input from
injected text.

## Field by field against `docs/intermediate-format.md`

| Intermediate-format need | Codex | Carried by |
| --- | --- | --- |
| `timestamp` per message | recorded | Top-level `timestamp` on every line (write time, UTC, ms). 15% of `response_item` lines share a timestamp with the line before, so several items are written in one batch. `item_completed` also has `completed_at_ms`. |
| Transcript order | recorded | `ordinal`; file order and timestamp order agree in all 154 files, unlike Claude Code. |
| `role` | recorded | `payload.role` on `message`; calls and results are their own line types. `developer` is a third role (injected instructions) with no Claude Code counterpart. |
| What the human typed (`prompt`, `is_human_turn`) | recorded | `event_msg` / `item_completed` with `item.type: "UserMessage"`: `content` is a list of `{type: "text", text, text_elements}`, `image` or `local_image`. The `response_item` user messages cannot be used alone: of 2,296 user text parts, about 360 are injected (`<environment_context>`, `AGENTS.md` instructions, `<recommended_plugins>`, `<turn_aborted>` and others) and the rest include subagent prompts. |
| Injected text (`injected`, `system_instruction`, `skill_body`) | recorded | `role: "developer"` messages, and `role: "user"` messages whose text opens with a tag. Distinguished by tag, and by having no `UserMessage` item. |
| Automation input that looks like a human | partly | `UserMessage` items also appear for automation heartbeats (25, text opens `<heartbeat>`), in subagent threads (36, the prompt the parent sent) and in `guardian_review` threads (13). The thread kind and the leading tag separate them; there is no single "typed by a human" flag. `metadata.client_authored` exists but is false or absent on nearly all lines. |
| Slash and local commands, `bash_input` | absent | No entry type for them in these files or in the source's persisted set. Not determined whether the client expands a slash command into a plain user message. |
| Queued prompt (typed while the agent works) | not determined | No distinct marker found. `metadata.user_input_order` (int) is on 319 lines and may order such input; unverified. |
| Assistant text (`response`) | recorded | `message` with `role: "assistant"`; `phase` separates mid-turn `commentary` (2,048) from `final_answer` (611). One line per message, so no merging by response ID is needed. |
| `reasoning` | partly | `reasoning.summary` when the summary setting is on (16% of reasoning lines); the full text is only `encrypted_content`. |
| `tool_calls` (`id`, `name`, `input`) | recorded | `function_call` (`call_id`, `name`, `namespace`, `arguments`), `custom_tool_call` (`call_id`, `name`, `input`), plus `web_search_call`, `tool_search_call`, `image_generation_call`. Each call is its own line, not nested in an assistant message. |
| Tool results (`tool_use_id`, `tool_name`, `text`) | recorded | `function_call_output` / `custom_tool_call_output`, joined by `call_id`; the name comes from the call. Web search and image generation have no output line. Richer copies are in `item_completed`: `CommandExecution` (`command`, `exit_code`, `aggregated_output`, `duration`), `FileChange` (`changes` with `unified_diff`), `McpToolCall` (`server`, `tool`, `arguments`, `result`). Outputs over 64 KiB are truncated on write (*source*). |
| `is_error` | partly | No flag on the output line. `exit_code` is in the output's JSON `metadata` for `shell` and `apply_patch` (693 outputs) and on `CommandExecution` items; `status` is `completed` or `failed` on `CommandExecution` and `McpToolCall`; MCP results carry `isError`. For `exec_command` it must be read from the output text. |
| Approval request shown to the human | absent | `ExecApprovalRequest`, `ApplyPatchApprovalRequest`, `RequestPermissions` and `ElicitationRequest` events are "transient, non-durable" and never written (*source*). What remains is the agent's side: `sandbox_permissions: "require_escalated"` and `justification` in the call's arguments (385 calls), which shows the agent asked, not that a prompt appeared. |
| Approval given | absent | Nothing is written when the human approves; the call just has a normal result. An escalated call that ran may also have been approved by a saved rule or by auto-review. |
| `is_permission_rejection`, `rejection` | partly, unverified | No event. Per *source* the result text becomes `exec command rejected by user` or `patch rejected by user`, and the item `status` becomes `declined`; the source notes that some non-user failures take the same path. Zero occurrences in these files, so not confirmed by inspection. |
| `rejection_feedback` (words typed when declining) | absent | No such path in the source's approval decisions; the human's next message carries any words. |
| Automatic approval review | partly | `turn_context.approvals_reviewer` is `user` or `auto_review` (148 of 381 turns that record it). The reviewer runs as its own thread (`thread_source: "guardian_review"`, 3 files); its verdict event (`GuardianAssessment`) is not written. A denial reaches the tool result as text (seen once). |
| `permission_mode` | recorded | `turn_context.approval_policy` (`on-request` 989, `never` 97, or a `granular` object) with `sandbox_policy.type` (`workspace-write`, `read-only`, `danger-full-access`). Per turn, and present on 150 of 154 files. The values do not map one to one onto Claude Code's modes. |
| Plan updates | recorded | `function_call` with `name: "update_plan"`, arguments `{explanation?, plan: [{step, status}]}`, status `pending`, `in_progress` or `completed`; 48 calls in 6 files. The `PlanUpdate` event itself is not written (*source*). |
| Plan mode, `plan_approval`, `edited_plan_approval` | not observed | `collaboration_mode.mode` is `default` on every turn that records it, so plan mode was never used here. The source defines a `Plan` turn item that would be written; how approving a plan is logged is not determined. |
| `question_answer` | partly | The agent asks with `function_call` `request_user_input_async` (2 calls) or an `AgentMessage` item with `questions` and `delivery`; the reply arrives as a user message opening `<send_user_message_question_reply>` (3 lines, 1 `UserMessage` item). The synchronous `RequestUserInput` event is not written (*source*). Too few cases to settle the format. |
| `is_interrupt`, `tool_interrupted` | recorded | `event_msg` / `turn_aborted` with `reason: "interrupted"` (15 in 7 files), often followed by a `<turn_aborted>` user or developer message. No per-call interrupted flag. |
| `model` per message | partly | Not on the message. `turn_context.model` gives it per turn; messages join to a turn by position, and about half of `response_item` lines also carry `internal_chat_message_metadata_passthrough.turn_id`. 103 of 108 non-subagent files use one model throughout, 1 uses two, 4 record none. Enough for `attributed_model`. |
| `api_message_id` | partly | `token_usage_record.response_id` (45 files only); `id` on some `response_item` lines is an item ID, not a response ID. |
| `is_synthetic` | no counterpart | No client-made assistant messages were found. `turn_context.model` is `codex-auto-review` in the review threads. |
| Subagent transcript (`transcript`, messages) | recorded, more fully than Claude Code | A separate rollout file per subagent with its own text, reasoning, calls and results (43 subagent files and 3 review files). |
| `parent_tool_use_id`, `agent_id` | partly | The child's `session_meta` has `parent_thread_id` and `source.subagent.thread_spawn` (`agent_path`, `agent_nickname`, `depth`); 43 of those 46 name a parent and all 43 parents are on disk. The link is to the parent thread, not to the launching call: that has to be matched through the parent's `collaboration.spawn_agent` call (`task_name`, `message`; 41 calls in 11 files) and its `SubAgentActivity` items (`agent_thread_id`, `kind`: `started`, `interacted`, `completed`, `interrupted`). |
| Subagent traffic in the parent | recorded | `collaboration` namespace calls (`spawn_agent`, `send_message`, `followup_task`, `wait_agent`, `list_agents`, `interrupt_agent`), and `agent_message` lines for messages in both directions (140 to the root, 78 from it). 164 of their content parts are `encrypted_content`, so some inter-agent text is unreadable. |
| Forked history | caution | 40 threads have `forked_from_id`; 29 files hold a second `session_meta` (the parent's) and copied history, marked by `subagent_history_start_ordinal` and `metadata.inherited_user_message`. An adapter must skip the copied part or it will count the parent's human messages again. |
| `compact_summary` | partly | `compacted` lines and `ContextCompaction` items mark the event; the summary text is not readable (`message` is empty, history items are of type `compaction`). |
| Session fields: `started_at`, `ended_at`, `models`, `cwd`, git | recorded | `session_meta.timestamp`, first and last line timestamps, `turn_context.model`, `session_meta.git` (`branch`, `commit_hash`, `repository_url`; present on 112 of 183 headers). |
| `pr_links`, `checkpoints`, `commit_shas` | absent | No such records. |
| `source_lines` | recorded | Line number or `ordinal`. |

## Counts

A **session** here is one rollout file whose first `session_meta` is not a subagent,
`guardian_review` or `automation` thread. An **agent action** is the first `response_item`
that is a tool call (`function_call`, `custom_tool_call`, `web_search_call`,
`tool_search_call` or `image_generation_call`). A **human-typed message** is a `UserMessage`
item whose text does not open with `<heartbeat>`. Months are from the file name (local time).

| Month | Files | Sessions | Subagent threads | Review threads | Automation threads | Sessions with a human-typed message | With one after the first agent action |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2025-11 | 1 | 1 | 0 | 0 | 0 | 1 | 1 |
| 2026-03 | 5 | 5 | 0 | 0 | 0 | 3 | 1 |
| 2026-04 | 15 | 15 | 0 | 0 | 0 | 15 | 6 |
| 2026-05 | 41 | 38 | 3 | 0 | 0 | 36 | 6 |
| 2026-06 | 12 | 12 | 0 | 0 | 0 | 12 | 0 |
| 2026-07 | 19 | 11 | 6 | 0 | 2 | 11 | 6 |
| 2026-08 | 16 | 11 | 5 | 0 | 0 | 11 | 5 |
| 2026-09 | 23 | 7 | 14 | 2 | 0 | 7 | 3 |
| 2026-10 | 22 | 6 | 15 | 1 | 0 | 6 | 6 |
| **Since 2026-06-01** | **92** | **47** | 40 | 3 | 2 | 47 | **20** |
| All | 154 | 106 | 43 | 3 | 2 | 102 | 34 |

- Of the 20, 13 came from the desktop app and 7 from the terminal client. They have a median
  of 3.5 human-typed messages after the first agent action (range 1 to 50).
- The latest file is dated Oct 21, 2026; there is none for November. Not determined whether
  Codex was unused after that date or newer sessions are stored elsewhere.
- The 27 archived files are all from April and May 2026, so the window since June lies
  wholly in `sessions/`.
- Counting plain-text user `response_item` lines instead of `UserMessage` items gives 19, not
  20: one July session differs.
- The count of 20 is below the map's target of about 30 per product and environment.

## Main gaps for the pipeline

1. **Approval and rejection events.** Not in the log. Human actions (`rejection`,
   `chat_about_this`) and `rejection_feedback` can at best be inferred from result text, and
   an approval cannot be told from a call that never needed one. Permission-rejection counts
   and anything built on them are unsupported for Codex from these files.
2. **Model per message** is per turn. Workable, by position.
3. **Human turn needs a rule, not a field**: `UserMessage` items, minus heartbeats, minus
   subagent, review and automation threads, minus inherited history in forks.
4. **Subagent runs link to a parent thread, not a launching call**, and sit in separate
   files, so the adapter must read several files per session.
5. **Reasoning and some inter-agent messages are encrypted**; compaction summaries are not
   readable.
6. **Plan mode, plan approval and question answers** are too rare here (0, 0 and 3) to pin
   down their format.

## Not determined

- The format of a user rejection, a plan-mode plan and a plan approval in a real file.
- Whether slash commands and messages typed mid-turn leave any mark.
- What `metadata.user_input_order` and `metadata.client_authored` mean exactly.
- Whether `~/.codex/logs_2.sqlite` or other local stores hold the approval events the rollout
  files leave out. They were not opened.
- Legacy-mode (`history_mode: "legacy"`) files: none were available to inspect.
