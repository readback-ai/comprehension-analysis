# Codex cloud tasks: can transcripts be exported, and what do they record?

Research for #137 (map #134), Nov 30, 2026. Describes formats only; no transcript content,
prompts, paths or repository names from the PI's machine appear here.

Each claim is tagged with how it is known:

- **[doc]** stated in OpenAI's documentation or help center.
- **[src]** read in the open-source repo `openai/codex` at commit
  [`31d8ed6`](https://github.com/openai/codex/tree/31d8ed6d0fa087fad0bb3adf0b7882449ec8bd4a) (Nov 30, 2026). Paths below are under `codex-rs/`.
- **[local]** verified by inspecting the PI's machine (`codex-cli 0.163.0`, `~/.codex`), by key names, column names and entry types only.
- **[inference]** my reading, not stated by a source.

Nothing here was tested against a live account: no `codex cloud` call, no sign-in, no data export request.

## Short answer

1. **No documented way exports a Codex cloud task's full transcript.** The `codex cloud` CLI gives task metadata, the diff and (in its interactive picker) the prompt and the agent's text messages of the *current* turn. It has no transcript, log or export command. [doc][src]
2. **The ChatGPT account data export is the only owner-level export, and its Codex contents are undocumented.** The help article says the export viewer has a "Codex" tab, but not what Codex data is in it. It is self-service on Free, Go, Plus, Pro and eligible Edu only. Whether it holds cloud task transcripts, and with what fields, can only be settled by requesting one. [doc]
3. **A fuller history API exists in source but is an undocumented preview.** The repo has a client for a native cloud `ThreadService` (`ListThreads`, `ListTurns`, `ListItems`) that returns per-item history with timestamps, commands, outputs and file diffs. It is behind an under-development feature flag, is absent from the installed 0.163.0 binary, and it is unknown whether it serves the tasks created at chatgpt.com/codex. [src][local]
4. **Local installs cache nothing of a cloud task's transcript.** `~/.codex` on the PI's machine holds only local threads; the desktop app's catalog has a `chatgpt` host registered with zero threads. [local]
5. **Enterprise and Edu workspaces have the Compliance API** (`conversation_message` and `codex_log` event types), which is an admin route, not an owner one. [doc]

So for the pipeline: Codex cloud sessions have no adapter input today. The next step, if cloud Codex stays in scope, is for the PI to request a ChatGPT data export and inspect the shape of its Codex part.

## Route 1: the `codex cloud` CLI and `codex apply`

Documented in the CLI reference (experimental) [doc], and matching the installed binary's `--help` [local]:

| Command | Returns |
| --- | --- |
| `codex cloud` | Interactive picker of recent cloud tasks. |
| `codex cloud list [--env] [--limit 1-20] [--cursor] [--json]` | One page of tasks. JSON: `tasks[]` with `id`, `url`, `title`, `status`, `updated_at`, `environment_id`, `environment_label`, `summary` (`files_changed`, `lines_added`, `lines_removed`), `is_review`, `attempt_total`; plus `cursor`. |
| `codex cloud status <TASK_ID>` | Status line for one task (in `--help`; not in the docs page). |
| `codex cloud diff <TASK_ID> [--attempt N]` | The task's unified diff (in `--help`; not in the docs page). |
| `codex cloud apply <TASK_ID> [--attempt N]`, `codex apply <TASK_ID>` | Applies the latest diff with `git apply`. Transfers the patch only: no messages, no session file. |
| `codex cloud exec --env <ENV_ID> [--attempts N] [--branch]` | Submits a new task. |

The docs name no command that fetches a task's messages, log or transcript. [doc]

### What the underlying task API returns [src]

The CLI calls ChatGPT's backend with the user's ChatGPT sign-in (`backend-client/src/client.rs`):

- `GET /backend-api/wham/tasks/list` — paginated task list.
- `GET /backend-api/wham/tasks/{id}` — task details.
- `GET /backend-api/wham/tasks/{id}/turns/{turn_id}/sibling_turns` — the other best-of-N attempts for one turn.
- `POST /backend-api/wham/tasks` — create.

The details response, as far as the client's types declare it (`backend-client/src/types.rs`, `codex-backend-openapi-models/src/models/`):

- `task`: `id`, `title`, `created_at`, `has_generated_title`, `current_turn_id`, `has_unread_turn`, `archived`, `denormalized_metadata`, and `external_pull_requests[]` (`id`, `assistant_turn_id`, `codex_updated_sha`, and `pull_request` with `number`, `url`, `state`, `merged`, `mergeable`, `draft`, `title`, `body`, `base`, `head`, `base_sha`, `head_sha`, `merge_commit_sha`, `comments`, `diff`, `user`).
- `current_user_turn`, `current_assistant_turn`, `current_diff_task_turn`: each a turn with `id`, `attempt_placement`, `turn_status`, `sibling_turn_ids`, `input_items[]`, `output_items[]`, `worklog.messages[]` and `error` (`code`, `message`).
  - Items have `type` (`message`, `output_diff`, `pr`, `pre_apply_patch`), `role`, `content[]` (`content_type`, `text`), `diff` or `output_diff.diff`.
  - Worklog messages have `author.role` and `content.parts[]`.
- `task_status_display` (untyped map): status, diff statistics, environment label, attempt count, latest turn timestamp.

Limits of this route:

- **Only the current turns.** The client has no call that lists a task's earlier turns, so a task with follow-ups exposes its latest user turn and assistant turn, not the sequence. [src]
- **No per-message timestamps, tool calls, tool results or model** in the fields the client declares. The generated model keeps turns as untyped JSON maps and the hand-written types parse only what the CLI needs, so the raw response may carry more (the worklog is the likely place for tool activity). What the raw JSON holds is not determined. [src][inference]
- The CLI's own extraction keeps the user's prompt text, assistant text messages (output items plus worklog entries whose author is the assistant), the diff, and the turn's error. [src]
- The endpoint is internal to ChatGPT (`/backend-api/wham/`) and undocumented; the CLI is labelled experimental. [doc][src]

## Route 2: ChatGPT account data export

From the help article "How do I export my ChatGPT history and data?" [doc]:

- Requested in ChatGPT settings (Export data) or the Privacy Portal. Arrives within up to 7 days; the download link lasts 24 hours.
- Self-service on Free, Go, Plus, Pro and eligible Edu workspaces. Not available self-service on Business, Enterprise or Healthcare workspaces.
- The ZIP has conversations as JSON, other data as CSV or other formats, and a local viewer (`index.html`) with tabs "ChatGPT, Codex, or Files".
- The article does not say which Codex data is included (cloud tasks, their turns, logs or diffs), nor name the files.

Not determined: whether cloud tasks appear at all, whether follow-up turns, tool calls and timestamps are kept, and the file layout. The "Codex" tab makes it likely that some Codex task data is included [inference]. This is the route to test first, since it is documented, owner-initiated and needs no undocumented API.

## Route 3: the cloud conversation preview (`ThreadService`) [src]

The repo has a second, newer cloud surface, separate from `codex cloud`:

- `cloud-client/` is a client for a native gRPC `ThreadService` (`oaiproto.codex_app_server_backend.ThreadService`), reached at `https://codex-cloud-backend.chatgpt.com` with the ChatGPT bearer token and account ID (`app-server-client/src/cloud_backend/auth.rs`, which calls it "the internal Cloud preview").
- Methods used: `ListThreads`, `ReadThread`, `ListTurns`, `ListItems`, `Resume`, `Attach` (live stream), `AddUserMessage`, `InterruptTurn`, `SetThreadName`, `ArchiveThread`, `UnarchiveThread`, `Prewarm`, `UpdateConfig`.
- The terminal UI attaches it as a "Cloud" backend only when `features.tui_multi_backend` is on (stage: under development, default off), on macOS or Linux, signed in with ChatGPT. The CLI reference mentions it as "an experimental Cloud connection". [doc][src]
- The installed `codex-cli 0.163.0` binary contains the `wham/tasks` paths but not the `ThreadService` method names, the backend host or the feature key, so this preview is not in that build. [local]

What its history calls return (`cloud-client/src/history.rs`, `item_wire.rs`, `transcript_wire.rs`, `activation.rs`):

- **Thread**: `id`, `session_id`, `forked_from_id`, `parent_thread_id`, `preview`, `model`, `model_provider`, `reasoning_effort`, `created_at`, `updated_at`, `recency_at`, `status`, `cwd`, `cli_version`, `originator`, `source`, `thread_source`, `git_info` (branch, origin URL), `name`, `environments`.
- **Turn** (`ListTurns`): `id`, `status` (completed, interrupted, failed, in progress), `started_at`, `completed_at`, `duration_ms`, `error`.
- **Item** (`ListItems`, per turn or whole thread, paginated with cursors): `turn_id`, `started_at_ms`, `completed_at_ms`, and one of 19 item variants. The client decodes five:
  - user message (`id`, `client_id`, ordered text, image and mention parts);
  - agent message (`id`, `text`, `phase`: commentary, final answer or partial answer; structured `questions`);
  - reasoning (`summary`, `content`);
  - command execution (`command`, `cwd`, `actions`, `source`, output, `exit_code`, `duration_ms`, `status`);
  - file change (`path`, change kind, `diff`, `status`).
- The other 14 variants stay as undecoded protobuf bytes in the raw payload: hook prompt, function call output, plan, MCP call, dynamic tool, collab agent, subagent, web search, image view, sleep, image generation, enter review, exit review, compaction. The schema for them is not in the repo.
- Approval requests arrive on the live stream as opaque server requests; the README says approval replies are a later slice. History pages carry no approval records in the decoded fields.
- The terminal UI itself shows only user and agent messages from this backend; it drops reasoning, command and file-change items when converting (`cloud_backend/events.rs`).

This is the only route seen whose shape is close to a local session (ordered items, per-item timestamps, tool calls with results, model). But there is no export command, the service is undocumented and unreleased, and using it would mean writing a client against a moving internal protocol with the user's ChatGPT token. Whether tasks created at chatgpt.com/codex are listed by `ListThreads` is not determined: the query's originator filter says an empty filter includes "conversations created by other clients", which suggests but does not show it. [src][inference]

## Route 4: Compliance API (workspace admins) [doc]

The Codex enterprise docs say Codex records appear in the Compliance API under the `conversation_message` and `codex_log` event types, with schemas in the Admin API reference (not read for this ticket). It needs a workspace administrator's compliance key, so it does not apply to a personal account, and it is not an owner export. The same page warns these sources are not a complete record of local commands, file operations or approvals.

## Routes that do not reach cloud tasks

- **Codex SDK** (TypeScript, Python): controls local Codex threads. The docs say Codex cloud "can also" be controlled programmatically but describe no API for it. [doc]
- **App server**: its protocol's thread source kinds are `cli`, `vscode`, `exec`, `appServer` and subagent kinds; there is no cloud kind [src], so a local app server lists local threads only [inference].
- **Applying a cloud task locally**: transfers the diff only (Route 1). [doc][src]

## What a local install keeps about cloud tasks [local][src]

Inspected `~/.codex` on the PI's machine (names and types only):

- **Session files**: `sessions/YYYY/MM/DD/rollout-<timestamp>-<uuid>.jsonl.zst` and `archived_sessions/rollout-….jsonl.zst`. Every `session_meta` has `source` of `cli`, `vscode` or a subagent object, and `originator` of the CLI, the terminal UI or the desktop app. None is a cloud task.
- **`state_5.sqlite` `threads`**: one row per local thread (`source`, `thread_source`, `originator`, `model`, `history_mode`, git columns). All rows point at local rollout files.
- **Desktop app database** (`sqlite/codex.db`): `local_thread_catalog` has columns `host_id`, `source_kind`, `conversation_origin`, `chatgpt_async_status`, and `local_thread_catalog_hosts` lists two hosts, kinds `local` and `chatgpt`. Every catalog row belongs to the local host; the `chatgpt` host has none. `thread_timeline_ledger` is empty.
- **Desktop app global state**: an `environment-catalog-cache-v1` entry (account, user, workspace lists, refresh times) and a `legacy-cloud-settings-environments-v1` key. These describe cloud environments, not tasks.
- **`codex cloud`** keeps no cache. It appends diagnostics to an `error.log` in the current directory, including the environment list response and detected git remotes, but no task messages. [src]

So nothing under `~/.codex` holds a cloud task's transcript, and nothing there even lists cloud tasks on this machine. The catalog columns suggest the desktop app can list ChatGPT-hosted threads; whether it would then store their items locally is not determined. [inference]

## Field comparison with local session files

Local rollout lines on the PI's machine have keys `timestamp`, `ordinal`, `type`, `payload` (some with `metadata`). Entry types seen: `session_meta`, `turn_context`, `response_item` (`message`, `reasoning`, `function_call`, `function_call_output`, `custom_tool_call`, `custom_tool_call_output`, `web_search_call`, `tool_search_call`, `tool_search_output`, `agent_message`, `image_generation_call`), `event_msg` (`task_started`, `task_complete`, `turn_aborted`, `item_completed`, `token_count`, `thread_settings_applied`, `thread_goal_updated`), `token_usage_record`, `compacted`, `world_state`, `inter_agent_communication_metadata`. Every line has a timestamp. `thread_history_1.sqlite` holds a projection of the same history as `thread_turns` and `thread_items` (`item_type`: `userMessage`, `agentMessage`, `reasoning`, `commandExecution`, `fileChange`, `mcpToolCall`, `webSearch`, `subAgentActivity`, `contextCompaction` and others). [local]

| Pipeline need (`docs/intermediate-format.md`) | Local rollout [local] | `codex cloud` / task API [src] | `ThreadService` preview [src] | Data export [doc] |
| --- | --- | --- | --- | --- |
| Ordered messages across the whole session | Yes | No: current turns only | Yes: `ListItems`, paginated | Unknown |
| Per-message `timestamp` | Yes, every line | No (task `created_at`, `updated_at` only) | Yes: `started_at_ms`, `completed_at_ms` per item; turn start and end | Unknown |
| What the human typed, and follow-ups (human turns) | Yes (`message` with user role) | Latest user turn's text only | Yes: user message items with `client_id` | Unknown |
| Agent text, delivery vs. commentary | Yes (`phase` on messages) | Assistant text of the current turn; no phase | Yes, with `phase` | Unknown |
| Tool calls and results (`tool_calls`, `tool_use_id`, `is_error`) | Yes: call and output entries joined by `call_id` | Not in declared fields; possibly in `worklog` | Commands (with output, exit code) and file changes decoded; MCP, web search, subagent and other tools opaque | Unknown |
| Reasoning | Yes (summary; content encrypted) | No | Yes (`summary`, `content`) | Unknown |
| Approvals, permission mode | `turn_context` carries `approval_policy` and permission profile; no approval-decision entry type seen in this sample | None | Not in decoded history; live approval requests opaque | Unknown |
| Interrupts | `turn_aborted` | `turn_status` only | Turn status `interrupted` | Unknown |
| Plan updates | Not a distinct entry type in this sample (would be a tool call) | No | Plan is an item variant, but opaque | Unknown |
| `model` | `turn_context.model`, per turn | No | Thread-level `model`, `reasoning_effort` | Unknown |
| Subagent runs | Separate rollout per subagent thread, linked by `parent_thread_id` | Best-of-N attempts as sibling turns | `parent_thread_id`; subagent items opaque | Unknown |
| Diff | Via patch tool calls | Yes: unified diff per attempt | File-change items with per-file diff | Unknown |
| PR linkage | Not recorded | Yes: `external_pull_requests` (number, URL, state, SHAs) | `git_info` (branch, origin) only | Unknown |

Cloud tasks run unattended in a sandbox, so approval prompts are not expected in them at all [inference]; the human's oversight shows up as follow-up turns, PR creation and review, which only the task API's PR fields and the PR itself record.

## Not determined

- What the Codex part of a ChatGPT data export contains and in what format. Needs one export request by the PI.
- Whether the raw `GET /wham/tasks/{id}` JSON carries timestamps, tool calls or earlier turns beyond the fields the open-source client declares, and whether another endpoint lists a task's full turn history (the web UI must get it somehow; that code is not in the repo).
- Whether tasks from chatgpt.com/codex are visible through `ThreadService`, and the schemas of its 14 opaque item variants.
- The schemas of the Compliance API's `codex_log` and `conversation_message` events (Admin API reference not read).
- Retention: how long OpenAI keeps cloud task history, and whether archived tasks stay exportable. The docs pages read do not say.
- Whether the PI has any organic cloud tasks in the window (not checked: it would call the account).

## Sources

- Codex cloud docs: <https://developers.openai.com/codex/cloud> (redirects to <https://learn.chatgpt.com/docs/cloud>)
- CLI reference: <https://developers.openai.com/codex/cli/reference> (redirects to <https://learn.chatgpt.com/docs/developer-commands?surface=cli>)
- Codex SDK: <https://developers.openai.com/codex/codex-sdk>
- Compliance API: <https://developers.openai.com/codex/enterprise/compliance-api>
- Data export help article: <https://help.openai.com/en/articles/7260999-how-do-i-export-my-chatgpt-history-and-data>
- `openai/codex` at `31d8ed6`, under `codex-rs/`: `cloud-tasks/src/cli.rs`, `cloud-tasks/src/lib.rs`, `cloud-tasks/src/util.rs`, `cloud-tasks-client/src/api.rs`, `cloud-tasks-client/src/http.rs`, `backend-client/src/client.rs`, `backend-client/src/types.rs`, `codex-backend-openapi-models/src/models/`, `chatgpt/src/get_task.rs`, `cloud-client/README.md`, `cloud-client/src/`, `app-server-client/src/cloud_backend/`, `tui/src/lib.rs`, `features/src/lib.rs`, `app-server-protocol/src/protocol/v2/thread.rs`
