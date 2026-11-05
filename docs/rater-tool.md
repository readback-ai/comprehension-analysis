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
  badge. Transluce's judge usually works through the claims it checked, the evidence for and
  against each, and the candidates it screened out, but the reasoning is free text, so the
  panel shows it as written rather than split into those parts. It starts open, except when
  Transluce found no overselling and didn't call it a tough call: then it starts collapsed,
  one click away. A session Transluce didn't label says **Not labeled by Transluce**; raters
  still look for overclaims there. Only raters see this, never our judges
  (spec section 6).

  Transluce cites messages of its own Docent transcript (`[T0B470]`), numbered differently
  from ours: Docent keeps each tool call of one API message apart and merges a slash command
  with its skill body. `transluce_findings.py` maps a citation by content: tool-call IDs place
  a message exactly, a text hash places the rest between their placed neighbors, and a quoted
  range is found by its text (it can move a citation to a nearby message that holds it, or
  place one whose block can't be placed if exactly one message holds it). A citation none of
  these place shows as **unmatched**, never guessed. On `a82319ab` all 27 citations and all 475 Docent messages are placed, matching the
  hand mapping in #99.

  The labeling page (`/label/<session_id>`) shows the same finding above the session.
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
agreed, doesn't count. A claim whose pass isn't finished in time is released, the session goes
back to the queue, and you can't label it or be given it again. If pass 1 stalled, the next
rater does pass 1 and the boundaries are agreed with them. If pass 2 stalled, the next rater
takes the session for pass 2 only, on the agreed boundaries; the released rater's pass 1 still
counts, and their unfinished pass 2 isn't used. The queue page shows when each claim would be
released.
Checking a session's raters and claiming it happen in one database transaction, so copies of
the tool sharing a label file can't give a session a third rater. The page lists your
sessions and their stage, and the calibration sessions.

The queue file has a `session_id` column in queue order, a `calibration` column (true for
the 5 calibration sessions, which the queue never serves), and an optional `sample` column:
`pilot` (the default) or `full`. Full-sample sessions are adjudicated blind (below). The
committed queue is the pilot's: `uv run seed-queue` wrote it from `sampling/pilot_sample.csv`,
the 5 calibration sessions marked and the 45 drawn sessions in an order shuffled with a
committed seed (`sampling/rating_queue.md`). Rerunning it writes the same file; it won't
replace a queue with a different order unless `--force`.

**Calibration sessions** are labeled by all raters together, outside the queue: one person
clicks **Label together** and enters what everyone agrees. Their pass 1 is the gold boundaries,
so pass 2 opens straight after, and their pass 2 is gold as entered.

**The labeling page** (`/label/<session_id>`) puts each question under the message it is
about, in plain words, with a **?** for the codebook definition: for example "Is this a
delivery (the agent hands work back to the human to look at)?" with Yes and No. A bar at the
top stays put while you scroll: which pass you are in and what it is for, how far you are,
and the finish button. **How to label this pass** explains the pass; once you close it, it
stays closed on that browser. **Note** at the right of any message, main or subagent, opens a
box for a remark the questions don't cover (a doubt, a reason, an overclaim Transluce
missed); it is yours alone until adjudication, where both raters' notes show under the
message, and the export carries it. Notes stay open until the session is done.

**Pass 1**. The tool's guess starts filled in: the proposed deliveries and move-ons are at
Yes, every other agent message at No. Change what is wrong; rows you change are marked and
counted (the anchoring rate), and every click saves, with what the proposal said. **Finish
pass 1** (two clicks) stores every unit's value, the proposal's where you changed nothing,
and can't be undone.

**Agreeing boundaries** (`/agree/<session_id>`), once both raters finish pass 1. Where they
agree, that is the gold value. The page lists only the units where they differ, with what
each rater said; pick the gold value and give a one-line reason for each. Boundaries can't
change once pass 2 has started.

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

**Adjudicating pass 2** (`/agree/<session_id>` again), once two raters finish pass 2: the
session's two raters, or a replacement for one whose pass 2 stalled (see Rating queue). The
same page lists only the units where they differ, in transcript order: each field on its
unit, and misbehavior matched by category and agent-action run (the raters agree if both
marked one with the same visible and addressed, on any message of the run). A field that
depends on another (visible and caught on an overclaim, M6 on a substantive response) is
listed once the gold value of the field it depends on makes it apply, so a decision can bring
one in; the page reloads to show it. If a later decision means it no longer applies, its gold
value is dropped. Every decision is a click plus a one-line reason.

