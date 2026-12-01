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

- A page names a session by its row in the rater tool, as the tool's notes page does: Row 2
  (calibration) here is Row 2 (calibration) there. The rows are the rating queue's
  (`sampling/rating_queue.csv`), which are not in the order of the calibration pick. A
  session the queue doesn't list goes by its place in the run. No session ID is shown.
- The form offers only the calibration sessions, which every rater has finished.
- A run on other sessions, made with `run-judge`, is listed with its cost, but its labels,
  reasons, score and the link to its Docent collection are hidden. So are its progress, its
  cost by reading and what wasn't sent: a verifier that was sent says its detector found
  something. `uv run judge-ui --all-sessions` shows them: that is for someone who isn't
  rating those sessions.

On your own machine this guards against seeing something by accident. It is not a lock: the
run's files are in your data folder. A hosted version can enforce it, because it knows who is
signed in and what they have finished.

## Hosting it

`add_judge_routes(app, place, prefix=...)` puts these pages in another app. The app passes a
place of its own (`judge_ui/place.py`), which says who is at a page and which sessions'
labels they may see, where the runs are kept, how a run is started, and what one may cost.
`Place` itself is your own machine, as above.

The app this is for is the hosted rater tool, which knows who is signed in and what they have
finished. Its place, and what it needs in AWS, come with the tool's hosting (#107).
