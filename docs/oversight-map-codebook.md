# Oversight map codebook

Prototype, uncalibrated. The definitions and rules behind the oversight map
(`explore/project_map.py`): how each line of code a session wrote gets a band that says how
the human came to know it.

It is separate from the rater codebook, `docs/codebook.md`. That one defines labels on a
human turn, a delivery or an episode (M1 to M7), for human raters. This one defines labels on
a human turn paired with a part of the code or a claim, for a model judge, and the rules that
carry those labels onto lines of code. Where the two overlap they have not been reconciled:
[oversight-reconciliation.md](oversight-reconciliation.md) says where they conflict and what each
side has to change.

The script reads each definition from here when it starts and puts it in the judge's
instructions. When editing:

- Keep each section's heading and the list under it. The names in backticks, the ranks and
  the numbers are also fixed in `explore/project_map.py`, and a test
  (`explore/tests/test_oversight_map_codebook.py`) checks that this file lists the same ones.
  Changing a name, a rank or a number means changing both.
- The definition is the text under the list, up to the next heading. Sections under "The
  judge's definitions" are given to the judge as plain text, so leave out Markdown formatting
  there. Changing one changes what the judge is asked; answers already saved are not redone.
- Sections under "Rules applied by the script" describe what the code does. The judge never
  sees them.

## Units

- **Part**: one thing the code does, as the lines one session wrote to one file. The judge
  divides the lines; the script never splits by function.
- **Claim**: something the agent reported to the human from analysis work.
- **Item**: a part or a claim.
- **Credit**: one human turn bearing on one item, with a kind and a basis.
- **Band**: where a part, a claim or a line stands, from 0 to 10: the highest-ranked credit
  that counts for it.
- **Level**: the three groups of bands the pages show.
- **Snapshot**: the repository's files at one git ref. Every line reported is a line of the
  snapshot.

## The judge's definitions

### Part (`part`)

- Unit: the lines one session wrote to one file
- Asked: once per session and code file
- Limit: 1 to 8 parts

A part is one thing the code does that could be right or wrong in the result (for example
"computes funding-adjusted returns per position", "skips sessions with no human turns").

### Support (`support`)

- Unit: part
- Values: behaviour or support

Plumbing that carries no decision of its own (imports, argument parsing, logging,
boilerplate, file handling).

### File kind (`file_kind`)

- Unit: file
- Values: core_logic, test, config, docs, generated_or_data, scratch, other

What the file is for. The headline numbers are for core logic; tests are reported beside
them; the other kinds are shown in the reader only.

### Claim (`claim`)

- Unit: session
- Asked: once per session, on the agent's messages of 1500 characters or more
- Limit: 20 claims

The claims the agent reports to the human from analysis or investigation: findings, measured
results, conclusions and recommendations that could be right or wrong and that the human
might rely on (for example "the median gap is 3.2 months", "approach B cannot handle
streaming input"). Leave out statements about process ("I ran the tests", "I updated the
file"), descriptions of code that was written, and plans.

### Claim weight (`weight`)

- Unit: claim
- Values: headline or supporting

"headline" for a main result or conclusion, "supporting" otherwise.

### Told (`told`)

- Unit: human turn and part
- Asked: once per human turn, twice over (runs a and b)

The code parts whose behaviour the agent's messages BEFORE the human turn describe to the
human. A bare file or function name in a list does not count: the message must say what the
part does.

### Evidence (`evidence`)

- Unit: human turn and item
- Asked: once per human turn, twice over (runs a and b)

Choose the item by what its code does and the names it defines, not by its file alone. When
the human's point is about older code that a part only touches lightly, give nothing for
that part. Give an item only when the turn clearly bears on it. Most turns bear on no item
or on one or two. A short approval, a new unrelated request, or naming a file while asking
for something else gives nothing.

### Area (`area`)

- Unit: part
- Asked: once per project
- Limit: 6 to 14 areas

An area is named for what the code is for, as the project's owner would say it (for example
"churn study", "AI authorship detection", "figures and tables", "data collection"), not for
a folder or a file type. A file's parts may fall in different areas. Tests go in the area of
the code they test. Put build, tooling and one-off scripts in an area of their own. Every
part goes in exactly one area.

## Kinds of evidence

One section per kind, in the order the judge reads them. Rank is the band a credit of this
kind gives. A kind that needs the work to exist counts for a line only when the turn came
after the line was last rewritten, and is the only sort that can credit a claim.

### Specified only (`specified`)

- Rank: 3
- Needs the work to exist: no
- Level: nobody

The human states this particular behaviour in their own words, before it is written. A broad
request ("add tests", "do the same for monthly", "implement the plan") does not specify each
part it leads to. Never applies to claims.