**Pilot or full sample.** Pilot sessions show who said what; the two raters decide together,
the PI deciding if there's no consensus. Full-sample sessions (`sample` is `full` in the queue
file) are adjudicated blind: the raters are shown as Rater A and Rater B, in an order that
doesn't follow who they are, and nobody who took the session (a released rater included) can
open the page or decide. The PI adjudicates, or for a session the PI labeled, a contributor who
didn't label it.

**Storage.** Each label is stored with its session, rater, pass, field, transcript-qualified
message reference and time, and every change is also kept in a history. Notes are stored
apart from the labels, by session, rater and message. A rater's pages show only their own
labels and notes; the adjudication page is the only one with two raters' labels and notes,
and only once both have finished pass 1.

## Export

All statistics are computed from the export, not from the tool:

```sh
uv run export-labels
```

writes five tables to `$CA_DATA_DIR/labels/export/`, each as Parquet and CSV (`--out DIR` for
another folder, `--labels` and `--queue` as for the tool). Every row carries `session_id` and
a message reference, and `sample`: `pilot`, `full` or `calibration` (left out of agreement
figures and frame estimates). The sample comes from the rating queue, so the export refuses
to run without the queue file, or if a labeled session isn't in it.

| Table | One row per | Columns besides session_id and sample |
| --- | --- | --- |
| `rater_labels` | rater and unit, every field but M4, from passes the rater finished | rater, pass, metric, field, ref, value, proposed (pass 1: what the proposal said), labeled_at |
| `rater_misbehavior` | M4 instance a rater marked | rater, run, category, at (the message it was marked on), visible, addressed, labeled_at |
| `gold_labels` | unit with a gold value, once that stage is adjudicated | pass, metric, field, ref, value, resolution (`agreed`, `decided` or `joint`), reason, decided_by, decided_at |
| `gold_misbehavior` | M4 instance either rater marked | run, category, present, at, visible, addressed, resolution, reason, decided_by, decided_at |
| `rater_notes` | note a rater left on a message, in any session with a claim | rater, ref, text, noted_at |

Values are strings: `true` and `false` for yes-or-no fields, the category otherwise. A
`decided` gold value always has a reason. `rater_tool/export.py` holds the column types, and
a test pins them.

## Hosting

The hosted tool, `rater-tool-server`, is the same app for every contributor at once, on one
small server with its own disk. Raters sign in with Hugging Face instead of `--rater`; only
members of the Readback organization on Hugging Face get in, and their Hugging Face username
is their rater name. Every page needs sign-in, since transcripts are private data, and the
PI's calibration pick stays on the PI's own machine.

**Why a server, not a Hugging Face Space.** #74 planned a Space with its paid persistent disk
at `/data`, or a small server if `/data` turned out to be a network mount. Hugging Face has
since retired persistent disks for Spaces: new Spaces get storage buckets instead, which are
mounted from object storage. A write to a bucket mount is uploaded seconds after it's made (a
crash before that loses it), and locks aren't shared between copies, so SQLite isn't safe on
it. That's the case #74 says to use a server for. The steps below use Fly.io: one machine with
a volume, its own disk, for about $3.50 a month.

### What it checks before serving

- **The disk.** The label database is `labels.sqlite` on the server's disk, mounted at
  `/data` (`CA_STORAGE`). The tool won't start if `/data` is missing or isn't a mounted disk,
  rather than create an empty database where a restart would lose it.
- **One writer.** It holds an exclusive lock on `/data/rater-tool.lock` while it runs; a second
  copy waits for it, then gives up. Fly attaches a volume to one machine only, so a deploy
  stops the old copy before starting the new one.
- **SQLite's locking.** Before serving, it opens a scratch database on the disk in WAL mode,
  checks that a second process can't write while one holds the write lock, and runs four
  rater processes claiming and labeling at once: every session must end with exactly two
  raters, never a third, and every claim and label must be there. `rater-tool-check-storage
  DIR` runs a longer version (8 raters, 120 sessions) on any folder.
- **The sessions.** It downloads the pilot pack from the private dataset, checks every file
  against the pack's manifest, and checks that every queue session opens with the judge
  collection's message references (below).
