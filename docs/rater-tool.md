# Rater tool

Our own labeling tool (spec §6): raters will label sessions in it, blind to judge output and
to each other, but shown Transluce's overselling findings (#99). This first slice (#71) is a
transcript viewer and the page where the PI picks the 5 calibration sessions. Labeling and
the rating queue (#88), and adjudication, come next on the same viewer.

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

- Every message carries its reference, `transcript:position`, such as `main:42`: the
  transcript's name in the session's Docent run (`main`, `subagent-N`) and the message's
  index in it, the same reference labels use.
- Human turns and agent text in full; reasoning collapsed. Human turns include the input the
  human gives through a tool result (#92): answers to the agent's questions, feedback typed
  when declining a permission prompt, and plan approvals. They show as human turns with a
  "human turn" badge, labeled with the tool and the kind (such as
  `AskUserQuestion · question_answer`), and the outline shows the human's part. Human actions, where the human acted through a tool's prompt
  without words (a tool call declined without a word, "Chat about this", an empty answer),
  carry a "human action" badge but are not turns: no move-on, not in the outline.
- Each tool call on one line (tool name and its main argument), expandable to the full input.
  Tool results collapsed to their first line. A collapsed result, call input or reasoning
  over 2,000 characters loads when you open it rather than with the page, so long sessions
  open quickly; until it's opened, the browser's find doesn't see it. Pages are sent
  compressed.
- Subagent transcripts folded under the call that started them, nested runs inside their
  parent's run. Some sessions' subagent messages aren't in SWE-chat's logs (later Claude Code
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

  Still to come with labeling (#88, #96): recording which of Transluce's flagged claims each
  rater confirmed, rejected or added, and reporting those rates, since the findings anchor
  raters the way the mechanical proposal does (spec decision log, Oct 27).
- The mechanical delivery and move-on proposal (spec §6, Pass 1), read-only. Deliveries: in
  `main`, the last agent message before each human turn and before the session ends,
  skipping `<synthetic>` messages, and none for a human turn with no new agent message.
  Move-ons: every human turn after the first agent message.
  `rater_tool/proposal.py` holds the rule; the labeling slice reuses it.

## Hosting plan

The labeling slice deploys the tool with label storage: a private Hugging Face Space with
Hugging Face login limited to Readback org members, reading session files from a private
Hugging Face dataset. Nothing here blocks that: the app keeps no state besides the pick file
and reads session files from one directory, which the Space will fill from the dataset.
