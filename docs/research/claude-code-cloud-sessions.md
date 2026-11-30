# Claude Code cloud sessions: where transcripts live and how to export them

Research for #136 (map #134). Checked Nov 30, 2026 against Anthropic's documentation and the
PI's machine (Claude Code CLI 2.1.327, macOS, Claude Desktop installed).

Each claim is marked **documented** (a primary source says it), **inspected** (seen on the
local machine) or **inference**. The inspection read formats only: entry types, key names and
counts. No transcript content, project path or repository name is recorded here. Nothing was
signed in to, exported or downloaded, and no authenticated API was called.

## Short answer

- **Where they live.** A cloud session's transcript is stored on Anthropic's servers, tied to
  the claude.ai account. Nothing is written to the owner's machine while the session runs in
  the cloud.
- **Export.** There is no documented bulk or structured export of cloud session transcripts.
  The one documented route that produces a local JSONL file is **teleport**
  (`claude --teleport <session-id>`), one session at a time, run from a clean checkout of the
  same repository, and it leaves out any part of the session that was compacted in the cloud.
- **Format.** Not verified. This machine holds no teleported session, so whether a teleported
  transcript carries every field the pipeline reads is open. It is the first thing to test.
- **Under `~/.claude/projects`.** Cloud to local (teleport): documented to give the terminal
  "its own copy of the session", which by the documented storage rule lands under
  `~/.claude/projects/<project>/`. Local to cloud: the local transcript stays where it was, and
  the cloud session starts from a summary, not from the transcript.

## Where cloud session transcripts live

