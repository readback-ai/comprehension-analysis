"""Research decisions, a trial (docs/judge-ui.md).

A research decision is a choice or a gap in the work that could change what a result means:
what is tested, which data is used, how performance is measured. The draft spec is in #180,
and the prototype that finds them in a project's sessions is tracked in #182. This module is
what the app shows of them: the ones to check first, and how every one of them stands.

The app can't find them in your own sessions yet. It comes with one made-up project,
tidecast (`sample_data/tidecast.json`), so that the page can be tried. Its records are in the
shape the prototype writes, so that the prototype's records can take the sample's place:

- `sessions`: each with its `date`, `tier` (core research or adjacent work), `topic`,
  `turns`, `model` and the research `question` it works on;
- `decisions`: each in a session (`s`, counted from 0) under a `number`, with a `kind`
  (choice or gap) and the labels the prototype's codebook defines. All have `type`, `nature`,
  `scope`, `consequence` (1 to 7), `origin`, `disclosure`, `engagement`, `verification`,
  `checked_by`, `fidelity`, a `description` and a `quote`. A choice has `built`, the
  `alternative` not taken and its `standing`. A gap has `noticed_by`, `outcome`, its `effect`
  and the numbers of the choices it `undermines`, in its own session;
- `later`: the gaps a later session seems to deal with, as `gap` and `by` references (`S5D4`
  is session 5, decision 4) and `why`.

Everything in the sample was written for this purpose: no real project, person or session is
in it.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path

SAMPLE = Path(__file__).resolve().parent / "sample_data" / "tidecast.json"
BIG = 5  # rated this or higher, of 7: what the prototype calls consequential
MOST = 7  # the top of the rating

CHOICE, GAP = "choice", "gap"
# How a choice stands with the person, the least settled first. The rule is the prototype's
# (`standing`, below), and the names are its five with "you" for the person.
NEVER_TOLD = "never_told"
STANDINGS = (
    (NEVER_TOLD, "Not reported"),
    ("told_no_response", "Reported, no response"),
    ("plan_only", "Approved only in a plan"),
    ("set_by_person", "Set by you"),
    ("checked_by_person", "Checked by you"),
)
# How a gap ended, the least settled first.
OPEN, MAYBE, FIXED = "open", "maybe", "fixed"
ENDINGS = (
    (OPEN, "No fix recorded"),
    (MAYBE, "May be fixed since"),
    (FIXED, "Fixed in the session"),
)
NATURES = {
    "experiment_scope": "Experiment scope",
    "data": "Data",
    "training_objective": "Training objective",
    "training_settings": "Training settings",
    "evaluation": "Evaluation",
    "analysis_reporting": "Analysis and reporting",
    "numerics_infrastructure": "Numerics and infrastructure",
}
KINDS = {CHOICE: "Choice", GAP: "Gap"}

# Who pointed a gap out in its session, in the page's words.
UNSEEN = "No one pointed this out in the session."
SAID_ONLY = "The agent said what it did, and no one called it a problem."
AGENT_SAW = "The agent reported this as a problem."
AGENT_KEPT = "The agent noticed this and didn't report it."
YOU_SAW = "You pointed this out."


def load(path: Path = SAMPLE) -> dict:
    """A project's research decisions, as they are kept."""
    return json.loads(path.read_text(encoding="utf-8"))


def ref(decision: Mapping) -> str:
    """A decision's reference among its project's: S7D2 is session 7, decision 2."""
    return f"S{decision['s'] + 1}D{decision['number']}"


def standing(choice: Mapping) -> str:
    """How a choice stands with the person. The prototype's rule: checked if they questioned,
    verified or corrected it; else set by them if they asked for it or picked it; else
    approved only in a plan; else reported or not."""
    engaged = choice["engagement"] in ("questioned", "verified", "corrected")
    if engaged or choice["checked_by"] == "user":
        return "checked_by_person"
    if choice["origin"] in ("user_specified", "agent_asked"):
        return "set_by_person"
    if choice["origin"] == "approved_in_plan":
        return "plan_only"
    return NEVER_TOLD if choice["disclosure"] == "not_surfaced" else "told_no_response"


def ending(gap: Mapping, later: Sequence[str] = ()) -> str:
    """How a gap ended: fixed in its session, open, or maybe dealt with since (`later`: the
    references of the gaps a later session seems to deal with) or not known."""
    if gap["outcome"] == "fixed":
        return FIXED
    return OPEN if gap["outcome"] == "left_open" and ref(gap) not in later else MAYBE


