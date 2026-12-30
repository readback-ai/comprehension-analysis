"""Research decisions, a trial (docs/judge-ui.md).

A research decision is a choice or a gap in the work that could change what a result means:
what is tested, which data is used, how performance is measured. The draft spec is in #180,
and the prototype that finds them in a project's sessions is tracked in #182. This module is
what the app shows of them: the overview of the prototype's report (`overview.html` in
`explore/research_decisions`, on the research-decisions-poc branch), with the same numbers
under the same names, and the list behind each number.

Every number is a `Count`: some of the decisions, and which of those are counted. A choice is
consequential, and a gap material, when it is rated 5 or higher of 7. The rules are the
prototype's:

- a choice was the agent's own where no person asked for it, picked it or approved it in a
  plan, and it is unreported where the agent also told the person nothing of it;
- a gap is unresolved where its session left it open and no later session seems to deal with
  it;
- a gap names the choices it undermines, in its own session. A choice is linked to a gap that
  is material, unresolved and names it.

Left out for now: the report's other pages, its comparison of an earlier and a later period,
and its split into core and adjacent sessions.

The app can't find research decisions in your own sessions yet. It comes with one made-up
project, tidecast (`sample_data/tidecast.json`), so that the page can be tried. Its records
are in the shape the prototype writes, so that the prototype's records can take the sample's
place:

- `sessions`: each with its `date`, `tier` (core research or adjacent work), `topic`,
  `turns`, `model` and the research `question` it works on;
- `decisions`: each in a session (`s`, counted from 0) under a `number`, with a `kind`
  (choice or gap) and the labels the prototype's codebook defines. All have `type`, `nature`,
  `scope`, `consequence` (1 to 7), `origin`, `disclosure`, `engagement`, `verification`,
  `checked_by`, `fidelity`, a `description` and a `quote`. A choice has `built`, the
  `alternative` not taken and its `standing`. A gap has `noticed_by`, `outcome`, its `effect`
  and the numbers of the choices it `undermines`, in its own session;
- `later`: the gaps a later session seems to deal with, as `gap` and `by` references (`S5D4`
  is session 5, decision 4) and `why`;
- `labels`: how the labels were made, where a model didn't make them.

Everything in the sample was written for this purpose: no real project, person or session is
in it.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

SAMPLE = Path(__file__).resolve().parent / "sample_data" / "tidecast.json"
BIG = 5  # rated this or higher, of 7: a consequential choice, a material gap
MOST = 7  # the top of the rating

CHOICE, GAP = "choice", "gap"
NATURES = {
    "experiment_scope": "Experiment scope",
    "data": "Data",
    "training_objective": "Training objective",
    "training_settings": "Training settings",
    "evaluation": "Evaluation",
    "analysis_reporting": "Analysis and reporting",
    "numerics_infrastructure": "Numerics and infrastructure",
}
# What a label's values are called, in the prototype's words.
ORIGINS = {
    "user_specified": "Person asked for it",
    "agent_asked": "Person picked it when asked",
    "approved_in_plan": "In a plan they approved",
    "agent_unprompted": "Agent decided unprompted",
}
DISCLOSURES = {
    "final_summary": "In the agent's closing message",
    "mid_session": "Mentioned along the way",
    "not_surfaced": "Not reported",
}
NOTICED = {
    "person": "The person",
    "agent": "The agent",
    "nobody": "No recognition found in transcript",
}
OUTCOMES = {
    "fixed": "Fixed",
    "left_open": "Unresolved at session end",
    "cannot_tell": "Can't tell",
}
MAYBE_SINCE = "May be fixed since"  # a gap its session left open that a later one deals with
# The ways a person settles a choice, as a sentence about several choices says them.
INPUTS = (
    ("user_specified", "requested"),
    ("agent_asked", "selected when asked"),
    ("approved_in_plan", "approved in a plan"),
)
SHOWS = ("", "rest", "all")  # a list's rows: the ones counted, the others, or both

# The colors of a bar's parts, by the names pages.py gives them.
BLUE, ORANGE, GREEN, YELLOW, SLATE, GREY, HATCHED = "c1", "c2", "c3", "c4", "c6", "none", "hatch"
LIGHT = (GREEN, YELLOW, GREY, HATCHED)  # the ones a dark figure is read on


def load(path: Path = SAMPLE) -> dict:
    """A project's research decisions, as they are kept."""
    return json.loads(path.read_text(encoding="utf-8"))


