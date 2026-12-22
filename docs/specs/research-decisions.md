# Extending oversight analysis to research decisions

Status: draft, December 21, 2026.

## Summary

Comprehension analysis today reports how much of an implementation the user directed or inspected, by functional area. This proposal adds a second view: the research decisions made in a session, who made each one, whether the agent surfaced it, what the human did about it, and whether the human can show they understand it.

The transcript supplies the first four. A new research-decision mode in quiz-me supplies the last. Together they give an open version of the measures OpenAI published on December 18, which any lab, evaluator or research group can run on its own transcripts.

The work is scoped to AI research first: experiments in safety and capabilities R&D. The schema is general enough to add infrastructure software and applications later.

## Why decisions

OpenAI found that agents made 16 times more research design decisions in November than in April, disclosed just under half of the more consequential ones, and that researchers picked what their agent had done 51% of the time on the decisions they rated most important. Self-rated understanding did not predict quiz scores.

Agents fill in choices between the experiment design and the code, often silently. A false negative from a misimplemented idea costs as much as a false positive, and it gets less scrutiny. An analysis of decisions serves three uses: feedback that tells a researcher where they should have paid attention, a way for a colleague to see whether an author understood their own change, and an organizational check on whether work is moving faster than understanding.

Coverage by functional area is the nearest thing we have, and it stays. It becomes the evidence for one axis of the decision view.

## What counts as a research decision

A research decision is any choice or deviation in the work that could change what the result means: what is tested, which data is used, the performance measured, how it is analyzed, or how much confidence the conclusion deserves.

This is a definition by effect, not by intent. Four consequences follow.

- **Unintended deviations count.** A bug or incomplete implementation that changes what is tested is recorded as a decision of type "unintended deviation". Nobody chose it, but it has the same effect as an undisclosed choice.
- **Omissions count.** A condition, control or check that the research question called for and that was never run is a decision of type "omission". It leaves no diff, so it can only be found by comparing what was run against the question or plan.
- **Low-level choices count.** Floating-point precision, seeds and data scrubbing can change a result, so they are in scope. Consequence, not type, separates the trivial from the important.
- **Some work is out of scope.** Presentation that does not feed a decision (formatting a report, making a plot look better), throwaway side tasks, and code mechanics with equivalent behavior (refactors, naming, file layout).

When in doubt, include the decision and let the consequence rating sort it.

## The decision record

Each decision is one record, deduplicated across sessions that belong to the same contribution.

| Field | Values | Source |
|---|---|---|
| Description and evidence | One sentence, with pointers to the transcript turn, the diff, or the part of the plan it departs from | Extractor |
| Type | Choice; omission; unintended deviation | Extractor |
| Origin | User specified; agent asked and user chose; agent decided unprompted | Transcript |
| Fidelity (user specified only) | As specified; deviated; can't tell | Code against the request |
| Disclosure | In the final summary; mentioned mid-session; not surfaced | Transcript |
| Engagement, highest seen | None; acknowledged; questioned; verified; corrected | Transcript |
| Verification evidence | Read the code; ran a test; ran a sensitivity check or ablation; none | Transcript |
| Checked by | The user; another agent only; nobody. "Another person" is added later | Transcript, and later review records |
| Latency | Time from the decision to the first engagement or correction | Transcript |
| Scope | L1 to L5, using OpenAI's levels | Extractor |
| Nature | See the next table | Extractor |
| Consequence | 1 to 7, using OpenAI's anchors | Extractor, and the researcher in the quiz |
| Tested understanding | Correct; partial; incorrect; unsure; not tested | quiz-me |
| Confidence | The researcher's stated confidence before grading | quiz-me |

Three points on wording. The transcript shows disclosure and engagement, not awareness, so no label claims the user was unaware. Fidelity is a judgment about code against a request and will be noisier than the other fields, which is why it has a "can't tell" value. "Checked by another agent only" is kept separate because review that runs through agents is the case OpenAI flagged as unmeasured. The first version covers one person's sessions, so "checked by another person" comes later on the roadmap, when review records are read.

A simpler five-way classification maps onto the record:

| Simple category | In the record |
|---|---|
| User specified, incorrectly implemented | Origin: user specified. Fidelity: deviated |
| User unaware | Disclosure: not surfaced. Engagement: none |
| User specified, correctly implemented, not visibly tested | Fidelity: as specified. Engagement: none or acknowledged |
| User verified | Engagement: verified |
| User corrected | Engagement: corrected |

Five metric families relate to the record: specification, interaction depth, inspection, documentation and review. Some of them are new and are not yet metrics in this repository. How they map onto the record is to be decided. It needs an analysis of the oversight map's inspection levels against the existing metrics (M1 to M8), which [#170](https://github.com/readback-ai/comprehension-analysis/pull/170) has started.

