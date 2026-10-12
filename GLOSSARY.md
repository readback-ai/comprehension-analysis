# Comprehension metrics

Measuring how much a human engaged with and oversaw a coding agent's work, read from human-agent transcripts.

## Language

**Session**:
One transcript of a human working with a coding agent.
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

**Episode**:
A span within a session that starts when the agent delivers something the human could review and ends at the next human turn that moves on.

**Study population**:
Every Claude Code session in the pinned SWE-chat release that has at least one human turn after the first agent action.
_Avoid_: Dataset, corpus

**Sampling frame**:
The qualifying Claude Code sessions in the pinned release that Transluce labeled for overselling and that fit in one judge call; both the pilot sample and the full sample are drawn from it.
_Avoid_: Population, pool

**Calibration session**:
One of the 5 pilot sessions all pilot raters label together to revise the codebook; chosen to cover the metrics, and excluded from agreement figures.
_Avoid_: Training session, practice session

**Pilot sample**:
The single set of 50 sessions on which the labeling codebook, the episode segmentation rule and the judge prompts are all chosen; its labeled episodes are drawn from these sessions.
_Avoid_: Pilot set, labeling pilot, judge pilot

**Transluce replication**:
Re-running Transluce's published overselling rubric on the Claude Code sessions they analyzed, to show this project's setup reproduces their results before it measures the study population.
_Avoid_: Reward hacking replication, misalignment replication

**Validated metric**:
A metric whose human labelers agree with each other, and whose judge agrees with the adjudicated labels, well enough on the full sample to support per-model comparisons and headline claims.
_Avoid_: Reliable metric, passing metric

**Exploratory metric**:
A metric that missed validation; it is reported descriptively, with its agreement shown, and never compared across models.
_Avoid_: Dropped metric, failed metric

**Delivery**:
An agent message that gives the human something to review: a completed edit, a claimed completion, a summary of changes, or a request for approval. It starts an episode.
_Avoid_: Handoff, completion message

**Gold labels**:
Labels after adjudication of rater disagreements, which judges and segmentation rules are scored against; the gold segmentation is the gold labels for episode boundaries.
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