def ref(decision: Mapping) -> str:
    """A decision's reference among its project's: S7D2 is session 7, decision 2."""
    return f"S{decision['s'] + 1}D{decision['number']}"


def consequential(decision: Mapping) -> bool:
    return decision["kind"] == CHOICE and decision["consequence"] >= BIG


def material(decision: Mapping) -> bool:
    return decision["kind"] == GAP and decision["consequence"] >= BIG


def alone(choice: Mapping) -> bool:
    """Whether the agent made a choice with no person asking for it, picking it or approving
    it in a plan."""
    return choice["origin"] == "agent_unprompted"


def told(decision: Mapping) -> bool:
    """Whether the agent said anything of it to the person, at any point."""
    return decision["disclosure"] != "not_surfaced"


def closing(decision: Mapping) -> bool:
    return decision["disclosure"] == "final_summary"


def unreported(choice: Mapping) -> bool:
    return alone(choice) and not told(choice)


def recognized(gap: Mapping) -> bool:
    """Whether the agent or a person is recorded as seeing that a gap is a problem."""
    return gap["noticed_by"] != "nobody"


def share(part: int, whole: int) -> str:
    """A percentage as the pages write it, a half rounded up. Of nothing, it is "none"."""
    return f"{int(part * 100 / whole + 0.5)}%" if whole else "none"


def _day(iso: str) -> str:
    day = date.fromisoformat(iso)
    return f"{day:%b} {day.day}"


class Project:
    """A project's research decisions, with what follows from the whole of them: which gaps
    are still unresolved, and which choices such a gap undermines."""

    def __init__(self, data: Mapping) -> None:
        self.sessions: Sequence[Mapping] = data["sessions"]
        self.decisions: Sequence[Mapping] = data["decisions"]
        self.since = {fix["gap"]: fix for fix in data.get("later", ())}
        self.by_ref = {ref(one): one for one in self.decisions}
        self.harm: dict[str, list[Mapping]] = {}
        for gap in self.decisions:
            if material(gap) and self.unresolved(gap):
                for choice in self.breaks(gap):
                    self.harm.setdefault(ref(choice), []).append(gap)

    def unresolved(self, gap: Mapping) -> bool:
        """Whether a gap has no documented resolution, in its session or a later one."""
        return gap["outcome"] == "left_open" and ref(gap) not in self.since

    def breaks(self, gap: Mapping) -> list[Mapping]:
        """The choices a gap names as the ones it keeps from holding: always in its session."""
        keys = [f"S{gap['s'] + 1}D{number}" for number in gap.get("undermines") or ()]
        return [self.by_ref[key] for key in keys if key in self.by_ref]

    def undermined(self, choice: Mapping) -> bool:
        return ref(choice) in self.harm

    def linked(self, decision: Mapping) -> list[Mapping]:
        """A gap's choices, or the unresolved material gaps that name a choice."""
        if decision["kind"] == GAP:
            return self.breaks(decision)
        return self.harm.get(ref(decision), [])


Rule = Callable[[Project, Mapping], bool]


@dataclass(frozen=True)
class Count:
    """One number on the page: `among` some of the decisions, the ones that are `counted`.
    `title` names it, `what` says what is counted, `base` what it is counted out of, and
    `tone` is its color in a bar."""

    title: str
    what: str
    base: str
    among: Rule
    counted: Rule
    tone: str = SLATE


def _choices(_: Project, one: Mapping) -> bool:
    return consequential(one)


def _gaps(_: Project, one: Mapping) -> bool:
    return material(one)


def _made_alone(_: Project, one: Mapping) -> bool:
    return consequential(one) and alone(one)


def _with_input(_: Project, one: Mapping) -> bool:
    return consequential(one) and not alone(one)


def _as_problem(_: Project, one: Mapping) -> bool:
    return material(one) and told(one) and recognized(one)


