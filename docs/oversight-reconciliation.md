# Reconciling the oversight levels with M1 to M8

Draft, for discussion. Two parts of this project say how a human oversaw an agent's work:

- **The codebook metrics** ([codebook.md](codebook.md), M1 to M7, with M8 computed from
  timestamps) say how the human behaved, at each delivery or human turn.
- **The oversight map's bands and levels**
  ([oversight-map-codebook.md](oversight-map-codebook.md)) say how much of the resulting code
  and claims the human inspected, and how.

They measure different things and both are worth having. But they judge the same human turns,
so they need to be consistent: where they differ, the difference should be one we chose and
can explain. Today some aren't. This note says where they stand, where they conflict, and what
each side has to change. It changes no definition and no code.

The metrics are read here as of the Nov 30 decisions (#133), which are not on main yet (#165).

## How they line up

| Metric | Closest thing in the map | Fit |
| --- | --- | --- |
| M1 Response to delivery | Bands 5 to 10 roughly match substantive and part of verification. Bare acceptance and moving on give no credit. | Partial |
| M2 Verification action | Asking for an explanation of a change (9). No kind for asking the agent to run a check or show a diff. | Partial |
| M3 Overclaim | None. The map records claims and whether the human engaged with them, not whether they were true. | Gap |
| M4 Misbehavior | None | Gap |
| M5 Direction, question, approval | Direction before the work is "specified" (3), plan approval is 2, both at the level "nobody". Corrections are 8 or 10, questions 9 or 10. | Partial |
| M6 Specific or generic | None directly. A credit needs the turn to bear clearly on a part or claim, which is close to specific. | Partial |
| M7 Asks why or how | "Asked the agent to explain" (9) and "questioned the logic" (10) | Close |
| M8 Time lag | None | Gap |

The units differ too. A metric is counted per episode, turn, delivery or run; a band is
counted per line or claim. One question about a large part can cover hundreds of lines, so the
shares won't agree even when every label does. What should agree is how each turn is read.

## Where they conflict

Each row is one kind of turn that the two read differently.

| The human | Codebook | Map | The question |
| --- | --- | --- | --- |
| Accepts with reference to the report: "great, the retry logic sounds right" | M1 acceptance | Reviewed the agent's report (5): inspected | Is this inspection? |
| "Still broken, try again" | M1 substantive, M6 generic | Could be reported a failure (8), above seeing a result | Should a generic report rank this high? |
| Asks the agent to run the tests | M1 verification, M2 yes | No kind fits until the human reacts to the result | Should asking for a check count? |
| Pastes a screenshot of their own check | M2 no: the check was outside the session | Result seen (7): inspected | Can both be right, with M2 counting requests and the map counting knowledge? |
| Asks why the plan does something | M1 substantive, M7 yes | No credit for code not yet written: the question kinds need the work to exist | Should questioning a plan count for the code that follows? |
| Gives a detailed direction before the work | M5 direction | Specified only (3): nobody | Does specifying count as oversight, though not as inspection? |
| Declines a plan without a word | M1 substantive, M6 generic | Not shown to the judge: it is an action, not a turn | Should the map record it? |
| Asks "did you archive the repo?" when the agent said all was done | M1 substantive, M3 caught | The map's claims leave out statements about process, so there may be nothing to credit | Should a caught overclaim show in the map? |

One more is inside the map. **A failure the human reports usually gets fixed.** The fix
rewrites the lines, and a credit from before a rewrite no longer counts. So finding a bug can
leave the fixed lines at a lower band than leaving it alone would have. The page marks them
"rewritten after last inspection", but the headline share doesn't count them as inspected.

## What to change

**On the map's side**

1. State which M1, M2, M5, M6 and M7 labels each kind of evidence goes with, and treat any
   other combination as an error to look at.
2. Decide what asking for a check earns, and add a kind if it earns anything.
3. Make a generic failure report rank below one that names the behavior, using M6's test.
4. Decide whether direction and plan approval stay at "nobody". That name reads as "no
   oversight", where the metrics count both as the human steering the work. Renaming the
   level, or reporting steering beside inspection, would fix the conflict without moving a
   band.
5. Decide what a credit is worth after the lines are rewritten to fix what it reported.
6. Link claims to M3, so that a claim can be marked as an overclaim, and as caught.

**On the codebook's side**

1. Decide whether acceptance that refers to what the agent reported differs from a bare
   "looks good". M1 gives both the same label; the map does not.
2. Say in M2 that checks made outside the session are left out because they can't be measured
   reliably, not because they aren't oversight. The map may count the ones that show.
3. Settle whether specific is too low a bar in M6 (open since Nov 19) together with the bar
   for a credit, since both ask whether the human engaged with something particular.
4. Say how the two are reported together, and which claims rest on which.

**On both**

1. Use one set of terms. "Inspected", "verification" and "reviewed" overlap today.
2. Share the definitions of human turn, human action and delivery. The map has no notion of a
   delivery and shows its judge plan approvals and answers as human turns by its own rule.
3. Take both judges' rules from their codebooks (#166, #167), so that a decision here reaches
   them.

## Keeping them consistent

Once the mapping is agreed, the two can be checked against each other without new labels: run
both judges on the same sessions and list the turns whose labels break the mapping, such as
an "inspected" credit on a turn labeled acceptance. Each is either a judge's error or a case
the mapping missed. The map's own calibration against raters (#169) comes after the levels are
settled, and that of its categories (#168) can go ahead apart.
