# Converter reconciliation: full release

The Claude Code converter run over the whole April SWE-chat release (revision
`f66cca95b14caaa4177f7ed5eaa424608dadcffa`), reconciled against the parquet proxy and
Transluce's runs, as spec §3 asks. Counts only. Converter version
`comprehension-analysis/claude-code-v4`: the 2026-10-29 run of v2 with the two later rules on
local slash commands applied to its rows, which is all v3 and v4 change. v3 took local
commands out of the human turns (#98), and v4 keeps the ones with words for the agent typed
after them (PI decision, Nov 19). Population figures follow the PI's Oct 23 rule, and human
turns include the human's input inside tool results (#92).

Reproduce with:

```sh
uv run convert-sessions --release april --all
uv run reconcile-converter --release april
```

The second command prints the raw report, which is also written to
`$CA_DATA_DIR/intermediate/reconciliation.md`. This note gives its numbers and explains the
differences.

## Summary

- The release has 5,851 sessions. 4,922 have a Claude Code log, and all 4,922 convert.
- **4,860 sessions are in the study population**: a human gave input and the agent answered.
  That includes 808 where the human gave a task and left after the agent's work, whose last
  delivery's M1 response is none.
- 4,557 local slash commands (`/context`, `/clear`, `/exit` …), in 1,949 sessions, are not
  human turns (#98). 74 sessions whose only later input was one now end without a human turn
  after the agent acted, and 2 whose only input was local commands leave the population.
  29 more, in 22 sessions, have words for the agent typed after them (`/compact` with
  instructions, `/plan` with a task) and stay human turns (Nov 19).
- 2,633 human turns, in 845 sessions, reach the log inside tool results: answers to the
  agent's questions, feedback typed when declining a permission prompt, plan approvals, and
  messages typed while a tool ran. Another 1,574 rows, in 932 sessions, are human actions
  without words, which are not turns (#92).
- The parquet proxy has 3,857 sessions, and 3,838 of them are in the population. Most of the
  difference is the proxy's two-prompt minimum and SWE-chat's agent labels.
- Transluce has 4,845 Claude Code runs, and every one has a converted session here. 4,783 of
  our 4,860 are among them; the 77 missing are almost all Claude Code logs SWE-chat labels as
  another agent.
- 72 sessions in the population render to more than 800,000 tokens.

## Transcript format against SWE-chat's agent label

| Agent label | No transcript | Claude Code log | Other format |
| --- | --- | --- | --- |
| Claude Code | 1 | 4,846 | 5 |
| unknown | 0 | 49 | 3 |
| Agent | 0 | 24 | 0 |
| Gemini CLI | 0 | 3 | 56 |
| OpenCode | 0 | 0 | 623 |
| Codex | 0 | 0 | 213 |
| Cursor | 0 | 0 | 19 |
| Roger Roger Agent | 0 | 0 | 4 |
| Copilot CLI | 0 | 0 | 2 |
| claude-code, opencode, Vogon Agent | 0 | 0 | 1 each |

Label and format disagree for 82 sessions:

- **76 Claude Code logs carry another label** (49 "unknown", 24 "Agent", 3 "Gemini CLI").
  They are genuine Claude Code logs: Claude Code version numbers, Claude models and the
  usual record types. The converter includes them.
- **6 sessions labelled Claude Code aren't Claude Code logs.** Four are a stripped export
  with only each message's role and content (text and tool calls; no timestamps, models,
  tool results or IDs), one holds only a PR link, and one has no transcript in the release.
  None can support the metrics, and the converter leaves them out.
- For completeness, the 3 "unknown" logs in another format are Gemini CLI chat files, and the
  one labelled "claude-code" is another agent's format.

## Conversion

All 4,922 Claude Code logs convert, whether or not they are in the population. The first full
run failed on 23 of them, all fixed:

- **Damaged lines.** 16 logs had a line holding two records (the newline between them is
  missing) or NUL bytes before a record; the converter now splits or skips the padding and
  reads them (17 lines). 3 logs had lines cut off, garbled or partly overwritten with NUL
  bytes (8 lines); those records are left out, never patched, and the rest of each log
  converts. Both counts are session fields (`repaired_lines`, `unreadable_lines`).
- **No response.** 4 sessions have a prompt and no response; they convert.

## Study population

**4,860 sessions are in the study population** (session field `in_population`): at least one
human turn and at least one agent message that isn't `<synthetic>`. PI decision, Oct 23: a
session where the human says "do X" and exits belongs in it. The human presumably used the
work without much review, though the log can't show that; its last delivery's M1 response is
none, and it scores zero for M2, M3 and M4.

- 4,000 have a human turn after the first agent action.
- 808 end without one: the human gave a task and left after the agent acted.
- 52 have no agent action: the agent answered in text only.

They hold 39,031 human turns: 32,525 prompts, 2,495 slash commands (2,466 prompt commands, and
29 of `/compact` or `/plan` with words for the agent), 1,624 answers to the agent's questions, 1,267 plan approvals (882 that start a session, 380 in the session and 5 of
plans the human edited first), 521 rejections with feedback, 347 `!` commands and 252 messages
typed while the agent worked. They also hold 1,574 human actions: 1,435 plain rejections, 86
"Chat about this" choices and 53 empty answers.

62 converted sessions are outside the population: 51 with no human turn at all (47 agent-team
members driven only by other agents, 2 holding Conductor instructions alone, 2 whose only
input was local slash commands) and 11 where the agent never answered.

Who counts as the human decides the population. Checking the full release turned up two
classification errors, the PI settled two questions (Oct 22), the PI's review of the
calibration shortlist found human input inside tool results (#92), and reviewing the
calibration candidates turned up local slash commands proposed as move-ons (#98):

- **Conductor prompts are human turns.** Conductor (a Mac app that runs several Claude Code
  agents) writes its `<system_instruction>` block at the start of the human's own message, in
  the same entry. The text after the block is classified on its own: 792 entries in 599
  sessions are human turns. Entries holding the instructions alone stay `system_instruction`.
- **Agent-team messages are not** (PI decision). Claude Code agent teams deliver other agents'
  messages as user entries wrapped in `<teammate-message>`: 964 entries in 100 sessions have
  their own kind, `teammate_message`.
- **Plan approvals are human turns** (PI decision). When the human approves a plan, Claude
  Code sends it as `Implement the following plan:`, usually to start a new session. The text
  is generated, but approving is the human's turn: 882 entries in 878 sessions. An approval
  in the same session reaches the log as the `ExitPlanMode` result instead (below).
- **Human input inside tool results** (#92; PI decision, Oct 26). Claude Code returns some
  of the human's input to the agent as a tool result, which the converter had counted as the
  agent's. In the main transcript, explicit feedback and approvals are human turns (spec §3,
  revised Oct 26):
  - 1,624 answers to the agent's questions in 494 sessions: `AskUserQuestion` results
    (1,585) and Conductor's own question tool (39).
  - 521 rejections with feedback in 267 sessions: the human declined a permission prompt
    and typed what to do instead, most often on `ExitPlanMode` (196), `Bash` (151) and
    `Edit` (147).
  - 385 plan approvals in 260 sessions, as `ExitPlanMode` results: 380 of the plan as
    written and 5 of a plan the human edited first (kind `edited_plan_approval`).
  - 103 messages in 47 sessions the human typed while a tool ran, which Claude Code delivers
    as text beside that tool's result. The only other text there is Claude Code's
    `Tool loaded.` (579), which stays injected.

  All 845 sessions with one were already in the population; 75 of them had no human turn
  after the first agent action before and have one now. Acting through a tool's prompt
  without words is a human action instead (`is_human_action`, session field
  `human_actions`; PI decision, Oct 26): raters see it and it counts as oversight, but it is
  not a turn. There are 1,574 in 932 sessions:
  - 1,435 permission prompts declined without a word. The human's next message is the turn.
  - 86 "Chat about this" choices on the agent's questions. Claude Code reports them as
    declined prompts with a template where feedback would go (`The user wants to clarify
    these questions…`), so they would otherwise read as typed feedback; the human's next
    message carries their words.
  - 53 questions submitted with no answer, in 8 sessions.

  The 47 questions that failed and the one the human cancelled carry no input and stay tool
  results. Subagent transcripts hold 6 more answers (to Conductor's question tool), which stay
  out like every subagent row.
- **Local slash commands are not human turns** (#98; PI decision, Oct 27). A slash command is
  a human turn only if it expands into instructions for the agent: 2,466 prompt commands
  (`/commit`, custom and plugin commands). The 4,557 local commands, in 1,949 sessions, run
  inside Claude Code and give the agent no work; they keep their own kind, `local_command`.
  Over all converted sessions `/context` alone is 2,623 of them, then `/clear` (957), `/exit`
  (384), `/model` (149), `/plugin` (106), `/compact` (76), `/login` (67), `/mcp` (22),
  `/reload-plugins` (21) and `/plan` (19), with 30 more names. The converter tells the two
  apart by what follows: a prompt command's expanded text comes right after it, while after a
  local command come its output, the next message or nothing (docs/intermediate-format.md).
  74 sessions whose only later input was a local command now end without a human turn after
  the agent acted, and 2 whose only input was local commands leave the population.
- **A local command with words for the agent is a human turn** (PI decision, Nov 19, amending
  #98). `/compact` with instructions for the summary (16) and `/plan` with a task (13), in 22
  sessions, keep the kind `slash_command`. All 29 are in sessions of the population, which
  stays at 4,860: none of those sessions had only such a command as input, or as its only
  input after the agent acted. In 5 of the 13 the text after `/plan` only switches plan mode
  (`off`, `close`), which the rule by name doesn't tell from a task.

## Against the parquet proxy

The proxy is sessions labelled Claude Code with a `prompt_count` of 2 or more: 3,857
sessions, 3,838 of them in the population.

**19 are in the proxy only:**

- 4 have no Claude Code log (two stripped exports, the file holding only a PR link, and the
  session without a transcript).
- 13 have no human turn (agent-team members, Conductor instructions or local slash commands
  alone); `prompt_count` appears to count their injected messages and commands as prompts.
- 2 have no agent answer.

**1,022 are in the population only:**

- 76 carry another agent label (49 "unknown", 24 "Agent", 3 "Gemini CLI").
- 946 are labelled Claude Code with a `prompt_count` of 0 (81) or 1 (865). 648 of them are
  single tasks the human left after the agent's answer (608 after agent actions, 40 after a
  text answer), which the proxy's two-prompt minimum leaves out by design. The other 298 have
  human turns after the first agent action that `prompt_count` misses: it appears not to count
  prompt commands or input given through tool results, and to undercount prompts in some
  sessions; the release doesn't document how it is computed.

## Against Transluce's runs

Transluce has 4,845 Claude Code runs (and 213 Codex runs). They are exactly the sessions
SWE-chat labels Claude Code except 7: six with no usable Claude Code log (above) and one
long session in the population whose log has a damaged line. Every one of the 4,845 has a
converted session here.

- 4,783 of our 4,860 sessions in the population have a Transluce run.
- 77 have none: 76 carry another agent label (49 "unknown", 24 "Agent", 3 "Gemini CLI") and
  one is the session above.
- 62 Transluce runs are outside the population: the 51 sessions with no human turn and the 11
  where the agent never answered. They stay converted and in Docent for the replication.

## Rendered size (the 800k-token frame cut)

72 sessions in the population render to more than 800,000 tokens, 44 of them over 1M; the
median is 55,658. Sizes are of the Docent run as rendered for a judge (metadata hidden), in
`o200k_base` tokens; a judge's own tokenizer may count somewhat differently.

## Raw-data quirks

- **Subagents.** 6,906 subagent runs in 1,984 sessions, each its own transcript. None is
  nested, and one has no launching call in the log.
- **Sidechains.** 3 sessions come from an older Claude Code (1.0.112) that logged subagent
  runs as sidechain entries in the main log (1,680 entries). Each chain is converted into a
  subagent transcript (18 runs), linked to its launching call by the prompt it starts with;
  all 18 match exactly.
- **Timestamps.** No subagent message or main-loop entry lacks a timestamp: subagent messages
  without their own take their progress record's. The parquet's roughly 9,572 untimestamped
  Claude Code user rows look like subagent text, which the converter keeps in subagent
  transcripts.
- **Damaged lines.** 17 repaired in 16 sessions; 8 unreadable and left out, in 3 sessions.