- **Documented.** Cloud sessions run in Anthropic-managed VMs, and "Anthropic stores the
  session transcript so you can return to the session later"
  ([Data usage, Cloud execution](https://code.claude.com/docs/en/data-usage#cloud-execution-data-flow-and-dependencies)).
  The same holds for a self-hosted environment: code stays on the operator's machines, but the
  conversation goes to Anthropic, which stores the transcript
  ([Self-hosted environments](https://code.claude.com/docs/en/self-hosted-environments)).
- **Documented.** The VM is reclaimed after inactivity. Reopening the session restores the
  conversation history onto a fresh VM
  ([Environment expired](https://code.claude.com/docs/en/claude-code-on-the-web#environment-expired)).
  So the server copy, not the VM's disk, is the durable one.
- **Documented.** Each cloud session has a transcript URL, `https://claude.ai/code/session_…`.
  Inside the VM the ID is in `CLAUDE_CODE_REMOTE_SESSION_ID` with a `cse_` prefix
  ([Configure cloud environments](https://code.claude.com/docs/en/cloud-environments)).
- **Documented.** Sessions stay listed at claude.ai/code until the owner deletes them; archived
  ones are at claude.ai/code/sessions. Deleting "permanently removes the session and its data"
  ([Manage sessions](https://code.claude.com/docs/en/claude-code-on-the-web#delete-sessions)).
  Retention otherwise follows the account's policy: for consumer plans, 30 days or 5 years
  depending on the model-improvement setting
  ([Data retention](https://code.claude.com/docs/en/data-usage#data-retention)). The docs do
  not say how long an undeleted cloud session stays openable. **Not determined:** whether a
  cloud session from Oct 1 is still retrievable today.
- **Documented.** Local transcripts are JSONL at
  `~/.claude/projects/<project>/<session-id>.jsonl`, with subagent transcripts in
  `<session-id>/subagents/`
  ([Where transcripts are stored](https://code.claude.com/docs/en/sessions#where-transcripts-are-stored),
  [application data](https://code.claude.com/docs/en/claude-directory#application-data)).
  Files attached to a cloud session are saved in the cloud environment, "not on your machine".
- **Inference.** Inside the VM, Claude Code writes the usual JSONL under the VM's own
  `~/.claude/projects/` (the docs show `/root/.claude/` as the VM's config directory, and hooks
  receive a `transcript_path` wherever they run). That file dies with the VM.

## Can the owner export them, and how

| Route | Status | What you get |
| --- | --- | --- |
| `claude --teleport [<session-id>]`, `/teleport`, `/tp`, `/tasks` then `t`, or "Open in > Terminal" on claude.ai/code | Documented | The conversation loaded into a local CLI session. Needs a claude.ai subscription sign-in, a clean checkout of the same repository (not a fork), and the session's branch pushed. One session per run; the picker is interactive. |
| VS Code extension, Web tab of the session dialog | Documented | "Downloads a copy of the conversation history; changes don't sync back." Same idea as teleport. |
| `/export` | Documented, local only | A plain-text rendering of the current conversation, for people. Not structured, and it runs in a local session. |
| Reading the session on claude.ai/code, or a share link | Documented | A web view: messages, tool calls and results. No download is documented. |
| claude.ai account data export (Settings > Privacy) | Documented, coverage unknown | "Conversation data and the user data for your account", sent as an emailed link. The article names neither Claude Code nor cloud sessions, and gives no format. **Not determined** whether cloud sessions are in it. |
| Compliance API (Enterprise) | Documented: excluded | It returns local Claude Code sessions (rebuilt from API calls), but "Claude Code cloud sessions … are not captured". |
| A hook committed to the repository that copies `transcript_path` out of the VM | Inference | The raw JSONL as Claude Code wrote it in the VM. See below. |
| The sessions API the CLI itself calls | Inspected, undocumented | See below. Not a supported interface. |

Sources: [Continue a cloud session in your terminal](https://code.claude.com/docs/en/claude-code-on-the-web#from-cloud-to-terminal),
[CLI reference](https://code.claude.com/docs/en/cli-reference),
[VS Code: resume cloud sessions](https://code.claude.com/docs/en/vs-code),
[Export and locate session data](https://code.claude.com/docs/en/sessions#export-and-locate-session-data),
[Share a session](https://code.claude.com/docs/en/share-sessions),
[How can I export my Claude data](https://support.claude.com/en/articles/9450526-how-can-i-export-my-claude-data),
[Retrieve session transcripts](https://platform.claude.com/docs/en/manage-claude/compliance-sessions).

### Teleport's limits (documented)

- **Compaction loses history.** If the cloud session was compacted, "the earlier messages it
  summarized aren't copied to your terminal". Long sessions compact automatically, so a
  teleported copy of a long session is the summary plus the tail. The full history stays
  readable only in the web view.
- **One way from the CLI.** `--cloud "<task>"` starts a new cloud session; it does not push an
  existing terminal session. `claude -p "<message>" --cloud <session-id>` only queues a message.
- **A copy, not a link.** Work after the teleport stays local and never reaches the cloud
  session.
- **`--resume` does not list cloud sessions.** It reads this machine's history only.

### A hook that copies the transcript out (inference)

Two documented facts make this plausible. Hooks fire the same in cloud sessions as elsewhere
([Hooks](https://code.claude.com/docs/en/hooks)), and a cloud session with one repository
reads that repository's `.claude/settings.json` hooks
([What carries over](https://code.claude.com/docs/en/cloud-environments#what-carries-over-from-your-setup)).
Every hook gets `transcript_path`, and the docs suggest a `SessionEnd` hook to archive a
transcript. So a `Stop` or `SessionEnd` hook in the repository could copy the VM's JSONL
somewhere the owner can fetch it. This would give the uncompacted raw file. It only works for
sessions run after the hook is committed, needs somewhere to send the file that the
environment's network policy allows, and nobody has tested it here. It is no help for the
organic sessions already in the window.

### The API the CLI uses (inspected, undocumented)

Identifier strings in the 2.1.327 binary show teleport fetching a session's events from
Anthropic's sessions API, page by page with a page cap (`/v1/code/sessions/<id>/events`,
a `teleport-events` path, telemetry names such as `teleport_events_fetch` and
`teleport_events_page_cap`), then converting them for resume
(`processMessagesForTeleportResume`). No public documentation covers these endpoints, and
they were not called. They show that the server holds an event stream, not a JSONL file, and
that the local file after a teleport is rebuilt from it.

## Same JSONL format, same fields?

**Not determined by test.** What can be said:

- **Documented.** The teleported session becomes an ordinary local session, and local sessions
  are stored as JSONL under `~/.claude/projects`. Anthropic calls the entry format "internal to
  Claude Code", changing between versions.
- **Inference.** Since the local file is rebuilt from server events, the messages themselves
  (`type`, `message.role`, `message.content` with `tool_use` and `tool_result` blocks,
  `message.id`, `message.model`, `timestamp`) should come through. Per-entry local metadata is
  less sure: `permissionMode` on user entries, `toolUseResult` (source of `tool_interrupted`),
  `isMeta`, `isCompactSummary`, `sourceToolUseID`, `queued_command` attachments, and subagent
  traffic. Timestamps might be the cloud's or the time of the teleport.

How each field the pipeline needs is likely to fare (`docs/intermediate-format.md`,
`src/comprehension_analysis/claude_code.py`):

| Pipeline need | Reads | In a teleported cloud session |
| --- | --- | --- |
| Timestamps | `timestamp` per entry | Expected. Check they are the original times. |
| Human turns | user entries' text and leading tags; `isMeta`, `isCompactSummary` | Text expected. Compacted history is gone, so early human turns of long sessions are missing. |
| Tool calls and results | `tool_use` / `tool_result` blocks, `is_error` | Expected. |
| Permission events | Result text of a declined prompt; `permissionMode` | Cloud sessions pre-approve file edits and offer only Accept edits, Plan and Auto, with no Bypass ([Desktop](https://code.claude.com/docs/en/desktop)). Rejections will be rare by design, and the mode mix differs from local. Whether `permissionMode` survives is unknown. |
| Plan responses | `ExitPlanMode` results, `Implement the following plan:` | Plan mode exists in the cloud; expected if tool results come through. |
| Model per message | `message.model`, `message.id` | Expected. |
| Subagent traffic | `progress`/`agent_progress` records, or sidechain entries | Unknown. Locally, current versions write subagents to separate files, which a teleport may not rebuild. |

## Do moved sessions appear under `~/.claude/projects`?

- **Cloud to local.** Documented: the terminal "gets its own copy of the session", and local
  sessions are stored under `~/.claude/projects/<project>/`. Not confirmed by inspection: no
  file on this machine can be identified as teleported (below).
- **Local to cloud.** Documented: from the CLI there is no push. Desktop's **Continue in cloud**
  starts a cloud session "with your conversation carried over as a summary", and may archive
  the local one
  ([Continue in another surface](https://code.claude.com/docs/en/desktop#continue-in-another-surface)).
  So the local JSONL keeps the local part, and the cloud session holds only a summary of it
  plus what follows. A session moved this way is two transcripts, one per environment.
- **Remote Control is not a cloud session.** It runs locally and writes the local JSONL as
  usual; the transcript is also synced to Anthropic while connected
  ([Remote Control](https://code.claude.com/docs/en/remote-control)). These sessions belong
  with local ones.

## What the local machine shows (inspected)

`~/.claude/projects`: 54 project directories, 433 JSONL files in three shapes:
`<project>/<uuid>.jsonl` (118), `<project>/<uuid>/subagents/agent-<id>.jsonl` (226), and
`<project>/agent-<id>.jsonl` (89, an older layout). `cleanupPeriodDays` is set to 999, so the
default 30-day sweep has not removed anything. By modification month, the main-session files
are mostly from Dec 2025 to Feb 2026 and Nov 2026, with only two in Oct 2026.

No file looks cloud-originated or teleported:

- `entrypoint` is `cli` (106 files) or `claude-desktop` (23), nothing else.
- Every `cwd` is under the user's home directory, apart from one file with a temp directory.
  None is a cloud VM path such as `/home/user` or `/root`.
- Every `sessionId` is a UUID; none has the `session_` or `cse_` prefix of a cloud session.
- No entry type or key mentions teleport. The `derived-from` entries (6) record `via` values
  `resume`, `compact` and `launch` only.

Cloud-related markers that do appear, all in local sessions:

- `bridge-session` entries (310, in 5 files) with `bridgeSessionId` (`cse_…`),
  `lastSequenceNum`, `ownerAccountUuid`, `ownerOrganizationUuid`: Remote Control links.
- `attachment` entries of type `remote_session_change` (83), keys `commit`, `pr`, `url`,
  `sendUserFileHint`, sometimes `managedCommit`, `managedPr`.
- `clientPlatform: desktop_app` on 58 user entries.

Entry types seen in main-session files, most common first: `assistant`, `progress`, `user`,
`attachment`, `last-prompt`, `permission-mode`, `mode`, `ai-title`, `system`,
`queue-operation`, `pr-link`, `file-history-snapshot`, `api-request-blob`, `atis-latch`,
`agent-name`, `api-request`, `custom-title`, `relocated`, `file-history-delta`,
`bridge-session`, `data-flow-records`, `artifact-autoreact-ledger`, `frame-link`,
`session-owner`, `cost-state`, `tools-used`, `api-request-shape`,
`artifact-comment-monitor`, `derived-from`, `summary`, `data-flow-incomplete`.

Two things that matter to the local adapter too (they belong to the local-format ticket, noted
here because they came up):

- Subagent traffic is now mostly in separate `subagents/agent-<id>.jsonl` files, which the
  converter does not read. It expects `agent_progress` records in the main file; 4,198 exist
  here, alongside the 226 separate files.
- Newer entries carry permission data the pinned SWE-chat release lacks: `permissionDecision`
  (`decision`, `source`, `reasonType`) and `toolDenialKind` (`user-rejected`,
  `automode-blocked`, `permission-rule`, `automode-unavailable`) on user entries, and
  standalone `permission-mode` entries. Every assistant entry has `message.model` and
  `message.id`.

Claude Desktop's data directory (`~/Library/Application Support/Claude`) caches no cloud
transcripts that could be found. `claude-code-sessions/` holds one small metadata JSON per
session, all named `local_<id>.json` (keys such as `cliSessionId`, `cwd`, `model`,
`permissionMode`, `adoptedFromOtherSurface`, `steeredByRemoteClient`), pointing at CLI
transcripts. `local-agent-mode-sessions/` is Cowork's and does hold JSONL, for Cowork sessions
that run on this machine. IndexedDB and the other browser stores were not opened.

## Not determined

1. Whether a teleported transcript has the pipeline's fields, especially `permissionMode`,
   `toolUseResult`, subagent traffic and original timestamps. Test: teleport one cloud session
   and run the format scan on the new file.
2. Whether the account data export includes Claude Code cloud sessions, and in what format.
3. How many cloud sessions the PI has in the window and whether sessions from Oct 1 are still
   retrievable. This needs the signed-in session list.
4. Whether teleport can be scripted over about 30 sessions without the interactive picker
   getting in the way (`claude --teleport <session-id>` takes an ID, but opens an interactive
   session).
5. Whether the hook route works in an Anthropic-hosted environment.

## What this means for the map

- A cloud adapter, if there is one, reads teleported JSONL through the existing Claude Code
  converter, after a one-session test of item 1. No new format is needed unless that test fails.
- Long cloud sessions will be truncated at their last compaction. Report how many are, by
  counting `isCompactSummary` entries at the head of a teleported file; do not treat them as
  whole sessions.
- Permission-based measures are not comparable between cloud and local: the cloud has no
  manual mode for edits.
- For staged cloud sessions, a committed hook that saves the raw transcript is worth a
  prototype, since it would avoid both teleport and the compaction loss.
