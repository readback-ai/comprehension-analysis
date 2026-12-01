# How each product's session log has changed across versions

Research note for #150 (map #134). It covers Claude Code, Codex and Antigravity. It describes
formats only: entry types, key names, value types, version strings, dates and counts. No
transcript content, prompt text, project path or repository name is quoted.

Two earlier notes describe the current formats and are not repeated here:
`docs/research/codex-local-logs.md` (branch `research/codex-local-logs`) and
`docs/research/claude-code-cloud-sessions.md` (branch `research/claude-code-cloud-sessions`).

## How to read this note

Each claim is marked with where it comes from:

- **inspected**: seen in the session owner's local files on Nov 30, 2026, grouped by the
  version stamp the files carry. Only structure was read.
- **source**: read in first-party source code or its commit history.
- **changelog** or **docs**: read in first-party release notes or documentation.
- **community**: third-party reverse engineering, low trust, listed only where nothing better exists.

Limits of the inspected evidence that apply throughout:

- The local sample has gaps between versions. "First seen in X" means the change happened
  at or before X and after the previous local version, which is named where it matters.
- Features that were never used locally (for example plan mode after September 2026) leave
  no trace, so their absence in a version proves nothing.
- One user's settings: what is recorded can depend on settings (thinking display, permission
  mode, entry point) as well as on version.

## Answer in short

| Product | Stored as | Version stamp | Main break points |
| --- | --- | --- | --- |
| Claude Code | JSONL, one file per session, plus one per subagent | `version` on every conversational entry | Subagent traffic moved three times (2.1.9, after 2.1.83). Injected context became separate `attachment` entries (2.1.110). Human turns gained origin labels (2.1.128, 2.1.191, 2.1.280). Thinking text became mostly empty (2.1.72). Rejections and approvals became explicit fields (2.1.198, 2.1.295). Request records that duplicate message content appeared (2.1.300). |
| Codex | JSONL, one file per thread, zstd-compressed since 0.137 | `cli_version` in the file's first line only | Line envelope introduced (0.32). Turn boundaries and items persisted (by 0.114). A second, "paginated" history mode with different event types (0.143), ordinals (0.145), and old files rewritten into it. Shell tools replaced by one `exec` tool (0.144). Approvals never written in any version; declined commands start to be recorded after 0.172. |
| Antigravity | 1.x: one opaque `.pb` file per conversation. 2.x and CLI: one SQLite database per conversation plus a `transcript.jsonl` | None found in the 1.x files | The 1.x files are not readable. The move to SQLite and `transcript.jsonl` came with 2.0 (May 2026) and CLI 1.0.4 (June 1, 2026). The JSONL schema is undocumented. |

## Claude Code

### Evidence

- **Inspected**: 435 JSONL files under `~/.claude/projects` (119 session files, 89 old-layout
  agent files, 227 files under `subagents/`), about 114,000 entries, written by 65 versions
  from 2.0.74 (first seen Dec 24, 2025) to 2.1.330 (Nov 24 to Dec 1, 2026).
- **Changelog**: [`CHANGELOG.md`](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md)
  in `anthropics/claude-code`, read at 2.1.333. It has no dates and almost never mentions the
  transcript format; the few useful lines are cited below.