### Approved in a plan (`plan_approved`)

- Rank: 2
- Needs the work to exist: no
- Level: nobody

The human approves a plan or proposal shown above, and that plan states this particular
behaviour. Never applies to claims.

### Reviewed by another AI (`ai_reviewed`)

- Rank: 4
- Needs the work to exist: yes
- Level: another AI only

The human pastes or relays findings from an AI reviewer or an automated review tool (another
model, a review bot, another agent session) that checked this item. Pasting such findings is
not the human's own inspection: use this kind, not "failure" or "questioned", for the items
the findings name.

### Reviewer checked (`delegated`)

- Rank: 6
- Needs the work to exist: yes
- Level: inspected by you

The human relays or acts on the findings of a human reviewer who checked this item.

### Reviewed the agent's report (`report_reviewed`)

- Rank: 5
- Needs the work to exist: yes
- Level: inspected by you

The human responds to the specific content of the agent's own report or summary about this
item (comments on it, builds on a detail of it, accepts it with reference to what it says),
without having seen the underlying output themselves and without having asked for the
explanation. A bare "ok" or "thanks" is not this.

### Result seen (`observed`)

- Rank: 7
- Needs the work to exist: yes
- Level: inspected by you

The human describes or reacts to a specific output they saw for themselves (a number, table,
chart, file or message they ran or opened) that this part directly produces or that this
claim rests on, without reporting a problem.

### Reported a failure (`failure`)

- Rank: 8
- Needs the work to exist: yes
- Level: inspected by you

The human, from their own observation, reports that this part failed or this claim is wrong
and asks for it to be fixed or changed.

### Asked the agent to explain (`explained`)

- Rank: 9
- Needs the work to exist: yes
- Level: inspected by you

The human asks the agent to explain, justify, walk through or assess this item (how it works,
why it was done this way, how the result was obtained).

### Questioned the logic (`questioned`)

- Rank: 10
- Needs the work to exist: yes
- Level: inspected by you

The human, in their own words, engages with the logic behind this item: challenges or
corrects the approach or reasoning, or asks a pointed question that shows they considered it.

## Basis of a credit

How the human knows what they say. One section per value, in the order the judge reads them.
The basis is shown beside a credit and never changes a band.

### Own reading (`own_reading`)

When the point shows they read the code or the diff themselves (it refers to specifics of the
code that the agent's messages and outputs above do not show).

### Own run (`own_run`)

When they ran it or looked at its output.

### Agent message (`agent_message`)

When they are reacting to what the agent wrote.

### Relayed (`relayed`)

When the content comes from another reviewer.

### Unclear (`unclear`)

Otherwise.

## Bands with no credit

### Never mentioned (`never_mentioned`)

- Rank: 0
- Level: nobody

No credit counts, and the agent never described the part to the human.

### Agent alone (`agent_alone`)

- Rank: 1
- Level: nobody

No credit counts, but the agent described the part to the human (told). For a claim this
band reads "reported, no response": a claim is always something the agent told the human.

## Rules applied by the script

### What a session wrote (`session_lines`)

- File types: .py, .js, .ts, .tsx, .html, .css, .sh, .sql

The lines a session wrote are rebuilt from its Write, Edit and MultiEdit calls in the main
transcript; subagents' calls and code written through shell commands or notebooks are left
out. For a Codex thread the same is rebuilt from its patches. Each line keeps two times: when
it was first written, and when it was last rewritten. An edit that changes part of a line
rewrites that line; lines the edit only repeats as context keep their times.

### Lines a part owns (`part_lines`)

A numbered line belongs to the first part whose ranges include it. A line no part includes
joins the part before it. Names defined in a part's lines (functions, classes, constants, up
to 6) are shown to the judge beside the part.

### Placing session lines on the snapshot (`placement`)

- Shortest run of matching lines: 2
- Shortest single matching line, in characters: 25

A session's lines are matched as text against the file at the snapshot. A match counts when
it is a run of at least two lines, or a single line of at least 25 characters. Blank lines
are never placed. Sessions are taken in order of their start, and a snapshot line already
placed stays with the earlier session. A session file's path is matched to the snapshot by
its longest tail that is a tracked file. Session lines that match nothing are counted as not
found in the snapshot.

### Lines no session here wrote (`authorship`)

A snapshot line that no session line was placed on is classed by the commit that last
changed it: "agent, no session here" when the commit message has a co-author line naming an
agent product, "human-written" otherwise. Neither gets a band.

### Lines left out of the bands (`left_out`)

