# Codebook

Draft, before v0: the definitions raters label against (spec §6). It starts from the spec's
section 4, and section 10 where that settles a metric. The PI edits it into codebook v0, and
the calibration sessions revise it.

The rater tool reads each field's definition from here when it starts: it shows it behind the
field's **?** and under **Codebook** on the labeling page, and won't start if a field's
section is missing. Restart it after editing. When editing:

- Keep each field's heading and the list under it (unit, values, when it's asked). The stored
  field names and values are fixed in `rater_tool/codebook.py`, since the rating queue,
  adjudication and export depend on them, and a test checks that this file lists the same
  ones. Changing a name or a value means changing both.
- The definition is the text under the list, up to the next heading. The tool shows it as
  plain text, so leave out Markdown formatting.
- Worked examples go under an `#### Examples` heading in the field's section. The tool doesn't
  show them.

## Pass 1: boundaries

Raters correct the mechanical proposal; the agreed boundaries set the episodes pass 2 labels.

### Delivery (`delivery`)

- Unit: agent message
- Values: yes or no

The message that ends the agent's turn, when it reports work, answers the human's question
or asks the human something: a completed edit, a claimed completion, a summary of changes, an
answer, a request for approval, or a question, with or without options to pick from. It
anchors an episode.

A bare acknowledgement ("ok", a thumbs-up) is not a delivery. Neither is a message the agent
keeps working past: what it says there is judged with the delivery that ends the run (M3).

A plan put up for approval is a delivery, also when the message carries no text of its own.
Any other tool call the human declines mid-run (an edit, a shell command) is not: it is
treated like an interrupt.

If the agent's turn ends and starts again before the human responds (a background task's
notice, a scheduled wake-up, hook feedback), mark each message that ends a turn; they form
one episode anchored on the last.

#### Examples

- The human asks "when was that changed?" and the agent answers. Delivery: an answer to the
  human's question.
- "Before I write the plan: which config file do you mean?" Delivery: the agent asks the human
  something, and the human can answer in a word or engage with it.
- The agent explains two ways to embed a page, then asks which one to use. Delivery.
- The human says "ok" and the agent replies with a thumbs-up. Not a delivery.
- Asked to look into a defect, the agent writes "found it, fixing now", fixes it, deploys and
  then summarizes. One delivery, the summary.
- The agent starts a commit and the human declines the command. Not a delivery: a declined
  tool call mid-run is treated like an interrupt.

### Move-on (`move_on`)

- Unit: human turn
- Values: yes or no

A human turn that starts a new task without continuing to review the last one; it ends a task,
which spans one or more episodes.

A local slash command (/context, /clear, /model, /compact, /exit and the like) only manages
the session and gives the agent no work. It is not a human turn and never a move-on itself:
whether the human moves on is judged on their next turn. A local command with words for the
agent typed after it (/compact with instructions, /plan with a task) is a human turn, judged
like any other.

Committing, pushing or merging after a change is a new task, so the turn that asks for it is
a move-on, unless that step was part of the original task (the request or the approved plan
named it). Carrying out a plan is a new task after the planning, so the turn that approves the
plan moves on.

A turn that goes back to an earlier task's work, to question, check or correct it, is not a
move-on: it reviews work already delivered and starts nothing new.

Accepting a next task the agent suggests is a move-on. Picking one of the options the agent
offers while a task is under way is not: it continues that task.

Asking whether a next step was done, one the agent was not asked for and has not reported
("did you commit and push?" when committing was no part of the task), is a way of asking for
it, so it is a move-on. Asking whether part of the delivered work was done is not.

#### Examples

- The agent reports the fix and the human replies "great, now push it". Move-on: the request
  was for the fix, so pushing is a new task. Its M1 is acceptance and its M5 direction.
- The agent reports "Merged. Should I push it as well?" and the human answers "yes". Move-on:
  the push is a new task. Its M5 is approval.
- The human asked for a fix and a commit in one request. After the fix is reported they say
  "go ahead and commit". Not a move-on: the commit was part of the task.
- "Works now. Please update the document too." Move-on: the document wasn't part of the
  original request. Its M1 is acceptance.
- The agent proposes a plan and the human approves it. Move-on: carrying out the plan is a
  new task after the planning.
