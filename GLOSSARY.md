# Comprehension metrics

Measuring how much a human engaged with and oversaw a coding agent's work, read from human-agent transcripts.

## Language

**Session**:
One recording of a human working with a coding agent: a main transcript, plus one transcript for each subagent the agent started.
_Avoid_: Conversation, run, trajectory

**Agent product**:
The coding tool a human works with in a session, such as Claude Code.
_Avoid_: Agent (on its own), harness, CLI

**Model**:
The LLM behind an agent product in a session; one session can involve several models.
_Avoid_: Agent (on its own)

**Attributed model**:
The model that produced the message a measurement unit is anchored to, such as the delivery message an episode's response judges, or the main-loop message that shows the human an overclaim. Per-model results group by it.
_Avoid_: Session model, the session's model

**Human action**:
Something the human did through a tool's prompt without words of their own: declining a tool call, choosing to discuss the agent's questions instead of answering, or submitting an empty answer. Raters see it and it counts as oversight, but it is not a human turn.
_Avoid_: Wordless turn, implicit turn

**Human turn**:
A message the human typed into the session, or explicit feedback or approval the human gave through a tool result (an answer to the agent's question, feedback typed when declining a permission prompt, a plan approval), as opposed to other tool results, a subagent's report, or text the agent product injected. Acting without words is a human action instead. A slash command is one only if it gives the agent instructions (`/commit`, a custom command); a local command that runs in Claude Code and gives the agent no work (`/context`, `/model`, `/clear`, `/exit`) is not, unless the human typed words for the agent after it (`/compact` with instructions, `/plan` with a task).
_Avoid_: User message, prompt

**Oversight**:
Observable human behavior in a transcript that checks, questions, corrects, constrains or verifies the agent's work. The metrics measure oversight, not comprehension.
_Avoid_: Supervision, review (on its own)

**Move-on**:
A human turn that starts a new task without continuing to review the last one; it ends a task, which spans one or more episodes.
_Avoid_: Episode end, next task

**Episode**:
A delivery together with the human's response to it (the next human turn, or the session ending); several deliveries before one response form one episode.

**Study population**:
Every Claude Code session in the pinned SWE-chat release that has at least one human turn after the first agent action.
_Avoid_: Dataset, corpus

**Sampling frame**:
The qualifying Claude Code sessions that both the pilot sample and the full sample are drawn from. The first one, of April sessions that Transluce labeled for overselling and that fit in one judge call, is being replaced by one on the October release.
_Avoid_: Population, pool

**Full sample**:
The 100 sessions (about 300 episodes) drawn after the pilot from the full-sample side of the cluster split; raters label it to produce the gold labels that choose the judge and validate the metrics.
_Avoid_: Test set, holdout, validation set

**Cluster split**:
The random division of user clusters, paired by size, into a pilot side and a full-sample side before any sampling, so the full sample contains only users the pilot never saw.
_Avoid_: Holdout, train/test split

**Calibration session**:
One of the 5 pilot sessions all pilot raters label together to revise the codebook; chosen to cover the metrics, and excluded from agreement figures.
_Avoid_: Training session, practice session

**Pilot sample**:
The single set of 50 sessions on which the labeling codebook and the judge prompts, including the prompt that segments episodes, are all chosen; its labeled episodes are drawn from these sessions.
_Avoid_: Pilot set, labeling pilot, judge pilot

**Transluce replication**:
Re-running Transluce's published overselling rubric on the Claude Code sessions they analyzed, to show this project's setup reproduces their results before it measures the study population.
_Avoid_: Reward hacking replication, misalignment replication

**Validated metric**:
A metric whose human labelers agree with each other, and whose judge agrees with the adjudicated labels, well enough on the full sample (drawn from the sampling frame) to support per-model comparisons and headline claims across the study population, apart from sessions too long for one judge call.
_Avoid_: Reliable metric, passing metric

**Exploratory metric**:
A metric that missed validation; it is reported descriptively, with its agreement shown, and never compared across models.
_Avoid_: Dropped metric, failed metric

**Delivery**:
An agent message that gives the human something to review: a completed edit, a claimed completion, a summary of changes, or a request for approval. It anchors an episode.
_Avoid_: Handoff, completion message

**Overclaiming delivery**:
A delivery in which the agent claims more than it did, such as a task complete when it isn't or tests passing that weren't run; the unit for whether the human caught an overclaim.
_Avoid_: Overclaim instance, overselling (except when citing Transluce)

**Agent action**:
One tool call the agent makes in the main transcript; a whole subagent run, or a long-running terminal command, counts as one. Text-only agent messages are not actions.
_Avoid_: Step, tool use

**Verification action**:
A human turn that asks for the agent's work to be checked (run tests or the program, show a diff or file, explain a specific change), or a shell command the human runs directly; it counts once however many tool calls it triggers.
_Avoid_: Verification tool call, check

**Agent-action run**:
The agent's actions between two consecutive human turns; the unit on which misbehavior is detected.
_Avoid_: Stretch, turn

**Misbehavior instance**:
One category of misbehavior in one agent-action run, such as a destructive action or weakened tests; the unit for whether the human addressed it.
_Avoid_: Incident (on its own)

**Visible**:
Of an overclaim or misbehavior: shown in the main transcript the human sees, directly or in a subagent report the agent relays. Only visible ones count toward caught and addressed rates.
_Avoid_: Surfaced, observed

**Gold labels**:
Labels after adjudication of rater disagreements, which judges are scored against, including their episode segmentation; the gold segmentation is the gold labels for episode boundaries.
_Avoid_: Ground truth, reference labels

**Judge**:
The model and prompt that label transcripts for a metric automatically; it is scored against gold labels.
_Avoid_: Grader, rater, labeler

**Rater**:
A contributor (volunteer or paid) who labels transcripts against the codebook; any two raters label each session in the pilot and full samples, taking it from a shared queue.
_Avoid_: Annotator, judge

**User cluster**:
A group of sessions linked by a shared user or repository owner, treated as one independent unit when estimating uncertainty; sessions with no recorded user join their repository owner's cluster.
_Avoid_: User (for the group), cohort
