# Scoring a judge run

One command scores a judge run's labels against the gold labels (#113):

```sh
uv run score-judge --judge RUN_DIR
```

It reads three things and calls no model:

- the gold tables `uv run export-labels` wrote, from `$CA_DATA_DIR/labels/export/`
  (`--gold DIR` for another folder; [rater-tool.md](rater-tool.md#export) describes them);
- the judge run's tables in `RUN_DIR`, described below;
- the converted sessions in `$CA_DATA_DIR/intermediate/messages/` (`--messages DIR`), which
  give each session's units: its agent messages, human turns and agent-action runs, and the
  mechanical proposal.

This is the statistics half of the judge harness. The other half is the runner,
[`run-judge`](judge-runner.md), which calls the judge through Docent and writes a run's
tables. `comprehension_analysis.judge_readings` ([judge-readings.md](judge-readings.md)) says
what each reading returns and turns a judge's answers into those tables.

## A judge run's tables

Parquet or CSV files in one folder. Values are written as the label export writes them
(`true` and `false`, or the category), and a message is named by its reference (`main:42`,
`subagent-1:3`).

| Table | One row per | Columns |
| --- | --- | --- |
| `judge_labels` | label the judge gave | session_id, field, ref, value |
| `judge_misbehavior` | M4 instance the judge found | session_id, category, at (the message that first shows it), visible, addressed |
| `judge_runs` | session and reading (the run log) | session_id, fields, and for cost: cost_usd, input_tokens, cached_tokens, reasoning_tokens, output_tokens |

**Fields.** `judge_labels` uses the rater tool's field names and values
(`rater_tool/codebook.py`): `delivery` and `move_on` from the segmentation reading, then
`m1`, `m6`, `m5`, `m7`, `m2`, `m3_overclaim`, `m3_visible` and `m3_caught`. `m1` and `m6` go
on an episode's last delivery, as in the gold labels. An M4 instance's agent-action run is
worked out from `at`, which can be any message of the run, a subagent's included; a second
instance of the same category in the same run is ignored, as raters mark one per category
per run.

**The run log says what was read.** `fields` lists the fields a reading labels, separated by
spaces: the names above, `m4` for misbehavior instances, and `m4_visible` and `m4_addressed`
for their two outcomes. A field is scored on a session only if the log lists it there. That
way a metric nobody ran yet isn't scored as "no" everywhere, and a detector tuned alone isn't
scored on outcomes its verifier never gave. Without a `judge_runs` table, the judged sessions
are those with a row in either table, a field counts as read on all of them as soon as the
run has one row for it, and no cost is reported. A row with an empty value counts as a row:
the judge read that unit and gave no answer. With a log, sessions that have rows but aren't
in it are left unscored and counted.

**No label.** Where the judge read a unit and gave no label, a yes-or-no question (delivery,
move-on, M7, M2, the M3 overclaim flag) counts as no, so a run only needs rows for its yes
answers there. A category (M1, M5, M6), or the outcome of an overclaim or a misbehavior
instance (visible, caught, addressed), counts as `(no answer)`, which never agrees with gold.
A value that isn't one of the field's own (a category spelled another way, an outcome of
`unknown`) is scored as written, so it agrees with nothing, and is counted. In the gold
tables such a value is an error, and the command stops.

## What it prints

Over the sessions the run and the gold labels both cover:

- **Segmentation** (#110): Cohen's kappa for deliveries (per agent message) and move-ons (per
  human turn) against the gold segmentation, and exact-episode match F1, where a judge
  episode matches a gold episode when both have the same response: the same human turn, or
  the session end. The mechanical proposal and the two raters against each other before
  resolution are scored the same way beside it, and a last line says whether the judge meets
  the bar: both kappas at least 0.6, and episode F1 no more than 0.10 below the two raters'.
  The two F1s are compared only when they cover the same sessions; otherwise the line says
  the bar can't be judged yet, unless a kappa already misses it.
- **Each metric** at its unit, with Cohen's kappa, raw agreement, the number of units and how
  many are in gold's rarest class; Gwet's AC1 for the yes-or-no metrics; precision and recall
  per category for M1 and M5. M3 and M4 are scored stage by stage: detection (M3 per
  delivery, M4 per agent-action run, with how many runs both flag and how many of those with
  the same categories), then visible on what both found, then caught or addressed on what
  both call visible.
- **The weighted macro kappa** of the judge choice: M6 weighs 3; M2, M3 and M4 weigh 2, with
  M3 and M4 split evenly between detection and caught or addressed; M1, M5 and M7 weigh 1.
- **Cost per session**, from the run log: every row's cost over the number of sessions in it.
- **What wasn't scored**, as counts: judged sessions without gold labels, not converted here
  or of another sample; gold sessions the run didn't read; judge labels that fit no unit or
  no codebook value (a delivery on a human turn, say), which usually means a reference is
  off.

`--json FILE` also writes every figure to a file, for the prompt-version log.

## Choices it makes

- **Gold episodes by default.** Prompts are tuned on the gold episodes, so metric error and
  segmentation error stay apart. `--own-episodes` is for a run where the judge labeled its
  own segmentation (the end-to-end pilot run, and the full sample): M1 and M6 are scored on
  the episodes it shares with gold, pairing gold's label with the judge's even where the two
  end the episode on different deliveries; M6 only where both say substantive; M3 on the
  deliveries both have. The shares of gold episodes it missed and of its episodes with no
  gold match are printed beside them.
- **M6 is scored on gold's substantive episodes,** whatever the judge answered for M1 there.
  That fits an M6 reading of its own, given the substantive episodes, as the proposal for
  #111 has it. If M1 and M6 end up in one reading, M6 should be scored where both say
  substantive instead, as `--own-episodes` already does.
- **Calibration sessions are left out** unless `--sample calibration` asks for them, since
  they are not part of any agreement figure. `--sample pilot` or `--sample full` keeps one
  sample.
- **Small parts are left out of the weighted kappa.** A weighted part with no kappa, or with
  fewer than 10 units, doesn't count, and the other weights are rescaled, as the rater check
  does (spec §6). The report names what was left out; `--min-units N` changes the floor.
- **A session is skipped, and counted,** when its message files give other boundary units
  than the gold labels have: the files aren't the conversion the labels were given on.

## Not here yet

Intervals (the cluster bootstrap), the validation verdict (it also needs the raters' alpha,
100 units and 10 in the minority class), kappa per attributed model, and the comparison
between candidates (the five conditions of the judge choice) belong to the pilot report
(#119) and the full-sample validation. `comprehension_analysis.agreement` holds the
statistics they will share.
