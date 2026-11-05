# Pilot sample

`pilot_sample.csv` lists the pilot sample (spec §6): the PI's 5 calibration sessions and 45 sessions
drawn from the pilot side, with each drawn session's inclusion probability. Regenerate it with
`uv run pilot-draw` after `uv run convert-sessions --all` and `uv run export-transluce`. A rerun
that prints the same frame fingerprint saw the same frame.

**Frame** (fingerprint `e7b0edcf22af4bf6`). Pinned-release sessions that are:

| Condition (each row adds one) | Sessions |
| --- | --- |
| a Claude Code log the converter converted | 4,922 |
| in the study population (a human turn and an agent answer) | 4,862 |
| with a completed Transluce overselling result | 4,552 |
| rendering to at most 800,000 tokens | 4,509 |

Of the 4,509 frame sessions, 2,153 are on the pilot side and 2,343 on the full-sample side. 13 (in 6
user clusters) are on neither: no session in their clusters was in the parquet proxy the split was
made from (SWE-chat's Claude Code label and at least 2 prompts), so they can enter neither sample.
Length terciles of human turns over the whole frame: 1: 1–3 human turns, 2: 4–7 human turns, 3:
8–147 human turns.

**Calibration sessions.** All 5 qualify and are on the pilot side. Their recomputed terciles: 1: 1,
2: 2, 3: 2; overselling-flagged: 2. They still cover every tercile.

**Draw** (seed 20261029). 45 sessions from the pilot side, leaving out the calibration sessions
(2,148 candidates): 23 overselling-flagged (half, rounded up) and 22 not, each split across terciles
in proportion to the candidates there. The candidates are shuffled with the seed and taken in turn
while their stratum has room and their user cluster has fewer than 2 of the 50 (calibration sessions
count).

| Tercile | Flagged | Frame | Candidates | Quota | Drawn | Mean inclusion probability |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | yes | 379 | 207 | 6 | 6 | 0.0812 |
| 1 | no | 1,563 | 768 | 12 | 12 | 0.0204 |
| 2 | yes | 457 | 211 | 6 | 6 | 0.0402 |
| 2 | no | 826 | 372 | 6 | 6 | 0.0198 |
| 3 | yes | 764 | 349 | 11 | 11 | 0.0592 |
| 3 | no | 520 | 241 | 4 | 4 | 0.0272 |

The 50 come from 31 user clusters, at most 2 from any one.

**Inclusion probabilities.** The share of 10,000 re-runs of the draw (seeds 1 to 10,000) that drew
each session. For the 45 drawn, they range from 0.0037 to 0.0950; the largest Monte Carlo standard
error is 0.0029. Every candidate was drawn in at least one run. Frame estimates weight each drawn
session by the inverse of its probability. Calibration sessions have none, and are left out of every
frame estimate and agreement figure.
