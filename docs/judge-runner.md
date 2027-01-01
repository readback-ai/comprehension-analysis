# Running a judge

One command reads a list of sessions with a judge candidate's prompt version and writes the
run's tables (the runner of #113):

```sh
uv run run-judge --candidate gpt-6.1-sol --prompts v0 --calibration --episodes own
```

It sends each reading through hosted Docent (spec section 10, Substrate), checks what comes
back against the list the reading was given ([judge-readings.md](judge-readings.md)), and
writes what [`score-judge`](judge-scoring.md) reads. It sizes the run first and asks before
anything is sent.

A candidate whose name starts with `claude-code-` goes another way: it is asked from this
machine by Claude Code, under Claude Code's own login, and Docent is sent nothing. See
[Through Claude Code](#through-claude-code).

[`uv run judge-ui`](judge-ui.md) does the same from a page in a browser, and shows the runs
in the data folder.

**First run against Docent: Nov 30, 2026** (docent 0.1.88), on one calibration session: one
reading, then all ten on the judge's own episodes.
[What the first run showed](#what-the-first-run-showed) lists what it settled. The five
calibration sessions haven't been read together yet.

## What it needs

- `DOCENT_API_KEY` in your `.env`. A candidate reached through Claude Code needs Claude Code
  signed in instead, and no key.
- The sessions converted by the current converter, in `$CA_DATA_DIR/intermediate/messages/`
  (`--messages DIR` for another folder). A session converted before local commands stopped
  being human turns is refused: convert it again.
- For `--episodes gold`: the label export from `uv run export-labels`, in
  `$CA_DATA_DIR/labels/export/` (`--gold DIR`).
- For the calls to be billed to our own key: that key saved in Docent (Settings, Model
  Providers) under the account whose `DOCENT_API_KEY` makes the calls. Docent uses the
  provider key of the account that makes the call, so a key saved under another account pays
  for nothing. Docent's Usage page (Settings, Usage) shows who paid: the spend is listed
  under your own key, or drawn from the weekly free allowance.

## Which sessions

Name them, or pass `--sessions FILE` (one session ID per line, or a CSV with a `session_id`
column), or `--calibration` for the five calibration sessions
(`sampling/calibration_pick.csv`). Everything the command prints names a session by its place
in that list, never by its ID, so the output can be passed on.

## Where the episodes come from

`--episodes` has no default, because the two answers measure different things:

- **`gold`**: the metrics are read on the gold labels' episodes, as prompts are tuned (spec
  section 6), so a metric's error and the segmentation's stay apart. The segmentation reading
  still runs, and is scored on its own.
- **`own`**: the judge's own. Its segmentation gives M1 and the M3 detector their episodes
  and deliveries, and its M1 answers give M6 its substantive episodes. Score such a run with
  `score-judge --own-episodes`.

## What it sends

Readings go one after another, in the order of the table in
[judge-readings.md](judge-readings.md), each for all the sessions at once: one Docent reading
per reading of ours, with one request per session. A request is:

1. the session's agent run, with each message's kind and whether it is a human turn or a
   human action shown, as raters see them;
2. the prompt version's instructions for the reading
   (`judge-prompts/<candidate>/<version>/<reading>.md`);
3. the session's list of units for the reading.

The session comes first so that a provider can reuse it between readings. The reading's
schema goes with it, and the candidate's effort for the reading: for gpt-6.1-sol, high for the
M3 and M4 detector and verifier and medium for the rest (spec section 5).

- A detector's findings go to its verifier.
- A reading with nothing to ask of a session isn't sent: no later human turn for M5, say, or
  no finding for a verifier. The labels that need no judge are still made, and the log still
  lists the reading, so the session is scored on it.
- A reading that can't be built is left out and counted with its reason: M6 after an M1 call
  that failed, say.
- A call that fails leaves the rest of the run standing. Its session isn't scored on that
  reading.
- `--readings m5,m7` sends only those.

Sessions are uploaded to a new Docent collection, or to the one `--collection ID` names. A
session whose run by this converter version is already there isn't uploaded again.

### When a reading fails

A call that fails is recorded with its error: Docent's or the provider's one line, cut to
200 characters, since more can quote the session.

Docent fails a reading as a whole when every result in it failed, which with one session is
any failed call. Its SDK then raises an error that says how many results failed and not why.
The runner asks Docent for the reading's results all the same and records each session's own
error; a result that gives none gets the reading's. It finds the reading by the ID its handle
holds or, failing that, by the step of the plan the error names. Where neither gives one, the
error is recorded as it was raised: `the reading wasn't completed: ...`, with the plan's ID.
The plan's page in Docent (`<the collection's page>/analysis-plan/<plan ID>`) shows each
result.

## Before it sends

The command prints each session's size in tokens as the judge is shown it, the number of
calls, and three figures in dollars at the candidate's list price:

- the input as it is;
- the input if the provider reads each session from its cache after the first reading;
- the most the output can cost: every call using all the tokens it may (`--max-new-tokens`,
  32,000 unless set). Reasoning is billed as output.

Then it asks. `--dry-run` stops before asking, and `--yes` sends without asking. On the
judge's own episodes, a reading that waits for an earlier one is counted as a call.

`--preview DIR` also writes the first session's requests to a folder, one text file per
reading, as the judge reads them: the session by Docent's own renderer, the instructions,
the list. Only readings whose list is known before the run are written. The files hold the
session: keep them with the data.

## What it writes

A folder, `$CA_DATA_DIR/judge-runs/<candidate>-<version>-<time>/` unless `--out` names one:

| File | Holds |
| --- | --- |
| `judge_labels`, `judge_misbehavior`, `judge_runs` | The run's tables, as Parquet and CSV ([judge-scoring.md](judge-scoring.md#a-judge-runs-tables)). `judge_runs` is the log: a row per session and reading, with the candidate, the prompt version, Docent's reading ID, the model, the effort, tokens and cost, and what was dropped from the answers. |
| `outputs.jsonl` | Every call's output as it came back, explanations and citations included, or its error. It quotes sessions: keep it with the data. |
| `quotes.csv` | When the run ends: each citation in the explanations, and whether the words it quotes are in the message it cites ([judge-quotes.md](judge-quotes.md)). No words of a session are in it. |
| `run.json` | The candidate, the prompt version and its fingerprint, where the episodes came from, the sessions and the SWE-chat release they are from, the converter version, the Docent collection, and when it ran. When the run ends: the calls made, the calls that failed (a session by its place in the list), what wasn't sent and why, and the error if one cut it short. |

**Cost in the log** is tokens at list price. Docent's results give input and output tokens,
so input read from the provider's cache is priced as fresh and the figure is an upper bound.

**Going on after an interruption.** What has been read is written before each reading starts
and when the run ends, however it ends. A run whose `run.json` has no `finished` was stopped
with its program. Run it again with `--collection` set to the collection in `run.json`: by
Docent's default, a request it has already answered gets that answer again without a new call
to the model.

## Prompt versions

A version is a folder of ten prompts, one per reading, under
`judge-prompts/<candidate>/<version>/`. It stays as it was once a run has used it. The next
version is a copy with its changes, and the candidate's `log.md` says what each changed and
how it scored (#115).

```sh
uv run write-judge-prompts --candidate gpt-6.1-sol --version v0
```

writes a version from the codebook as it stands (`judge_prompts.baseline`): how to read the
rendered session, the reading's task, the codebook's definitions and worked examples for the
fields it labels, word for word, and how to answer. v0 for gpt-6.1-sol was made this way from
the codebook with the Nov 19 and Nov 23 decisions. It is the starting point, not a tuned
prompt.

## The first run

In this order, each step cheap enough to stop after:

1. `uv run run-judge --candidate gpt-6.1-sol --prompts v0 --check` lists Docent's catalog
   entries for the model. It should show both efforts and a context window that fits the
   longest session. `uses_byok` doesn't say whether our key pays: it was false for every
   model with the key saved (Nov 30). The Usage page after step 3 does.
2. `--calibration --episodes own --dry-run` sizes the run.
3. One reading of one session, to see Docent's result as it really is:
   `uv run run-judge ID --candidate gpt-6.1-sol --prompts v0 --episodes own --readings m5`.
   Look at `judge_runs` (are the tokens there?) and `outputs.jsonl` (is the output the
   reading's object?).
4. The five calibration sessions, then
   `uv run score-judge --judge RUN_DIR --sample calibration --own-episodes`.

## What the first run showed

One calibration session, about 36,000 tokens as rendered, on Nov 30, 2026 (steps 1 to 3, then
all ten readings of that session):

- The token fields are `input_tokens` and `output_tokens`, as assumed. Docent gave no cached
  or reasoning tokens, so the log prices all input as fresh. Output tokens appear to include
  reasoning: a detector that found nothing used several hundred.
- A cited string comes back as an object with the text and its citations. The model comes
  back as an object too (provider, model name, effort): the log holds it as provider/model.
- A request's result carries the agent run it was for.
- 32,000 new tokens is accepted. The longest answer, the M3 detector's at high effort, took
  under 2,000.
- A request Docent has already answered comes back with the same reading ID and isn't billed
  again. A session already in the collection isn't uploaded again.
- The input billed was within a few percent of the estimate. Output was about 1% of the
  input in tokens, so the "at most" figure for output is far above what a run costs.
- With our key saved under the calling account, Docent's Usage page listed the spend under
  that key and the free allowance stayed untouched.

## What the first run on a session brought in showed

A session brought in from a file ([judge-ui.md](judge-ui.md#sessions-from-a-file-or-from-github)),
about 358,000 tokens by our count, read by ergo-1.0 on Dec 3, 2026, after a run of the same
judge on a new session of about 55,000:

- The model counts tokens its own way. A call's input was 474,000 tokens where we count
  358,000 for the session, and 76,000 where we count 55,000: about 1.3 times, the prompt's
  few thousand aside. The estimate before sending is by OpenAI's tokenizer, so it was that
  much low.
- Its answers are long, since output tokens include reasoning. On the shorter session the
  segmentation's answer took about 10,600 tokens and the M4 detector's about 22,700, of the
  32,000 an answer may.
- On the longer session those two readings failed, each as a whole, and Docent said only
  that every result had failed. M5, M7 and M2 were answered, in 5,700 to 7,800 tokens each.
  The five readings that build on the two weren't sent, so the run has no deliveries, no M1,
  M6, M3 or M4. Why the two failed isn't known: an answer cut off at the cap, one that
  doesn't parse (OpenRouter doesn't hold this model to the answer's shape) and a time limit
  are the first to rule out. The runner now asks for each result's own error
  ([above](#when-a-reading-fails)).
- OpenRouter picked who served each call: four providers over the two runs, changing from
  one reading to the next. A session read by such a judge goes to each of them.
- The five calls took 18 minutes.
- The log's cost counts answered calls. What the failed ones cost is on the provider's page.

## Through Claude Code

`judge_claude_code.py` is a second way to a model. Each call is one run of Claude Code's
print mode on this machine:

```sh
claude -p --model claude-haiku-5-5 --effort medium --tools "" --disallowedTools "mcp__*" \
  --strict-mcp-config --setting-sources "" --no-session-persistence \
  --output-format stream-json --verbose --json-schema SCHEMA \
  --system-prompt-file SESSION
```

with the reading's instructions and its list of units on the command's input.

**Why it is here.**

- **Who is charged.** Claude Code asks under the login it already has. With a Claude plan
  that is the plan's usage, and no call is charged. A run still has a dollar figure: Claude
  Code's own, for the same tokens at the API's list prices.
- **Where a session goes.** To Anthropic, and nowhere else. Nothing is uploaded to Docent,
  which is what the PI's rule for people's own sessions asks (#134).

**What a call is given.**

- **The session is the system prompt.** It opens with Docent's own words for a reading that
  cites (`LLMContext.get_system_message`), then the session as Docent renders it. The
  instructions and the list are the prompt. A session's ten readings then open with the same
  text, and Anthropic's prompt cache keeps it between calls: every reading after a session's
  first reads the session from the cache, at a tenth of the input price or less. Within a
  plan's usage Claude Code asks for the cache that lasts an hour.
- **Nothing of the machine.** No tools, no MCP servers, no settings files, none of the
  person's own instruction files, and no saved session: a judge's call doesn't join the
  sessions under `~/.claude/projects`. Signed in with a Claude plan, Claude Code also
  fetches the connectors of the person's claude.ai account (their mail, their drive), and
  those are turned off too (`ENABLE_CLAUDEAI_MCP_SERVERS`). The first thing a call prints
  says what it started with, and a call that ran with a tool or an MCP server after all is
  logged as failed.
- **The whole session or nothing.** Claude Code shortens a long conversation by
  summarizing it, near 400,000 tokens on these models by its own notes. A judge has to be
  shown the session whole, so that is turned off (`DISABLE_COMPACT`): a session too long for
  the model fails with "Prompt is too long".
- **A short list of the environment** (`PASSED_ON`): where the command and its login are,
  the language, and the way through a proxy. In print mode Claude Code uses
  `ANTHROPIC_API_KEY` whenever it is set, in place of the login, and a gateway or a cloud
  provider set in the environment takes the calls the same way. None of them is passed on.
- **The model by its own ID**, not by an alias that moves. Claude Code can pass a flagged
  request on to another model, and its one result doesn't say which model wrote the answer.
  So what it prints is read as events (`stream-json`): the message that hands the answer in
  names its model, and when that isn't the candidate's the call is logged as failed. Another
  model in the call's usage beside the candidate's is named in the log and fails nothing. A
  version that prints no such message is held to the older rule: any other model in the
  usage fails the call.
- **The schema without `citations`**, Docent's own keyword. Claude Code checks a schema
  strictly and turns away a word it doesn't know.

**What isn't the same as through Docent.** The request isn't the one Docent builds. The
session is a system prompt where Docent sends it in the request, Claude Code adds a few lines
of its own about the machine after the prompt, and the answer's shape is kept by a tool the
model calls, which Claude Code asks again when the answer doesn't fit. So a candidate
reached through Claude Code is its own candidate, with its own prompt versions and its own
score. `claude-code-sonnet-5.5` isn't `claude-sonnet-5.5` asked more cheaply.

**The data's terms follow the login.** On a Pro, Max or Ultra plan Anthropic may train on
what Claude Code sends when the account's privacy setting allows it, and keeps it for five
years then, or 30 days with the setting off. On a Team or Enterprise plan, or with an API
key, it doesn't train on it. That matters for sessions that aren't the person's own.

**What it needs.** Claude Code installed and signed in on the machine that runs the command.
`uv run run-judge --candidate claude-code-haiku-5.5 --prompts v0 --check` says whether it is,
and how, without asking a model. A run doesn't start otherwise.

**When a call fails.** The run's record has Claude Code's own words: a usage limit with the
time it resets, "Prompt is too long", "Not logged in". A plan's limit fails the calls it
meets and the run still ends, with what was read before it.

**Checked against Claude Code 2.1.337** (Dec 7, 2026), with the command pointed at a stand-in
for Anthropic's API on the same machine: what it sends, where the cache marker sits, and the
events it prints for an answer, a wrong shape, a usage limit, a prompt too long and no login.
**No call has been made to a real model this way yet.** Two things to watch:

- Claude Code's notes say `--bare` is to become print mode's default, and bare mode doesn't
  use a plan's login. If a later version says no one is signed in, that is where to look.
- The first real run should be one session, one reading:
  `uv run run-judge ID --candidate claude-code-haiku-5.5 --prompts v0 --episodes own --readings m5`.

## The candidates

`judge_runner.CANDIDATES` holds each candidate under the name Docent's catalog gives its
model, with its efforts and list prices. The names are the catalog's of Dec 3, 2026 (#109):

| Candidate | Model in Docent | Effort | What it is here for |
| --- | --- | --- | --- |
| `gpt-6.1-sol` | `openai/gpt-6.1-sol` | high for the M3 and M4 detector and verifier, medium for the rest | The default judge |
| `gpt-6.1-terra` | `openai/gpt-6.1-terra` | medium | The fallback cheap challenger |
| `muse-ember` | `openrouter/meta/muse-ember` | high | The first cheap challenger |
| `ergo-1.0` | `openrouter/amazon/ergo-1.0` | as gpt-6.1-sol | A trial: not one of the spec's candidates |
| `claude-sonnet-5.5` | `openrouter/anthropic/claude-sonnet-5.5` | as gpt-6.1-sol | Calibration only |
| `claude-opus-5.5` | `openrouter/anthropic/claude-opus-5.5` | as gpt-6.1-sol | Calibration only |
| `claude-haiku-5.5` | `openrouter/anthropic/claude-haiku-5.5` | as gpt-6.1-sol | A trial: a cheap read, not one of the spec's candidates |
| `gpt-6-luna` | `openai/gpt-6-luna` | as gpt-6.1-sol | A trial: a cheap read, not one of the spec's candidates |

Two more are reached through Claude Code, by the model's own ID:

| Candidate | Model in Claude Code | Effort | What it is here for |
| --- | --- | --- | --- |
| `claude-code-haiku-5.5` | `claude-haiku-5-5` | as gpt-6.1-sol | A trial: a cheap read, not one of the spec's candidates |
| `claude-code-sonnet-5.5` | `claude-sonnet-5-5` | as gpt-6.1-sol | Calibration only |

- A model reached through OpenRouter is paid with the OpenRouter key saved in Docent
  (Settings, Model Providers). Docent's catalog also lists the two Claude models under
  `anthropic/`, which would need an Anthropic key there.
- **Muse Ember's effort.** The spec sets max. Docent's catalog offers the model at low,
  medium and high only, so it runs at high here. Whether that will do, or MiMo-V2.6-Pro
  takes its place (the catalog has `openrouter/xiaomi/mimo-v2.6-pro`), is the PI's to say.
- **The cheap reads.** Three candidates list $0.10 a million tokens in and $0.50 out, a
  twentieth of gpt-6.1-sol (read Dec 7, 2026): Muse Ember, the spec's first cheap
  challenger, and two that aren't in the spec, Claude Haiku 5.5 and GPT-6 Luna. They differ
  on a long session. Haiku charges five times as much for a request whose prompt is over
  100,000 tokens, and Luna twice the input and 1.5 times the output over 272,000. Ember
  lists no step. A Claude model isn't eligible as the judge, so of the two trials Luna is
  the one that could be.
- **Amazon Ergo** was released on Dec 1, 2026 and isn't in the spec. OpenRouter says the
  model takes no response format there, so the shape of an answer isn't enforced: a reading
  whose answer doesn't parse is logged as failed. Amazon Bedrock does enforce a shape for it,
  but Docent has no Bedrock provider, so that would take a backend of our own.
- Every candidate's `v0` is the same text, the baseline written from the codebook, so first
  runs differ by the model alone. Each is then tuned in its own versions and its own `log.md`.
- The first read of a new candidate is one session, one reading:
  `uv run run-judge ID --candidate NAME --prompts v0 --episodes own --readings m5`, after
  `--check` shows its catalog entries.

## Not here yet

Reading a sample of episodes three times for the consistency figure (spec section 5).
