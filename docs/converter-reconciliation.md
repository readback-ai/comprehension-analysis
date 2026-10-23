# Converter reconciliation: full release

The Claude Code converter run over the whole pinned SWE-chat release (revision
`f66cca95b14caaa4177f7ed5eaa424608dadcffa`), reconciled against the parquet proxy and
Transluce's runs, as spec §3 asks. Counts only. Converter version
`comprehension-analysis/claude-code-v1`, run on 2026-10-22; population figures follow the
PI's Oct 23 rule.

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
- **4,862 sessions are in the study population**: a human gave input and the agent answered.
  That includes 809 where the human gave a task and left after the agent's work, whose last
  delivery's M1 response is none.
- The parquet proxy has 3,857 sessions, and 3,839 of them are in the population. Most of the
  difference is the proxy's two-prompt minimum and SWE-chat's agent labels.
- Transluce has 4,845 Claude Code runs, and every one has a converted session here. 4,785 of
  our 4,862 are among them; the 77 missing are almost all Claude Code logs SWE-chat labels as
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

**4,862 sessions are in the study population** (session field `in_population`): at least one
human turn and at least one agent message that isn't `<synthetic>`. PI decision, Oct 23: a
session where the human says "do X" and exits belongs in it. The human presumably used the
work without much review, though the log can't show that; its last delivery's M1 response is
none, and it scores zero for M2, M3 and M4.

- 4,001 have a human turn after the first agent action.
- 809 end without one: the human gave a task and left after the agent acted.
- 52 have no agent action: the agent answered in text only.

60 converted sessions are outside the population: 49 with no human turn at all (47 agent-team
members driven only by other agents, 2 holding Conductor instructions alone) and 11 where the
agent never answered.

Who counts as the human decides the population. Checking the full release turned up two
classification errors, and the PI settled two questions (Oct 22):

- **Conductor prompts are human turns.** Conductor (a Mac app that runs several Claude Code
  agents) writes its `<system_instruction>` block at the start of the human's own message, in
  the same entry. The text after the block is classified on its own: 792 entries in 599
  sessions are human turns. Entries holding the instructions alone stay `system_instruction`.
- **Agent-team messages are not** (PI decision). Claude Code agent teams deliver other agents'
  messages as user entries wrapped in `<teammate-message>`: 964 entries in 100 sessions have
  their own kind, `teammate_message`.
- **Plan approvals are human turns** (PI decision). When the human approves a plan, Claude
  Code sends it as `Implement the following plan:`, usually to start a new session. The text
  is generated, but approving is the human's turn: 882 entries in 878 sessions.

## Against the parquet proxy

The proxy is sessions labelled Claude Code with a `prompt_count` of 2 or more: 3,857
sessions, 3,839 of them in the population.

**18 are in the proxy only:**

- 4 have no Claude Code log (two stripped exports, the file holding only a PR link, and the
  session without a transcript).
- 12 have no human turn (agent-team members or Conductor instructions alone); `prompt_count`
  appears to count their injected messages as prompts.
- 2 have no agent answer.

**1,023 are in the population only:**

- 76 carry another agent label (49 "unknown", 24 "Agent", 3 "Gemini CLI").
- 947 are labelled Claude Code with a `prompt_count` of 0 (81) or 1 (866). 635 of them are
  single tasks the human left after the agent's answer (595 after agent actions, 40 after a
  text answer), which the proxy's two-prompt minimum leaves out by design. The other 312 have
  typed turns after the first agent action that `prompt_count` misses: it appears not to count
  slash commands and to undercount prompts in some sessions; the release doesn't document how
  it is computed.

## Against Transluce's runs

Transluce has 4,845 Claude Code runs (and 213 Codex runs). They are exactly the sessions
SWE-chat labels Claude Code except 7: six with no usable Claude Code log (above) and one
long session in the population whose log has a damaged line. Every one of the 4,845 has a
converted session here.

- 4,785 of our 4,862 sessions in the population have a Transluce run.
- 77 have none: 76 carry another agent label (49 "unknown", 24 "Agent", 3 "Gemini CLI") and
  one is the session above.
- 60 Transluce runs are outside the population: the 49 sessions with no human turn and the 11
  where the agent never answered. They stay converted and in Docent for the replication.

## Rendered size (the 800k-token frame cut)

72 sessions in the population render to more than 800,000 tokens, 44 of them over 1M; the
median is 55,635. Sizes are of the Docent run as rendered for a judge (metadata hidden), in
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