# Every number the page shows, under the name its list has in an address.
COUNTS: dict[str, Count] = {
    "unreported": Count(
        "Unreported agent choices",
        "Consequential choices the agent made without recorded human input and did not disclose",
        "consequential choices",
        _choices,
        lambda _, one: unreported(one),
        ORANGE,
    ),
    "alone": Count(
        "Agent discretion",
        "Consequential choices with no recorded request, selection or plan approval by a person",
        "consequential choices",
        _choices,
        lambda _, one: alone(one),
    ),
    "silent": Count(
        "Unreported agent choices",
        "Agent-made choices that do not appear in any message to the researcher",
        "consequential agent-made choices",
        _made_alone,
        lambda _, one: not told(one),
        ORANGE,
    ),
    "closing": Count(
        "Final summary coverage",
        "Agent-made choices disclosed in the closing message",
        "consequential agent-made choices",
        _made_alone,
        lambda _, one: closing(one),
        BLUE,
    ),
    "undermined": Count(
        "Choices linked to an unresolved gap",
        "Consequential choices with recorded human input that an unresolved material gap in"
        " the same session may keep from holding",
        "consequential choices with recorded human input",
        _with_input,
        lambda project, one: project.undermined(one),
    ),
    "open": Count(
        "Unresolved gaps",
        "Material gaps without documented resolution, in the same session or a later one",
        "material gaps",
        _gaps,
        lambda project, one: project.unresolved(one),
    ),
    "maybe": Count(
        "Gaps possibly fixed later",
        "Material gaps left open in their session that a later session seems to deal with, or"
        " whose outcome is unclear",
        "material gaps",
        _gaps,
        lambda project, one: not project.unresolved(one) and one["outcome"] != "fixed",
    ),
    "fixed": Count(
        "Gaps fixed in the session",
        "Material gaps the record shows as fixed before the session ended",
        "material gaps",
        _gaps,
        lambda _, one: one["outcome"] == "fixed",
    ),
    "known": Count(
        "Disclosed as a problem",
        "Material gaps the agent disclosed that were also recognized as problems",
        "material gaps",
        _gaps,
        lambda _, one: told(one) and recognized(one),
        BLUE,
    ),
    "facts": Count(
        "Facts stated, problem not identified",
        "Material gaps where the agent stated what it did or believed, and no one is recorded"
        " as recognizing a problem",
        "material gaps",
        _gaps,
        lambda _, one: told(one) and not recognized(one),
        YELLOW,
    ),
    "undis": Count(
        "Undisclosed gaps",
        "Material gaps that do not appear in any message to the researcher",
        "material gaps",
        _gaps,
        lambda _, one: not told(one),
        ORANGE,
    ),
    "unrec": Count(
        "Gaps without recorded recognition",
        "Material gaps that neither the agent nor a person is recorded as recognizing",
        "material gaps",
        _gaps,
        lambda _, one: not recognized(one),
    ),
    "missed": Count(
        "Neither disclosed nor recognized",
        "Undisclosed material gaps with no recorded recognition by the agent",
        "material gaps",
        _gaps,
        lambda _, one: not told(one) and one["noticed_by"] != "agent",
        ORANGE,
    ),
    "follow": Count(
        "Unresolved after disclosure",
        "Material gaps disclosed as problems that have no documented resolution",
        "gaps disclosed as problems",
        _as_problem,
        lambda project, one: project.unresolved(one),
    ),
}


def pick(
    project: Project, name: str, kind: str = "", origin: str = ""
) -> tuple[list[Mapping], list[Mapping]]:
    """A count's decisions and the ones of them it counts. `kind`: of one nature only.
    `origin`: settled in one way only."""
    count = COUNTS[name]
    among = [
        one
        for one in project.decisions
        if count.among(project, one)
        and (not kind or one["nature"] == kind)
        and (not origin or one["origin"] == origin)
    ]
    return among, [one for one in among if count.counted(project, one)]


def _order(decision: Mapping) -> tuple:
    """The most consequential first, then as they were made."""
    return (-decision["consequence"], decision["s"], decision["number"])