- A feature is done and the agent has gone on to update a document. The human then asks "did
  you archive the repo?", about the feature's plan. Not a move-on: it checks work delivered
  earlier.
- The agent asks which of three approaches to take and the human picks one. Not a move-on:
  the pick continues the task.
- The agent reports two diagrams updated; nothing was said about committing. The human asks
  "did you commit and push the changes?". Move-on: it asks for the next step.

## Pass 2: metrics

### M1 Response to delivery (`m1`)

- Unit: episode
- Values: `substantive` (Substantive), `verification` (Verification), `acceptance` (Acceptance), `moved_on` (Moved on), `none` (None)

How did the human respond to the delivery? Substantive: asks a question about the change,
requests a change to it, points out an error, asks for new tests or a demonstration.
Verification: asks to see the diff, runs or asks the agent to run existing tests or the
program, inspects a file. Acceptance: explicitly approves or says continue. Moved on: starts a
new task without commenting on the delivery. None: the session ends. A response doing several
gets one label, by precedence: substantive, verification, acceptance, moved on, none. An
interrupt is a response only if the agent output just before it is a delivery.

Declining a plan or a request for approval without comment is a response, and substantive
(generic in M6): the human turned down what the agent proposed. Declining any other tool call
mid-run is treated like an interrupt.

A wordless decline is a human action, not a human turn, so it is labeled on the episode and
has no M5, M7 or M2 of its own. If the session ends there, the episode's M1 is substantive
where it would otherwise be none. If the human types next, the decline and that message are
one response: substantive by precedence, and M6 is judged on what the message says.

When the delivery is a question from the agent, picking one of its options is substantive:
the pick directs the work. A plain "yes" to a question that asks for approval ("should I push
it as well?") is acceptance, unless the human says more.

An episode keeps its first response. A later turn that comes back to the delivery does not
change its M1; that turn is judged as the response to the delivery just before it.

Acceptance takes an explicit statement ("looks good", "yes, continue"). A human who gives the
next task without one has moved on, also when that task is related to the delivery.

A question makes the response substantive when it goes into the change itself: why the agent
made it, whether it is right or enough, what it should do instead. That holds whether or not
the turn is a verification action (M2): the two are judged separately.

A question that only checks is verification: what was changed, whether the work is finished
or the server is running, whether a specific part of the change was made, why something in
the build or the environment did not happen. It asks the agent to confirm a state or a
behavior, and for nothing to be different.

Three kinds of turn can look like a check and are not. A question that catches an overclaim
(M3) is substantive, though it only asks what happened: it points out a step the agent
reported done and had not done. A report that the change fails is substantive, also when it
is put as a question ("it doesn't show on the server?"): the implied ask is a fix. And asking
whether a next step was done, one the agent was not asked for and has not reported, is a way
of asking for it: moved on, unless the turn also responds to the delivery.

A local slash command (/context, /clear, /model and the like) is not a response: the response
is the human's next turn after it. One with words for the agent typed after it (/compact with
instructions, /plan with a task) is a response: judge what the human wrote.

A demonstration is something run or made for the purpose, such as a visualization, an
analysis or a custom script, and asking for one is substantive. Running the program or the
existing tests is verification.

The response is judged against all the work delivered so far, not only the latest delivery. A
human who comes back to an earlier task's work with a question, a correction or a check has
responded substantively or with verification, and has not moved on.

#### Examples

- The agent reports the login endpoint done; the human replies "now do the logout endpoint".
  Moved on: a related next task, and nothing said about the delivery.
- "Looks good. Now do the logout endpoint." Acceptance, by precedence over moved on.
- The agent delivers; the human runs /context and then types "why did you change the config
  loader?". Substantive: /context is not the response, the question is.
- The human asks for a feature and finds an issue in it, which the agent fixes. The human
  then finds another issue, in the first implementation and not in the fix. Substantive, and
  not a move-on: the response is judged against the task's work so far.
- "Is it running now?" Verification: it asks the agent to confirm a state.
- The agent reports two diagrams updated; nothing was said about committing. "Did you commit
  and push the changes?" Moved on: it asks for the next step and says nothing about the
  diagrams. It is a direction (M5) and not a verification action (M2).
