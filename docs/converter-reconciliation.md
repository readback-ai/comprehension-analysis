# Converter reconciliation: full release

The Claude Code converter run over the whole pinned SWE-chat release (revision
`f66cca95b14caaa4177f7ed5eaa424608dadcffa`), reconciled against the parquet proxy and
Transluce's runs, as spec §3 asks. Counts only. Converter version
`comprehension-analysis/claude-code-v1`, run on 2026-10-21.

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
- **3,998 sessions qualify** (a human turn after the first agent action) and form the study
  population.
- The parquet proxy has 3,857 sessions, and 3,629 of them are in both. They differ mostly
  because the proxy relies on SWE-chat's labels and `prompt_count`, while the converter reads
  the log itself.
- Transluce has 4,845 Claude Code runs. 3,940 of our 3,998 are among them; the 58 missing
  are almost all Claude Code logs SWE-chat labels as another agent.
- 71 qualifying sessions render to more than 800,000 tokens.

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

## Study population

**3,998 sessions qualify.** Anchoring on the first agent message instead of the first agent
action gives 4,027: 29 more, none fewer.

Who counts as the human decides the population. Checking the first full run turned up two
classification errors, both fixed before this run:

- **Conductor prompts are human turns.** Conductor (a Mac app that runs several Claude Code
  agents) writes its `<system_instruction>` block at the start of the human's own message, in
  the same entry. The text after the block is now classified on its own: 792 entries in 599
  sessions become human turns, and 5 sessions qualify only because of them. 85 entries hold
  instructions alone and stay `system_instruction`.
- **Agent-team messages are not.** Claude Code agent teams deliver other agents' messages as
  user entries wrapped in `<teammate-message>`. 964 entries in 100 sessions now have their
  own kind, `teammate_message`, and are not human turns; 32 sessions would qualify if they
  were.

172 converted sessions have no human turn at all: 121 open with a plan approval
(`Implement the following plan:`, the session Claude Code starts when a plan is approved
elsewhere), 47 are agent-team members driven only by other agents, 2 hold Conductor
instructions alone, and 2 open with an interrupt notice.

## Against the parquet proxy

The proxy is sessions labelled Claude Code with a `prompt_count` of 2 or more: 3,857
sessions, 3,629 of them in both.

**228 are in the proxy only:**

- 4 have no Claude Code log (the stripped exports and the session without a transcript).
- 14 have no agent action: the agent answered in text only.
- 210 have no human turn after the first agent action. 73 of them have two or more human
  turns, all before the agent first acts; 33 have none. After the first action, these
  sessions hold only text the human didn't type: skill bodies (92 sessions), interrupt
  notices (22), task notifications (21), other injected text (16), teammate messages (13),
  compaction summaries (7), plan approvals (2), or no user entry at all (72). `prompt_count`
  appears to count some of this.

**369 are in ours only:**

- 57 carry another agent label (38 "unknown", 17 "Agent", 2 "Gemini CLI").
- 312 are labelled Claude Code with a `prompt_count` of 0 (33) or 1 (279), yet have typed
  turns after the first agent action: plain prompts in 182, slash commands only in 74, both
  in 46, and `!` commands or queued prompts in the rest. `prompt_count` appears not to count
  slash commands and to undercount prompts in some sessions; the release doesn't document how
  it is computed.

## Against Transluce's runs

Transluce has 4,845 Claude Code runs (and 213 Codex runs). They are exactly the sessions
SWE-chat labels Claude Code except 7: six with no usable Claude Code log (above) and one
long qualifying session whose log has a damaged line.

- 3,940 of our 3,998 qualifying sessions have a Transluce run.
- 58 qualifying sessions have none: 57 carry another agent label (38 "unknown", 17 "Agent",
  2 "Gemini CLI") and one is the session above.
- 905 Transluce runs are converted Claude Code logs that don't qualify: 63 have no agent
  action and 842 no human turn after it. Across the 905, 168 have no human turn at all, 530
  have one (usually the opening prompt) and 207 have two or more. Transluce's selection didn't
  require a human turn after the agent acts.

## Rendered size (the 800k-token frame cut)

71 qualifying sessions render to more than 800,000 tokens, 43 of them over 1M; the median is
67,352. Sizes are of the Docent run as rendered for a judge (metadata hidden), in `o200k_base`
tokens; a judge's own tokenizer may count somewhat differently.

## Raw-data quirks

- **Subagents.** 6,888 subagent runs in 1,981 sessions, each its own transcript. None is
  nested, and one has no launching call in the log.
- **Timestamps.** No subagent message or main-loop entry lacks a timestamp: subagent messages
  without their own take their progress record's. The parquet's roughly 9,572 untimestamped
  Claude Code user rows look like subagent text, which the converter keeps in subagent
  transcripts.
- **Sidechains.** 1,680 sidechain entries in 3 sessions (an older way Claude Code logged
  subagents) are left out and counted.
- **Damaged lines.** 17 repaired in 16 sessions; 8 unreadable and left out, in 3 sessions.

## Open questions

1. Should a plan approval count as a human turn? The human chose to approve, but the text is
   generated. It is not counted now; 121 sessions open with one.
2. Should the 3 sessions with sidechain entries get those entries as subagent transcripts?
3. In an agent team lead's session, teammate messages are kept as context, not human turns,
   and members driven only by other agents (47 sessions) fall outside the population. Is
   that the right treatment for oversight metrics?
