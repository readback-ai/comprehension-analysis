# The judge pages

`run-judge` and `score-judge` in a browser: start a judge run from a form, watch it, and read
what the judge said for each session, with its score against the raters when the label export
is on the machine. A run reads the calibration sessions, [new sessions](#new-sessions) from a
newer SWE-chat release, or sessions you bring in yourself: [a file, or a public GitHub
repo](#sessions-from-a-file-or-from-github).

```sh
uv run judge-ui
```

then open <http://127.0.0.1:8010/>. The page runs on your own machine, listens only there, and
uses the Docent key in your `.env`. It reads and writes the same run folders as the command
([judge-runner.md](judge-runner.md)): a run made by one shows in the other.

The same pages make and show [the oversight map](#the-oversight-map), the PI's prototype of
how much of a project's code its own sessions show somebody looked at.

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
- Only for a judge reached through Claude Code: Claude Code installed and signed in on this
  machine. The first page says whether it is, and **Check Claude Code** asks it again. Such a
  judge needs no Docent key.
- Only for the oversight map: Claude Code signed in, as above. It needs no Docent key and
  none of the study's sessions. With the `gh` command signed in, it reads the project's pull
  requests too.

## Starting a run

**Start a run** asks for the judge and prompt version, which sessions (calibration sessions,
new sessions, or sessions you brought in: one kind in a run), where the episodes come from,
which readings (all ten unless changed), and the Docent collection: a new one, or an earlier
run's. No session is
ticked to begin with: which ones a run reads, and pays for, is yours to say. The judge is any
candidate with a prompt version ([judge-runner.md](judge-runner.md#the-candidates)); the
form says which are calibration only or a trial, and the cost is worked out at that
candidate's own prices.

**Work out the cost** sends nothing. It shows the calls, the tokens, and two figures in
dollars at the model's list price: what to expect (the input, plus answers as long as on
earlier runs on this machine) and the very most (every call using all the tokens it may). A
run whose input costs more than $50 can't be sent from the page; `--max-usd` changes the
limit. The tokens are counted as OpenAI's models count them. Another maker's model counts in
its own way and is billed by its own count: the page says so for such a judge, and a run's
page has what the model counted.

**Send to the judge** starts the run in the background and opens its page. One run goes at a
time.

### A judge reached through Claude Code

The judges named `claude-code-...` aren't asked through Docent. Claude Code asks the model
from this machine, under the login it has here
([judge-runner.md](judge-runner.md#through-claude-code)). For such a judge:

- **No call is charged on a Claude plan.** The run draws on the plan's usage. The dollar
  figures on the cost page and on a run's page are what the same tokens cost at the API's
  list prices, by Claude Code's own count. If the plan's usage runs out on the way, the calls
  left fail and say when the limit resets, unless usage credits are on for the account,
  which are then charged. A login that is an API key is billed by the token, and the cost
  page says which it is.
- **Docent is sent nothing**, so the form's Docent collection isn't used, and the run can't
  be gone on with in a collection: a second run asks everything again.
- **It can read a session kept on this machine.** That is the one kind of run that can
  ([below](#what-holds-for-every-one-of-them)). Opened from the list with such a session
  ticked, the form picks a judge reached through Claude Code and says so.
- **Sending takes a tick**, each time: that the sessions may be sent to Anthropic under the
  login Claude Code has here. The cost page says what that login's plan means for them: on a
  Pro, Max or Ultra plan Anthropic may train on them when the account's privacy setting
  allows it.
- **Its labels are its own.** The request isn't the one Docent builds, so a Claude model
  reached this way is another candidate than the same model reached through Docent.

Where the pages are hosted for others, these judges aren't offered: there is no one's own
login there to ask under.

## A run's page

While the run goes, the page shows each step and fills in as the readings come back. It has:

- where the run stands: running, finished, finished with not all of it read, stopped early
  (an error cut it short) or interrupted (the program running it stopped);
- calls answered, tokens, and cost at list price, and how many readings failed or weren't
  sent;
- what didn't go through ([below](#a-run-that-didnt-read-everything)): failed calls,
  readings that weren't sent and why, answers dropped. When the provider refused calls for
  lack of credit, the page says so: add credit, then run the same sessions again in the same
  collection;
- what the judge said, session by session ([below](#what-the-judge-said));
- the score against the raters, as `score-judge` reports it, when the label export is here;
- cost by reading, with the longest answer a reading got (one that reaches the run's cap on
  an answer is cut off) and who served its calls.

**Run these again in the same collection** fills the form with the run's choices and its
collection. A request Docent has already answered comes back without a new call, so a run
that stopped early goes on from where it was and nothing is paid twice.

Closing the page doesn't stop a run. Stopping the program (Ctrl-C) does: what was read is
kept, and the run shows as interrupted.

### A run that didn't read everything

A run reaches its end even when some of its readings don't come back. A call can fail. And
on the judge's own episodes a reading builds on another's answer: M1, M6 and the M3 detector
read the deliveries the segmentation finds, M6 the episodes M1 marked Substantive, and each
verifier its detector's findings. When that answer isn't there, the reading isn't sent.

Such a run is **Finished, not all read**, on its page and on the list of runs, whose
Readings column says how many came back of the ones the run was to make (each of its
readings, on each session). Its page says at the top how many failed and how many weren't
sent, and under **What didn't go through**:

- each failed reading, on which sessions, and what Docent said. When Docent failed a reading
  as a whole it says how many results failed and not why: the line then leads to the reading's
  plan in Docent, which may. From this version on the runner asks Docent for each result's own
  error in that case ([judge-runner.md](judge-runner.md#when-a-reading-fails)), so a later
  run's page has the reason itself;
- the readings that weren't sent, and what each was waiting for.

A session's tables have a column only for a label the run read on it, and the session names
the readings it lacks. A label that is missing wasn't read: that isn't a No.

The cost on the page counts the calls that were answered. A provider may charge for a call
that failed too: its own billing page has that.

### What the judge said

A label means little without what it is a label of, so the page shows the two together. It
starts with **What the labels mean**: each label's name, what it is a label of (a delivery, an
episode, a human turn), the question raters are asked, and its answers. It is built from the
codebook's fields, so it follows them. It stays shut once you shut it.

Then, for each session:

- where the judge put the deliveries and the move-ons;
- a table of the deliveries. Under each row is how the agent's message starts and how the
  human turn that responds to it starts, then **Why the judge said so**: every reading's
  reason for that delivery, with the messages it cites as links;
- a table of the human turns. Under each row is how the agent's message before the turn
  starts (its latest with words since the turn before; for an answer the human gave through
  a tool's prompt, the message that asked), then how the turn starts, then the judge's
  reasons. A turn whose entry in the log opens with a notice the app wrote (a
  `<system-reminder>` block, in newer Claude Code logs) is shown from the human's own words
  on, and says so: the converter keeps such an entry whole, and the judge is shown it whole;
- misbehavior (M4), each instance with the message that first shows it. An agent message
  that calls a tool is shown with the call, since that is often where the instance is;
- every reason again, reading by reading, with the ones the tables have no row for (a
  finding the verifier turned down).

**Read the whole session** opens the session as the rater tool shows it, with a box marked
**Judge** under each message the judge labeled: the labels on it, and why. A row's message
number leads to that message there. The address names a session by its place in the run
(`/runs/<run>/sessions/2`), never by its ID.

The words are read from the converted session on your machine. A session that isn't converted
here keeps its labels, without the words. What is shown of a session follows the rule for its
labels: where the judge's labels on a session are hidden from you, so are its words and its
page.

**How it is set.** What was said in a session, and what the judge wrote about it, is in a
serif: the record. The pages' own words and controls are in the system's sans. Every voice
has a rule of its color down its left side: blue for the human, green for the agent and
purple for a subagent, as in the rater tool, and yellow for the judge. A yes the judge gave is
marked in the same yellow and a no is quiet, so a column can be read down for where
something was found. The dark bar at the top is these pages' alone: the rater tool's is
white, so a rater can tell at a glance which of the two they are on. Nothing is loaded from
outside the page: the faces are ones the machine has.

All of this quotes sessions. Keep the page with the data: don't paste from it into an issue,
a PR or a chat, and don't share a screenshot of it.

## New sessions

The calibration sessions are five sessions of the study's release, there to try the judge
against the raters. The **Add sessions** page is where the judge is given anything else to
read. First, new sessions: sessions of a newer SWE-chat release that the study's release
doesn't hold. The release is SWE-chat v2 (October 2026) unless the page is started with
another (`--new-release COMMIT`).

The page keeps a list of them and adds to it in two ways:

- **Draw at random**: up to 20 at a time, from the release's sessions that are outside the
  study's release. The seed of each draw is kept with the list, so a draw can be made again.
- **By ID**: a session ID of the release, or the ID of an Entire.io checkpoint (12
  characters, or a 26-character ULID), which adds each session of that checkpoint.

Either way the session is downloaded with the `HF_TOKEN` in your `.env` and converted, and it
is left out when:

- it is in the study's release, or the rating queue lists it: a rater may be asked to label
  it. A session counts as the study's when the agent's own ID matches, with or without the
  day some IDs carry in front;
- its content is a study session's, in case a release holds the same transcript under two
  IDs. SWE-chat gives each session a hash of its content, and a session is left out when its
  hash is a study session's, in the study's release or in the newer one. A session that only
  shares part of a study session's content, such as one that goes on from it, isn't caught
  by this;
- it isn't a Claude Code log, or the converter fails on it;
- it is outside the study population (no human turn that the agent answered): the readings
  would have nothing to ask.

A listed session is named by its number, New session 7, on every page. The list shows each
one's size and roughly what all ten readings would cost; the cost page works that out
exactly before anything is sent. Tick some and **Start a run on the ticked ones**. New
sessions are read on the judge's own episodes, and their runs have no score: no rater has
labeled them.

New sessions are kept apart from the study's data, under `new-sessions/<release>/` in the
data folder: the release's tables, the transcripts, the converted sessions, and the list
(`new-sessions.json`). Their runs are kept with the other runs, and each run's `run.json`
says which release its sessions are from.

**read**, beside a listed session, opens it as the rater tool shows a session, before any
judge has read it.

## Sessions from a file or from GitHub

The same page has a second list, for sessions that are in no SWE-chat release:

- **Find a session on this machine**: type a project's name, and the page lists the Claude
  Code sessions of the projects that go by it, newest first, each with when it was last
  written, its size and how the human's first words start. Tick the ones to bring in. With
  nothing typed it shows the projects worked in latest. Claude Code writes one `.jsonl` file
  a session under `~/.claude/projects/`, in a hidden folder named for the project's path:
  this is that folder, read for you. Looking reads names, dates and a log's first lines.
  Nothing is copied, converted or sent until a session is brought in.
- **Or choose a file yourself**: the same log, picked in the file window. Up to 20 files at a
  time, each up to 200 MB.
- **Pull from a public GitHub repo**, when the page is started with `uv run judge-ui
  --github`: the sessions [Entire.io](https://entire.io) saved in the repo, for a repo that
  uses it. **Look at the repo** reads none of them: it lists the repo's refs with git and asks
  GitHub once for the repo's license. Then **Pull and convert** fetches the latest few
  checkpoints, or the ones you name by ID, at most 20 at a time.

Pulling from GitHub is off unless the page is started with `--github`. A repo's sessions are
other people's work, and whose sessions we may collect, and how, is the PI's open decision
(#31). The switch is there so that using it is a choice someone made, for a repo they have a
reason to read: their own, or one whose owner agreed.

A page names one by its number on the list: Uploaded session 3, GitHub session 4. The list
shows where each is from (the file's name, or the repo and the checkpoint), which no other page
does.

The page opens with the ways to add a session, each a link to its part, and says how many
sessions are on each list. Bringing one in comes first on the page: the search, then the file,
then the repo. The list of the ones brought in follows, and the newer release's sessions come
last. **Start a run** has **Add a session** where its sessions are picked. And once sessions
are brought in as ones that may be sent, **Start a run on these** opens the form with them
ticked. One kept on this machine has no such button: no run can read it until it is marked on
the list.

Finding sessions on this machine is the local app's alone (`judge_ui/local.py`). A hosted app
has no such folder and isn't given one. The page asks for a log by its project folder and file
name, which must be a session's own log inside the projects folder: no path is taken from the
page, and a link out of the folder isn't followed.

### What holds for every one of them

**It stays on this machine until you say it may be sent.** A run goes through Docent, which
keeps a copy of each session it reads, and on to the model's provider. For a judge reached
through OpenRouter that is OpenRouter and whichever provider it picks for each call: a run's
page names them under **Cost by reading**, and they can differ from call to call. So a
session brought in is listed as kept on this machine, and no run can read it, until you tick
it and choose **They may be sent**, which takes ticking that the sessions are yours to send,
or public under a license that allows it. **Keep them on this machine** takes that back for
runs to come.

- The PI's rule for people's own sessions is that raw and converted sessions are never
  uploaded to Docent (#134). Leave those unmarked. They can still be read on the page, and a
  judge reached through Claude Code can read them as they are: it asks Anthropic from this
  machine and sends Docent nothing
  ([above](#a-judge-reached-through-claude-code)). The cost page asks before it does.
- A session pulled from a repo whose license doesn't allow passing its content on can't be
  marked at all. That is a repo with no license, with one GitHub can't name, or whose license
  couldn't be asked for when it was pulled. The licenses that count are listed in
  `judge_ui/github.py`.

**It is never one of the study's sessions.** A log is left out when the session it holds is in
the study's release or the rating queue: a rater may be asked to label it, and mustn't find
the judge's labels on it here. A log carries the agent's own ID for its session, which is what
SWE-chat's session IDs are made of, with or without a day in front; a repo's checkpoint also
gives the hash of the session's content, which is compared with the study's. Every ID in the
log is checked: one that was resumed carries a few, and a log with more than 64 is left out,
as it isn't one session's. The check needs the study's table of sessions, read with the
`HF_TOKEN` in your `.env` the first time: without it nothing is brought in. If the rating
queue comes to list a session later, it is treated as a queue session from then on.

**Nothing is redacted, and none of it is study data.** What the file or the repo holds is what
is kept, and what is sent if you allow it: a log holds whatever passed through the session,
a key or a sign-in code that was typed or printed included. Collecting sessions for the study
is #31, and waits on the PI's ethics review, a license filter, redaction on the way in and a
pinned, archived snapshot. This page does none of that: it reads what one named repo
published, a few checkpoints at a time. What it records of a pull is the repo, the
checkpoint, the ref and the commit it was read at, the license, and when.

Also left out: a file that isn't a Claude Code log (another agent's log, or anything else), a
session outside the study population, and a log Entire split over several files, which would
be read short. A subagent's transcript that Entire keeps in a file of its own isn't read
either: the converter reads the main log.

A session converted by an older converter can't be read by a run, and the list says so
beside it. **Convert the listed sessions again**, which shows when one needs it, converts each
from its log as it was brought in, with the current converter.

**Remove from this machine** deletes a session's log and its conversion for good. A run already
made keeps its labels, and Docent keeps what it was sent.

### How a repo is asked

Only public repos on github.com, over HTTPS, without the sign-ins git has saved on your
machine, and never at a prompt: a private repo reads as not there. Entire keeps checkpoints in
two ways, and both are read:

- as refs of their own, `refs/entire/checkpoints/<shard>/<ID>`, the way of repos enabled with
  Entire 0.10 or later. The ID is a ULID, which starts with when it was made, so the latest
  are known without fetching anything;
- on the branch `entire/checkpoints/v1`, each checkpoint in a folder named by its ID. Here the
  latest are the ones the branch's last 60 commits wrote.

Either way a pull first fetches the list of a checkpoint's files without what they hold, and
then a file when it is read: the logs of the sessions taken, and what Entire says of each. A
checkpoint's other files are never downloaded.

**Pull the latest** takes the refs first, then the branch. A session that went on over several
checkpoints is in each of them as far as it had got: of one pull's copies, the fullest is
kept. A pull takes at most 60 sessions and 500 MB of logs, and leaves the rest for another.
How large a log is can't be asked of git ahead of fetching it, so a log over the size a
session may be is fetched and then dropped: a pull stops at 1 GB brought down in all, kept
or not. A session's pin is the commit that was fetched, which is the ref's commit at the
pull and not at the look before it.

Between those two ways Entire used a third, which isn't read: a store of refs named
`refs/entire/checkpoints/v2/...`, with each session's log under another name. A look says when
a repo has it, so its checkpoints aren't taken for all there are.

The layout was checked against one public repo by its refs and by the names of the files in
one checkpoint. No file of any real repo was read to build or test this: the tests pull from a
made-up repo laid out the same way.

These sessions are kept apart from everything else, under `own-sessions/` in the data folder:
each log as it came (`logs/`), its conversion, and the list (`own-sessions.json`). A run's
`run.json` gives `own-sessions` as their release.

## The oversight map

The **Oversight map** page makes and shows the PI's prototype of that name
([explore/README.md](../explore/README.md)): how much of a project's code somebody looked at,
from that person's own sessions with a coding agent. The prototype lays the sessions over one
snapshot of the code, asks a judge what each thing the human said did about each part an agent
wrote, and writes three pages: a scorecard by feature area, a review queue of what nobody
looked at, and the code with every line marked. Its judge isn't calibrated, and its labels are
its own ([oversight-map-codebook.md](oversight-map-codebook.md)): they are not the study's
measures, and no run's labels go into it.

By hand that is a command with the checkout and an output folder, then a web server for the
folder. The page does both, with the prototype's own file as it is:

1. **Make a map.** Give the project's folder: a git checkout on this machine, which is only
   read. The projects with Claude Code sessions here are offered to fill it in. The name is
   the repository's unless you type one, and the sessions read are the ones Claude Code ran in
   a folder whose name holds it, in either case (`~/.claude/projects`). The snapshot is
   `origin/main` unless you give another branch, tag or commit. The judge is Haiku unless you
   pick Sonnet.
2. **Check what it would read.** The page says what it found: how Claude Code is signed in,
   the snapshot's commit and how many code files it has, the sessions and the folders they are
   in, and whether the project's pull requests and Codex threads are read too. No model is
   asked by this, and nothing is sent. What keeps a map from being made is said here: no such
   folder, not a checkout, no such snapshot, no sessions by that name, or Claude Code not
   signed in.
3. **Make the map.** Tick that the sessions are yours to send, and start it. The page shows
   what the prototype says, how many answers have come back and what Claude Code says they
   cost, with a **Stop** button. When it ends, its three pages open inside these pages, under
   the same bar.

What holds for a map made here:

- **Where the sessions go.** Their text goes to Anthropic, through Claude Code, under the
  login Claude Code has on this machine: what Anthropic keeps of it follows that login, as
  for [a judge reached through Claude Code](#a-judge-reached-through-claude-code). Nothing
  goes to Docent, and nothing is uploaded anywhere else. The prototype is started with what
  such a judge is started with: none of this page's keys, no key that would be billed in
  place of the login, and none of the account's connectors or memory.
- **What it costs.** On a Claude plan it draws on the plan's usage. The prototype's notes
  give about $6 at list price on Haiku for 11 sessions with about 660 human turns. A map
  stops by itself when Claude Code's figure for its answers passes the pages' limit
  (`--max-usd`, $50 unless given).
- **Nothing is asked twice.** The prototype keeps each answer in the map's folder. Stopping
  loses none of them, and making the map again asks only what has no answer: the sessions
  that are new, and the calls that failed. An answer cut off while it was being written is
  set aside and asked again: by itself the prototype would fail on that file each time.
  Another judge's map is another folder.
- **It stops with the pages.** The prototype runs as a program of its own. Stop, the limit
  and the end of the pages each stop it together with every call it has going: a map is
  never left asking a model with nobody there. A call that doesn't stop when asked is killed
  five seconds later. While a map is being made no other is started, and no judge is asked
  through Claude Code.
- **Where it is kept.** Under `oversight-maps/` in the data folder, a folder a map, named
  for the project and the judge, with a mark of which project it is: two projects of one
  name don't share a folder, and one project has the same folder from every clone of it. It
  holds the sessions' text and the judge's answers, so it stays out of git and on this
  machine: only the headline numbers are safe to pass on. A map the prototype's own command
  wrote into that folder (`--out`) is listed too.
- **Its pages are boxed in.** They are the prototype's own, with scripts of their own, and
  they show the sessions' text. Their address holds a key made anew each time the pages
  start, so a page of another site can't load them. Each runs as a site of its own
  (`sandbox`), which can reach nothing of these pages, load nothing but the map's own files
  and send nothing anywhere. That is also why the strip above a map's page stops marking
  where you are once a link inside it is followed.

This is for the app on your own machine: `create_app(..., maps=False)` leaves it out, and a
hosted app isn't given it. It needs the prototype in the checkout (`explore/`) and Claude Code
signed in. Two layers of the map need more, and are left out without it: the project's pull
requests (how long each was open, and whether an AI reviewed it) need the `gh` command,
signed in, and a GitHub remote; Codex threads need `zstd`. By hand the prototype doesn't run
without `gh`: the page gives it one that says no.

Not built: a map from sessions brought in through these pages (a file, or a public GitHub
repo), which would need that project's code as well; and a map to show other people, made
from SWE-chat sessions with their details scrambled. Whose sessions either may be made from
is the PI's to decide (#31, #134).

## Who sees the judge's labels

A rater who hasn't finished labeling a session mustn't see the judge's labels on it, as they
mustn't see another rater's.

- A page names a session by its row in the rater tool, as the tool's notes page does: Row 2
  (calibration) here is Row 2 (calibration) there. The rows are the rating queue's
  (`sampling/rating_queue.csv`), which are not in the order of the calibration pick. A
  session the queue doesn't list goes by its place in the run. No session ID is shown.
- Of the study's sessions, the form offers only the calibration ones, which every rater has
  finished.
- New sessions are open to everyone at the pages: the study samples from its own release, so
  no rater is asked to label them. If the rating queue ever comes to list one, it is treated
  as a queue session from then on.
- So are sessions brought in from a file or from GitHub, by the same reasoning and with the
  same exception. One that holds a session of the study isn't listed in the first place.
- A run on other sessions, made with `run-judge`, is listed with its cost, but its labels,
  reasons, score and the link to its Docent collection are hidden. So are its progress, its
  cost by reading and what wasn't sent: a verifier that was sent says its detector found
  something. How many readings failed or weren't sent is still shown, as a count: a reading
  goes unsent when what it builds on failed or wasn't asked for, whatever that would have
  found.
  `uv run judge-ui --all-sessions` shows the rest: that is for someone who isn't rating
  those sessions.
- A session's words beside its labels, and its own page, are shown only where its labels
  are: the page holds both.

On your own machine this guards against seeing something by accident. It is not a lock: the
run's files are in your data folder. A hosted version can enforce it, because it knows who is
signed in and what they have finished.

## Hosting it

`add_judge_routes(app, place, prefix=...)` puts these pages in another app. The app passes a
place of its own (`judge_ui/place.py`), which says who is at a page and which sessions'
labels they may see, where the runs are kept, how a run is started, and what one may cost.
`Place` itself is your own machine, as above. A place's `pool` is its list of new sessions
(`judge_ui/pool.py`), or `None` where there are none. Its `own` is its list of sessions
brought in (`judge_ui/own.py`) and its `github` where repos are asked (`judge_ui/github.py`):
both `None` unless the app gives them, since a hosted app would first have to say whose each
session is. Its `session_rows` hands back a session's converted messages, for the words beside
the labels: a place that keeps them somewhere else reads them from there.

The app this is for is the hosted rater tool, which knows who is signed in and what they have
finished. Its place, and what it needs in AWS, come with the tool's hosting (#107).
