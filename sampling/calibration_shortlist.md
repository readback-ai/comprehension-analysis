# Calibration shortlist

`calibration_shortlist.csv` lists 25 candidates for the 5 calibration sessions (spec §6).
Regenerate it with `uv run calibration-shortlist --sessions <sessions.parquet> --transcripts
<transcripts folder>`, both from the pinned release, after `uv run export-transluce` (seed
20261064; coverage was met on draw 1).

**Provisional frame.** Qualifying Claude Code sessions (SWE-chat's label and at least 2
prompts) with a completed Transluce overselling result under 800,000 input tokens:
3,584 sessions, 1,718 of them on the pilot side of the cluster split.
Length terciles of `prompt_count` over the whole frame: 1: 2–4 prompts, 2: 5–9 prompts, 3: 10–520 prompts.

**Draw.** 25 pilot-side sessions at random, at most 2 per user
cluster, redrawn until it covers at least 2 overselling-flagged sessions, a
permission rejection, a subagent call and every tercile.

| Candidates with | Count |
| --- | --- |
| oversold (at least 2) | 7 |
| severe | 0 |
| permission rejection | 8 |
| subagent call | 13 |
| tercile 1 | 16 |
| tercile 2 | 3 |
| tercile 3 | 6 |

**Before the pilot draw.** The PI's 5 are re-checked against the converter's qualifying rule
(a human turn after the first agent action, Claude Code by transcript format). Any that fail
are replaced from this shortlist.
