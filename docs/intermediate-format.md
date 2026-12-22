# Intermediate format

The converter (`uv run convert-sessions`) writes two Parquet files per session, outside git:
`messages/<session_id>.parquet`, where each row is one message, and
`sessions/<session_id>.parquet`, one row of session fields. They are in
`$CA_DATA_DIR/intermediate-df393df5/` for the October release and in
`$CA_DATA_DIR/intermediate/` for the April one (`--release april`): the same session can differ
between the two. Metrics and statistics read these files; the Docent adapter renders them as agent
runs, one Docent message per row at the same position.

The source is the session's raw Claude Code transcript in either pinned
SWE-chat release. `src/comprehension_analysis/claude_code.py` holds the rules.

## Rows

Rows are in transcript order: the order of the raw file, not of timestamps, which run
backwards in places (parallel tool results finish out of order).

| Column | Type | Meaning |
| --- | --- | --- |
| `transcript` | string | Where the message ran: `main` for the main loop, `subagent-N` for the Nth subagent run to appear in the log. |
| `position` | int | 0-based position in its transcript. A message reference is (`transcript`, `position`). |
| `role` | string | `user`, `assistant` or `tool`. |
| `kind` | string | What the message is; see Kinds below. |
| `is_human_turn` | bool | Whether the row is a human turn (spec §3): typed by the human, or explicit feedback or approval given through a tool result (an answer to the agent's question, feedback typed when declining a permission prompt, a plan approval). A local slash command such as `/context` is not one (#98), unless the human typed words for the agent after it (Nov 19). True only for the human-turn kinds below, and never in a subagent transcript. |
| `is_human_action` | bool | Whether the row is a human action (PI decision, Oct 26, #92): the human acted through a tool's prompt without words of their own, such as declining a tool call. Raters see it and it counts as oversight, but it is not a human turn. True only for the human-action kinds below, and never in a subagent transcript. |
| `is_interrupt` | bool | An interrupt notice (`[Request interrupted by user…]`). |
| `timestamp` | timestamp (UTC) | When the message was logged; for a merged response, its first entry. |
| `model` | string | Assistant rows: the model the log names, including `<synthetic>`. Empty otherwise. |
| `is_synthetic` | bool | Assistant rows whose model is `<synthetic>` (made by Claude Code, not a model). |
| `attributed_model` | string | The row's attributed model (spec §10, Model attribution). Empty when no real model precedes the row: those units go in the unknown group. A subagent's prompt takes the model of the row that launched it. |
| `api_message_id` | string | Assistant rows: the API response ID (`message.id`). |
| `text` | string | Text content. Tool rows: the result text. Images appear as `[image]`. |
| `reasoning` | string | Assistant rows: thinking text, if logged. |
| `tool_calls` | string (JSON) | Assistant rows: the tool calls, as a list of `{id, name, input}`. |
| `tool_use_id` | string | Tool rows: the call this result answers. |
| `tool_name` | string | Tool rows: the called tool's name. |
| `is_error` | bool | Tool rows: the result's `is_error` flag. Empty when the log leaves it out, which is most results. |
| `is_permission_rejection` | bool | Tool rows: the human declined the permission prompt for this call (the result starts "The user doesn't want to proceed with this tool use"; the row's kind says whether the human typed feedback: `rejection`, `rejection_feedback` or `chat_about_this`). Denials by settings or hooks are not rejections. |
| `tool_interrupted` | bool | Tool rows: the log's `interrupted` flag for the call, when it records one. |
| `permission_mode` | string | The permission mode on the user entry the row came from, when the log records one. |
| `parent_tool_use_id` | string | Subagent rows: the tool call that launched the run (a `Task` or `Agent` call in `main`, or in another subagent for a nested run). Empty in `main`. |
| `agent_id` | string | Subagent rows: Claude Code's ID for the subagent. A resumed subagent keeps its ID under a new launch, which gets its own transcript. |
| `source_lines` | list of int | Line numbers in the raw transcript the row was built from. |

A field the log doesn't carry is left empty, not given a default.

## Messages and merging

- **Assistant responses.** Claude Code writes one log entry per content block (thinking,
  text, each tool call). Entries that share an API response ID (`message.id`) become one
  row, placed where the first one appears. Tool results that arrive between its parts follow
  it, so every tool result comes after the call it answers.
- **Tool results.** Each `tool_result` block is its own `tool` row. Text in the same entry
  follows as a `user` row: Claude Code's notice "Tool loaded.", or a message the human typed
  while the tool ran.
- **Subagent runs.** In this release a subagent's messages are logged as `progress` records
  (`agent_progress`) in the session's file, each carrying the `parentToolUseID` of the call
  that launched the run. Each launch becomes one transcript, numbered in order of first
  appearance; parallel runs interleave in the log but not in their transcripts. Its first
  row is the prompt the call sent (kind `subagent_prompt`), and its responses merge by API
  response ID like the main loop's. Only tool calls and tool results are logged for
  subagents: their text and thinking are not, and a run's final report reaches its parent
  transcript as the launching call's tool result. Subagent rows are never human turns.
- **Sidechains.** Older Claude Code versions (1.0.x) logged a subagent run in the main log as
  a chain of `isSidechain` entries instead, text included. Each chain (linked by
  `parentUuid`) becomes a subagent transcript the same way, linked to the launching call
  whose prompt it starts with.
- **Left out.** Other `progress` records, system records, file snapshots, queue bookkeeping
  and other attachments. The one attachment kept is `queued_command`, a message delivered
  mid-turn.

## Kinds

Every row has one kind. The human-turn kinds are the human's input: what the human typed, plan
approvals, and the feedback and answers the human gives through a tool result (#92). The human-action kinds are what the human does through a tool's prompt without words of
their own.

User rows:

| Kind | Human turn | What it is |
| --- | --- | --- |
| `prompt` | yes | Text the human typed, with any pasted images or IDE context. |
| `slash_command` | yes | A slash command that gives the agent the human's words. A prompt command expands into instructions for the agent, such as `/commit` or a custom or plugin command; its expanded text follows it as `injected` or `skill_body`. `/compact` or `/plan` with text typed after it is one too (PI decision, Nov 19): a local command, but the text is the human's instructions for the summary, or a task to plan. |
| `local_command` | no | A local command (#98): a slash command that runs inside Claude Code and gives the agent no work, such as `/context`, `/model`, `/clear` or `/exit`, or `/compact` or `/plan` with nothing typed after it. Raters see it and its output, but it doesn't move on or answer a delivery; the human's next turn does. |
| `bash_input` | yes | A shell command the human ran with `!` (spec §4, M2). |
| `queued_prompt` | yes | A prompt typed while the agent worked, delivered mid-turn: as its own entry, or as text beside the result of the tool that was running. |
| `interrupt` | no | An interrupt notice. M1 treats it and the next human turn as one turn. |
| `skill_body` | no | The text of a skill the agent loaded. |
| `compact_summary` | no | The summary Claude Code writes when it compacts the context. |
| `plan_approval` | yes | `Implement the following plan:`, which Claude Code sends when the human approves a plan (often as the first message of a new session). The text is generated, but approving is the human's turn (PI decision). |
| `task_notification` | no | A background task's notice. |
| `system_instruction` | no | Instructions an app injects, such as Conductor's `<system_instruction>`, with nothing typed after them. Conductor writes them at the start of the human's own message; such an entry takes the kind of the text after them, usually `prompt`. |
| `teammate_message` | no | A message from another agent in a Claude Code agent team (`<teammate-message>`), or the team's own notices. |
| `command_output` | no | Output and caveats from local commands and `!` commands. |
| `injected` | no | Anything else the agent product adds: meta entries, hook feedback, Claude Code's notices beside tool results ("Tool loaded."), CI monitor events, IDE context on its own. |
| `subagent_prompt` | no | The first row of a subagent transcript: the prompt its launching call sent. |

A slash command is `slash_command` or `local_command` by what follows it, not by its name,
since plugins add their own commands (PI decision, Oct 27, #98). If the next row is an
expansion (`skill_body`, or `injected` other than a `<local-command-caveat>`), it is a prompt
command; anything else makes it a local command: its output (`command_output`), the caveat of
the next local command, the next message (for a `/context` run while the agent works, the
agent's reply that was already under way) or nothing. On the April release this reads 3 of
7,060 slash commands wrongly: two `/context` runs followed at once by injected text (a hook's
feedback, Claude Code's "Continue from where you left off.") count as prompt commands, and one
plugin command whose setup step failed, printing an error before its expansion, counts as local.

A local command is a human turn all the same when the human typed words for the agent after
it (PI decision, Nov 19), and it keeps the kind `slash_command`. This one is told by name:
`/compact` and `/plan` are Claude Code's own commands that hand what follows them to the
agent, as instructions for the summary or as a task to plan. Over all converted sessions of
the April release, 129 of the 4,593 local commands have something typed after them. 29 are
`/compact` or `/plan` and are human turns; in 5 of them the text after `/plan` is only `off`
or `close`. The other 100 set something (`/model opus`, `/plugin install`, `/effort high`,
`/clear new`, `/rename`, `/add-dir`, `/fast on`) and stay local commands.

Assistant rows have kind `response`. Tool rows (PI decision, Oct 26, #92):

| Kind | Human input | What it is |
| --- | --- | --- |
| `tool_result` | no | A tool's result. A question that failed or that the human cancelled is one too. |
| `question_answer` | turn | The human's answers to the agent's questions: an `AskUserQuestion` result (`User has answered your questions: …`, including anything typed under "Other" or as notes), or Conductor's question tool (`User responses: …`). |
| `rejection_feedback` | turn | A permission prompt the human declined with feedback: the result goes on `To tell you how to proceed, the user said:` and what the human typed. |
| `plan_approval` | turn | An `ExitPlanMode` result where the human approved the plan as written (`User has approved your plan…`), the same approval as the user-row kind. |
| `edited_plan_approval` | turn | An `ExitPlanMode` result where the human edited the plan and approved it (`## Approved Plan (edited by user)`). |
| `rejection` | action | A permission prompt the human declined without typing anything. The human's next message is the turn. |
| `chat_about_this` | action | The human chose "Chat about this" instead of answering the agent's questions. Claude Code reports it as a declined prompt with a template where the feedback would be (`The user wants to clarify these questions…`); the human's next message carries their words. |
| `empty_answer` | action | The agent's questions submitted with no answer (`User has answered your questions: .`). |

## Sessions

One row per session, in `intermediate/sessions/`. Counts are over the main transcript, where
each API response is one row, so a response logged as several entries counts once.

| Column | Type | Meaning |
| --- | --- | --- |
| `session_id` | string | SWE-chat's session ID. |
| `in_population` | bool | The session is in the study population (spec §3, revised Oct 23): at least one human turn and at least one agent message that isn't `<synthetic>`. A session the human leaves after the agent's work is in; `human_turns_after_first_action` is then 0, and its last delivery's M1 response is none. |
| `first_agent_action` | int | Position in `main` of the first assistant row with a tool call (an agent action, per the glossary). Empty if there is none. |
| `human_turns` | int | Human turns in `main`. |
| `human_turns_after_first_action` | int | Of those, the ones after `first_agent_action`. |
| `first_agent_message`, `human_turns_after_first_message` | int | The same anchored on the first assistant row instead, for comparison. |
| `human_actions` | int | Human actions in `main` (`is_human_action`): tool calls declined without a word, "Chat about this" and empty answers. |
| `messages` | int | Rows in all transcripts. |
| `agent_messages` | int | Assistant rows in `main` that are not `<synthetic>`: API responses, each counted once. |
| `agent_actions` | int | Tool calls in `main`. A subagent launch is one call, so a whole run counts once. |
| `subagent_runs` | int | Subagent transcripts. |
| `nested_subagent_runs` | int | Of those, runs launched by a call inside another subagent. |
| `unlinked_subagent_runs` | int | Of those, runs whose launching call isn't in the log. |
| `started_at`, `ended_at` | timestamp (UTC) | Earliest and latest timestamps in `main`. |
| `models` | list of string | Real models in `main`, most messages first. |
| `permission_mode_mix` | string (JSON) | Human turns per permission mode, e.g. `{"acceptEdits": 4, "default": 2}`, counting only turns that log a mode. |
| `human_turns_without_permission_mode` | int | Human turns that log no mode; they are not counted as `default`. |
| `permission_rejections` | int | Tool rows in `main` with `is_permission_rejection`. |
| `interrupts` | int | Interrupt notices in `main`. |
| `tool_errors` | int | Tool rows in `main` whose `is_error` is true. |
| `tool_results_without_error_flag` | int | Tool rows in `main` whose `is_error` is empty. |
| `pr_links` | int | `pr-link` records in the log (PR URLs and repository names are not kept). |
| `checkpoints` | list of string | `checkpoint_pk` of every row in SWE-chat's checkpoints table that lists this session. Empty when the table wasn't read. |
| `commit_shas` | list of string | The commits those checkpoints saved, sorted. Empty when the table wasn't read. |
| `sidechain_entries` | int | `isSidechain` entries: subagent messages in the format older Claude Code versions used, each chain converted into a subagent transcript. |
| `untimestamped_subagent_messages` | int | Subagent messages with no timestamp of their own; their rows take the `progress` record's. |
| `untimestamped_main_entries` | int | Main-loop user or assistant entries with no timestamp. |
| `repaired_lines` | int | Damaged log lines read in full anyway: two records on one line (the newline between them is missing), or NUL bytes before or after a record. |
| `unreadable_lines` | int | Log lines with a record that couldn't be read whole (cut off, garbled, or partly overwritten with NUL bytes), or with nothing but NUL bytes. The record is left out, not patched. |
| `rendered_chars` | int | Length of the session's Docent run as rendered for a judge, metadata hidden, in characters. |
| `rendered_tokens` | int | The same in tokens (tiktoken `o200k_base`), for the 800k-token frame cut. Empty when the tokenizer couldn't be loaded. A judge's own tokenizer may count differently. |

## Manifest

A full `--all` run also writes `intermediate/manifest.parquet`: one row per session in the
release, whatever its agent.

| Column | Type | Meaning |
| --- | --- | --- |
| `session_id` | string | SWE-chat's session ID. |
| `agent_label` | string | SWE-chat's agent label (noisy; spec §3 goes by format). |
| `transcript_format` | string | `claude_code` for a Claude Code log, `other` for another agent's, `empty`, or empty when there was no transcript to read. |
| `converted` | bool | Whether the session was converted. |
| `failure` | string | Why conversion failed: the error's type and message. `no transcript in the release` when SWE-chat lists the session but has no transcript for it. |

## Docent runs

`--docent` uploads one agent run per session: the transcript `main`, then one transcript per
subagent run, each named after its `transcript` value and holding one message per row, in
order. A subagent transcript starts (`created_at`) at its first message, and its metadata
carries `parent_tool_use_id`, `started_by` (the message that made the launching call, as a
Docent block reference: `T0B3` is transcript 0, message 3), `relayed` (whether the run's
result came back to that transcript), `agent_id`, and the call's `subagent_type` and
`description`. Message metadata carries `timestamp`, `model` (the attributed
model), `kind`, `is_human_turn` and `is_human_action`; judges don't see message metadata unless a reading asks
for it. Run metadata carries the session fields, plus `swe_chat_revision` and the converter
version.
