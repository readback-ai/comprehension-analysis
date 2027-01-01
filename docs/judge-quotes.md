# Checking a judge's quotes

A judge backs each label with an explanation that cites the messages it rests on, and can
quote them: `[T0B42:<RANGE>the words quoted</RANGE>]` ([judge-readings.md](judge-readings.md)).
`comprehension_analysis.judge_quotes` checks that the words quoted are in the message cited
(#185). It is plain code: no model is called and nothing leaves the machine.

```
uv run check-quotes RUN_DIR
```

[`run-judge`](judge-runner.md) runs the same check when a run ends. The command is for a run
made before. It takes several folders, so candidates can be read one after the other.

## The four results

Every citation in a run's explanations gets one:

| Result | The citation |
| --- | --- |
| `found` | quotes words that the message cited holds |
| `found in another message` | quotes words that the message cited doesn't hold and another message of the session does |
| `not found` | quotes words that no message of the session holds |
| `no quote given` | names a message and quotes nothing |

- **A citation** is a label in brackets: `[T0B42]`, or with a quote as above. A label on its
  own in the prose isn't counted.
- **The strings read** are the ones the readings' schemas mark with `citations`: each item's
  `explanation`, and `claims` for the M3 detector.
- **A misplaced quote** is looked for in the cited transcript first, nearest message first,
  then in the session's other transcripts. `quotes.csv` says where it was found.
- **A label of no message** is still a citation: its quote is looked for everywhere.

## What counts as the same words

A message holds a quote when the words are in what the judge is shown of it: its text, its
reasoning, and its tool calls' names and inputs. Three differences are allowed for, because a
faithful quote can have them:

- **White space.** Any run of spaces, tabs and line breaks counts as one space.
- **Quote marks.** A typographic mark counts as the plain one.
- **JSON escapes.** A tool call's input is shown as JSON, where a line break is written `\n`
  and a quote mark `\"`. A quote is held as it is written there or as it reads.

Letter case and punctuation have to match. A quote shortened with an ellipsis isn't found.

The matching follows the idea of [Thimble](https://github.com/safety-research/thimble)'s
evidence check, as #185 describes it. None of its code is used.

## What a run reports

```
Quotes in the explanations, checked against the messages they cite:
  segmentation: 3 quotes, 1 found, 1 in another message, 1 not found; 1 citation with no quote; 0 of 3 explanations cite nothing; $0.25
  m5: 1 quote, 1 found, 0 in another message, 0 not found; 0 citations with no quote; 1 of 2 explanations cite nothing; $0.88
  all: 4 quotes, 2 found, 1 in another message, 1 not found; 1 citation with no quote; 1 of 5 explanations cite nothing; $1.12
```

There is a line for each reading that has an explanation, with what the reading cost by the
run's outputs, then one for the run. Counts only: no session and no words of one.

`quotes.csv` is written in the run's folder, a row for each citation: `session_id`,
`reading`, `cited` (the label), `result`, and `found_at` (the label of the message that holds
the quote, when it isn't the one cited). The words quoted aren't in it. They stay in
`outputs.jsonl`. The file names sessions, so it stays with the data.

A session whose converted messages aren't at hand can't be checked, and the report says how
many calls that left out. `--messages` names their folder (by default the data folder's).

## What it doesn't show

- **That the evidence supports the label.** It shows only that the evidence exists.
- **Anything about a label.** The check reports. No label is dropped or asked for again.

Still to decide (#185): whether a quote that isn't found should do more than be reported, and
whether the prompts should require a quote. Today they ask for a citation, not a quote.
