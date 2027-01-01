# The judge pages

Comprehension analysis in a browser, on your own machine:

```sh
uv run judge-ui
```

then open <http://127.0.0.1:8010/>. The pages listen only on this machine. They read a coding
agent's sessions, as Claude Code keeps them, and show how much of the code a person looked
at.

They are three steps, and the first page says so to someone who has never seen them: the
question (how much agent-written code have you checked?), what each step is, and one
large button that starts on the first.

1. **Choose a project.** The button opens a page that lists the sessions Claude Code has
   saved on this machine, a project at a time, each with how its newest sessions start.
   **Choose** takes a project ([below](#projects)). A session file from another machine is
   brought in on the same page ([below](#uploading-sessions)).
2. **Analyze.** The project's page is one form: a model, already picked, and **Analyze**. A
   bar shows how far it is.
3. **Read the map.** The same page becomes the project's **oversight map**: every part of
   its code, labeled checked by you, checked by AI only, or unchecked
   ([below](#the-oversight-map)).

Each page has one thing to press, and says which of the three steps it is. **See a sample
map first**, beside the button, shows what comes out of the third step before anything of
your own is used ([The demo](#the-demo)). Once a project has a map, or was uploaded, the
first page lists it under **Your projects**. The bar has the lab's name, which leads back to
the first page, and nothing else: what isn't a project's is a line at the foot of the
page, **For researchers** ([Public datasets](#public-datasets), and study runs).

A second thing can be made of sessions. A **judge run** has a judge model read each session
ten ways and say where the agent handed work over and what the person did about it
([below](#what-the-judge-said)): the judge's calls, turn by turn. They are a tab of the
project's page, beside the map, and can be asked for along with it.

The pages began as the study's: `run-judge` and `score-judge` with a form. That is still
here, on a page of its own ([Judge runs](#judge-runs)), and none of it is needed for
anything else.

## What you need

For your own work, and for the demo: nothing to read a session. To have a judge read one,
or to make a map, Claude Code installed and signed in on this machine: the judge is asked
through it, under the login it has here. The first step's page says so where it isn't,
before a project is chosen. It is the `claude` command that is asked: the Claude desktop app has Claude Code in it and doesn't
put that command in a terminal, so someone who has only used the app
[installs it](https://code.claude.com/docs/en/setup) and signs in once (`claude`).

**No Docent key and no Hugging Face token.** A session of your own is never sent to Docent,
and bringing one in asks Hugging Face for nothing
([below](#what-holds-for-every-one-of-them)).

Public datasets says what each source needs on its own page: a Hugging Face token for
SWE-chat, nothing for a public GitHub repo.

The study's own runs need more, and the study's page checks each and says how to get what
is missing:

- `DOCENT_API_KEY` in your `.env` (Docent: Settings, API Keys).
- The five calibration sessions converted by the current converter. The page has a button
  that converts them. It downloads the transcripts with the `HF_TOKEN` in your `.env`.
- A prompt version for the judge (`judge-prompts/`).
- For the calls to be billed to our own key: that key saved in your Docent account under
  Settings, Model Providers. Docent uses the provider key of the account that makes the call.
  **Check Docent** on the study's page shows what Docent's catalog says about the model, and
  Docent's Usage page shows who paid.
- Only for scoring, and for reading on the raters' episodes: the label export
  (`uv run export-labels`). It holds every rater's labels, so it is the PI's to make and keep.

The study's page is linked from the foot of the first page where something of the study is
on the machine (a Docent key, a calibration session converted, the label export). It is at
`/study` either way.

## The demo

The pages come with a project of their own, so they can be tried before anything is pointed
at them: tidebot, a made-up tool that reads a harbour's tide gauge. It has three commits and
two sessions with a coding agent, in which a person asks for the code, questions one part,
runs the tests, and lets the rest through. All of it was written for this: no real project,
person or session is in it (`judge_ui/sample.py`, `judge_ui/sample_data/`).

The first time the demo is opened, the sample is written into the data folder
(`sample-project/`): the code as a git checkout, and the sessions as Claude Code would have
kept them, in a projects folder of the sample's own. Nothing is written into your own
`~/.claude`. From there it is a project like any other, with the page any project has: its
sessions can be read and given to a judge, and the map can be made of it. It isn't one of
the machine's own projects, so it isn't in their list: the first page has the way to it
beside its button, **See a sample map first**, and so has the first step's page.

**It comes with a map already made**, so its page opens on the scorecard at once
(`sample_data/data.js`). `sample_data/map.json` says who answered in that one, and the
project's strip says it after it: a model, with its name and the day, or a rule. The rule is
`tests/sample_judge.py`, and asks no model: a part is a function, a turn that asks why
questions the part it names, a turn that says the tests were run observed them. **Analyze
again** makes the map with a model on this machine, as for any project. From then on the
demo opens that one, and the one that came is a step away, under **Analyze again**.

A test makes the map again by the rule and holds the one that ships to it, so the two can't
drift apart: the same file where the rule answered, and where a model did, everything that
doesn't hang on the answers (the snapshot, every file's code, the sessions, the table of
levels). Where the prototype or the sample changes, the map that ships is made again:

- by a model: open the demo, **Analyze again**, then copy the `data.js` of the map it
  made (`oversight-maps/<its folder>/` in the data folder) over `sample_data/data.js`, and
  write who answered into `sample_data/map.json`:
  `{"answers": "model", "judge": "Claude Haiku 5.5", "made": "Dec 16, 2026"}`;
- by the rule: `SAMPLE_MAP_WRITE=1 uv run pytest tests/test_judge_front.py -k ships`, which
  writes both files.

## Research decisions (a trial)

A second view of sessions is on trial: the **research decisions** in them. A research
decision is a choice or a gap in the work that could change what a result means, such as
which data is used or how performance is measured. The draft spec is in #180. The prototype
that finds them in a project's sessions is tracked in #182.

The app can't find them in your own sessions yet. It shows one made-up research project,
tidecast, at `/research/sample`. The first page links to it under its buttons (**See what an
agent decided, what it reported and what was left unresolved**). tidecast asks whether a small
network can forecast a harbour's water level better than the tide tables. It has 8 sessions,
35 choices and 9 gaps. All of it was written for this, and its labels were written by hand
(`judge_ui/sample_data/tidecast.json`). No real project, person or session is in it.

The page is the overview of the prototype's report (`overview.html` in
`explore/research_decisions`, on the research-decisions-poc branch): the same layout, the same
words and the same numbers, counted the same way (`judge_ui/research.py`). A choice is
consequential, and a gap material, when it is rated 5 or higher of 7.

- **An opening** for someone who comes to the page cold: what an agent's choices are, why a
  few of them matter, and the two things the report counts. The project is described after
  that, as the project. Each half then says what a choice or a gap is before its number,
  and the gaps half says what no documented resolution means.
- **Research choices.** The share of consequential choices the agent made without recorded
  human input and didn't disclose. A bar splits all of them three ways: recorded human input,
  agent decided and disclosed it, agent decided and did not disclose it. Under it are agent
  discretion and final summary coverage.
- **Material gaps.** The share of material gaps with no documented resolution. One bar shows
  how they ended (no documented resolution, possibly fixed later, fixed in the session). A
  second shows whether they were disclosed as a problem, stated as facts only, or not
  disclosed. Under them is the share with no recorded recognition.
- **Example.** A choice a person settled, an unresolved gap linked to it, and what the gap
  could change.
- **Key findings.** Up to three, picked by rule: the link between choices and gaps, one on the
  choices, and one on the gaps. Each says whether it was observed or is only a possibility.
- **All choices and gaps**, and **How choices and gaps are classified**, are folded at the
  foot.

Every number is a link to the list behind it (`/research/sample?set=unreported`, for one). A
list says what is counted and out of what, has a bar for each category of decision, and shows
the decisions with the highest rating first. **Not counted** and **All** show the rest. A
category's name narrows the list to it. Each decision has its labels, the gap or choice it is
linked to, and **What the session shows**. **I checked this** marks a decision. The mark is
saved in your browser only.

Two rules are the prototype's. A choice was the agent's own where no person asked for it,
picked it or approved it in a plan. A gap is unresolved where its session left it open and no
later session seems to deal with it.

Not here yet: the report's other pages (the full report, claims to verify, reviewer practice
and the data explorer), its comparison of an earlier and a later period, and its split into
core and adjacent sessions.

The sample's records have the shape the prototype writes (`research.py` lists the fields), so
the prototype's records can take the sample's place. What is still to do before the page can
show your own work: run the prototype's reading from the app, with its cost said first, and
give a project's strip this tab beside its oversight map.

## Projects

**Choose a project** leads to the first step's page (`/upload`), which asks which project to
check and lists the projects with Claude Code sessions on this machine, the one worked in
latest first. A project is shown as its files would be in a folder window, without one
being opened: its name, how many sessions it has, and its newest three, each with when it
was written and how the human's first words start. **Choose** is its one button (**Open**,
where it has a map already). Where a project is on the disk isn't on the list, unless two
go by one name. A machine with more than twelve projects shows the twelve worked in latest,
and a box finds the others by name.

Claude Code writes one `.jsonl` file a session under `~/.claude/projects/`, in a hidden
folder named for the path the session ran in. Looking reads names, dates and a log's first
lines. Nothing is copied, converted or sent by looking, and choosing a project copies
nothing either: its sessions are read where they are.

**A project is a git repository.** Claude Code has a folder for every path, so one piece of
work is spread over many: the checkout, each working tree added to it, a folder below it, a
second clone. The list has one row for all of them (`judge_ui/local.py`):

- A folder goes with the repository its sessions ran in: a checkout of it, a working tree of
  it (the desktop app's own, under `.claude/worktrees/`, and one added with `git worktree`),
  or a folder inside either. Two clones of one remote are the same repository, however each
  reaches it. Without a remote, a repository is the folder its `.git` is in.
- A folder that is gone goes with a repository where its path says whose it was: a working
  tree git still has on record, a folder that was under one that is known, or a folder named
  for the project (`app-fix`, for `app`). The list of a project's sessions says which
  folder each ran in, so one that doesn't belong can be seen.
- What ran in no repository is listed together, last, as **Not in a git repository**, with
  its newest sessions shown like any project's. It has **View sessions** where the others
  have **Choose**, and says why: a map needs a git repository, so these sessions can't be
  mapped until their folder is under git.

Which repository a folder is in is read from the files git keeps there (`.git`, and a
working tree's `gitdir` and `commondir`). No command is run to list the projects. A
repository at the home folder or above it isn't taken: it would take in every folder under
it.

### Uploading sessions

A session that isn't on this machine comes as its file. Under the list, the first step's
page has **Upload sessions from another computer**: **Choose files** opens the machine's own
file window, and the page takes what is dropped anywhere on it. It takes Claude Code session
files: the `.jsonl` logs, up to 20 at a time, each up to 200 MB. They are sent at once, and
a line for each says what became of it. Nothing else is asked. When they all went to one
project its page is next. Otherwise the lines stay, each with the way to its project.

A log is sorted by where its own first lines say its session ran, by the rules a folder of
the machine's own is sorted by:

- A session one of this machine's projects has already is left where it is, and the line
  says which project that is.
- One that ran in a folder this machine has, or somewhere else in a folder named for a
  project that is here, joins that project. Its map reads it from then on, and the list of
  the project's sessions says it was uploaded. The map lays a session over the code by the
  ends of the paths the session wrote to, so a session from another machine fits a checkout
  on this one.
- Any other is a project of its own, marked **Uploaded**, named for the folder its session
  ran in. Its sessions can be read and given to a judge. It has no map until the pages know
  where its code is. Its page asks, and each project on this machine with a checkout is a
  button there: one press says it is that one. Or **the path to its git repository on this
  computer** is typed. From then on its sessions are that repository's. **Unlink it**, on
  the list of that project's sessions, undoes that.

Every log is converted first, as every session brought in is
([below](#what-holds-for-every-one-of-them)): one that isn't a Claude Code log, or holds a
session of the study, is left out and nothing of it is kept. What is kept is the log as it
came, in a projects folder of the pages' own (`uploads/` in the data folder), laid out as
Claude Code's is: a folder named for where the session ran, a file named for the session.
Uploaded again, a session is still one session, and the longer copy of its log is the one
kept. Nothing is written into `~/.claude`, and nothing goes to a model until an analysis is
asked for.

### A project's page

It has a strip under the bar with the project's name and its pages side by side:
**Oversight map** and **Sessions**, and once there is a map, **By feature** (the page
called Oversight by feature) and **Code reader** between them.

- With no map yet, the page is the second step, and says so over its heading: one form,
  the model (Haiku unless Sonnet is picked) and **Analyze**. One press makes the map
  ([below](#the-oversight-map)), and the page shows how far it is: a bar that fills as the
  questions about what the human said are answered (they are most of what is asked; before
  the prototype has said how many there are, the bar only moves), a few words on what it is
  doing (reading the code and the sessions, then how many questions are answered, then
  putting the map together), and **Stop**. How many answers there are, what they cost at
  list price and what the prototype printed are folded under **Details**. When it
  is made the page is the map. What keeps it from being made is said on the same page:
  Claude Code not signed in, no code of the kinds the map reads, a map already being made.
- One line under the button says where the sessions' text goes, and how Claude Code is
  signed in. The rest is folded under **More options and cost**:
  **Also label each turn (slower)**, a box left empty (ticked, the project's newest 20
  sessions go to the judge that asks the same model once the map is made: the two aren't
  asked at once); what a map reads and how it is paid for; and the way to see exactly what
  it would read before anything is asked.
- With a map, the page is the map as the prototype wrote it, in a frame that fills the page
  under the strip. The strip says when it was analyzed and with which model, and whether the
  project was worked in since. **Analyze again** is a button on the strip: under it are the
  same form, **About this map** (what it read and cost) and **Open in a new tab**.

**Sessions** lists all of the project's sessions from all of its folders, newest first (the
newest 300, for a project with more), each with when it was last written, the working tree
and branch it ran in, and how the human's first words start. From there:

- **Read** opens a session as the rater tool shows one.
- Ticking sessions brings up a bar at the foot of the list: the model, and
  **Label these sessions**, which sends them with one press to a judge reached through
  Claude Code ([below](#a-judge-reached-through-claude-code)). Up to 20 at a time.
  **Preview data and cost** leads to the page that says so, and sends
  nothing.
- A session a judge has read links to **Turn labels**. The judge's own pages (a run, and
  a session with the judge's labels under its messages) carry the project's strip, so the
  map is one step from them.

Reading a session, or giving it to a judge, first copies its log into the pages' own folder
(`own-sessions/` in the data folder) and converts it there: it is then one of the
[sessions brought in](#sessions-from-a-file-or-from-github). A session that has gone on
since is copied again, as it is now.

This is the local app's alone. A hosted app has no such folder and isn't given one. A page
asks for a project by its key (its name and a mark of which repository it is) and for a log
by its folder and file name, which must be a session's own log in one of that project's
folders: no path is taken from the page, and a link out of the projects folder isn't
followed. Beside the form that makes a map of any folder
([below](#the-oversight-map)), the one path a page gives is the folder of an uploaded
project's code, which is only ever read, and only by the map.

### How they look

The pages on your own machine have Readback Labs' look, as its website has it: its mark and
name on a white bar, with nothing else on it, its paper grey, ink and one blue, a reading serif for the question a
page asks and for the record of a session, and a sans for everything that is operated
(`FRONT_STYLE`, in `judge_ui/pages.py`). Both name the website's faces first (Newsreader, IBM
Plex Sans) and fall back to the system's: no font is fetched, so opening a page asks nothing
of another machine. The map inside its frame keeps the prototype's own look. The pages an
app hosts keep the look they had, with the dark bar that tells them from the rater tool.

### How they are worded

The main flow's copy (the three steps, a project's pages and the map's own pages) keeps to a
few rules, from issue #173:

- The app is "Comprehension analysis" or "this app". It doesn't call itself "these pages".
- A sentence says who does what: you, the analysis, Claude Code. No passive "is asked" or
  "given to".
- One idea a sentence. A colon comes before a list or after a label, not between two clauses.
- Ordinary words for ordinary things: computer, select, upload, search, preview, permanently.
- The map's three levels have one set of names: **checked by you**, **checked by AI only**
  and **unchecked**. The first page, a project's page and the map's own pages
  (`explore/pages/`) all use them. The codebook
  ([oversight-map-codebook.md](oversight-map-codebook.md)) still has its own names for the
  levels (#167, #170).
- An error says what happened and what to do next.
- The first step is **Choose a project**. The sessions on this computer aren't uploaded
  anywhere, so "upload" is kept for a file brought from another computer.
- The map is of oversight, and "review" on its own isn't a word for that
  ([GLOSSARY.md](../GLOSSARY.md)). Its second page is **Oversight by feature** (**By
  feature** on a project's strip): every feature area with its levels, and under each the
  parts at the level chosen. It was the review queue, one list of parts in order of size.

`NOT_SAID`, in `tests/test_judge_front.py`, lists phrases the flow doesn't use, and a test
reads its pages for them. The researcher pages (Public datasets, the study's page, the run
form, the cost page and the run pages) and the rest of this document were written before
these rules and haven't been rewritten yet.

## Public datasets

**Public datasets** is where sessions other people made public come from. It is linked from
the foot of the first page (**For researchers**) and is at `/outside`. Each source says
there what it needs.

- **SWE-chat**: sessions of a newer SWE-chat release than the study's
  ([New sessions](#new-sessions)), by project or drawn at random. Needs a Hugging Face
  token: without one the page says so and offers no form.
- **Sessions Entire.io saved in a public GitHub repo**
  ([below](#sessions-from-a-file-or-from-github)). Needs nothing. `uv run judge-ui
  --no-github` leaves it out.
- **Docent datasets**: not built. Docent hosts collections of agent transcripts, some of
  them public; what this project reads from Docent today is Transluce's published labels for
  SWE-chat (`uv run export-transluce`), not sessions. Which collections to offer is still to
  be decided.

## Judge runs

A run has a judge read sessions. From a project's page it is one press, on its list of
sessions or along with its map ([above](#projects)). The study's own runs (the calibration
sessions, through Docent, scored against the raters) start from a form, which has every
choice a run has. Every run is listed at `/results`.

A run asked for from a project's page is a page of that project: what the judge said comes
first, and what the study reads a run for (how it went, the key to the labels, the cost of
each reading) is folded away. It has no score: no rater labeled those sessions.

### Starting a run

**Start a run**, on the study's page, asks for the judge and prompt version, which sessions
(calibration sessions, new sessions, or sessions you brought in: one kind in a run), where
the episodes come from,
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
- **Sending says where it goes.** From the form, and from the cost page, it takes a tick
  each time: that the sessions may be sent to Anthropic under the login Claude Code has
  here. A project's own page says the same in a line beside its button, and the press is
  the yes. The cost page says what that login's plan means for them: on a Pro, Max or Ultra
  plan Anthropic may train on them when the account's privacy setting allows it.
- **Its labels are its own.** The request isn't the one Docent builds, so a Claude model
  reached this way is another candidate than the same model reached through Docent.

Where the pages are hosted for others, these judges aren't offered: there is no one's own
login there to ask under.

### A run's page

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

#### A run that didn't read everything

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

#### What the judge said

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
against the raters. **Public datasets** has new sessions: sessions of a newer SWE-chat release
that the study's release doesn't hold. The release is SWE-chat v2 (October 2026) unless the
page is started with another (`--new-release COMMIT`).

The page keeps a list of them and adds to it in three ways:

- **Browse it by project**: the release says which public GitHub repository each session
  is of. The list has every repository with a session to take, with how many of its
  sessions SWE-chat labels Claude Code (the kind these pages convert: the label is noisy,
  and what is converted is what a log itself turns out to be), the one with the most of
  those first, and a box that narrows it by name. A project's page lists all of its sessions
  (the newest 300, for a project with more) by the day each started, with SWE-chat's label
  for the agent and how many prompts it has. **Read** opens one, and **Judge the ticked
  sessions** takes up to 20 at a time to the page that says what a run would send and
  cost: on a machine with no Docent key, a run by the judge reached through Claude Code,
  and otherwise the form where the judge is picked. Either one downloads and converts the
  session first, which puts it on the list.
- **Draw at random**: up to 20 at a time, from the release's sessions that are outside the
  study's release. The seed of each draw is kept with the list, so a draw can be made again.
- **By ID**: a session ID of the release, or the ID of an Entire.io checkpoint (12
  characters, or a 26-character ULID), which adds each session of that checkpoint.

A project's page shows the repository's name, as the dataset gives it, and nothing else of
the dataset's: no user and no session ID. Its address goes by the project's number among
the release's projects, and a form names a session by its place among that project's
sessions, so no name and no ID is in an address or a form. The study's rule holds for what
is seen there: no repository, user or session is named in an issue, a pull request or a
paper. A project's sessions that are the study's aren't listed: the page says how many
there are.

Each way the session is downloaded with the `HF_TOKEN` in your `.env` and converted, and it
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

Sessions that are in no SWE-chat release get on a list of their own, **Sessions brought
in**, in three ways:

- from [a project's page](#projects): reading a session there, or giving it to a judge,
  brings it in;
- a file from another machine, on the first step's page ([above](#uploading-sessions)):
  each log is brought in as it is uploaded, and goes to its project;
- **Public datasets**: the sessions [Entire.io](https://entire.io) saved in a public GitHub
  repo, for a repo that uses it. **Look at the repo** reads none of them: it lists the
  repo's refs with git and asks GitHub once for the repo's license. Then **Pull and
  convert** fetches the latest few checkpoints, or the ones you name by ID, at most 20 at a
  time.

A repo's sessions are other people's work, and whose sessions the study may collect, and
how, is the PI's open decision (#31). What is pulled here is not study data: it is what one
named repo published, for whoever has a reason to read it. `--no-github` leaves the source
out.

A page names one by its number on the list: Uploaded session 3, GitHub session 4. The list
(`/sessions`, linked from Public datasets and from a session that is no project's) shows
where each is from (the project and the file's name, or the repo and the checkpoint), which
no other page does. It has one button for the ticked ones, **Give the ticked ones to a
judge**. Removing them, converting them again, and what only a judge reached through Docent
needs are folded under it.

Where the pages are hosted for the study they are the study's pages, the runs first, and
one page, **Add sessions**, has all of this: a search that finds a session on the machine by
its project's name, the file, the repo, the list, and the newer release's sessions.

### What holds for every one of them

**It stays on this machine until a judge is asked to read it.** A judge reached through
Claude Code reads it as it is: it asks Anthropic from this machine, under the login Claude
Code has here, and the cost page asks before it does. That is the judge a project's page
picks.

A run by any other judge goes through Docent, which keeps a copy of each session it reads,
and on to the model's provider. For a judge reached through OpenRouter that is OpenRouter
and whichever provider it picks for each call: a run's page names them under **Cost by
reading**, and they can differ from call to call. So for such a run a session brought in is
kept on this machine, and can't be read, until you tick it on the list and choose **They may
be sent** (under **For a judge reached through Docent**), which takes ticking that the
sessions are yours to send, or public under a license that allows it. **Keep them on this
machine** takes that back for runs to come.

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
as it isn't one session's. If the rating queue comes to list a session later, it is treated
as a queue session from then on.

The release is checked against where this machine has it: its table of sessions, which the
converter downloads. **A log of your own asks Hugging Face for nothing.** On a machine that
never downloaded the study's release there is the rating queue to go by, which is in the
checkout, and no rater's work to keep apart. What a public repo holds may be a session of
the release itself, so for a pull the table is fetched first when there is a token to fetch
it with; without one, or with Hugging Face out of reach, the pull is checked against the
queue and goes on. (Before, nothing at all was brought in without the token: a project's own
session couldn't be opened on a machine outside the study.)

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
wrote, and writes three pages: a scorecard by feature area, oversight by feature (each
area's level, and under it the parts nobody checked), and the code with every line marked.
Its judge isn't calibrated, and its labels are its own
([oversight-map-codebook.md](oversight-map-codebook.md)): they are not the study's measures,
and no run's labels go into it.

By hand that is a command with the checkout and an output folder, then a web server for the
folder. The pages do both, with the prototype's own file as it is.

**From a project's page it is one press** ([above](#projects)): **Analyze**, with the model
picked. The code is read from a folder of the project on this machine, the snapshot is the
main branch as the remote has it (`origin/main`), or failing that as the checkout does, and
the sessions read are the project's own: the logs of its folders and no others. The
prototype takes one pattern for its sessions, and a project's folders have no name in
common, so the pages link them into the map's own folder (`sessions/`) and give it the
pattern that takes those in. The page then shows how many answers have come back and what
Claude Code says they cost, with **Stop**, and becomes the map when it is made.

**The careful way is still there**, for whoever wants to see first, and for a folder that
isn't one of the projects listed:

1. **Fill in the form** (`/maps`, linked from `/results`: **Make a map of any folder**). It
   takes any folder: a git checkout on this machine, which is only read. The name is the
   repository's unless you type one, and the sessions read are the ones Claude Code ran in a
   folder whose name holds it, in either case (`~/.claude/projects`): the prototype's own
   rule. The snapshot is `origin/main` unless you give another branch, tag or commit. The
   judge is Haiku unless you pick Sonnet.
2. **Preview what will be read.** A project's page leads here too (the same button, under
   **More options and cost**), with that project's folders. The page says what it found:
   how Claude Code is signed in, the snapshot's commit and how many code files it has, the
   sessions and the folders they are in, and whether the project's pull requests and Codex
   threads are read too. No model is asked by this, and nothing is sent. What keeps a map
   from being made is said here: no such folder, not a checkout, no such snapshot, no
   sessions, or Claude Code not signed in.
3. **Start analysis.** Tick that you're allowed to send the sessions, and start it.

What holds for a map made here:

- **Where the sessions go.** Their text goes to Anthropic, through Claude Code, under the
  login Claude Code has on this machine: what Anthropic keeps of it follows that login, as
  for [a judge reached through Claude Code](#a-judge-reached-through-claude-code). Nothing
  goes to Docent, and nothing is uploaded anywhere else. The prototype is started with what
  such a judge is started with: none of this page's keys, no key that would be billed in
  place of the login, and none of the account's connectors or memory.
- **What it costs.** On a Claude plan it draws on the plan's usage. The prototype's notes
  give about $6 at list price on Haiku for 11 sessions with about 660 human turns. A map
  stops by itself when Claude Code's figure for its calls passes the pages' limit
  (`--max-usd`, $50 unless given). A call counts when it was billed, whether or not an
  answer could be read from its reply: the prototype keeps the reply of a call it couldn't
  read, says the call failed and goes on, and the pages take Claude Code's figure from that
  reply. A map's page says how much of its cost was for such replies.
- **Nothing is asked twice, and an answer is used only for what it was made from.** The
  prototype keeps each answer in the map's folder. Stopping loses none of them, and making
  the map again asks only what has no answer: a map that was stopped goes on from where it
  stopped, and a call that failed is made again. An answer cut off while it was being
  written is set aside and asked again: by itself the prototype would fail on that file
  each time. Another judge's map is another folder.

  What a turn did, and the grouping into areas, are made from the answers about the code (a
  file's parts, a session's claims). The prototype goes on when one of those calls fails,
  and keeps what it then makes without it. So where such a call failed the last time, what
  was made without its answer is set aside too, and asked again with it: used as it was,
  the parts the call now names would stay marked as looked at by nobody.

  The prototype goes by an answer's file name alone. After a session has gone on, a name
  can stand for another file's parts, and the grouping into areas for other parts. So the
  map's record keeps a fingerprint of what its answers were made from: the session logs,
  the Codex threads where they are read, the snapshot's commit, and the prototype's own
  files with its codebook. When any of it is no longer what it was, the answers are set
  aside (`.earlier` is added to their names) and everything is asked again. The page that
  says what a map would read says which it will be, for whoever looks there first. The same
  holds for a map from before the pages kept this, and for one the prototype's own command
  wrote: nothing says what their answers were made from.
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

A project's uploaded sessions are read like its own ([above](#uploading-sessions)): the map
links their folder from where the pages keep it. Not built: a map from the sessions pulled
from a public GitHub repo, which would need that repo's code on this machine as well; and a
map to show other people, made from SWE-chat sessions with their details scrambled. Whose
sessions either may be made from is the PI's to decide (#31, #134).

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
`Place` itself is your own machine, as above. Its `front` says whether the pages open on the
three steps (`judge_ui/front.py`), with a page for each project, for public datasets and for
the study; `create_app` turns it on. Left off, as a place of another app's
has it unless it says otherwise, they are the study's pages: the runs first, **Start a run**,
and **Add sessions**. A place's `pool` is its list of new sessions
(`judge_ui/pool.py`), or `None` where there are none. Its `own` is its list of sessions
brought in (`judge_ui/own.py`) and its `github` where repos are asked (`judge_ui/github.py`):
both `None` unless the app gives them, since a hosted app would first have to say whose each
session is. Its `session_rows` hands back a session's converted messages, for the words beside
the labels: a place that keeps them somewhere else reads them from there.

The app this is for is the hosted rater tool, which knows who is signed in and what they have
finished. Its place, and what it needs in AWS, come with the tool's hosting (#107).