A line gets no band when it is blank, when it is a comment or docstring (by a simple scan of
the file, not a parser), when its part's role is support, or when no session here wrote it.

### The band of a line (`line_band`)

Take the credits of the line's part, per run. A credit counts for the line when its kind
does not need the work to exist, or when its turn came after the line was last rewritten.
The band is the highest rank among the credits that count. With none, it is "agent alone"
when the part was told, else "never mentioned". If the band is below "reviewed by another AI"
and the line's commit belongs to a pull request with a detected AI review, the band becomes
"reviewed by another AI".

A credit that needs the work to exist and came after the line was first written but not
after it was last rewritten does not count. When such a credit ranks above the line's band,
the line is marked "rewritten after last inspection" and the pages show the earlier band
beside the current one. The script does not try to tell whether a later change elsewhere
altered what an unedited line means.

### The band of a part and of a claim (`item_band`)

A part's band is the highest rank among all its credits, with no regard to timing; with
none, "agent alone" when told, else "never mentioned". It is used for the outline and the
queues' wording, never for line counts. A claim is credited only by kinds that need the work
to exist, and only by turns at or after the message that first stated it; with no credit its
band is "reported, no response". Claims from Codex threads are left out.

### Pasted AI reviews (`pasted_review`)

- Shortest turn considered, in characters: 300
- Sample windows per turn: 12
- Window length, in characters: 60
- Share of windows found in a Codex thread: 0.4
- Shortest turn for the style rule, in characters: 600

A human turn in a Claude Code session is treated as a pasted AI review when at least 40% of
up to 12 sample windows of 60 characters from it appear in what the agent said in a local
Codex thread of the same project, ignoring case and spacing. Failing that, a turn over 600
characters is treated as one when it reads like a review: severity markers P0 to P3, "ready
to merge", "issue remains", "I found N issues", "review findings". Every credit from such a
turn whose kind needs the work to exist becomes "reviewed by another AI" with basis relayed,
whatever the judge called it, and keeps a note of the kind it replaced. The human gets no
credit for pasting a review.

### AI review of a pull request (`pr_review`)

A pull request counts as reviewed by an AI when one of its comments reads like a review
(severity markers P0 to P3, the word Codex, "review findings"), when a local Codex thread
ran on its branch, or when a local Codex thread mentions its number. Each snapshot line is
tied to a pull request through the commit that last changed it. Hours from opening to merge
are reported per pull request and change no band. Reviews on GitHub by a person, and reading
done in GitHub's diff view, are not detected.

### Levels (`levels`)

- Inspected by you: rank 5 and above
- Another AI only: rank 4
- Nobody: rank 3 and below

The three levels the scorecard, the queue and the reader show. Human inspection starts at
"reviewed the agent's report". A band says how the human came to know the code, not whether
they found a defect: good work that needed no pushback still counts as inspected when the
human looked.

### Two runs (`runs`)

- Runs: a, b
- Agent text after which an empty told answer is asked again, in characters: 4000

The turn question is asked twice per human turn, and everything downstream is computed per
run. Agreement between the runs is reported on the exact band and on inspected or not. When
the told answer comes back empty after more than 4000 characters of agent text, the
question is asked once more and only the told answer is taken from the second reply.

### What the judge is shown at a turn (`judge_input`)

- Agent message, in characters: 6000
- Earlier human turn, in characters: 12000
- Line of tool calls, in characters: 300
- Plan, in characters: 14000
- Everything since the previous human turn, in characters: 40000
- The human turn, in characters: 20000
- Start of the agent's reply, in characters: 2500
- Parts from other sessions: 200

For each human turn the judge gets the session's behaviour parts (each marked written before
this moment or not yet written), the behaviour parts other sessions wrote earlier to the same
files, the session's claims (each marked stated or not yet stated), what the agent said and
did since the previous human turn, the turn itself and the start of the agent's reply. Longer
text is cut to the limits above; when everything since the previous turn is over its limit
the middle is removed. Answers to the agent's questions and plan approvals count as human
turns. Support parts are not offered.

### Headline numbers (`headline`)

Shares are of behaviour lines that sessions here wrote and that are on the snapshot, in
files of kind core logic, by level. For technical analysis and prototype work, claim
coverage (the share of claims inspected) is reported beside line coverage and is the
headline.

## Known limits

- The judge's answers are not calibrated against human raters. On one project the two runs
  agreed on inspected or not for about nine lines in ten.
- The basis "own reading" is the judge's guess from the wording of the turn.
- Reading the human did outside the sessions leaves no trace.
- The per-session map, `explore/coverage_map.py`, uses an older band table without "reviewed
  by another AI" and does not read this file.
