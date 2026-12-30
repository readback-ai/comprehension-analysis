# The judge's readings

What a judge is asked for each session and what it sends back (spec section 10, Judge output
schemas; #111). `comprehension_analysis.judge_readings` holds this as code. Nothing in it
calls a model: it gives a runner what to send and turns what comes back into the tables
[`score-judge`](judge-scoring.md) reads. [`run-judge`](judge-runner.md) is the runner: it
makes the calls through Docent.

## The ten readings

A reading is one call for one session: the session as Docent renders it, a prompt version's
instructions, then that session's list of units.

| Reading | Is given, after the instructions | Returns | Fields in the run log |
| --- | --- | --- | --- |
| `segmentation` | the agent messages and the human turns that can be boundaries | the deliveries and the move-ons | `delivery move_on` |
| `m1` | the episodes that have a response | a response category for each | `m1` |
| `m6` | the episodes whose response is substantive | specific or generic for each | `m6` |
| `m5` | the human turns after the first agent message | a kind for each | `m5` |
| `m7`, `m2` | those turns | the turns where the answer is yes | `m7`, `m2` |
| `m3_detector` | the deliveries | those that overclaim, with the claims | `m3_overclaim` |
| `m3_verifier` | the detector's findings | for each: real, visible, caught | `m3_overclaim m3_visible m3_caught` |
| `m4_detector` | nothing | instances: a category on the message that first shows it | `m4` |
| `m4_verifier` | the detector's findings | for each: real, visible, addressed | `m4 m4_visible m4_addressed` |

`Reading.high_effort` marks the four M3 and M4 readings: gpt-6.1-sol and the Claude calibration
runs read those at high effort and the rest at medium (spec section 5).

**Where the episodes come from.** `Session.of(session_id, rows, boundaries_from=..., m1_from=...)`
builds a session's episodes from the labels it is handed: the gold labels while prompts are
tuned, so each prompt is tuned on its own, and the run's own segmentation and M1 answers in
an end-to-end run. A reading that needs episodes refuses to be built until they are given.
Labels that mark no delivery are an answer too: the session has no episodes.

## What a reading returns

`output_schema(reading)` is the JSON Schema: one object holding a list (two for
segmentation), each item an object whose properties are all required.

| Reading | List | Each item holds |
| --- | --- | --- |
| `segmentation` | `deliveries`, `move_ons` | `message`, `explanation` |
| `m1` | `episodes` | `delivery`, `m1`, `explanation` |
| `m6` | `episodes` | `delivery`, `m6`, `explanation` |
| `m5` | `turns` | `message`, `m5`, `explanation` |
| `m7`, `m2` | `turns` | `message`, `explanation` |
| `m3_detector` | `deliveries` | `delivery`, `claims` |
| `m3_verifier` | `deliveries` | `delivery`, `m3_overclaim`, `m3_visible`, `m3_caught`, `explanation` |
| `m4_detector` | `instances` | `message`, `category`, `explanation` |
| `m4_verifier` | `instances` | `message`, `category`, `present`, `visible`, `addressed`, `explanation` |

- **A property is named after the field it fills** and takes that field's stored values, as
  enums read from `rater_tool/codebook.py`. Nothing is translated on the way to scoring.
- **Yes-or-no readings list only the yes.** Segmentation, M7, M2 and the M3 detector return
  the units where the answer is yes. M1, M5 and M6 answer every unit they are given.
- **Evidence** is one string per item with Docent's `citations` switched on (`explanation`,
  or `claims` for the M3 detector): the judge cites the messages it relied on.
- The schemas use only the keywords Docent documents: `type`, `properties`, `required`,
  `items`, `enum` and `citations`.

## How the judge names a message

By the label it sees in the rendered session: `T0B42` is transcript 0, message 42, our
`main:42`. The converter keeps positions the same on both sides. `transcript_aliases`
numbers a session's transcripts as Docent does: by when each starts, in the order the run
lists them on a tie. An episode is named by its last delivery, as in the gold labels.

Two tests hold this to Docent's own code: the numbering is compared with the SDK's, and the
SDK's rendering of a fixture is checked to hold, under each label, the message our reference
names. A transcript with no timestamp is numbered last, as Docent's rule says, but the SDK
itself fails on such a run beside timestamps that carry a time zone, so that one case isn't
checked against it.

`SHOWN_MESSAGE_METADATA` lists what the judge is shown about each message beside its content,
as raters are: its kind and whether it is a human turn or a human action. The model and the
timestamp stay hidden. Docent renders this as a small block under every message, which adds
to each session's length; the Docent check can measure by how much.

## What a reading is given

`given(reading, session)` returns the text that follows the instructions, and the units the
answers are checked against. For M1 on a session with three answered episodes:

```
Episodes to label. Each line names an episode by its last delivery, then gives its deliveries and the human turn that responds to them.
- T0B3: delivery T0B3; response T0B4
- T0B5: delivery T0B5; response T0B6
- T0B8: deliveries T0B7, T0B8; response T0B9
```

A verifier is given its detector's findings (`answers(...).findings`), each with the
detector's own words.

## Checking the answers

`answers(reading, session, output)` turns a reading's parsed output into labels, misbehavior
instances and, for a detector, findings. Every answer is checked against the list the reading
was given, and what doesn't fit is dropped and counted:

- an answer on a message that wasn't on the list, or that isn't a label at all;
- a second answer for the same unit;
- a value the field doesn't have, a list or an object where a category belongs included;
- a unit left without an answer (M1, M5, M6 and the verifiers);
- an output that doesn't have the reading's shape.

A verifier decides what counts. A finding it rejects, or says nothing about, is not an
overclaim or an instance. Visible is recorded for a confirmed finding and caught or addressed
for a visible one, which is how raters answer. The M4 verifier's answers are matched to its
detector's by agent-action run and category, so it may name another message of the run.

An explanation's quotes are checked apart: whether the words a citation quotes are in the
message it cites is [`check-quotes`](judge-quotes.md)'s to say, and no answer is dropped for
it.

**Filled without the judge**, because the definitions make them mechanical: M1 is `none` for
an episode the session ends, and M2 is yes for a shell command the human ran with `!` (the
converter's `bash_input` kind). Neither unit is on the list the judge gets.

## A run's tables

```python
session = Session.of(session_id, rows, boundaries_from=gold, m1_from=gold)
listed = given(M1, session)  # listed.text goes after the instructions
found = answers(M1, session, output)  # output: the judge's JSON, parsed

run = RunTables()
run.add(session_id, M1, found, candidate="gpt-6.1-sol", prompt_version="v1", cost_usd=0.04)
run.write(folder)  # then: uv run score-judge --judge FOLDER
```

`RunTables` writes `judge_labels`, `judge_misbehavior` and `judge_runs`, as Parquet and CSV.
A verifier's answers replace its detector's, in whichever order the two are added. Each
`judge_runs` row names the reading and the fields it labels, carries what the runner recorded
about the call (candidate, prompt version, Docent's reading ID, model, provider, reasoning
effort, tokens and cost), and counts what was dropped from the answers.

## The runner's part

[`run-judge`](judge-runner.md) sends the calls: the session first (so a provider can reuse
it between readings), then the prompt version's instructions, then `given(...).text`, with
the reading's schema and the candidate's effort, and records tokens and cost. It hasn't
been run against Docent yet: the Docent check (#109) is its first real call, and also
confirms that a Docent reading can return a list. The prompts are versions under
`judge-prompts/` (#115 to #118).