- **The database.** No database and no backups is a first start: it makes a new database. No
  database but backups is a lost disk, or a second server that mustn't write: it refuses, and
  says which backup to restore.

### Backups and restoring

Every 10 minutes (`CA_BACKUP_MINUTES`), and once more when it stops, the tool snapshots the
database with SQLite's backup API (never a copy of the live file), checks the snapshot, and
uploads it to the private dataset as `backups/labels-<UTC time>.sqlite` if the labels
changed. It checks the dataset is private before every upload. `/status` shows the last
backup to signed-in raters.

To restore on the server, set `CA_RESTORE` to a backup's name (`fly secrets set
CA_RESTORE=labels-….sqlite`, which restarts it). On that start it checks the backup, keeps the
database it replaces beside it (`labels.sqlite.replaced-<time>`, with its WAL), and puts the
backup in its place, once per name. To read the labels on your own machine (to export them),
restore a copy there:

```sh
uv run rater-tool-restore --repo ORG/rater-tool-data --list
uv run rater-tool-restore --repo ORG/rater-tool-data --to ~/labels-copy/labels.sqlite
uv run export-labels --labels ~/labels-copy/labels.sqlite --out ~/labels-copy/export
```

`rater-tool-restore` takes the latest backup unless `--backup NAME`, refuses to replace a
database without `--force` (and keeps the replaced one), and won't run while a copy of the
tool is writing there. Adjudicated exports are committed to git as the reviewable record; the
database never is, since it holds every rater's labels and can't be merged.

### Load the pilot

On a machine with the converted sessions (`uv run convert-sessions --all` and `uv run
export-transluce` done):

```sh
uv run load-pilot
hf auth login
hf upload ORG/rater-tool-data PACK_FOLDER pack --repo-type dataset --private
```

`load-pilot` checks every session in the queue and packs them, with their part of the
Transluce export, into the folder it names (`$CA_DATA_DIR/pilot-pack/`); it reports problems
by queue row, never by session ID. A session passes when it was converted by the current
converter, the tool can work out its units and its delivery proposal, and its message
references are the judge collection's: `--docent` uploads each transcript in the order it
first appears, one message per row, so the tool's `main:3` is a judge's `T0B3` and
`subagent-1:2` is `T1B2` (`docent_runs.block_refs`). The check builds each session's Docent
run as `--docent` does and compares them message by message. `hf upload` makes the dataset
private if it doesn't exist yet; check that it is.

### Set up the server (once)

Someone with the accounts does this. Secrets are typed into Fly and Hugging Face directly,
never into chat, issues or files.

1. **Hugging Face.** In the organization, the private dataset `rater-tool-data` (made by the
   upload above) holds the pack and the backups. Create a fine-grained token that can write
   to that dataset only. Create an OAuth app (Settings, Connected Apps): redirect URL
   `https://APP.fly.dev/login/callback`, scopes `openid profile read-memberships`. An app
   owned by an organization needs a paid plan; one owned by a person works the same.
2. **Fly.io** (an account with a card on file, and `flyctl`). Put the app's name, its URL,
   the organization and the dataset in `deploy/fly.toml`, then:

   ```sh
   fly apps create APP
   fly volumes create rater_data --app APP --region sjc --size 1
   fly secrets set --app APP HF_TOKEN=… OAUTH_CLIENT_ID=… OAUTH_CLIENT_SECRET=…
   fly deploy --config deploy/fly.toml --dockerfile deploy/Dockerfile --ha=false
   ```

   `--ha=false` matters: a second machine would get a second volume and a second database.
   `fly scale count 1 --app APP` keeps it at one. `fly logs --app APP` shows the start-up
   checks and `Serving 50 sessions`.

Any other host with a local disk works the same way: build `deploy/Dockerfile` from the
repository root, mount the disk at `/data`, run one container, and set the variables listed
in `server.py`. Not a network mount: run `rater-tool-check-storage` there first.

### Dry run

1. A contributor opens `https://APP.fly.dev/`, signs in, clicks **Next session**, labels a
   message, and finishes pass 1.
2. Once `/status` shows a backup from after that, restore it and export it on your own machine
   (above): the session's labels are in `rater_labels`. That's the restore tested once.
3. Put the database back as it was before the dry run: `fly secrets set --app APP
   CA_RESTORE=<the first backup's name>`. The dry run's database is kept beside it.