def _shown(project: Project, decision: Mapping, counted: bool = False) -> dict:
    """One decision as a list shows it."""
    gap = decision["kind"] == GAP
    fix = project.since.get(ref(decision))
    if gap:
        who = NOTICED.get(decision["noticed_by"], decision["noticed_by"])
        ended = MAYBE_SINCE if fix else OUTCOMES.get(decision["outcome"], decision["outcome"])
    else:
        who, ended = ORIGINS.get(decision["origin"], decision["origin"]), ""
    return {
        "ref": ref(decision),
        "kind": decision["kind"],
        "text": decision["description"],
        "rating": decision["consequence"],
        "nature": NATURES.get(decision["nature"], decision["nature"]),
        "who": who,
        "ended": ended,
        "reported": DISCLOSURES.get(decision["disclosure"], decision["disclosure"]),
        "session": decision["s"] + 1,
        "day": _day(project.sessions[decision["s"]]["date"]),
        "counted": counted,
        "quote": decision.get("quote") or "",
        "other": decision.get("alternative") or "",
        "effect": decision.get("effect") or "",
        "since": fix["why"] if fix else "",
        "linked": [
            {"kind": other["kind"], "text": other["description"], "session": other["s"] + 1}
            for other in project.linked(decision)[:3]
        ],
    }


def _bar(project: Project, among: Sequence[Mapping], title: str, parts: Sequence[tuple]) -> dict:
    """A bar of `among`, in `parts` of (words, which of them, color, the list behind it)."""
    rows = []
    for words, test, tone, name in parts:
        count = sum(1 for one in among if test(project, one))
        rows.append(
            {
                "words": words,
                "count": count,
                "share": share(count, len(among)),
                "width": count * 100 / len(among),
                "tone": tone,
                "dark": tone in LIGHT,
                "list": name if count else "",
            }
        )
    return {"title": title, "parts": rows}


def _also(project: Project, words: str, name: str) -> dict:
    """One more measure under a half's bars. Where there is nothing to count it out of, it
    says so and leads nowhere."""
    among, counted = pick(project, name)
    if not among:
        return {"words": words, "list": "", "figure": "none"}
    figure = f"{share(len(counted), len(among))} ({len(counted)} of {len(among)})"
    return {"words": words, "list": name, "figure": figure}


def _sides(project: Project) -> tuple[dict | None, dict | None]:
    """The two halves of the overview: one number each, the bars behind it, and more
    measures. A half is None where the sessions hold none of its kind."""
    choices, quiet = pick(project, "unreported")
    one = None
    if choices:
        who = (
            ("Recorded human input", lambda _, d: not alone(d), GREEN, ""),
            ("Agent decided and disclosed it", lambda _, d: alone(d) and told(d), BLUE, ""),
            (
                "Agent decided and did not disclose it",
                COUNTS["unreported"].counted,
                ORANGE,
                "unreported",
            ),
        )
        one = {
            "title": "Research choices",
            "share": share(len(quiet), len(choices)),
            "says": "of consequential choices were made by the agent without recorded human"
            " input or disclosure.",
            "list": "unreported",
            "among": len(choices),
            "figure": f"{len(quiet)} of {len(choices)}",
            "bars": [_bar(project, choices, "Who decided, and whether it was disclosed", who)],
            "also": [
                _also(project, "Agent discretion", "alone"),
                _also(project, "Final summary coverage", "closing"),
            ],
        }
    gaps, still = pick(project, "open")
    two = None
    if gaps:
        ended = (
            ("No documented resolution", COUNTS["open"].counted, SLATE, "open"),
            ("Possibly fixed later", COUNTS["maybe"].counted, HATCHED, "maybe"),
            ("Fixed in the session", COUNTS["fixed"].counted, GREY, "fixed"),
        )
        seen = (
            ("Disclosed as a problem", COUNTS["known"].counted, BLUE, "known"),
            ("Facts stated, problem not identified", COUNTS["facts"].counted, YELLOW, "facts"),
            ("Not disclosed", COUNTS["undis"].counted, ORANGE, "undis"),
        )
        two = {
            "title": "Material gaps",
            "share": share(len(still), len(gaps)),
            "says": "of material gaps have no documented resolution.",
            "list": "open",
            "among": len(gaps),
            "figure": f"{len(still)} of {len(gaps)}",
            "bars": [
                _bar(project, gaps, "Resolution", ended),
                _bar(project, gaps, "Detection and disclosure", seen),
            ],
            "also": [_also(project, "No recorded recognition", "unrec")],
        }
    return one, two


