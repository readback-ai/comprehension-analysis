# Converter reconciliation: full release

The Claude Code converter run over the whole pinned SWE-chat release (revision
`f66cca95b14caaa4177f7ed5eaa424608dadcffa`), reconciled against the parquet proxy and
Transluce's runs, as spec §3 asks. Counts only. Converter version
`comprehension-analysis/claude-code-v1`, run on 2026-10-22.

Reproduce with:

```sh
uv run convert-sessions --all
uv run reconcile-converter
```

The second command prints the raw report, which is also written to
`$CA_DATA_DIR/intermediate/reconciliation.md`. This note gives its numbers and explains the
differences.

## Summary

- The release has 5,851 sessions. 4,922 have a Claude Code log, and all 4,922 convert.
- **4,001 sessions qualify** (a human turn after the first agent action) and form the study
  population.
- The parquet proxy has 3,857 sessions, and 3,631 of them are in both. They differ mostly
  because the proxy relies on SWE-chat's labels and `prompt_count`, while the converter reads
  the log itself.
- Transluce has 4,845 Claude Code runs, and every one has a converted session here. 3,942 of
  our 4,001 are among them; the 59 missing are almost all Claude Code logs SWE-chat labels as
  another agent.
- 72 qualifying sessions render to more than 800,000 tokens.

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

All 4,922 Claude Code logs convert. The first full run failed on 23 of them, all fixed:

- **Damaged lines.** 16 logs had a line holding two records (the newline between them is
  missing) or NUL bytes before a record; the converter now splits or skips the padding and
  reads them (17 lines). 3 logs had lines cut off, garbled or partly overwritten with NUL
  bytes (8 lines); those records are left out, never patched, and the rest of each log
  converts. Both counts are session fields (`repaired_lines`, `unreadable_lines`).
- **No response.** 4 sessions have a prompt and no response; they convert and don't qualify.

Sessions that don't qualify are still converted, written to the intermediate files and
uploaded to Docent. They are outside the oversight metrics only, and remain valid for work
that doesn't need a human turn after the agent acts, such as the Transluce replication.

## Study population

**4,001 sessions qualify.** Anchoring on the first agent message instead of the first agent
action gives 4,030: 29 more, none fewer.

Who counts as the human decides the population. Checking the first full run turned up two
classification errors, and the PI settled two questions (Oct 22):

- **Conductor prompts are human turns.** Conductor (a Mac app that runs several Claude Code
  agents) writes its `<system_instruction>` block at the start of the human's own message, in
  the same entry. The text after the block is classified on its own: 792 entries in 599
  sessions are human turns, and 5 sessions qualify only because of them. Entries holding the
  instructions alone stay `system_instruction`.
- **Agent-team messages are not.** Claude Code agent teams deliver other agents' messages as
  user entries wrapped in `<teammate-message>`. 964 entries in 100 sessions have their own
  kind, `teammate_message`, and are not human turns (PI decision); 32 sessions would qualify
  if they were.
- **Plan approvals are human turns** (PI decision). When the human approves a plan, Claude
  Code sends it as `Implement the following plan:`, usually to start a new session. The text
  is generated, but approving is the human's turn. 882 entries in 878 sessions; 859 sessions
  open with one, and 3 sessions qualify only because of one.

49 converted sessions have no human turn at all: 47 are agent-team members driven only by
other agents, and 2 hold Conductor instructions alone.

## Against the parquet proxy

The proxy is sessions labelled Claude Code with a `prompt_count` of 2 or more: 3,857
sessions, 3,631 of them in both.

**226 are in the proxy only:**

- 4 have no Claude Code log (two stripped exports, the file holding only a PR link, and the
  session without a transcript).
- 14 have no agent action: the agent answered in text only.
- 208 have no human turn after the first agent action. 73 of them have two or more human
  turns, all before the agent first acts; 12 have none. After the first action, these
  sessions hold only text the human didn't type: skill bodies (92 sessions), task
  notifications (21), interrupt notices (20), other injected text (16), teammate messages
  (13), compaction summaries (7), or no user entry at all (72). `prompt_count` appears to
  count some of this.

**370 are in ours only:**

- 58 carry another agent label (38 "unknown", 18 "Agent", 2 "Gemini CLI").
- 312 are labelled Claude Code with a `prompt_count` of 0 (33) or 1 (279), yet have typed
  turns after the first agent action: plain prompts in 182, slash commands only in 74, both
  in 46, and `!` commands or queued prompts in the rest. `prompt_count` appears not to count slash commands and
  to undercount prompts in some sessions; the release doesn't document how it is computed.

## Against Transluce's runs

Transluce has 4,845 Claude Code runs (and 213 Codex runs). They are exactly the sessions
SWE-chat labels Claude Code except 7: six with no usable Claude Code log (above) and one
long qualifying session whose log has a damaged line. Every one of the 4,845 has a converted
session here.

- 3,942 of our 4,001 qualifying sessions have a Transluce run.
- 59 qualifying sessions have none: 58 carry another agent label (38 "unknown", 18 "Agent",
  2 "Gemini CLI") and one is the session above.
- 903 Transluce runs are converted sessions that don't qualify: 63 have no agent action and
  840 no human turn after it. Across the 903, 49 have no human turn at all, 647 have one
  (usually the opening prompt) and 207 have two or more. Transluce's selection didn't require
  a human turn after the agent acts, and these sessions stay available for the replication.

## Rendered size (the 800k-token frame cut)

72 qualifying sessions render to more than 800,000 tokens, 44 of them over 1M; the median is
67,391. Sizes are of the Docent run as rendered for a judge (metadata hidden), in `o200k_base`
tokens; a judge's own tokenizer may count somewhat differently.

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