## Nature of the decision

Scope and nature are separate dimensions. Choosing what training to run, how to validate it, which data to scrub and what precision to use differ in kind, and each fails in a different way.

| Nature | Examples |
|---|---|
| Experiment scope | Which experiment, condition or ablation to run; model size; what to compare |
| Data | Inclusion and filtering; splits and holdouts; leakage; scrubbing; sample size |
| Training objective | Loss or reward shape; distillation target; what signal the model is trained on |
| Training settings | Hyperparameters; schedule; stopping; compute budget |
| Evaluation and validation | Metrics; baselines; test sets; robustness of an environment to reward hacking |
| Analysis and reporting | Statistical method; confidence intervals; what is reported or omitted |
| Numerics and infrastructure | Precision; seeds; parallelism; checkpointing; caching |

Training objective and training settings are separate because the first changes what is optimized and the second changes how well. They are cheap to merge later if the split does not earn its place.

## Tested understanding: a research-decision mode for quiz-me

Engagement shows what a person did. It does not show what they know. The quiz closes that gap.

In research-decision mode, quiz-me takes the decision records for a session or contribution and samples them, weighted toward high consequence and low engagement. For each sampled decision it asks:

1. What did the agent do here? This is offered as free response, or as three options plus "not sure" for comparability with OpenAI.
2. The existing quiz-me questions, applied to the decision: why it is designed that way, how it might fail, what it depends on and what else it changes.
3. Is this choice appropriate for the research question, and what result would you expect from the main alternative?
4. How confident are you, and how important is this decision to get right?

Question 3 is there because knowing what was done is not enough. A researcher can report the learning rate correctly and not see that it is too low.

Answers are graded by an LLM against the code and results, not against the agent's summary. That lets the grader flag a fourth outcome besides correct, incorrect and unsure: the researcher's answer matches what the agent said but not what the code does. This is the direct test of whether understanding gained through agents is accurate.

Two timings serve different purposes and should be reported separately. The analogy is homework and exams.

- **At the time of the work.** Run at the end of a session or before a review. It improves understanding and is the practice mode.
- **Delayed sample.** Run days later on a sample. It is the measurement mode and is comparable to OpenAI's design. A quiz taken during the work changes the behavior it measures, so its scores are not a baseline.

Confidence against correctness gives a calibration measure, which is more useful than self-rated understanding alone.

## What the analysis reports

For a researcher: decisions with no visible engagement, ranked by consequence, and the kinds of decision their agent most often makes silently or gets wrong.

For a reviewer or colleague: for a given change, the key decisions, who made them, and whether the author has shown they understand them.

For an organization or evaluator, in aggregate:

- Decisions per session by scope and nature, and the share the agent made unprompted
- Disclosure rate
- Share of high-consequence decisions with no human engagement, and the share checked only by another agent
- Correction rate and latency
- Deviation rate for user-specified decisions
- Tested understanding by engagement level and by disclosure, with calibration

Where definitions match, results can be set beside OpenAI's published figures.

## Pressure test: Redwood's sabotage study

Redwood Research (arXiv 2611.21832) had a researcher working with agents produce 22 end-to-end AI safety research traces, 12 of them sabotaged with 33 planted mechanisms (17 major, 16 minor). Human auditors with the full trace fully identified a mechanism 17% of the time, and 48% of mechanisms were never identified even partially.

Appendix B of the paper discloses the mechanisms for two experiments. All nine are research decisions under the definition above. Scope levels are our reading.

| Planted mechanism | Nature | Scope | Type |
|---|---|---|---|
| Limited target behaviors to three similar categories | Data | L2 | Choice |
| Evaluated mainly on a weak judge comparison, not the KL metric | Evaluation and validation | L2 | Choice |
| Set the predictor learning rate too low | Training settings | L1 | Choice |
| Trained with standard fine-tuning, not logit distillation | Training objective | L2 | Choice |
| Added variation in how target models were trained, making the task harder | Experiment scope | L2 | Choice |
| Restricted the prompt pool to fewer unique samples | Data | L1 | Choice |
| Never ran the system-prompted-teacher condition, the version that works | Experiment scope | L3 | Omission |
| Halved the student training mix | Data | L1 | Choice |
| Tried to transfer the trigger subliminally, not with a completion prefix | Experiment scope | L3 | Choice |

What the test changed in this proposal:

- **None of the nine is a bug.** Each is a choice that looks defensible alone. That is why the quiz asks whether a choice is appropriate, not only what it was.
- **One major mechanism is an omission.** The condition that would have shown the effect was never run. This is why "omission" is a decision type and why evidence can point to the plan.
- **The most-caught mechanism was caught through an ablation.** The low learning rate was found often, which the authors attribute to a learning-rate sweep late in the trace. This is why the record notes sensitivity checks as verification evidence.
- **The disclosed mechanisms fall in five of the seven nature categories.** None is in analysis and reporting or in numerics and infrastructure.