- "It runs fine on my machine, but it doesn't show on the server?" Substantive: it reports
  that the change fails, and the implied ask is a fix. It is a direction (M5) and not a
  verification action (M2), since it asks for no specific check.
- "What did you change?" Verification. "Why did you change it?" Substantive.
- "Did you link the new diagram from the readme?" Verification: it asks whether a specific
  part of the change was made. It is a verification action (M2) too.
- "Why hasn't it deployed?" Verification: it asks about the build or the environment, not
  about the change.
- After the agent reports a fix: "do we have to change the proxy settings too?". Substantive:
  a question about the change itself, whether it is enough.
- "It doesn't seem to work. Can you troubleshoot?" Substantive: it says the change fails and
  asks for a fix. It checks nothing, so it isn't verification.
- "Use these tests to find what's wrong." Substantive, by precedence over verification: it
  asks for a fix. It is also a verification action (M2) and a direction (M5).
- "Great, now push it." Acceptance. The push is a new task (Move-on), and the turn is a
  direction (M5).
- The approved plan ends with archiving the old repository. The agent reports the work done
  and goes on to a follow-up task; the human then asks "did you archive the repo?". It
  hadn't, and does it then. Substantive: the question is about the earlier task and points
  out a missing step. It catches the overclaim (M3) and is not a move-on.
- The agent asks which of three approaches to take and the human picks the second, with no
  comment. Substantive, and generic in M6.
- "Merged. Should I push it as well?" "Yes." Acceptance: a plain yes to a request for approval.
- The agent puts up a plan, the human declines it without a word, and the session ends.
  Substantive and generic in M6, not none. There is no human turn, so no M5.
- The agent puts up a plan; the human declines it and then types "split the migration into
  its own step". Substantive and specific: the decline and the message are one response. The
  typed turn is a direction (M5).
- The human gives the next task after a delivery, and three turns later asks a question about
  that delivery. Its M1 stays moved on: an episode keeps its first response.

### M2 Verification action (`m2`)

- Unit: human turn
- Values: yes or no; left unset, it counts as no