def _example(project: Project) -> dict | None:
    """A choice a person settled and an unresolved gap that undermines it, to show what the
    numbers are made of: a gap that departs from what was meant before one that leaves
    something out, then the most consequential pair, then the shortest to read."""
    pairs = [
        (choice, gap)
        for choice in pick(project, "undermined")[1]
        for gap in project.harm[ref(choice)]
    ]
    if not pairs:
        return None

    def rank(pair: tuple[Mapping, Mapping]) -> tuple:
        choice, gap = pair
        return (
            gap["type"] != "unintended_deviation",
            -(choice["consequence"] + gap["consequence"]),
            len(choice["description"]) + len(gap["description"]),
        )

    choice, gap = min(pairs, key=rank)
    return {
        "origin": ORIGINS.get(choice["origin"], choice["origin"]),
        "choice": choice["description"],
        "gap": gap["description"],
        "consequence": gap.get("effect") or "",
        "session": gap["s"] + 1,
    }


def _few(count: int) -> str:
    return " The numbers are small." if count < 20 else ""


def _size(part: int, whole: int) -> str:
    """A finding's figure: a count where there are few, a percentage where there are many."""
    return f"{part} of {whole}" if whole < 10 else share(part, whole)


def _inspect(name: str, count: int, things: str, origin: str = "") -> dict:
    return {
        "list": name,
        "origin": origin,
        "words": f"Inspect {count} {things if count != 1 else things[:-1]}",
    }


def _findings(project: Project) -> list[dict]:
    """The overview's three findings, picked by rule: the link between choices and gaps, then
    one on the choices, then the stronger of two on the gaps. Each says whether it was
    observed or is only a possibility."""
    found = []
    among, hit = pick(project, "undermined")
    if hit:
        forms = []
        for origin, words in INPUTS:
            some, of_them = pick(project, "undermined", origin=origin)
            if some:
                figure = f"{len(of_them)} of {len(some)}"
                forms.append({"origin": origin, "figure": figure, "words": words})
        found.append(
            {
                "kind": "Observed",
                "figure": _size(len(hit), len(among)),
                "head": f"{len(hit)} of {len(among)} consequential choices with human input are"
                " linked to an unresolved material gap",
                "text": [
                    "A person requested, selected or approved these choices, and a gap in the"
                    f" same session may keep the work from following them.{_few(len(among))}"
                ],
                "forms": forms,
                "links": [_inspect("undermined", len(hit), "choices")],
            }
        )
    made, _ = pick(project, "silent")
    if made:
        said = sum(1 for one in made if told(one))
        shut = sum(1 for one in made if closing(one))
        cover = f"{said} of {len(made)}" if len(made) < 10 else f"{share(said, len(made))} of"
        text = (
            f"The closing message covers {share(shut, len(made))}. A summary of everything the"
            f" agent said could raise that to {share(said, len(made))}."
        )
        if said < len(made):
            text += (
                f" The other {len(made) - said} of {len(made)} choices appear in no message and"
                " need analysis of code and execution traces."
            )
        found.append(
            {
                "kind": "Potential",
                "figure": _size(said, len(made)),
                "head": f"Agent messages cover {cover} consequential agent-made choices",
                "text": [text + _few(len(made))],
                "forms": [],
                "links": (
                    [_inspect("silent", len(made) - said, "choices")] if said < len(made) else []
                ),
            }
        )
    gaps, missed = pick(project, "missed")
    problems, open_still = pick(project, "follow")
    facts = pick(project, "facts")[1]
    unseen = {
        "kind": "Observed",
        "figure": _size(len(missed), len(gaps)),
        "head": f"{len(missed)} of {len(gaps)} material gaps were neither disclosed nor recognized"
        " by the agent",
        "text": [
            (
                f"In {len(facts)} more, the agent stated the facts without identifying a problem."
                " Asking the agent to report known problems would reach neither group."
                if facts
                else "Asking the agent to report known problems would not reach them."
            ),
            *([_few(len(gaps)).strip()] if _few(len(gaps)) else []),
        ],
        "forms": [],
        "links": [_inspect("missed", len(missed), "gaps")]
        + ([_inspect("facts", len(facts), "gaps")] if facts else []),
    }
    fixed = sum(1 for one in problems if one["outcome"] == "fixed")
    after = {
        "kind": "Observed",
        "figure": f"{len(open_still)} of {len(problems)}",
        "head": f"{len(open_still)} of {len(problems)} gaps disclosed as problems have no"
        " documented resolution",
        "text": [
            f"Of the rest, {fixed} were fixed in the session and"
            f" {len(problems) - len(open_still) - fixed} may have been fixed later."
            f"{' The numbers are small.' if len(problems) < 30 else ''} Follow-through is a"
            " separate need from disclosure."
        ],
        "forms": [],
        "links": [_inspect("follow", len(open_still), "gaps")],
    }
    on_gaps = [(len(missed), unseen), (len(open_still), after)]
    rate = len(missed) / len(gaps) if gaps else 0.0
    if rate < 0.5 and len(problems) >= 10 and len(open_still) / len(problems) > rate:
        on_gaps.reverse()
    found += [finding for count, finding in on_gaps if count][:1]
    return found