- **Docs**: [Manage sessions](https://code.claude.com/docs/en/sessions#where-transcripts-are-stored).
  It says each line is "a message, a tool use or result, a record of a request Claude Code
  sent the model, or a metadata entry" and that "the entry format is internal to Claude Code
  and changes between versions". No first-party schema or format history exists.
- Claude Code is closed source, so there is no source evidence.

Version to date mapping comes from the local logs (first date an entry with that version
appears). Versions seen locally, with first date: 2.0.74 (Dec 24, 2025), 2.1.9 (Jan 16, 2026),
2.1.12 (Jan 22), 2.1.19 (Jan 24), 2.1.38 (Feb 10), 2.1.44 (Feb 18), 2.1.69 (Mar 5), 2.1.72
(Mar 11), 2.1.83 (Mar 31), 2.1.110 (Apr 15), 2.1.128 (May 14), 2.1.158 (May 31), 2.1.191
(Jun 24), 2.1.198 (Jun 29), 2.1.219 (Jul 24), 2.1.257 (Sep 1), 2.1.269 (Sep 11), 2.1.280
(Sep 29), 2.1.295 (Oct 8), 2.1.300 (Oct 19), 2.1.304 (Oct 21), 2.1.308 (Oct 25), 2.1.330
(Nov 24). Thin samples: 2.1.110 (12 entries), 2.1.117 (3), 2.1.289 (5).

Caveat on stamps: `user`, `assistant`, `system`, `attachment`, `progress`, `api-request` and
`api-request-shape` entries carry `version` and `timestamp`. Metadata entries (`mode`,
`permission-mode`, `ai-title`, `agent-name`, `last-prompt`, `custom-title`, `pr-link`,
`file-history-snapshot`, `queue-operation`, `api-request-blob` and others) carry no `version`,
and most carry no `timestamp`. Below they are attributed to the last version stamp seen
earlier in the same file, which is approximate. A resumed session mixes versions in one
file, so an adapter must branch per entry, not per file.

### What did not change (2.0.74 to 2.1.330, inspected)

- One JSON object per line with `type`, `uuid`, `parentUuid`, `sessionId`, `timestamp`
  (ISO, UTC), `cwd`, `gitBranch`, `isSidechain`, `userType`, `version`.
- `message.role`, `message.content` (a string, or a list of `text`, `tool_use`,
  `tool_result`, `thinking`, `image`, `document` blocks), and on assistant entries
  `message.id`, `message.model`, `message.usage`, `requestId`.
- One content block per assistant entry (38,868 of 38,876); a response is split across
  entries that share `message.id`.
- Tool calls are `tool_use` blocks (`id`, `name`, `input`); results are `tool_result` blocks
  (`tool_use_id`, `content`, `is_error`) in a `user` entry that also has `toolUseResult`.
- Compaction is a `system` entry with `subtype: "compact_boundary"` followed by a `user`
  entry with `isCompactSummary` and `isVisibleInTranscriptOnly`.
- Client-made assistant messages have model `<synthetic>` with `isApiErrorMessage`.
- `[Request interrupted…` marker text and `toolUseResult.interrupted`.

### Timeline

| Version (first local date) | Change | Evidence |
| --- | --- | --- |
| 2.0.74 to 2.0.76 (Dec 2025) | Subagent transcript is `<project>/agent-<id>.jsonl`, beside the session files, with `isSidechain: true` and `agentId`. The parent file holds only the `Task` call and its result. `user` entries carry `todos`. No `thinking` blocks at all in 4,705 entries. | inspected |
| 2.1.2 | Large tool outputs saved to disk (`<session>/tool-results/`) instead of truncated. | changelog; directory inspected |
| 2.1.9 (Jan 16) | Subagent files move to `<project>/<session>/subagents/agent-<id>.jsonl`. `progress` entries appear in the parent file: `data.type` of `agent_progress` (a copy of each subagent message, linked by `parentToolUseID`), `bash_progress`, `hook_progress`, later `query_update`, `search_results_received`, `waiting_for_task`. `queue-operation` gains `enqueue` with `content`. `sourceToolAssistantUUID` on tool-result entries. `<task-notification>` user text appears. | inspected |
| 2.1.12 (Jan 22) | `thinking` blocks first seen, with text and `signature`. `thinkingMetadata` on user entries (to 2.1.45). `system` subtype `turn_duration`. `summary` entries and `microcompact_boundary` seen only here. | inspected |
| 2.1.16 | New task tools. Locally `TaskCreate`/`TaskUpdate` first seen 2.1.19; `TodoWrite` last seen 2.1.44. | changelog; inspected |
| 2.1.17 (Jan 23) | `permissionMode` on user entries (`default`, `acceptEdits`, `plan`; `auto` from 2.1.158). Previous local version 2.1.12 has none. | inspected |
| 2.1.19 (Jan 24) | Metadata entries `mode`, `cost-state`, `tools-used`, `atis-latch` (attribution approximate). `system` subtype `api_error`. | inspected |
| 2.1.39 (Feb 12) | Background agents: the launching call's `toolUseResult` has `status: "async_launched"`, `isAsync`, `outputFile`; the result arrives later as a `<task-notification>` user entry. `planContent` on user entries (to 2.1.72). | inspected |
| 2.1.44 (Feb 18) | `pr-link` entries. `<local-command-stdout>` and `<local-command-caveat>` (the latter `isMeta`). IDE blocks `<ide_opened_file>`, `<ide_selection>` last seen here. | inspected |
| 2.1.69 (Mar 5) | Subagent tool is named `Agent`; `Task` last seen 2.1.45. `ToolSearch` and `tool_reference` result parts. `last-prompt` entries. | inspected |
| 2.1.72 (Mar 11) | `thinking` blocks arrive with empty text and a `signature` (7,115 empty against 1,951 with text over the whole sample; 2.1.69 still had text). `agent-<id>.meta.json` sidecar beside each subagent file, with `agentType`, `description` and later `toolUseId`, `spawnDepth`, `parentAgentId`, `model`. `system` subtype `local_command`. `custom-title` entries. | inspected |
| 2.1.74 (Mar 13) | `promptId` on user entries. | inspected |
| 2.1.81 (Mar 21) | `entrypoint` on entries (`cli`; `claude-desktop` from 2.1.304). | inspected |
| 2.1.83 (Mar 31) | Last version with `progress` entries (33,623 in 2.1.9 to 2.1.83, none in 2.1.110 or later). This is the format the converter's `agent_progress` path was written for. | inspected |
| 2.1.89 | "Changed thinking summaries to no longer be generated by default in interactive sessions"; `showThinkingSummaries: true` restores them. | changelog |
| 2.1.98 | "Improved transcript entries to carry final token usage instead of streaming placeholders." Locally `stop_reason` is null on 16,988 assistant entries, all at or before 2.1.309. | changelog; inspected |
| 2.1.110 (Apr 15) | `attachment` entries appear: injected context is written as its own entry with `attachment.type` instead of only as text in a user turn. First types: `skill_listing`, `deferred_tools_delta`. `permission-mode` metadata entries. | inspected |
| 2.1.128 (May 14) | `origin` on user entries, at first only `{kind: "task-notification"}`. `queued_command` attachments (`commandMode` of `task-notification`, later `prompt`). `ai-title` entries. `system` subtype `away_summary`. `task_reminder` attachments. | inspected |
| 2.1.158 (May 31) | `permissionMode: "auto"`. `attributionAgent` on assistant entries. `agent-name` entries. `plan_mode` and `plan_mode_exit` attachments; `ExitPlanMode` input gains `planFilePath`. Subagent files now contain `attachment` entries. Last local `toolUseResult.status: "completed"` for an agent; every later launch is `async_launched`. | inspected |
| 2.1.191 (Jun 24) | `origin: {kind: "human"}` and `promptSource` (`typed`, `system`; `queued` from 2.1.193; `sdk` from 2.1.304) on user entries. `toolUseResult.annotations` on question answers. `queued_command.origin`. Previous local version 2.1.158 has neither. | inspected |
| 2.1.198 (Jun 29) | `toolDenialKind` on tool-result entries (`automode-blocked`; `user-rejected` from 2.1.199; `automode-unavailable`, `permission-rule` from 2.1.219). `compactMetadata` grows from `{trigger, preTokens}` to include `postTokens`, `durationMs`, `preservedSegment`, `preservedMessages`. `toolUseResult.planWasEdited`. `attributionSkill`. Attachments `command_permissions`, `invoked_skills`, `file`, `plan_file_reference`. `system` subtype `model_refusal_fallback` and a `fallback` content block (to 2.1.220). | inspected |
| 2.1.210 (Jul 23) | `Skill` tool calls; `sourceToolUseID` on the injected skill body; `file-history-delta` entries; `classifierMetaLines` (to 2.1.269). | inspected |
| 2.1.218 to 2.1.222 (Jul to Aug) | `effort` on assistant entries. `userFeedback` on a rejected tool result (seen once, 2.1.220). `auto_mode` attachments. `bridge-session` entries (Remote Control). | inspected |
| 2.1.257 (Sep 1) | `apiBlockIndex`. `remote_session_change` attachments. `queue-operation.reason`. Last local `ExitPlanMode` call is 2.1.245. | inspected |
| 2.1.269 to 2.1.270 (Sep 11) | Attachment entries gain `rendered` (the text as sent to the model) and `renderedInHumanTurn`; new types `environment`, `instructions`, `model`, `session_context`, `date`, `prompt_snapshot`. `perTurnEffort`, `wireToolInputs`. | inspected |
| 2.1.280 to 2.1.285 (Sep 29) | `turnOrigin` on user entries (`human`, `peer`, `task_notification`, later `sdk`, `auto_continuation`, `host_synthetic`) and `turnPosition {turnIndex, promptIndex}`. `origin.kind: "peer"` for messages from other agents or sessions. `renderedRole` (`system` or `user`) on attachments. `advisorModel`. `<bash-input>`, `<bash-stdout>` user text. `SubagentHandback` tool. | inspected |
| 2.1.295 (Oct 8) | `permissionDecision` on tool-result entries: `decision` (`accept`, `reject`), `source` (`config`, `user_temporary`, `hook`), `reasonType`, later `ruleSource`, `reasonCode`. 2,238 entries. `requestedModel`. Previous local versions 2.1.288 and 2.1.289 have none. | inspected |
| 2.1.299 to 2.1.300 (Oct 14 to 19) | `thinkingDisplay` on assistant entries. New entry types `api-request`, `api-request-blob`, `api-request-shape`: records of requests sent to the model. `api-request-blob` holds `message.content` with `text`, `thinking`, `tool_use` and `tool_result` blocks, so it duplicates conversation content. `toolUseResult` may be a list. | inspected; docs mention request records |
| 2.1.303 to 2.1.308 (Oct 21 to 25) | `relocated` entries (session moved to another project directory). `system` subtype `stop_hook_summary`. Desktop app sessions (`entrypoint: "claude-desktop"`) use `promptSource: "sdk"`. `hook_additional_context` attachments, `sandboxed`, `mcpMeta`, `agent-<id>.prefix.json` sidecars. | inspected |
| 2.1.307 | "Fixed subagent transcripts recording placeholder token usage and an empty stop reason for streamed responses." | changelog |
| 2.1.312 to 2.1.330 (Oct 29 to Nov 24) | `session-owner`, `derived-from`, `data-flow-records` entries. `madeBy`, `turnPromptId`, `clientPlatform`. `origin.hostInjected`. | inspected |

### Subagent traffic: three layouts

| Versions | Where subagent messages are | Link to the launching call |
| --- | --- | --- |
| 2.0.74 to 2.0.76 | `<project>/agent-<id>.jsonl` | `agentId` in the `Task` call's `toolUseResult` |
| 2.1.9 to 2.1.83 | `<project>/<session>/subagents/agent-<id>.jsonl`, and copied into the parent as `progress`/`agent_progress` | `parentToolUseID` on the progress entries; `agentId` in `toolUseResult` |
| 2.1.110 and later (first local subagent 2.1.158) | `subagents/agent-<id>.jsonl` only | `toolUseId` in `agent-<id>.meta.json`; `agentId` in `toolUseResult`; `attributionAgent` on entries |

The converter on `main` reads the first layout only when the entries are in the same file
and the second through `progress`. It reads no subagent files, so sessions from 2.1.110 on
lose subagent traffic (already noted in #138).

### What an adapter must branch on

1. **Subagent source**: `progress`/`agent_progress` in the parent (2.1.9 to 2.1.83), else
   `subagents/agent-<id>.jsonl` with `meta.json` for the link, else top-level
   `agent-<id>.jsonl` (2.0.x). Do not read both the progress copies and the files.
2. **Human turn**: if `origin` or `turnOrigin` is present (2.1.191 and 2.1.280 on), use
   `origin.kind == "human"` or `turnOrigin == "human"`. Do not require
   `promptSource == "typed"`: desktop app turns are `sdk`. Before 2.1.191 fall back to the
   rule in the converter (not `isMeta`, not a tool result, not a compact summary, text not
   opening with a product tag).
3. **Injected blocks**: before 2.1.110 they are text inside user entries, recognized by
   leading tag (`<command-name>`, `<local-command-stdout>`, `<local-command-caveat>`,
   `<task-notification>`, `<system-reminder>`, `<ide_opened_file>`, `<ide_selection>`,
   `<bash-input>`, `<bash-stdout>`) or `isMeta`. From 2.1.110 most are `attachment` entries
   keyed by `attachment.type`; from 2.1.285 `renderedRole` says whether the model saw them
   as user or system text.
4. **Queued prompts and notifications**: `queue-operation` (all versions) and
   `attachment`/`queued_command` (2.1.128 on) describe the same event; pick one.
5. **Permission events**: no explicit field before 2.1.198, so a rejection is inferred from
   `toolUseResult` text and `is_error`. `toolDenialKind` from 2.1.198, `permissionDecision`
   from 2.1.295. Approvals are observable only from 2.1.295.
6. **Permission mode**: absent before 2.1.17; on user entries from 2.1.17; also as
   `permission-mode` metadata entries from 2.1.110.
7. **Thinking**: text present 2.1.12 to 2.1.69; from 2.1.72 usually an empty string with a
   signature, with text in some sessions (1,951 blocks). Treat empty text as "reasoned,
   content not stored", not as "no reasoning". `thinkingDisplay` (2.1.299 on) records the setting.
8. **Tool names**: `Task` before 2.1.69, `Agent` after; `TodoWrite` up to 2.1.44,
   `TaskCreate`/`TaskUpdate` from 2.1.19.
9. **Skip non-conversation entries**: `api-request*` (2.1.300 on) repeat message content and
   must not be counted as messages; all metadata types have no timestamp.
10. **Agent result shape**: synchronous (`status: "completed"`, with `content`) up to
    2.1.158; `async_launched` with the result in a later task-notification after.

### Unknown for Claude Code

- Exact versions of each change inside the local gaps (2.0.76 to 2.1.9, 2.1.83 to 2.1.110,
  2.1.128 to 2.1.158, 2.1.158 to 2.1.191). The changelog does not record them.
- Whether `progress` was removed in one release or phased out; no local data from 2.1.84 to 2.1.109.
- Plan mode records after 2.1.245 and agent questions after 2.1.309: not used locally.
- What `atis-latch`, `turnCompanion`, `data-flow-records` and several other new keys mean.
- Anything before 2.0.74. The default retention is 30 days (docs), so older files rarely exist.
- Whether empty thinking text is set by version, model or the `showThinkingSummaries` setting.

## Codex

### Evidence

- **Inspected**: the same 154 rollout files as #135, grouped by `cli_version` in the first
  `session_meta` line: 28 versions from 0.46.0 (file dated Nov 20, 2025) to 0.162.1 and
  0.162.0-alpha.17.2 (Oct 2026).
- **Source**: `openai/codex` at commit `092fc09d` (Dec 1, 2026), and its history. Key files:
  [`codex-rs/rollout/src/policy.rs`](https://github.com/openai/codex/blob/092fc09d9a5cfa67a512b4af673cc0ba7dc4402a/codex-rs/rollout/src/policy.rs)
  (before March 2026 at `codex-rs/core/src/rollout/policy.rs`), read at tags 0.36.0, 0.46.0,
  0.80.0, 0.114.0, 0.130.0 and 0.142.0. Release dates are tag dates. The latest stable tag is 0.172.0.

Two caveats on the inspected evidence:

- **The version stamp is per file, not per line.** It names the version that created the
  thread. Turns appended later by a newer version are not marked.
- **Old files have been rewritten.** Every local file, including those created by 0.46.0,
  has `history_mode: "paginated"`, `ordinal` on every line and `item_completed` events, all
  of which were introduced in 2026. So the local files do not show what older versions
  originally wrote. The original shapes below come from source. `response_item` payloads
  (messages, calls, results) do appear to be carried over unchanged: the 0.46.0 files keep
  that era's tool names and argument keys.

### Timeline

| Version (tag date) | Change | Evidence |
| --- | --- | --- |
| May 7, 2025 | Rust CLI starts saving session transcripts ([#845](https://github.com/openai/codex/pull/845)). | source |
| 0.32.0 (Sep 10, 2025) | "Rollout items" ([#3380](https://github.com/openai/codex/pull/3380)): each line is `{timestamp, type, payload}` with `session_meta`, `response_item`, `event_msg`. | source |
| 0.35.0 (Sep 15, 2025) | `compacted` and `turn_context` lines ([#3444](https://github.com/openai/codex/pull/3444)). Model and approval policy per turn start here. | source |
| 0.36 to 0.46 (Sep to Oct 2025) | Persisted events: `user_message`, `agent_message`, `agent_reasoning`, `agent_reasoning_raw_content`, `token_count`, `entered_review_mode`, `exited_review_mode`, `turn_aborted`. Not persisted: turn start and end, exec, patch, MCP and web-search events, plan updates, approval requests. | source |
| 0.46.0 | Tool calls: `shell` (`command`, `workdir`, `timeout_ms`, `with_escalated_permissions`, `justification`), `apply_patch` (custom tool, string input), `update_plan`. Model `gpt-5-codex`. | inspected |
| 0.48.0 (Oct 23, 2025) | `ItemStarted`/`ItemCompleted` events exist ([#5306](https://github.com/openai/codex/pull/5306)) but are not persisted (still false at 0.80.0). | source |
| by 0.80.0 (Jan 9, 2026) | Also persisted: `context_compacted`, `thread_rolled_back`, `undo_completed`. | source |
| by 0.114.0 (Mar 10, 2026) | Turn boundaries persisted (`task_started`, `task_complete`). `item_completed` persisted. An optional "extended" persistence mode also writes `exec_command_end`, `patch_apply_end`, `mcp_tool_call_end`, `web_search_end`, collab events. | source |
| 0.114.0 | First seen locally: `phase` on assistant messages (`commentary`, `final_answer`), `developer` role messages, `collaboration_mode`, `turn_id` on `turn_context`, `compacted` lines, tools `exec_command` (`cmd`, `workdir`, `yield_time_ms`, `sandbox_permissions`, `justification`) and `write_stdin` replacing `shell`. | inspected |
| 0.124 to 0.129 (Apr to May 2026) | First seen locally: `namespace` on function calls, `permission_profile`, `tool_search_call`, list-valued tool outputs, `thread_source` in `session_meta`, subagent threads (`forked_from_id`, `subagent_history_start_ordinal`), `originator` of the desktop app. | inspected |
| by 0.130.0 (May 8, 2026) | `patch_apply_end`, `mcp_tool_call_end`, `web_search_end`, `image_generation_end` persisted by default. | source |
| 0.133.0 | `thread_settings_applied` event exists (first seen locally in 0.144 files). `update_plan` calls last seen locally. | source; inspected |
| 0.137.0 (Jun 2026) | Cold rollouts compressed to `.jsonl.zst` ([#25087](https://github.com/openai/codex/pull/25087), [#25089](https://github.com/openai/codex/pull/25089)); a file is decompressed to append. | source |
| 0.142.0 (Jun 22, 2026) | `sub_agent_activity` persisted. | source |
| 0.143.0 (Jul 7, 2026) | `history_mode` on a thread, `legacy` or `paginated` ([#29927](https://github.com/openai/codex/pull/29927)). `world_state` lines ([#29835](https://github.com/openai/codex/pull/29835)). Agent messages persisted as `response_item`/`agent_message` with `inter_agent_communication_metadata` ([#29829](https://github.com/openai/codex/pull/29829)). | source |
| 0.144 (Jul 2026) | First seen locally: one custom tool `exec` with string input (and `wait`) replaces `exec_command`, `write_stdin` and `apply_patch`, which are last seen in 0.142.5. `collaboration.*` calls, `SubAgentActivity` items, `approvals_reviewer`, `parent_thread_id`, `agent_path`. | inspected |
| 0.145.0 (Jul 21, 2026) | `ordinal` on paginated records ([#32332](https://github.com/openai/codex/pull/32332)); dedicated storage for paginated history ([#32234](https://github.com/openai/codex/pull/32234)). | source |
| 0.153.0 (Sep 2, 2026) | `token_usage_record` lines ([#41912](https://github.com/openai/codex/pull/41912)). Line-level `metadata` (`client_authored`, `user_input_order`) first seen locally in 0.153.4. | source; inspected |
| after 0.154 | `content` key no longer present on `reasoning` items (it was always null). | inspected |
| 0.162.0 (Oct 8, 2026) | `turn_context` drops `workspace_roots`, `current_date`, `timezone`, `network`, `personality`, `multi_agent_mode`; `summary` is written as a placeholder ([#51492](https://github.com/openai/codex/pull/51492)). Command output in paginated history capped at 64 KiB ([#50427](https://github.com/openai/codex/pull/50427)). | source |
| after 0.172.0 (commit Nov 27, 2026; in 0.174 alphas) | Command items are recorded when an approval is declined, cancelled or fails: status `declined` or `failed` ([#64341](https://github.com/openai/codex/pull/64341)). First time a human rejection is reliably in the file. | source |

### Legacy and paginated modes (source, at `092fc09d`)

| | Legacy | Paginated |
| --- | --- | --- |
| Human message | `event_msg`/`user_message` | `event_msg`/`item_completed` with a `UserMessage` item |
| Agent text and reasoning summary | `agent_message`, `agent_reasoning` | `AgentMessage`, `Reasoning` items |
| Patches, MCP calls, web search | `patch_apply_end`, `mcp_tool_call_end`, `web_search_end` | `FileChange`, `McpToolCall`, `WebSearch` items |
| Compaction | `context_compacted` event | `ContextCompaction` item |
| Both | `response_item` lines, `turn_context`, `compacted`, `task_started`, `task_complete`, `turn_aborted`, `token_count`, `thread_settings_applied`, `world_state` | same |

Constant across all versions read (0.36 to current): approval requests
(`ExecApprovalRequest`, `ApplyPatchApprovalRequest`, later `RequestPermissions`,
`RequestUserInput`, `ElicitationRequest`) and `PlanUpdate` are never persisted. Reasoning is
`encrypted_content` plus an optional `summary` in every local file.

### What an adapter must branch on

1. **History mode**, from `session_meta.history_mode`: absent or `legacy` means human turns
   are `user_message` events; `paginated` means `UserMessage` items. Local files are all
   paginated; a third party's machine may hold legacy files.
2. **Envelope**: files older than 0.32 have no `{timestamp, type, payload}` envelope (source
   only; none seen).
3. **Compression**: `.jsonl` or `.jsonl.zst` (0.137 on).
4. **Model and permission mode**: from `turn_context` (0.35 on). Field set shrinks at 0.162.
5. **Tool-call names**: `shell` (to about 0.46), `exec_command`/`write_stdin`/`apply_patch`
   (0.114 to 0.142), `exec` with a script as string input (0.144 on). Under `exec` the
   command and file changes are best read from `CommandExecution` and `FileChange` items.
6. **Subagents**: none seen locally before 0.129; separate thread files with `parent_thread_id` from
   0.144; `agent_message` lines from 0.143.
7. **Turn boundaries**: `task_started`/`task_complete` only from about 0.114; before that,
   infer turns from user messages.
8. **Rejections**: unobservable through 0.172 except as result text; `declined` items after.
9. **Version is per file**: do not assume every line was written by `cli_version`.

### Unknown for Codex

- When and how old files were rewritten to paginated mode on this machine, and whether the
  rewrite drops or alters anything. `~/.codex/rollout-migrations/` exists and is empty.
- The exact release in which turn boundaries and `item_completed` became persisted (between
  0.80.0 and 0.114.0), and where the `exec` tool was introduced (between 0.142.5 and 0.144).
- Legacy-mode and pre-0.32 files: described from source, none inspected.
- Plan mode, plan approval and user rejection in a real file (as in #135).
- Codex cloud tasks: no local format to version (see #137).

## Antigravity

### Evidence

- **Inspected**: `~/.gemini/antigravity`, `~/.antigravity`, and
  `~/Library/Application Support/Antigravity`. Files date from Nov 18, 2025 to Jan 20, 2026;
  app logs run to Jun 1, 2026. The installed app bundle is 2.0.6; the app's stored
  "last changelog version" is 1.16.5. There is no `~/.gemini/antigravity-cli` or
  `~/.gemini/antigravity-ide`.
- **Docs**: [Hooks](https://antigravity.google/docs/hooks),
  [CLI conversations](https://antigravity.google/docs/cli/conversations),
  [Headless mode](https://antigravity.google/docs/cli/headless),
  [Changelog](https://antigravity.google/docs/changelog) (App track from 2.0.1, CLI track from 1.0.0).
  The pages were read through a summarizing fetch tool, so the quotes below are as that tool returned them.
- Antigravity is closed source. No first-party description of any on-disk schema was found.

### What is on this machine (inspected)

| Path | Format | Readable |
| --- | --- | --- |
| `~/.gemini/antigravity/conversations/<uuid>.pb` (3 files, 0.3 to 1.6 MB) | Opaque binary. Byte entropy 7.9995 to 7.9999 bits per byte, no gzip, zlib or zstd header, first bytes are not valid protobuf framing. Consistent with encryption. | No |
| `~/.gemini/antigravity/implicit/<uuid>.pb` (1 file) | Same | No |
| `~/.gemini/antigravity/brain/<uuid>/` (23 files, 2 conversations) | Artifacts as Markdown: `task.md`, `implementation_plan.md`, each with `.resolved`, numbered `.resolved.N` snapshots and `.metadata.json` (`artifactType`, `summary`, `updatedAt`, `version`). One `.webp` recording. | Yes |
| `~/.gemini/antigravity/browser_recordings/<uuid>/` | JPEG frames and one JSON file (`highlights`) | Yes |
| `…/Antigravity/User/globalStorage/state.vscdb` | SQLite key-value table. `antigravityUnifiedStateSync.trajectorySummaries` is base64 of a protobuf message with 2 entries (a conversation index); also `artifactReview`, `agentPreferences`, `jetskiStateSync.agentManagerInitState`. | Partly (index only; not decoded further) |
| `user_settings.pb`, `mcp_config.json`, `browserAllowlist.txt` | Settings | Not relevant |

So the local Antigravity sessions are 1.x conversations whose transcripts cannot be read
from disk. Only the plan and task artifacts and their revision snapshots are readable, with
update times but no per-message record. There is no `.system_generated` directory and no
`.db` file.

### Timeline

| Version (date) | Change | Evidence |
| --- | --- | --- |
| 1.x (from Nov 18, 2025) | Conversations as opaque `conversations/<uuid>.pb`; artifacts as Markdown under `brain/<uuid>/`; index in `state.vscdb`. | inspected |
| App 2.0.1 (May 19, 2026) | "importing from Antigravity 1.0" exists, so 2.0 uses a different store. | changelog |
| CLI 1.0.4 (Jun 1, 2026) | "Added SQLite (.db) conversation support and will be CLI's conversation format"; import of SQLite conversations from Antigravity 2.0. | changelog |
| CLI 1.1.8 (Jul 28, 2026) | `subagent_info` payload for delegated subagents, with `conversation_id` and `log_uri`: a subagent is its own conversation. | changelog |
| CLI 1.1.27 (Sep 5, 2026) | Denied actions reported as `denied_actions` in JSON output. | changelog |
| CLI 1.2.2 to 1.2.6 (Sep 12 to 18, 2026) | Thinking blocks from prior turns no longer dropped (1.2.2). "terminal ERROR steps … being omitted from transcript.jsonl" fixed (1.2.4), so earlier transcripts lack failed tool steps. Raw diff bodies omitted from stored history (1.2.6). | changelog |
| App 2.13.0 (Sep 9, 2026) | "Denied steps now stay visible with a Rejected label." | changelog |
| App 2.15.0 (Sep 18, 2026) | Permission settings had been accumulating inside conversation files (fixed). | changelog |
| CLI 1.5.14 (Nov 21, 2026) | Full thinking streamed live in the transcript view. | changelog |
| CLI 1.5.15 and App 2.35.0 (Nov 23, 2026) | CLI stores all conversations in `~/.gemini/antigravity-cli/conversations` by default. App adds a "Conversation Management API" and keeps local history unlimited by default. | changelog |

Current layout per docs: every hook receives `conversationId`, `transcriptPath` and
`artifactDirectoryPath`; the transcript "lives in"
`<app_data_dir>/brain/<conversationId>/.system_generated/logs/transcript.jsonl`, where
`<app_data_dir>` is `~/.gemini/antigravity` (app), `~/.gemini/antigravity-cli` (CLI) or
`~/.gemini/antigravity-ide` (IDE). The CLI conversations page describes each conversation as
a SQLite database with write-ahead log files, with pre-compaction originals kept in
`conversations_precompact/`. The headless `stream-json` output documents a step model:
`step_update` events with `conversation_id`, `step_index`, `step_type` (`user_input`,
`agent_response`, `tool`, `checkpoint`), `tool_info` (`name`, `parameters`, `output`,
`error`), `subagent_info` and `usage` (including `thinking_tokens`). No thinking text field
is documented.

Community only, unverified: `transcript.jsonl` lines have `type` (for example `USER_INPUT`,
`PLANNER_RESPONSE`), `content`, `created_at` and a step index; user prompts may be wrapped
in `<USER_REQUEST>`; the CLI also writes a fuller `transcript_full.jsonl`; the `.db` file has
a `gen_metadata` table with model and token usage per generation.

### What an adapter must branch on

1. **Store generation**: a `.pb` conversation (1.x) cannot be converted; report it as
   unsupported and, at most, use `brain/` artifact snapshots as evidence of plans.
   A `.db` plus `transcript.jsonl` (2.x app, CLI) is the only convertible form.
2. **Product directory**: `antigravity`, `antigravity-cli` or `antigravity-ide` under `~/.gemini`.
3. **Transcript completeness by version**: before CLI 1.2.4 failed tool steps are missing
   from `transcript.jsonl`; from 1.2.6 diff bodies are not stored in history.
4. **Subagents**: separate conversations linked by `subagent_info.conversation_id` (CLI 1.1.8 on).
5. Everything else waits on seeing a real 2.x file.

### Unknown for Antigravity

- The schema of `transcript.jsonl` and of the SQLite database: timestamps, model per step,
  how human input is distinguished from injected text, whether thinking text is stored,
  and how approvals and rejections are recorded. Not documented by Google and no 2.x
  conversation exists on this machine.
- Whether the 1.x `.pb` files are encrypted or merely an unrecognized encoding, and whether
  the 2.0 import converts them. No decryption was attempted.
- Whether the Conversation Management API (App 2.35.0) can export a full transcript.
- Which version writes into each line or database, if any.
- App changelog entries between 2.0.1 and 2.24.0 were read only through a filtered summary.

## Summary of confidence

| Claim | Basis |
| --- | --- |
| Claude Code timeline, layouts and field first-seen versions | Inspected, with version gaps as stated. Dates are local first-use dates, not release dates. |
| Claude Code changelog lines (2.1.2, 2.1.16, 2.1.89, 2.1.98, 2.1.307) | Changelog |
| Codex persisted-event history, mode split, compression, ordinals, declined items | Source and commit history |
| Codex tool names, key first-seen versions, rewritten old files | Inspected (by creating version only) |
| Antigravity 1.x storage and its unreadability | Inspected |
| Antigravity 2.x and CLI storage, paths, step model, dated changes | Docs and changelog, not inspected |
| Antigravity JSONL and database schema | Unknown; community hints only |
