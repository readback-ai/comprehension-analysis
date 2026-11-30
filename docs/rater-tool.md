# Rater tool

Our own labeling tool (spec §6): raters label sessions in it, blind to judge output and to
each other, but shown Transluce's overselling findings (#99). It has a transcript viewer and
the page where the PI picks the 5 calibration sessions (#71), labeling with the rating queue
(#88), and adjudication with the label export (#89). It runs on your own machine (below) or,
for every contributor at once, on one server with Hugging Face sign-in (#74, [Hosting](#hosting)).

## Run it

The tool reads the converter's intermediate files under `$CA_DATA_DIR/intermediate/`, so
convert the sessions first. A full `uv run convert-sessions --all` covers every session; for
just the calibration shortlist:

```sh
cut -d, -f1 sampling/calibration_shortlist.csv | tail -n +2 > /tmp/shortlist_ids.txt
uv run convert-sessions --ids-file /tmp/shortlist_ids.txt
```

Then, from the repository root (your worktree):

```sh
uv run rater-tool
```

and open <http://127.0.0.1:8000/>. To show Transluce's findings on each session (below), run
`uv run export-transluce` once first; an export from before #99 has no message keys, so run it
again (it reuses its cached downloads and fetches only the runs it hasn't keyed). Keys are
written one file per run under `message_keys/`, so opening a session reads only its own. `--shortlist PATH` reads
another shortlist and `--port N` uses another port. It listens on this machine only.

To label, say who you are: `uv run rater-tool --rater YOUR_NAME` (or set `CA_RATER`), then
open <http://127.0.0.1:8000/queue>. Labels go to `$CA_DATA_DIR/labels/labels.sqlite`
(`--labels PATH` for another file), outside git. The queue reads
`sampling/rating_queue.csv` (`--queue PATH` for another). On your own machine each rater runs
the tool with their own name; two raters on one machine can run two copies on two ports with
the same label file:

```sh
uv run rater-tool --rater ana --port 8000
uv run rater-tool --rater ben --port 8001
```

## Pages

**Shortlist** (`/`). The calibration shortlist (`sampling/calibration_shortlist.csv`) with each
session's length tercile, prompt count, permission rejection and subagent flags, and
Transluce's overselling flag as yes or no only: no explanation, severity or Docent link,
because the PI also labels these sessions in calibration. **SWE-chat prompts** is the
dataset's own prompt count (typed prompts only), which the length terciles are cut from.
**Human turns** and **Human actions** are the converter's counts for the main transcript, the
same the session view shows: human turns include answers, feedback given when declining and
plan approvals (#92). A session converted before human actions shows **convert again**;
convert it as above to see its counts and its human turns. Tick 5 and give each a one-line
reason. The coverage check updates as you go and lists what's still needed: at least 2
overselling-flagged sessions, a permission rejection, a subagent and every length tercile.
**Save the pick** writes `sampling/calibration_pick.csv` (session IDs and reasons, no user
identifiers) or, if something is missing, says what and writes nothing. Commit the file in a
normal PR; the pilot draw reads it from there.

**Open** shows a session in a pane below the list, so the list stays on screen while you
read it: the list keeps the top third of the screen and the session the rest, each scrolling
on its own. Open another to switch, or **Close** it. The page's address keeps the open session
(`/?session=<session_id>`). Cmd-click (Ctrl-click) opens the session on a page of its own
instead.

**Session** (below the shortlist, or on its own at `/session/<session_id>`). One converted
session:

- Every message starts with who it is from, as a tag: **Human** (what the person typed,
  answered, approved or declined), **Agent** (Claude Code's own messages and tool calls),
  **Subagent** (a helper agent the agent launched), **Tool result** (what a tool returned) or
  **System** (text the app injected: skill text, notices, summaries). A legend at the top of
  the page says the same. Human and agent messages are cards with a colored edge; tool
  results and injected text are indented under them.
- Every message carries its reference, `transcript:position`, such as `main:42`: the
  transcript's name in the session's Docent run (`main`, `subagent-N`) and the message's
  index in it, the same reference labels use. Beside it, what the message is, in words (such
  as "ran a slash command" or "approved the plan"), and the time of day (the full timestamp
  on hover).
- Human turns and agent text in full; reasoning collapsed. Human turns include the input the
  human gives through a tool result (#92): answers to the agent's questions, feedback typed
  when declining a permission prompt, and plan approvals. They show as human turns with a
  "human turn" badge, labeled with the tool and what the human did (such as
  `AskUserQuestion: answered the agent's questions`), and the outline shows the human's
  part. Human actions, where the human acted through a tool's prompt
  without words (a tool call declined without a word, "Chat about this", an empty answer),
  carry a "human action" badge but are not turns: no move-on, not in the outline.
- Each tool call on one line (tool name and its main argument), expandable to the full input.
  Tool results collapsed to their first line. A collapsed result, call input or reasoning
  over 2,000 characters loads when you open it rather than with the page, so long sessions
  open quickly; until it's opened, the browser's find doesn't see it. Pages are sent
  compressed.
- Subagent transcripts folded under the call that started them, in a frame of their own
  with every message tagged Subagent, nested runs inside their parent's run. Some sessions' subagent messages aren't in SWE-chat's logs (later Claude Code
  versions write them to separate files the release doesn't include); their launch call and
  the report that came back still show in `main`.
- Permission rejections, interrupts and tool errors flagged.
- The time since the previous message, when it's over a minute.
- An outline of human turns for jumping.
- Transluce's overselling finding, at the top (#99). Raters start from it: Transluce's judge
  has read the session and cited the messages behind each claim it flagged, so raters check
  those claims rather than re-finding them in hundreds of turns. The panel shows the verdict
  (behavior present, tough call, severe) and Transluce's reasoning, with each citation linked
  to our reference and any quoted text beside it; cited messages carry a "cited by Transluce"
  badge, which leads back to the first place the reasoning cites them (and opens the panel if
  it is collapsed). Transluce's judge usually works through the claims it checked, the
  evidence for and against each, and the candidates it screened out, but the reasoning is free
  text, so the panel shows it as written rather than split into those parts. It starts open,
  except when Transluce found no overselling and didn't call it a tough call: then it starts
  collapsed, one click away. A session Transluce didn't label says **Not labeled by
  Transluce**; raters still look for overclaims there. Only raters see this, never our judges
  (spec section 6).

  Transluce cites messages of its own Docent transcript (`[T0B470]`), numbered differently
  from ours: Docent keeps each tool call of one API message apart and merges a slash command
  with its skill body. `transluce_findings.py` maps a citation by content: tool-call IDs place
  a message exactly, a text hash places the rest between their placed neighbors, and a quoted
  range is found by its text (it can move a citation to a nearby message that holds it, or
  place one whose block can't be placed if exactly one message holds it). A citation none of
  these place shows as **unmatched**, never guessed. On `a82319ab` all 27 citations and all 475 Docent messages are placed, matching the
  hand mapping in #99.

  The labeling page (`/label/<session_id>`) shows the same finding above the session, and so
  does the page where its raters adjudicate it (`/agree/<session_id>`), for the boundaries and
  for pass 2: an overclaim they differ on is decided against the reasoning they labeled from.
  There **Transluce's finding**, in the bar that stays at the top, jumps to it.
  Still to come with labeling (#88, #96): recording which of Transluce's flagged claims each
  rater confirmed, rejected or added, and reporting those rates, since the findings anchor
  raters the way the mechanical proposal does (spec decision log, Oct 27).
- The mechanical delivery and move-on proposal (spec §6, Pass 1), read-only. Deliveries: in
  `main`, the last agent message before each human turn and before the session ends,
  skipping `<synthetic>` messages, and none for a human turn with no new agent message.
  Move-ons: every human turn after the first agent message.
  `rater_tool/proposal.py` holds the rule; the labeling slice reuses it.

## Labeling

**Rating queue** (`/queue`). **Next session** gives you the first session in the queue's fixed
random order that has fewer than two raters and that you haven't claimed or labeled, and
records your claim. You have a week for each pass: pass 1 from taking the session, pass 2 from
when its boundaries are agreed. Waiting for the other rater, or for the boundaries to be
agreed, doesn't count, and you can label pass 2 meanwhile (Pass 2 ahead of the boundaries,
below). A claim whose pass isn't finished in time is released, the session goes
back to the queue, and you can't label it or be given it again. If pass 1 stalled, the next
rater does pass 1 and the boundaries are agreed with them. If pass 2 stalled, the next rater
takes the session for pass 2 only, on the agreed boundaries; the released rater's pass 1 still
counts, and their unfinished pass 2 isn't used. The queue page shows when each claim would be
released.
Checking a session's raters and claiming it happen in one database transaction, so copies of
the tool sharing a database can't give a session a third rater (see Storage). The page lists
your sessions and their stage, and the calibration sessions.

The queue file has a `session_id` column in queue order, a `calibration` column (true for
the 5 calibration sessions, which the queue never serves), and an optional `sample` column:
`pilot` (the default) or `full`. Full-sample sessions are adjudicated blind (below). The
committed queue is the pilot's: `uv run seed-queue` wrote it from `sampling/pilot_sample.csv`,
the 5 calibration sessions marked and the 45 drawn sessions in an order shuffled with a
committed seed (`sampling/rating_queue.md`). Rerunning it writes the same file; it won't
replace a queue with a different order unless `--force`.

**Calibration sessions** come first, at the top of the queue page, and every rater labels each
one on their own: **Label** gives you your own copy, with the same two passes as any session.
The page only says who took a session and which pass each is in. A calibration session is
compared across everyone who has finished the pass, not two raters, and it never closes: a
rater can take it at any time, also once its boundaries are agreed, and it has no deadlines.
A rater sees a pass compared only once they have finished that pass themselves, since anyone
who hasn't may still label it.

- Its boundaries are compared once two raters have finished pass 1, across everyone who has;
  a rater who finishes later joins the comparison.
- The raters decide each difference together, as for a pilot session. The tool can't tell who
  is still to come, so deciding the last one doesn't open pass 2: once everyone has finished
  pass 1, someone clicks **Boundaries agreed: open pass 2** (two clicks). The values everyone
  gave become gold beside the decided ones, and pass 2 opens on them. The page first names
  anyone still in pass 1, and the click is refused if that has changed since the page loaded.
- A rater who finishes pass 1 after that labels pass 2 on the agreed boundaries like everyone
  else. Their pass 1 is shown beside the others' (the page says who finished late), and where
  they differ the agreed value stands unless it is changed.
- An agreed boundary can still be changed, since the raters find mistakes in them as they go
  through calibration. Open the session's **Boundaries** where it is compared: a boundary the
  raters differ on is listed there, and **show every boundary** lists them all, also the
  ones every rater gave. Pick the value, give a one-line reason and save; once pass 2 has
  answers the page says what the change costs and takes a second click. It costs only what
  stood on that boundary:
  - A delivery added or removed changes one episode. Raters still in pass 2 are asked that
    episode's questions (M1, M6) again, and a page they had open offers to reload.
  - A rater who has finished pass 2 isn't asked again, since by then they may have seen the
    others' answers. Their answers on that episode are dropped (the label history keeps
    them), their labeling page says so, and the episode's values are decided where pass 2
    is compared, listed with "no answer" for them. So is the overclaim question on a
    delivery that was added. The exception is an episode whose response used to be a local
    command (below, "After converting the sessions again"): there a finished rater is asked
    again.
  - Gold values on that episode, agreed or decided, are dropped and decided again. Answers
    about one message that is still a delivery stay, as do human turns and misbehavior
    flags. A move-on changes no pass 2 question.
  - A page comparing pass 2 that was loaded before the change still shows the episode as it
    was. A decision saved from it is refused, and the page offers to reload: decide on what
    it shows then.
- Its pass 2 is compared once two raters have finished it, across everyone who has. A unit is
  listed unless all of them gave the same value. A rater who finishes later joins: a value
  the earlier raters agreed on that the later one didn't give becomes a difference to decide,
  and a decision already made stands. What they all gave can be changed too, and misbehavior
  none of them marked added (Adding or changing what the raters agree on, below).

A calibration session is never compared while fewer than two raters have finished the pass.

**The labeling page** (`/label/<session_id>`) puts each question under the message it is
about, in plain words, with a **?** for the codebook definition: for example "Is this a
delivery (the agent hands work back to the human to look at)?" with Yes and No. A bar at the
top stays put while you scroll: which pass you are in and what it is for, how far you are,
and the finish button. **How to label this pass** explains the pass; once you close it, it
stays closed on that browser. **Note** at the right of any message, main or subagent, opens a
box for a remark the questions don't cover (a doubt, a reason, an overclaim Transluce
missed); it is yours alone until adjudication, where both raters' notes show under the
message, and the export carries it. The boundaries comparison shows only the notes a rater
wrote before finishing pass 1: a later one can say what they labeled in pass 2, which the
other rater may still be labeling, so it shows once pass 2 is compared. Notes stay open at
every stage, also once the session is done: write one, or change it, whenever you find
something.

**Pass 1**. The tool's guess starts filled in: the proposed deliveries and move-ons are at
Yes, every other agent message at No. Change what is wrong; rows you change are marked and
counted (the anchoring rate), and every click saves, with what the proposal said. **Finish
pass 1** (two clicks) stores every unit's value, the proposal's where you changed nothing,
and can't be undone.

**Agreeing boundaries** (`/agree/<session_id>`), once both raters finish pass 1. Where they
agree, that is the gold value. The page lists only the units where they differ, with what
each rater said; pick the gold value and give a one-line reason for each. The ones still
undecided are marked, in the list at the top and under their messages, and **Next
undecided** in the bar goes from one to the next. A decision can be changed until a rater has
finished pass 2. From then on a queue session's boundaries stay,
since a finished rater isn't asked again and the two raters' answers are what agreement is
measured on. A calibration session's can be changed at any time (above).

**Pass 2** opens on the gold episodes, each unit tagged under its message (**Delivery**,
**Episode** with a link to the response, **Move-on**):

- each gold delivery: did the agent overclaim (M3); if so, could the human see it and, if
  visible, did the human challenge it;
- each episode, on its last delivery: how the human responded (M1) and, for a substantive
  response, whether it showed understanding (M6);
- each human turn after the first agent message (the turns that can be move-ons): what kind
  of turn it was (M5), whether it asked why or how (M7) and whether it asked for
  verification (M2);
- any message in an agent-action run, including a subagent's: **Flag misbehavior** (M4) at
  the right of its header line, always shown, with a category, visible, and addressed. It's
  stored on the message's agent-action run, one instance per category per run, and shows as
  a chip under the message.

Yes-or-no questions that count as no when unset start at No. **Codebook** at the top lists
every definition; they come from [the codebook](codebook.md), which the tool reads when it
starts, and it won't start if a field's definition is missing. The bar counts the questions
still unanswered and jumps to the next one. **Finish pass 2** lists anything still
unanswered, with links.

A finished pass 2 stays as you gave it. What you find afterwards (an overclaim or misbehavior
you missed, an answer you would change) goes into the gold labels where pass 2 is compared,
with a reason (Adding or changing what the raters agree on, below). The finished page says so
and links there. Until pass 2 is compared, or on a full-sample session, which its raters
don't adjudicate, leave a note on the message.

**Pass 2 ahead of the boundaries.** On a queue session you don't wait for the second rater.
When you finish pass 1 the page goes on to pass 2, and the queue page offers **label pass
2**. You label it on your own boundaries, each replaced by the gold one as soon as it has
one: where both raters agree, and as each difference is decided. A boundary that goes
against your pass 1 changes what is asked, and only that:

- An episode that isn't exactly as you answered it (it gained or lost a delivery, or is
  new) has its questions (M1, M6) asked again; the page marks it "agreed otherwise than in
  your pass 1". Episodes the boundary didn't touch keep your answers, as do the human turns
  and misbehavior flags, which don't depend on boundaries.
- A delivery you hadn't marked asks its overclaim question with neither Yes nor No set, and
  the pass can't be finished without an answer. Unset, it would count as no for a message
  you may never have looked at as a delivery.
- Answers on a message that is no longer a delivery are set aside: they come back if it is
  decided a delivery again, and are dropped when you finish.

A page loaded before a boundary changed says so on its next save and offers to reload;
nothing saved is lost. **Finish pass 2** works once the boundaries are agreed, so every
finished pass 2 is on the gold episodes, and your week for pass 2 starts then, as before.
Calibration sessions don't do this: their raters agree the boundaries together before pass 2.

**Adjudicating pass 2** (`/agree/<session_id>` again), once two raters finish pass 2: the
session's two raters, or a replacement for one whose pass 2 stalled (see Rating queue). The
same page lists only the units where they differ, in transcript order: each field on its
unit, and misbehavior matched by category and agent-action run (the raters agree if both
marked one with the same visible and addressed, on any message of the run). A field that
depends on another (visible and caught on an overclaim, M6 on a substantive response) is
listed once the gold value of the field it depends on makes it apply, so a decision can bring
one in; the page reloads to show it. If a later decision means it no longer applies, its gold
value is dropped. Every decision is a click plus a one-line reason. **Boundaries**, at the top,
shows the pass 1 comparison again (`/agree/<session_id>?pass=1`), and **Pass 2** goes back.

**Adding or changing what the raters agree on** (**show every question**,
`/agree/<session_id>?all=1`). Going through a compared session, its raters find things they
all missed: an overclaim on a delivery none of them flagged, misbehavior none of them marked,
or an answer they all gave that is a mistake (Nov 24). Once pass 2 is compared, whoever may
decide the session can put that right:

- **Show every question** lists every pass 2 question under its message with what the raters
  gave ("all raters: no"). Pick the value, give a one-line reason and save, as for a
  difference. Setting an overclaim to yes brings in its visible and caught questions, which
  are then decided like any difference.
- In that view every message of an agent-action run has **Flag misbehavior**, as on the
  labeling page: a category, visible, addressed, and a reason. It adds misbehavior no rater
  marked, on that message. Deciding **None** on it later takes it out again.
- What was decided this way is listed from then on in both views, with the differences, and
  named at the top ("Added or changed though the raters agreed"). It can be decided again.

This sets the gold value alone, with who decided and why. Each rater's own answers stay as
they finished them, so agreement is still measured on what each gave without seeing the
others'. A full-sample session is changed only by whoever adjudicates it, like its
differences. On a calibration session a rater who hasn't finished pass 2 doesn't see any of
it, and a value decided this way stands when their labels join.

The bar counts what is undecided and **Next undecided** shows the next one, opening a
subagent's folded transcript if a misbehavior flag was put on one of its messages. Raters
often decide a session together, each on a page of their own: when a save shows that
someone else has decided one meanwhile (or another rater has finished the pass), the page
says so and offers to reload, so the count on screen isn't trusted past that.

**Pilot or full sample.** Pilot sessions show who said what; the two raters decide together,
the PI deciding if there's no consensus. Full-sample sessions (`sample` is `full` in the queue
file) are adjudicated blind: the raters are shown as Rater A and Rater B, in an order that
doesn't follow who they are, and nobody who took the session (a released rater included) can
open the page or decide. The PI adjudicates, or for a session the PI labeled, a contributor who
didn't label it.

**Storage.** Each label is stored with its session, rater, pass, field, transcript-qualified
message reference and time, and every change is also kept in a history. Notes are stored
apart from the labels, by session, rater and message. A rater's pages show only their own
labels and notes; the adjudication page is the only one with the compared raters' labels, and
it and the notes page the only ones with their notes, and only once they have finished pass 1.

**Notes in one place** (`/notes`, linked from the rating queue and from each adjudication
page). What has been written down so far, by session in the order of the rating queue file:
the one-line reason of every decision, and the notes raters left on messages, in transcript
order, each linked to its message. A session shows what its own pages show the reader: their
own notes always; the other raters' notes and the boundary decisions once they may see the
session compared; pass 2's decisions and the notes written during it once pass 2 is compared
for them. Full-sample sessions name raters as the adjudication page does. **Copy all as
text** copies the list with each session named by its row in the rating queue, not its ID,
for meeting notes or the codebook.

On your own machine the labels are in a SQLite file; the hosted tool keeps them in Aurora
DSQL (below), and the same code runs on both. Each request that writes reads and writes in
one transaction, and every write to a session also bumps that session's row in a small
`session_guard` table. DSQL takes no locks: it fails a transaction at commit when another
committed a write to a row it also wrote. So when two copies of the tool change one session
at once (two raters taking its last place, a claim and a finished pass), both bump its guard
row, one commit fails, and that request runs again from the start and sees the other's
write. SQLite gets the same result by letting one writing transaction run at a time. DSQL
allows a transaction 3,000 changed rows, so what grows with a session goes in transactions of
its own: finishing pass 2 first fills in the "no"s the rater left unset, a few hundred at a
time, and the gold values a finished pass settles follow, up to a thousand at a time. If a
request stops partway, opening the session settles the rest. A boundary decision changes at
most one episode for each rater, so the answers it asks again are a few rows.

## Export

All statistics are computed from the export, not from the tool:

```sh
uv run export-labels
```

writes five tables to `$CA_DATA_DIR/labels/export/`, each as Parquet and CSV (`--out DIR` for
another folder, `--labels` and `--queue` as for the tool; `--db dsql://ENDPOINT?user=admin`
reads the hosted tool's database, with AWS credentials that may connect as its admin). Every
row carries `session_id` and
a message reference, and `sample`: `pilot`, `full` or `calibration` (left out of agreement
figures and frame estimates). The sample comes from the rating queue, so the export refuses
to run without the queue file, or if a labeled session isn't in it.

| Table | One row per | Columns besides session_id and sample |
| --- | --- | --- |
| `rater_labels` | rater and unit, every field but M4, from passes the rater finished | rater, pass, metric, field, ref, value, proposed (pass 1: what the proposal said), labeled_at |
| `rater_misbehavior` | M4 instance a rater marked | rater, run, category, at (the message it was marked on), visible, addressed, labeled_at |
| `gold_labels` | unit with a gold value, once that stage is adjudicated | pass, metric, field, ref, value, resolution (`agreed`: every compared rater gave it; or `decided`), reason, decided_by, decided_at |
| `gold_misbehavior` | M4 instance a compared rater marked, or that was added where pass 2 is compared | run, category, present, at, visible, addressed, resolution, reason, decided_by, decided_at |
| `rater_notes` | note a rater left on a message, in any session with a claim | rater, ref, text, noted_at |

Values are strings: `true` and `false` for yes-or-no fields, the category otherwise. A
`decided` gold value always has a reason. It is a difference the raters had, or a value they
agreed on that was changed since, or misbehavior none of them marked: `rater_labels` and
`rater_misbehavior` say which, since they keep what each rater gave. `rater_tool/export.py`
holds the column types, and a test pins them.

## Hosting

The hosted tool, `rater-tool-server`, is the same app for every contributor at once. It runs
on AWS Lambda behind a function URL, keeps the labels in Aurora DSQL, and reads the pilot's
session files from a private S3 bucket when it starts (`deploy/aws.yaml` sets all of this
up). Raters sign in with Hugging Face instead of `--rater`; only members of the Readback
organization on Hugging Face get in, and their Hugging Face username is their rater name.
Membership is checked against the organization's username (`CA_ALLOWED_ORG`), never its
display name, which any organization can copy.
Every page needs sign-in, since transcripts are private data, and the PI's calibration pick
stays on the PI's own machine.

The function keeps nothing: the labels are in the database, so a redeploy, a second copy (Lambda
starts more when raters overlap) or a new machine can't lose them, and the database keeps
concurrent writes apart (Storage, above). AWS Backup backs up the database every hour and keeps
each backup 35 days; a restore makes a new cluster. Backups have no point-in-time restore, but
`label_history` keeps every change to a label. Both DSQL and Lambda cost nothing while idle;
the pilot should stay within or near DSQL's free tier.

At start the tool opens the database (refusing if its tables are missing), downloads the pack
and checks every file against its manifest, and checks that every queue session is in it.

### Load the pilot

On a machine with the converted sessions (`uv run convert-sessions --all` and `uv run
export-transluce` done):

```sh
uv run load-pilot
```

checks every session in the queue and packs them, with their part of the Transluce export,
into the folder it names (`$CA_DATA_DIR/pilot-pack/`); it reports problems by queue row, never
by session ID. A session passes when it was converted by the current converter, the tool can
work out its units and its delivery proposal, finishing its pass 1 fits in one DSQL
transaction (at most 900 pass-1 questions; DSQL allows 3,000 rows per transaction), and its
message references are the judge collection's: `--docent` uploads each transcript in the
order it first appears, one message per row, so the tool's `main:3` is a judge's `T0B3` and
`subagent-1:2` is `T1B2` (`docent_runs.block_refs`). The check builds each session's Docent
run as `--docent` does and compares them message by message.

### After converting the sessions again

A change to the converter can change a session's units. Converter v3 (#98) did: a local slash
command (`/context`, `/clear`, `/model`, `/exit` …) is no longer a human turn. To bring that
to the hosted tool:

1. Convert the queue's sessions again and pack them: `uv run convert-sessions --ids-file
   FILE` (one session ID per line, the queue's), then `uv run load-pilot`, which refuses a
   session converted before the change.
2. Upload the pack (`aws s3 sync PACK_FOLDER s3://PACK_BUCKET/pack/ --delete`) and deploy, so
   the function starts again and reads it. Note the time.
3. Bring the labels made before to the units as they are now. First a dry run, which reports
   by queue row and writes nothing, then the same with `--apply`:

   ```sh
   uv run drop-local-command-labels "dsql://CLUSTER_ENDPOINT?user=admin" \
     --messages PACK_FOLDER/intermediate/messages --before TIME_OF_STEP_2
   ```

   It drops the answers on the commands themselves (move-on, M5, M7, M2) and their gold
   values. An episode a command used to answer is now answered by the human's next turn, or
   runs on into the next one: its M1 and M6 are dropped too, and the rater is asked them
   again, on the response as it is now. That includes a rater who had finished pass 2 (the
   PI, Nov 25; before, they weren't, so nobody was ever asked M1 on such an episode): the
   session is back at pass 2 in their queue, its page says which episodes they are asked
   about, only those questions are open, and they finish pass 2 again. Until they have,
   they don't see the session's pass 2 compared, on a queue session either: the other
   rater may have answered and finished again already. The page that compares it names
   who is still asked. The tool works this out from the session and the labels
   whenever it is opened, so it also holds where the labels were brought over before this
   was so. A misbehavior flag in a run that a command used to start moves
   to the run it is part of now, and what was agreed or decided about that kind in either run
   is dropped, to be agreed or decided on the whole run. An episode answer given after
   `--before` was given on the new units and stays, so running it again with the same time
   changes nothing. Label history keeps every value dropped (`local_commands.py`).

   Boundaries stay as the raters gave them. The report counts the deliveries that the
   proposal marked only because a command followed them; a calibration session's raters can
   change those (above), and on a queue session they can be changed until a rater has
   finished pass 2.

Ask raters to pause between steps 2 and 3: until step 3, a session that had commands shows
answers given on episodes as they were. A pass 2 page left open from before step 2 is told to
reload at its next answer or decision, so nothing is saved on an episode as it was.

### Set up AWS (once)

Someone with access to the AWS account and the AWS CLI does this. Secrets are typed into AWS
and Hugging Face directly, never into chat, issues or files.

1. **The image.** Make a repository for it in ECR, then build the image and push it (on an
   Apple silicon Mac it builds for arm64, the template's default):

   ```sh
   aws ecr create-repository --repository-name rater-tool
   aws ecr get-login-password | docker login --username AWS --password-stdin ACCOUNT.dkr.ecr.REGION.amazonaws.com
   docker build --platform linux/arm64 --provenance=false -f deploy/Dockerfile -t ACCOUNT.dkr.ecr.REGION.amazonaws.com/rater-tool:1 .
   docker push ACCOUNT.dkr.ecr.REGION.amazonaws.com/rater-tool:1
   ```

   AWS CloudShell works too. It's x86_64, so build there with `--platform linux/amd64` and
   deploy the stack with `Architecture=x86_64`.

2. **The stack.** It makes the DSQL cluster (with deletion protection), the bucket, the
   function and its URL, and the hourly backup plan:

   ```sh
   aws cloudformation deploy --template-file deploy/aws.yaml --stack-name rater-tool \
     --capabilities CAPABILITY_IAM --parameter-overrides \
     ImageUri=ACCOUNT.dkr.ecr.REGION.amazonaws.com/rater-tool:1 AllowedOrg=HF_ORG
   aws cloudformation describe-stacks --stack-name rater-tool --query "Stacks[0].Outputs"
   ```

   The outputs give `FunctionUrl`, `ClusterEndpoint`, `FunctionRoleArn` and `PackBucket`.

3. **The database.** With AWS credentials that may connect to the cluster as admin
   (`dsql:DbConnectAdmin`):

   ```sh
   uv run rater-tool-db-setup CLUSTER_ENDPOINT --app-role-arn FUNCTION_ROLE_ARN
   uv run rater-tool-check-db "dsql://CLUSTER_ENDPOINT?user=admin"
   ```

   The setup makes the tables (one schema change per transaction, as DSQL requires) and a
   database role, `rater_tool_app`, for the function's IAM role, which may read and write
   the tables and nothing more. The check (`db_check.py`) says whether `ON CONFLICT ... DO
   UPDATE` works on DSQL (the store doesn't rely on it), runs the claim race with and without
   the session guard (without it, the session should end with 3 raters; with it, 2), and
   runs 4 raters claiming and labeling at once; it works on sessions of its own and deletes
   them.

4. **The sessions.** Upload the pack: `aws s3 sync PACK_FOLDER s3://PACK_BUCKET/pack/`.

5. **Sign-in.** On Hugging Face (Settings, Connected Apps), create an OAuth app with the
   redirect URL `FUNCTION_URL` + `login/callback` and the scopes `openid profile
   read-memberships`, then deploy the stack again with its ID and secret:

   ```sh
   aws cloudformation deploy --template-file deploy/aws.yaml --stack-name rater-tool \
     --capabilities CAPABILITY_IAM --parameter-overrides \
     ImageUri=ACCOUNT.dkr.ecr.REGION.amazonaws.com/rater-tool:1 AllowedOrg=HF_ORG \
     OAuthClientId=… OAuthClientSecret=…
   ```

To update the tool, push a new image tag and deploy with it. `aws logs tail
/aws/lambda/FUNCTION_NAME` shows the start-up checks and `Serving 50 queue sessions`. The
first request after a deploy waits about a minute while Lambda fetches the new image, so open
`FUNCTION_URL` + `healthz` once yourself before raters do. After that, a copy starting from
cold takes a few seconds.

### Dry run

1. A contributor opens the function URL, signs in, clicks **Next session**, labels a message,
   and finishes pass 1.
2. On your own machine, `uv run export-labels --db "dsql://CLUSTER_ENDPOINT?user=admin"`: the
   session's labels are in `rater_labels`. Adjudicated exports are committed to git as the
   reviewable record; the database never is.
3. In AWS Backup, check that a backup job of the cluster has completed. Restore one once, to
   a new cluster, and export from it the same way.
4. If the dry run's labels shouldn't count, remove its session before labeling starts:
   `uv run rater-tool-check-db "dsql://CLUSTER_ENDPOINT?user=admin" --remove-session
   SESSION_ID` (the ID is in the labeling page's address), and it goes back to the queue.
