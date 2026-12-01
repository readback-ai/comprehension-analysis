# The judge pages

`run-judge` and `score-judge` in a browser: start a judge run from a form, watch it, and read
what the judge said for each session, with its score against the raters when the label export
is on the machine.

```sh
uv run judge-ui
```

then open <http://127.0.0.1:8010/>. The page runs on your own machine, listens only there, and
uses the Docent key in your `.env`. It reads and writes the same run folders as the command
([judge-runner.md](judge-runner.md)): a run made by one shows in the other.

## What you need

The first page checks each of these and says how to get what is missing:

- `DOCENT_API_KEY` in your `.env` (Docent: Settings, API Keys).
- The five calibration sessions converted by the current converter. The page has a button
  that converts them. It downloads the transcripts with the `HF_TOKEN` in your `.env`.
- A prompt version for the judge (`judge-prompts/`).
- For the calls to be billed to our own key: that key saved in your Docent account under
  Settings, Model Providers. Docent uses the provider key of the account that makes the call.
  **Check Docent** on the first page shows what Docent's catalog says about the model, and
  Docent's Usage page shows who paid.
- Only for scoring, and for reading on the raters' episodes: the label export
  (`uv run export-labels`). It holds every rater's labels, so it is the PI's to make and keep.

## Starting a run

**Start a run** asks for the judge and prompt version, which calibration sessions, where the
episodes come from, which readings (all ten unless changed), and the Docent collection: a new
one, or an earlier run's.

**Work out the cost** sends nothing. It shows the calls, the tokens, and two figures in
dollars at the model's list price: what to expect (the input, plus answers as long as on
earlier runs on this machine) and the very most (every call using all the tokens it may). A
run whose input costs more than $50 can't be sent from the page; `--max-usd` changes the
limit.

**Send to the judge** starts the run in the background and opens its page. One run goes at a
time.

## A run's page

While the run goes, the page shows each step and fills in as the readings come back. It has:

- where the run stands: running, finished, stopped early (an error cut it short) or
  interrupted (the program running it stopped);
- calls answered, tokens, and cost at list price;
- what didn't go through: failed calls, readings that weren't sent and why, answers dropped;
- for each session, the judge's deliveries and move-ons, its labels in the codebook's words,
  any misbehavior, and its reasons. The reasons quote the session: keep them with the data;
- the score against the raters, as `score-judge` reports it, when the label export is here;
- cost by reading.

**Run these again in the same collection** fills the form with the run's choices and its
collection. A request Docent has already answered comes back without a new call, so a run
that stopped early goes on from where it was and nothing is paid twice.

Closing the page doesn't stop a run. Stopping the program (Ctrl-C) does: what was read is
kept, and the run shows as interrupted.

## Who sees the judge's labels

A rater who hasn't finished labeling a session mustn't see the judge's labels on it, as they
mustn't see another rater's.

- A page names a session by its row among the calibration sessions, or by its place in the
  run. No session ID is shown.
- The form offers only the calibration sessions, which every rater has finished.
- A run on other sessions, made with `run-judge`, is listed with its cost, but its labels,
  reasons, score and the link to its Docent collection are hidden.
  `uv run judge-ui --all-sessions` shows them: that is for someone who isn't rating those
  sessions.

On your own machine this guards against seeing something by accident. It is not a lock: the
run's files are in your data folder. A hosted version can enforce it, because it knows who is
signed in and what they have finished.

## Hosting it

Decided Dec 1 (Liam): this machine first, then AWS in two steps. Neither step is built, and
both are the PI's to agree.

1. **Results in the hosted rater tool.** `add_judge_routes` puts these pages in another app,
   which says who is looking (`Viewer`). The rater tool would show run folders published to
   its bucket, under its own sign-in: a rater sees the judge's labels on a session only after
   finishing it, and not while asked questions on it again; the PI sees all. It needs that
   rule confirmed, a way to publish a run's folder to the bucket, and a deploy. No new secret
   goes to AWS.
2. **Starting runs from AWS.** A web page could then spend the provider's key, so this needs
   agreeing first. It needs a Docent key stored in AWS, for a Docent account whose provider
   key pays; somewhere a run can go on for longer than a web request (the tool's function
   stops after 60 seconds); write access to the bucket; a limit on what a run and a week may
   cost; and a rule for who may start one.