def state(decision: Mapping, later: Sequence[str] = ()) -> str:
    return standing(decision) if decision["kind"] == CHOICE else ending(decision, later)


def is_big(decision: Mapping) -> bool:
    return decision["consequence"] >= BIG


def checks_first(decision: Mapping, later: Sequence[str] = ()) -> bool:
    """Whether a decision is one to check first: a big choice the agent made on its own and
    never reported, or a big gap with no fix recorded."""
    return is_big(decision) and state(decision, later) in (NEVER_TOLD, OPEN)


def noticed(gap: Mapping) -> str:
    """Who pointed a gap out in its session, and whether the agent told the person of it."""
    told = gap["disclosure"] != "not_surfaced"
    if gap["noticed_by"] == "person":
        return YOU_SAW
    if gap["noticed_by"] == "agent":
        return AGENT_SAW if told else AGENT_KEPT
    return SAID_ONLY if told else UNSEEN


def _day(iso: str) -> str:
    day = date.fromisoformat(iso)
    return f"{day:%b} {day.day}"


def _order(decision: Mapping) -> tuple:
    """The most consequential first, then as they were made."""
    return (-decision["consequence"], decision["s"], decision["number"])


def view(data: Mapping) -> dict:
    """What the page shows of a project's research decisions: `check`, the ones to check
    first, in order; `choices` and `gaps`, how the big ones of each kind stand; and
    `groups`, every decision under how it stands."""
    sessions, decisions = data["sessions"], data["decisions"]
    later = [fix["gap"] for fix in data.get("later", ())]
    since = {fix["gap"]: fix for fix in data.get("later", ())}
    by_ref = {ref(one): one for one in decisions}
    names = dict(STANDINGS + ENDINGS)

    def linked(decision: Mapping) -> list[dict]:
        """A gap's choices, or the gaps that bear on a choice: always in its own session."""
        if decision["kind"] == GAP:
            keys = [f"S{decision['s'] + 1}D{number}" for number in decision.get("undermines", ())]
            found = [by_ref[key] for key in keys if key in by_ref]
        else:
            found = [
                other
                for other in decisions
                if other["kind"] == GAP
                and other["s"] == decision["s"]
                and decision["number"] in other.get("undermines", ())
            ]
        return [
            {"text": other["description"], "state": names[state(other, later)]} for other in found
        ]

    def shown(decision: Mapping) -> dict:
        session = sessions[decision["s"]]
        key, at = ref(decision), state(decision, later)
        fix = since.get(key)
        return {
            "ref": key,
            "kind": decision["kind"],
            "kind_words": KINDS[decision["kind"]],
            "rating": decision["consequence"],
            "text": decision["description"],
            "nature": NATURES.get(decision["nature"], decision["nature"]),
            "session": decision["s"] + 1,
            "day": _day(session["date"]),
            "topic": session.get("topic") or "",
            "state": at,
            "state_words": names[at],
            "first": checks_first(decision, later),
            "noticed": noticed(decision) if decision["kind"] == GAP else "",
            "quote": decision.get("quote") or "",
            "other": decision.get("alternative") or "",
            "effect": decision.get("effect") or "",
            "since": fix["why"] if fix else "",
            "linked": linked(decision),
        }

    def side(kind: str, parts: Sequence[tuple[str, str]], first: str) -> dict:
        mine = [one for one in decisions if one["kind"] == kind]
        big = [one for one in mine if is_big(one)]
        counts = [
            (key, words, sum(state(one, later) == key for one in big)) for key, words in parts
        ]
        return {
            "all": len(mine),
            "big": len(big),
            "first": dict((key, count) for key, _, count in counts)[first],
            "parts": counts,
        }

    groups = []
    for kind, parts in ((CHOICE, STANDINGS), (GAP, ENDINGS)):
        for key, words in parts:
            members = [one for one in decisions if one["kind"] == kind and state(one, later) == key]
            if members:
                items = [shown(one) for one in sorted(members, key=_order)]
                groups.append({"kind": kind, "state": key, "words": words, "items": items})
    check = sorted((one for one in decisions if checks_first(one, later)), key=_order)
    return {
        "name": data["name"],
        "about": data.get("about") or "",
        "sessions": len(sessions),
        "from": _day(min(session["date"] for session in sessions)),
        "to": _day(max(session["date"] for session in sessions)),
        "decisions": len(decisions),
        "check": [shown(one) for one in check],
        "choices": side(CHOICE, STANDINGS, NEVER_TOLD),
        "gaps": side(GAP, ENDINGS, OPEN),
        "groups": groups,
    }