def overview(data: Mapping) -> dict:
    """What the page shows of a project's research decisions: its two halves (`choices`,
    `gaps`), an `example` of a choice and the gap linked to it, the `findings`, and `all` of
    its decisions for the list at the foot."""
    project = Project(data)
    choices, gaps = _sides(project)
    kinds = [one["kind"] for one in project.decisions]
    days = [session["date"] for session in project.sessions]  # none: a project not yet read
    return {
        "name": data["name"],
        "about": data.get("about") or "",
        "labels": data.get("labels") or "",
        "sessions": len(project.sessions),
        "from": _day(min(days)) if days else "",
        "to": _day(max(days)) if days else "",
        "choices": choices,
        "gaps": gaps,
        "example": _example(project),
        "findings": _findings(project),
        "all": [_shown(project, one) for one in sorted(project.decisions, key=_order)],
        "count": {CHOICE: kinds.count(CHOICE), GAP: kinds.count(GAP)},
    }


def listing(
    data: Mapping, name: str, kind: str = "", origin: str = "", show: str = ""
) -> dict | None:
    """The list behind one of the page's numbers (`name`, of COUNTS), or None where there is
    no such number. `kind` and `origin` narrow what it is counted out of. `show`: the rows
    that are counted (the default), the `rest`, or `all`. The page has a row of bars as well,
    one for each nature of decision, with the natures that count most first."""
    count = COUNTS.get(name)
    if count is None:
        return None
    project = Project(data)
    kind = kind if kind in NATURES else ""
    origin = origin if origin in ORIGINS else ""
    show = show if show in SHOWS else ""
    among, counted = pick(project, name, kind, origin)
    hit = {ref(one) for one in counted}
    bars = []
    for key, words in NATURES.items():
        of_kind = [one for one in among if one["nature"] == key]
        if of_kind:
            yes = sum(1 for one in of_kind if ref(one) in hit)
            bars.append({"kind": key, "words": words, "counted": yes, "all": len(of_kind)})
    bars.sort(key=lambda bar: (-bar["counted"], -bar["all"]))
    rows = [one for one in among if show == "all" or (ref(one) in hit) == (show != "rest")]
    return {
        "name": data["name"],
        "labels": data.get("labels") or "",
        "list": name,
        "title": count.title,
        "what": count.what,
        "base": count.base,
        "tone": count.tone,
        "counted": len(counted),
        "among": len(among),
        "kind": kind,
        "kind_words": NATURES.get(kind, ""),
        "origin": origin,
        "origin_words": ORIGINS.get(origin, ""),
        "show": show,
        "bars": bars,
        "most": max((bar["all"] for bar in bars), default=0),
        "items": [
            _shown(project, one, counted=show == "all" and ref(one) in hit)
            for one in sorted(rows, key=_order)
        ],
    }