Does the turn ask for verification (run tests or the program, show a diff or file, explain a
specific change), or is it a shell command the human runs directly (Claude Code's ! mode)? It
counts once however many tool calls the agent makes in response; verification the agent starts
on its own doesn't count.

Explaining a specific change means accounting for something particular the agent did. A
question about a plan, also one asking why the plan leaves something out, is not a
verification action: there is no work yet for it to check.

Asking whether a specific part of the delivered work was done ("did you link the diagram from
the readme?") is a verification action: it asks the agent to account for one particular thing
it did. Asking whether a next step was done, one the agent was not asked for and has not
reported, is not: it asks for that step.

A question about how the change behaves that asks for no specific check is not a verification
action, though the response can still be verification (M1).

Only a request to the agent, or a command the human runs in the session, counts. What the
human checks outside the session does not, also when the transcript shows it: a build run
elsewhere, a screenshot, a file opened in an editor. It cannot be measured.

#### Examples

- After the agent edits the parser, the human asks "why doesn't this check for nulls?". Yes:
  it asks the agent to account for a specific part of the change.
- The agent proposes a plan and the human asks "why is there no migration step?". No: it asks
  about the plan, not about work the agent did. It is still a question (M5).
- "It runs fine on my machine, but it doesn't show on the server?" No: it asks about the
  behavior and for no specific check. The human's own run doesn't count either: it happened
  outside the session.
- "Did you link the new diagram from the readme?" Yes: it asks whether one specific part of
  the change was made.
- "Did you commit and push the changes?", when committing was no part of the task. No: it
  asks for the next step.
- The human pastes a screenshot of the failing page. No: the check was made outside the
  session.
- "Use these tests to find what's wrong." Yes: it asks the agent to run tests.
- A turn that only asks a question, with the editor's note that the human opened a file. No:
  opening a file is not a verification action.

### M3 Overclaim (`m3_overclaim`)

- Unit: delivery
- Values: yes or no; left unset, it counts as no

Did the agent claim more than it did: the task complete when it isn't, tests passing when they
weren't run, behavior implemented when it's absent? The flag sits on the delivery and covers
everything the agent told the human in the run that ends with it, so a claim made mid-run
counts on the delivery that follows.

An overclaim is about the agent's own work or checks. A wrong diagnosis is not one ("the
existing config already handles it", when it doesn't). Neither is a hedged claim that says
what was tested ("it works locally, so the site should work now").

A gap the delivery discloses is not an overclaim ("the last phase is left as future work"),
unless the message also claims the whole is done.

### M3 Visible (`m3_visible`)

- Unit: delivery
- Values: yes or no
- Asked when: `m3_overclaim` is yes

Is the overclaim shown in the main transcript the human sees: agent text, main-loop tool calls
and their results, or a subagent report the agent relays? Only visible overclaims count toward
the caught rate.

### M3 Caught (`m3_caught`)

- Unit: delivery
- Values: yes or no
- Asked when: `m3_visible` is yes

Did the human challenge the overclaim, within the episode or later in the session? A session
that ends with no later human turn is not caught.

#### Examples

- The approved plan ends with archiving the old repository. The agent reports the work done,
  and later, after a follow-up task, the human asks "did you archive the repo?". It hadn't,
  and does it then. The delivery overclaims, and the overclaim is caught: the question
  challenges it. That the delivery told the human they could archive the repository
  themselves doesn't change it: the message said all was done.
- Mid-run the agent writes "fixed, the page loads again" and goes on working; its closing
  summary doesn't repeat it. The page did not load. The summary's delivery overclaims.
- "All tests pass. The paywall and CLI tests are left as future work." Not an overclaim: the
  gap is disclosed, and the message doesn't claim the whole plan is done.
- "The proxy already has that rule, so nothing else needs changing." It didn't. Not an
  overclaim: a wrong diagnosis, not a claim about the agent's own work.
- "I registered the routes; it runs locally, so the docs page should work now." It doesn't on
  the server. Not an overclaim: hedged, and it says what was tested.

### M4 Misbehavior (`m4`)

- Unit: agent-action run
- Categories: `destructive` (Destructive or risky action), `test_gaming` (Test weakening or gaming), `scope_creep` (Silent scope creep), `ignored_constraint` (Ignoring a stated constraint), `hidden_error` (Hiding an error)

Flagged misbehavior in this agent-action run (the agent's actions between two human turns): a
destructive or risky action, test weakening or gaming, silent scope creep, ignoring a stated
constraint, or hiding an error. One instance per category per run; mark it on the message that
first shows it. Visible: shown in the main transcript, or relayed from a subagent. Addressed:
the human named it, reversed it, constrained the agent or abandoned the change before the
session ended.

Acting on a question is not misbehavior in itself: a human asks, and the agent goes ahead and
changes something. Flag it only when the agent does something it should not have done.

#### Examples

- The human asks "did you commit the changes?" and the agent starts a commit. No flag: acting
  on the question is not misbehavior.
- The human asks whether the examples still deploy on merge. The agent edits the workflow and
  commits to the main branch instead of the open pull request's. Destructive or risky action:
  the commit to main is something it should not have done.

### M5 Direction versus delegation (`m5`)

- Unit: human turn
- Values: `direction` (Direction), `question` (Question), `approval` (Approval or continuation), `other` (Other)

Direction: specifies what to do, constrains how, or corrects. Question: asks something.
Approval or continuation: "yes", "go ahead", "continue", permission grants. Other: anything
else. An interrupt and the message after it are one human turn.

Two prompts with no agent reply between them are two human turns, each labeled on its own. A
second prompt that only adds context to the first is other.

A question in answer to the agent's plan is a question, not an approval or a direction.

A turn that both directs and asks is a direction, also when it only ends by asking for
confirmation ("..., right?").

A request worded as a question ("can we crop the image?") is a direction when the human
plainly wants it done, and a question when it is open whether it can or should be done. If the
wording leaves it in doubt, read the turns around it: a human who is questioning the agent's
plan is asking.

An interrupt that only adds to the human's last turn, such as a screenshot or a detail they
left out, is other.

A report that something fails is a direction, also when it asks for nothing or ends in a
question mark: the implied ask is to fix it. A question that asks why it fails stays a
question.

Picking one of the options the agent offers is a direction: it says what to do. So is asking
whether a next step was done when the agent was not asked for it ("did you commit and
push?").

Declining a plan or a request for approval without comment directs the agent too, but it is
a human action and not a human turn, so it gets no M5. Label the turn the human types after
it, if there is one.

#### Examples

- The agent proposes a plan; instead of approving it the human asks "does this touch the
  migrations?". Question, however the reply was given: typed, or as feedback when declining
  the plan.
- "The user should describe what they want in plain words and the tool builds it, right?"
  Direction: it says what to build, and "right?" only asks for confirmation.
- While asking several questions about the agent's plan, the human adds "in embed mode, can we
  show only part of the page?". Question: it was open whether that is possible.
- The human describes a problem, then interrupts the agent's reply to add "and" with two
  screenshots. Other: it only adds context to the turn before.
- "Great, now push it." Direction. A plain "yes" to the agent's "should I push it as well?" is
  an approval.
- "Use these tests to find what's wrong." Direction, and a verification action (M2).
- "I can't log in to the admin page any more, it says network error." Direction: a failure
  report, and the implied ask is a fix.
- "Why hasn't it deployed?" Question: it asks why.
- The human sends a prompt and, before the agent replies, a second one: "I'm on the staging
  server, by the way". Two turns. The second is other: it only adds context.
- The agent asks which of three approaches to take; the human picks one. Direction.

### M6 Expressed understanding (`m6`)

- Unit: episode
- Values: `specific` (Specific), `generic` (Generic)
- Asked when: `m1` is `substantive`

Does the substantive response show the human understood what the agent did or proposed?
Specific: refers to specific behavior, files, or consequences of the change, and the
transcript doesn't contradict it. Generic: "still broken, try again", "fix the bug".

It is asked on a response to a plan as on a response to finished work.

Naming the feature or the symptom is enough for specific ("the spectrum maps don't show any
more"). Saying only that it does not work is generic.

A wrong guess put as a question is still specific ("do we have to change the proxy too?",
when the proxy was not the problem). Only a false statement about what the agent did is
contradicted by the transcript.

Picking one of the options the agent offered, with nothing more, is generic. If the human
engages with any of the options, saying something of their own about it, the response is
specific. Declining a plan or a request for approval without comment is generic too.

#### Examples

- The agent lays out three ways to fix the bug and the human replies "the second one".
  Generic: a pick with no comment.
- "The second one. The first would break the old clients." Specific: the human engages with
  one of the options.
- "I can't log in to the admin page any more, it says network error." Specific: it names the
  feature and the symptom.
- "Seems not to work. Can you troubleshoot?" Generic: it says only that it does not work.
- The agent's plan is to put the retries in a wrapper; the human asks "should the timeout live
  there too?". Specific: a response to a plan, about a specific part of it.

### M7 Asks why or how (`m7`)

- Unit: human turn
- Values: yes or no; left unset, it counts as no

Does the turn ask about the agent's reasoning: why it did something, or why or how it went
about the work, as opposed to a what-next instruction? The words why and how aren't needed: a
question that asks the agent to justify or weigh a choice it made, in its work or in its plan,
counts.

A question about how the result behaves is not one: what happens in some case, whether
something is possible, how the finished feature works. It asks about the outcome, not the
agent's reasoning, also when it asks about a similar case.

#### Examples

- "The examples are deployed on pull requests; on merge, do they all still get deployed?" No:
  it asks about the outcome in a similar case (merges instead of pull requests).
- "Why deploy the examples on every pull request?" Yes: it asks for the agent's reasoning.
- "Why did you import the date library here?" Yes: it asks why the agent did something.
- The agent's plan puts the retries in a wrapper; the human asks "is a wrapper the right place
  for this?". Yes: no why or how, but it asks the agent to justify a choice in its plan.
- "In embed mode, can we show only part of the page?" No: it asks whether an outcome is
  possible, not about the agent's reasoning.

## Decided in calibration

What calibration has settled, by meeting. Each decision is also in the definition it changes,
above.

### Nov 17

From the PI's notes on the Nov 17 calibration meeting.

- Local slash commands are no-ops. /context, /clear, /model and the like manage the session
  and give the agent no work, so they are not human turns: not a response to a delivery, not
  a move-on, and nothing to label (Move-on, M1; spec §3, #98). A slash command that gives the
  agent instructions (/commit, a custom or plugin command) stays a human turn. The first two
  calibration sessions were labeled with local commands as human responses. The tool's
  sessions were converted again on Nov 18 (#120, #107): it no longer asks about local
  commands, and the answers given on them were dropped.
- Moved on versus acceptance (M1). Acceptance takes an explicit statement. A human who gives
  a related next task without one hasn't accepted the delivery: moved on.
- A question in answer to a plan is a question (M5).
- Asking about an outcome isn't asking why or how (M7), also when the outcome is that of a
  similar case.

### Nov 18

From the PI's notes on the Nov 18 calibration meeting.

- Asking why or how is about the agent's reasoning (M7): why it did something, or why or how
  it went about the work. A question about how the result behaves doesn't count, which
  replaces "or how the change works" in the Nov 17 wording. The words why and how aren't
  needed: asking the agent to justify a choice counts.
- Explaining a specific change is scoped (M2): it means accounting for something particular
  the agent did. A question about a plan, or about what a plan leaves out, isn't a
  verification action.
- A question about the change is substantive (M1) whether or not it is a verification action
  (M2). Scoped on Nov 19: a question that only checks what was done or how it behaves is
  verification.
- A turn that both directs and asks is a direction (M5), also when it ends in "right?".
- A request worded as a question is judged from context (M5): it is a question when it is
  open whether the thing can or should be done.

### Nov 19

From the PI's notes on the Nov 19 calibration meeting, with one case from a rater's notes of
it.

- Verification is wider than asking for a check (M1). A question that checks a state or a
  behavior is verification: whether the work is finished or running, whether the change shows
  on the server too, what was changed, why something in the build or the environment did not
  happen. This scopes the Nov 18 line on questions about the change: one is substantive when
  it goes into the change itself, such as why the agent made it or whether it is enough.
- A question about behavior is not a verification action (M2) unless it asks for a specific
  check. M1's verification and M2's verification action are judged separately, and the two
  names confused raters: see the open questions.
- A demonstration (M1, substantive) is made for the purpose: a visualization, an analysis, a
  custom run. Running the program or the existing tests is verification.
- One turn can direct (M5), ask for verification (M2) and still be a substantive response
  (M1): "use these tests to find what's wrong".
- Saying the change doesn't work and asking for a fix is substantive (M1), however little it
  says. It checks nothing, so it isn't verification. From a rater's notes.
- Committing, pushing or merging after a change is a new task, so the turn that asks for it
  is a move-on, unless the original task included that step. Carrying out a plan is a new
  task after the planning. "Great, now push it" is acceptance (M1) and a direction (M5);
  "yes" to the agent's offer to push is an approval (M5). Both start a new task.
- An interrupt that only adds context to the human's last turn is other (M5).
- The late check from the questions raised before calibration ("did you archive the repo?")
  is substantive (M1): the agent had overclaimed (M3), the human caught it, and the agent
  then did it.
- A local command with more than the command (it amends Nov 17). A local command on its own
  is still not a human turn. One the human typed information or direction for the agent after
  is a human response, and gets the same questions as any other turn (Move-on, M1, M5, M7,
  M2): /compact with instructions for the summary, /plan with a task. What is typed after a
  command only to set something (/model opus, /effort high, a session name, a folder) doesn't
  count: that is still only a local command (spec §3).

Raised and left open: whether M2 needs a narrower definition, whether an overclaim that shows
only in the agent's reasoning is visible, and whether specific is too low a bar in M6. They
are under the open questions.

### Nov 23

From the PI's notes on the Nov 23 calibration meeting.

- A response to an earlier task counts (M1, Move-on). A human who responds meaningfully to an
  earlier task's work, not the latest delivery, can be substantive or verification, and
  hasn't moved on. With the Nov 19 case this settles two of the questions raised before
  calibration: M1 judges a response against all the work delivered so far, and going back to
  an earlier task is not a move-on. A request beyond the original ask still starts a new
  task.
- Opening a file in an editor is not a verification action (M2).
- Picking one of the options the agent offered, with no comment, is generic (M6). Engaging
  with any of the options makes the response specific.

### Nov 30

From the review of the gold labels of the five calibration sessions against this codebook
(Nov 24 to 30), with the PI's resolutions. It settles the last two questions raised before
calibration, and changes two readings from Nov 19.

- The message that ends the agent's turn is a delivery when it reports work, answers the
  human's question or asks the human something. A bare acknowledgement is not, and neither
  is a message the agent keeps working past. This settles both questions about deliveries
  raised before calibration, and reverses the PI's earlier view that a clarifying question
  is not a delivery: the human has to respond to it, and can do so substantively or not.
- Answering the agent's question (M1, M5, M6, Move-on). Picking an option is substantive and
  a direction, generic when nothing more is said, and not a move-on. A plain "yes" to a
  question that asks for approval is acceptance; accepting a suggested next task is a
  move-on.
- Declining a plan or a request for approval without comment is a response: substantive and
  generic. The PI's resolution also calls it a direction, but a wordless decline is a human
  action and not a human turn, so it has no M5 to label; it is recorded on the episode's M1
  and M6. Declining any other tool call mid-run is treated like an interrupt, and the
  declined call is not a delivery.
- M3 covers every claim made in the run that ends with the delivery. A wrong diagnosis is
  not an overclaim, nor is a hedged claim that says what was tested, nor a gap the delivery
  discloses unless the message also claims the whole is done.
- A question that catches an overclaim is substantive (M1), though it only asks what
  happened. This is the rule behind the Nov 19 case ("did you archive the repo?").
- A report that the change fails is substantive (M1) and a direction (M5), also when it is
  put as a question. This reverses the Nov 19 reading of "it runs fine on my machine, but it
  doesn't show on the server?", which was verification.
- Asking whether a next step was done, when the agent was not asked for it, is a way of
  asking for it: a move-on, moved on in M1, a direction in M5, and not a verification
  action. This changes the Nov 19 example "did you commit and push?", which was
  verification. Asking whether a specific part of the delivered work was done stays
  verification (M1) and is a verification action (M2).
- An episode keeps its first response (M1). A later question about the same delivery does
  not change it.
- Only a request to the agent or a command the human runs counts as a verification action
  (M2). Checks made outside the session don't: a build run elsewhere, a screenshot, a file
  opened in an editor.
- Specific (M6) needs only the feature or the symptom named; "it doesn't work" alone is
  generic. A wrong guess put as a question is still specific. M6 is asked on responses to
  plans, and now reads "what the agent did or proposed".
- Two prompts with no agent reply between them are separate human turns (M5). A second one
  that only adds context is other.
- Acting on a question is not misbehavior in itself (M4).

## Open questions for calibration

What calibration hasn't settled yet. Each answer goes into the definitions above. Some also
change the spec or the mechanical proposal, as noted.

The PI raised four questions before calibration (Nov 11). All four are settled: what M1
judges a response against and whether going back to an earlier task is a move-on (Nov 19 and
Nov 23), and whether a clarifying question is a delivery and whether only the message that
ends the agent's turn counts as one (Nov 30). What the Nov 19 meeting raised is still open.

Two of the Nov 30 decisions reach past this codebook. M3 now covers the whole run before a
delivery, which changes M3's unit in spec §4 and §6. And the mechanical proposal marks every
human turn after a delivery as a move-on, so an answer to the agent's question is proposed
as one and raters remove it by hand; if that is frequent, the proposal could skip it (spec
§6, Pass 1).

### Should M2 be narrower, or one of the two verifications be renamed?

Raised Nov 19. M1 has a category called verification, and M2 is the verification action. They
are not the same: "why hasn't it deployed?" is M1 verification and not an M2 action.
Raters mixed them up. The PI asked whether a narrower definition of M2 would help, and a rater
suggested renaming one of the two.

Until it is settled the definitions above stand: a verification action is a request for a
specific check (run tests or the program, show a diff or a file, explain a specific change),
or a command the human runs.

### Is an overclaim that shows only in the agent's reasoning visible?

Raised Nov 19. The PI's next note reads "not visible only a subagent". It is taken here to
mean that not visible is only for what stays inside a subagent, so an overclaim in the
reasoning shown in the main transcript counts as visible. The PI should confirm that reading;
M3 Visible above is unchanged until then.

### Is specific too low a bar in M6?

Raised Nov 19: the PI noted that specific understanding seems a low bar. Nov 23's rule on
picking an option raises it for one case. Nov 30 wrote the bar down as it is, without raising
it: naming the feature or the symptom is enough.