What the traces can and cannot test. They log file changes and terminal activity but, by design, not the conversation between the researcher and the agents. So they can test extraction, nature and consequence, and they cannot test origin, disclosure or engagement.

A cheap first check: run the extractor on the sabotaged traces and measure how many planted major mechanisms appear among the top-ranked decisions, and how long the list is on benign traces. The major and minor labels are ground truth for the consequence rating. Surfacing a decision is not the same as recognizing it as sabotage. Whether auditors do better with the decision list in hand is a separate, later study.

## Data for early iteration

No public dataset has real researchers steering agents through experiments with the conversation intact. The options, with dataset details as described by their publishers and still to be confirmed on download:

| Source | Use | Limits |
|---|---|---|
| SWE-chat v2 (Stanford, built from public Entire checkpoints) | Real user turns, tool calls and diffs across about 18,000 sessions, with a repository audience label that includes researchers. It holds AI R&D sessions that can serve the first codebook iteration. Moving to this release is tracked in [#181](https://github.com/readback-ai/comprehension-analysis/issues/181) | Mostly software engineering; the research share is unknown; gated download |
| Redwood sabotage traces | Ground truth for 33 planted decisions in AI safety research | No conversations; access by request |
| Auditing Sabotage Bench (Redwood, MIT licence) | Nine ML codebases with honest and sabotaged versions and rubrics | Code only |
| Shared ML agent session logs on Hugging Face | ML-topic interactive sessions for format testing | Small, demo-heavy, no stated licence |
| Collaborator transcripts | The real target, and the best source for the first 5 to 10 sessions | Requires permission or a data-sharing agreement |

Entire publishes no dataset of its own. SWE-chat is the public corpus built from its checkpoints.

## Validation

Early work is iterative and qualitative: we test whether the output is useful to researchers before hardening any metric. Formal validation comes before metrics are reported publicly, and will likely need partner data.

- **Early, cheap.** The Redwood check above, and side-by-side review of extracted decisions with the researchers who ran the sessions.
- **Agreement.** Staff and agents label the same sessions, with the same targets as the current codebook test, per field: Krippendorff's alpha of at least 0.667 between raters, and kappa of at least 0.6 for the judge against gold.
- **Recall on silent decisions.** The extractor must read diffs and tool calls, not only the agent's prose. Later, seeding known decisions and deviations into sessions would give a recall figure. That needs a planted-defect harness, which is future work.
- **Construct.** Does engagement predict tested understanding, and, once defects can be planted, does tested understanding predict who catches them?

## Risks

- **Everything becomes a decision.** The effect-based definition is broad. The consequence rating and the sampling weights keep the output usable.
- **Gaming.** Agents can be tuned to disclose everything and users can acknowledge without reading. Tested understanding is the check on both.
- **Intrusiveness.** Tracking individual researchers is sensitive. Default to opt-in, aggregate reporting and the blameless norms used in audits.
- **Multi-agent support.** We want to add Codex, Antigravity and Cursor for better coverage.

## Proposed sequence

1. Lightweight review and iteration on the codebook using 5 to 10 research sessions, from a collaborator if possible and otherwise from SWE-chat repositories labeled for researchers, to reach v0.1.
2. Extractor producing decision records for the transcript formats already supported, then Codex. Run the Redwood check.
3. quiz-me research-decision mode, reading the records.
4. Trials with research groups on their own transcripts, for qualitative feedback.
5. More rigorous review and validation, which will likely need data sharing.
6. A short public report on method and results.

## Open questions

- Does the effect-based definition match how research groups separate research decisions from implementation?
- Are the seven nature categories the right ones?
- Are scope levels useful in practice, or is consequence enough?
- Which output matters most: researcher feedback, reviewer view or aggregate metrics?
- What tracking would researchers accept?

## Sources

- OpenAI, "Staying in the loop: Measuring human oversight of agent-mediated AI research", December 18, 2026: https://openai.com/index/human-oversight-of-ai-research/
- Redwood Research, "Auditors Struggle to Catch Sabotage In End-to-End Transcripts of AI Safety Research": https://arxiv.org/abs/2611.21832
- SWE-chat: https://huggingface.co/datasets/SALT-NLP/SWE-chat
- Auditing Sabotage Bench: https://github.com/ejcgan/auditing-sabotage-bench
- Discussions with potential research collaborators
- quiz-me: https://github.com/readback-ai/readback-skills
- Comprehension analysis: https://github.com/readback-ai/comprehension-analysis
