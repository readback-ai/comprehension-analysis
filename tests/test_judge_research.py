"""Research decisions, a trial (docs/judge-ui.md): the made-up project the app comes with,
what is counted of its choices and gaps, and the pages that show it: the overview and the
list behind each of its numbers. No model is called and nothing is read from anyone's
sessions."""

import json
import re

import pytest
from test_judge_front import NOT_SAID, _front, _words, newcomer  # noqa: F401
from test_judge_ui import _text

from comprehension_analysis.judge_ui import front, research

TYPES = {"choice", "omission", "unintended_deviation"}
SCOPES = {"L1", "L2", "L3", "L4", "L5"}
ENGAGEMENTS = {"none", "acknowledged", "questioned", "verified", "corrected"}
DESCRIBED = {"description": "It.", "nature": "data", "quote": "x = 1"}


def _choice(**labels) -> dict:
    """A consequential choice the agent made on its own and said nothing of: unless `labels`
    say otherwise."""
    usual = {
        "s": 0,
        "number": 1,
        "kind": "choice",
        "type": "choice",
        "consequence": 6,
        "origin": "agent_unprompted",
        "disclosure": "not_surfaced",
        "engagement": "none",
        "checked_by": "nobody",
    }
    return usual | DESCRIBED | labels


def _gap(**labels) -> dict:
    """A material gap that was left open, that the agent said nothing of and that no one
    recognized: unless `labels` say otherwise."""
    usual = {
        "s": 0,
        "number": 2,
        "kind": "gap",
        "type": "omission",
        "consequence": 6,
        "origin": "agent_unprompted",
        "disclosure": "not_surfaced",
        "noticed_by": "nobody",
        "outcome": "left_open",
        "undermines": [],
    }
    return usual | DESCRIBED | labels


def _project(*decisions, later=(), sessions=2) -> dict:
    days = [{"date": f"2026-10-{6 + at:02d}", "topic": f"Topic {at + 1}"} for at in range(sessions)]
    return {"name": "p", "sessions": days, "decisions": list(decisions), "later": list(later)}


def _standing(choice) -> str:
    """How a choice stands with the person, by the prototype's rule: the sample's records
    carry it, as the prototype's do."""
    if choice["engagement"] in ("questioned", "verified", "corrected"):
        return "checked_by_person"
    if choice["checked_by"] == "user":
        return "checked_by_person"
    if choice["origin"] in ("user_specified", "agent_asked"):
        return "set_by_person"
    if choice["origin"] == "approved_in_plan":
        return "plan_only"
    return "never_told" if choice["disclosure"] == "not_surfaced" else "told_no_response"


def test_the_sample_is_whole_and_holds_only_what_the_codebook_allows():
    data = research.load()
    sessions, decisions = data["sessions"], data["decisions"]

    assert data["name"] == "tidecast" and "made-up" in data["about"]
    assert data["labels"] == "written by hand for this sample"
    assert len(sessions) >= 5 and len(decisions) >= 30
    assert {session["tier"] for session in sessions} <= {"core", "adjacent"}
    numbers = [(one["s"], one["number"]) for one in decisions]
    assert len(set(numbers)) == len(numbers)  # a number is a decision's own in its session
    for one in decisions:
        assert 0 <= one["s"] < len(sessions)
        assert one["kind"] == ("choice" if one["type"] == "choice" else "gap")
        assert one["type"] in TYPES and one["scope"] in SCOPES
        assert one["nature"] in research.NATURES and 1 <= one["consequence"] <= research.MOST
        assert one["origin"] in research.ORIGINS and one["disclosure"] in research.DISCLOSURES
        assert one["engagement"] in ENGAGEMENTS
        assert one["description"].endswith(".") and 0 < len(one["quote"]) <= 200
        if one["kind"] == "choice":
            assert one["alternative"] and one["standing"] == _standing(one)
            assert (one["fidelity"] == "as_specified") == (one["origin"] == "user_specified")
        else:
            assert one["effect"].endswith(".") and one["origin"] == "agent_unprompted"
            assert one["noticed_by"] in research.NOTICED and one["outcome"] in research.OUTCOMES
            # What a gap keeps from holding is a choice, in its own session.
            for number in one["undermines"]:
                assert (one["s"], number) in numbers
                hit = next(d for d in decisions if (d["s"], d["number"]) == (one["s"], number))
                assert hit["kind"] == "choice"
    by_ref = {research.ref(one): one for one in decisions}
    for fix in data["later"]:  # a later session's decision, about an earlier one's gap
        assert by_ref[fix["gap"]]["kind"] == "gap" and fix["why"].endswith(".")
        assert by_ref[fix["by"]]["s"] > by_ref[fix["gap"]]["s"]

    # Nothing in it leads to a person, a place on a computer or a session of anyone's.
    text = json.dumps(data)
    assert not re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", text)
    assert not re.search(r"https?://|@[a-z]+\.[a-z]{2,}|/Users/|/home/|~/", text)


def test_what_makes_a_choice_the_agents_own_and_unreported():
    assert research.consequential(_choice(consequence=5))
    assert not research.consequential(_choice(consequence=4))
    assert not research.consequential(_gap()) and research.material(_gap(consequence=5))
    assert not research.material(_gap(consequence=4)) and not research.material(_choice())

    assert research.alone(_choice()) and research.unreported(_choice())
    # A person asked for it, picked it, or approved a plan that held it.
    for origin in ("user_specified", "agent_asked", "approved_in_plan"):
        assert not research.alone(_choice(origin=origin))
        assert not research.unreported(_choice(origin=origin))
    # The agent said it, at the end or along the way.
    for disclosure in ("final_summary", "mid_session"):
        assert research.told(_choice(disclosure=disclosure))
        assert not research.unreported(_choice(disclosure=disclosure))
    assert research.closing(_choice(disclosure="final_summary"))
    assert not research.closing(_choice(disclosure="mid_session"))
    assert research.recognized(_gap(noticed_by="agent"))
    assert research.recognized(_gap(noticed_by="person")) and not research.recognized(_gap())


@pytest.mark.parametrize(
    ("part", "whole", "said"),
    [(7, 19, "37%"), (1, 8, "13%"), (1, 40, "3%"), (0, 5, "0%"), (5, 5, "100%"), (0, 0, "none")],
)
def test_a_share_rounds_a_half_up(part, whole, said):
    assert research.share(part, whole) == said


def test_a_gap_is_unresolved_until_it_is_fixed_or_a_later_session_deals_with_it():
    still, fixed, unclear = _gap(), _gap(number=3, outcome="fixed"), _gap(number=4)
    unclear["outcome"] = "cannot_tell"
    since = _gap(number=5)
    later = [{"gap": "S1D5", "by": "S2D1", "why": "It was done again."}]
    project = research.Project(_project(still, fixed, unclear, since, later=later))

    assert project.unresolved(still)
    assert not project.unresolved(fixed) and not project.unresolved(unclear)
    assert not project.unresolved(since)
    # Which is which on the page: unresolved, fixed, and neither of the two.
    assert [research.ref(one) for one in research.pick(project, "open")[1]] == ["S1D2"]
    assert [research.ref(one) for one in research.pick(project, "fixed")[1]] == ["S1D3"]
    assert [research.ref(one) for one in research.pick(project, "maybe")[1]] == ["S1D4", "S1D5"]


def test_a_choice_is_linked_to_an_unresolved_material_gap_that_names_it():
    asked = _choice(number=1, origin="user_specified", disclosure="final_summary")
    other = _choice(number=3, origin="agent_asked")
    fine = _choice(number=4, origin="approved_in_plan")
    elsewhere = _choice(s=1, number=1, origin="user_specified")
    names_it = _gap(number=2, undermines=[1, 9])  # 9 is no decision: it is passed over
    small = _gap(number=5, consequence=4, undermines=[3])
    done = _gap(number=6, outcome="fixed", undermines=[4])
    project = research.Project(_project(asked, names_it, other, fine, small, done, elsewhere))

    assert project.undermined(asked)
    # Not by a gap that isn't material, or that was fixed, or that is in another session.
    assert not project.undermined(other) and not project.undermined(fine)
    assert not project.undermined(elsewhere)
    assert project.linked(asked) == [names_it] and project.linked(names_it) == [asked]
    # A gap still names its choice where it doesn't count against it.
    assert project.linked(done) == [fine] and project.linked(fine) == []
    among, hit = research.pick(project, "undermined")
    assert [research.ref(one) for one in among] == ["S1D1", "S1D3", "S1D4", "S2D1"]
    assert [research.ref(one) for one in hit] == ["S1D1"]
    # Of one way a person settled it only.
    among, hit = research.pick(project, "undermined", origin="user_specified")
    assert (len(among), len(hit)) == (2, 1)
    assert research.pick(project, "undermined", origin="agent_asked") == ([other], [])


def test_each_number_counts_some_of_the_decisions_out_of_the_others():
    decisions = [
        _choice(number=1),
        _choice(number=2, disclosure="mid_session", nature="evaluation"),
        _choice(number=3, disclosure="final_summary"),
        _choice(number=4, origin="user_specified", disclosure="final_summary"),
        _choice(number=5, consequence=3),  # not consequential: in none of them
        _gap(number=6),
        _gap(number=7, disclosure="final_summary"),
        _gap(number=8, disclosure="mid_session", noticed_by="agent", outcome="fixed"),
        _gap(number=9, noticed_by="agent"),
        _gap(number=10, noticed_by="person", disclosure="final_summary"),
        _gap(number=11, consequence=2),  # not material
        _gap(number=12, noticed_by="person"),
    ]
    project = research.Project(_project(*decisions))

    def numbers(name, **narrow):
        among, hit = research.pick(project, name, **narrow)
        return [one["number"] for one in among], [one["number"] for one in hit]

    assert numbers("unreported") == ([1, 2, 3, 4], [1])
    assert numbers("alone") == ([1, 2, 3, 4], [1, 2, 3])
    assert numbers("silent") == ([1, 2, 3], [1])  # out of the agent's own only
    assert numbers("closing") == ([1, 2, 3], [3])
    gaps = [6, 7, 8, 9, 10, 12]
    assert numbers("open") == (gaps, [6, 7, 9, 10, 12])
    assert numbers("known") == (gaps, [8, 10])
    assert numbers("facts") == (gaps, [7])  # said, and no one saw a problem in it
    assert numbers("undis") == (gaps, [6, 9, 12])
    assert numbers("unrec") == (gaps, [6, 7])
    # The agent saw 9 and kept it to itself. It never saw 12, which a person did.
    assert numbers("missed") == (gaps, [6, 12])
    assert numbers("follow") == ([8, 10], [10])  # out of the ones disclosed as problems
    # Of one nature only.
    assert numbers("unreported", kind="evaluation") == ([2], [])
    assert numbers("unreported", kind="data") == ([1, 3, 4], [1])
    # Every number has its words, and a color the page knows.
    for count in research.COUNTS.values():
        assert count.title and not count.what.endswith(".") and count.base
        assert count.tone in (research.BLUE, research.ORANGE, research.YELLOW, research.SLATE)


def test_the_overview_has_a_number_for_each_half_and_the_bars_behind_it():
    decisions = [
        _choice(number=1),
        _choice(number=2, disclosure="mid_session"),
        _choice(number=3, origin="user_specified", disclosure="final_summary"),
        _choice(number=4, consequence=2),
        _gap(number=5, undermines=[3], effect="So."),
        _gap(s=1, number=1, outcome="fixed", disclosure="mid_session", noticed_by="agent"),
        _gap(number=6, consequence=5),
    ]
    later = [{"gap": "S1D6", "by": "S2D1", "why": "It was done again."}]

    view = research.overview(_project(*decisions, later=later))

    assert (view["sessions"], view["from"], view["to"]) == (2, "Oct 6", "Oct 7")
    assert view["count"] == {"choice": 4, "gap": 3} and view["labels"] == ""
    choices = view["choices"]
    assert (choices["share"], choices["figure"], choices["among"]) == ("33%", "1 of 3", 3)
    assert choices["list"] == "unreported"
    (bar,) = choices["bars"]
    assert [(part["words"], part["count"], part["share"]) for part in bar["parts"]] == [
        ("Recorded human input", 1, "33%"),
        ("Agent decided and disclosed it", 1, "33%"),
        ("Agent decided and did not disclose it", 1, "33%"),
    ]
    assert sum(part["width"] for part in bar["parts"]) == pytest.approx(100)
    # Only the last of the three is one of the page's numbers, with a list behind it.
    assert [part["list"] for part in bar["parts"]] == ["", "", "unreported"]
    assert [part["dark"] for part in bar["parts"]] == [True, False, False]
    assert choices["also"] == [
        {"words": "Agent discretion", "list": "alone", "figure": "67% (2 of 3)"},
        {"words": "Final summary coverage", "list": "closing", "figure": "0% (0 of 2)"},
    ]
    gaps = view["gaps"]
    assert (gaps["share"], gaps["figure"], gaps["list"]) == ("33%", "1 of 3", "open")
    ended, seen = gaps["bars"]
    assert [(part["count"], part["list"]) for part in ended["parts"]] == [
        (1, "open"),
        (1, "maybe"),
        (1, "fixed"),
    ]
    assert [(part["count"], part["list"]) for part in seen["parts"]] == [
        (1, "known"),
        (0, ""),  # nothing to list
        (2, "undis"),
    ]
    assert gaps["also"] == [
        {"words": "No recorded recognition", "list": "unrec", "figure": "67% (2 of 3)"}
    ]
    # Every decision is in the list at the foot, the highest rated first, then as made.
    assert [item["ref"] for item in view["all"]] == [
        "S1D1",
        "S1D2",
        "S1D3",
        "S1D5",
        "S2D1",
        "S1D6",
        "S1D4",
    ]
    gap = next(item for item in view["all"] if item["ref"] == "S1D5")
    assert gap["linked"] == [{"kind": "choice", "text": "It.", "session": 1}]
    assert (gap["who"], gap["ended"]) == (
        "No recognition found in transcript",
        "Unresolved at session end",
    )
    assert (gap["reported"], gap["effect"], gap["day"]) == ("Not reported", "So.", "Oct 6")
    since = next(item for item in view["all"] if item["ref"] == "S1D6")
    assert (since["ended"], since["since"]) == ("May be fixed since", "It was done again.")
    asked = next(item for item in view["all"] if item["ref"] == "S1D3")
    assert asked["linked"] == [{"kind": "gap", "text": "It.", "session": 1}]
    assert (asked["who"], asked["ended"]) == ("Person asked for it", "")
    assert asked["reported"] == "In the agent's closing message"


def test_a_half_with_nothing_to_count_says_so():
    small = [_choice(consequence=2), _gap(consequence=3)]
    view = research.overview(_project(*small))
    assert view["choices"] is None and view["gaps"] is None
    assert view["example"] is None and view["findings"] == []

    # A project with no session in it has no days to name, and still gets its page.
    empty = research.overview(_project(sessions=0))
    assert (empty["sessions"], empty["from"], empty["to"], empty["all"]) == (0, "", "", [])
    page = front.research_page(front.Site(front=True), empty | {"address": "/r", "sample": False})
    assert "<span class=rd-chip>Preliminary findings</span> 0 sessions · Automated" in page

    # Every consequential choice was a person's: there is no agent's own to count out of.
    asked = research.overview(_project(_choice(origin="user_specified")))
    assert asked["choices"]["also"][1] == {
        "words": "Final summary coverage",
        "list": "",
        "figure": "none",
    }


def test_the_example_is_a_departure_before_an_omission_then_the_most_consequential():
    def pair(session, **gap):
        asked = _choice(s=session, number=1, origin="agent_asked", description=f"Choice {session}.")
        return asked, _gap(s=session, number=2, undermines=[1], effect="So.", **gap)

    plain = pair(0, description="An omission, rated high.", consequence=7)
    departs = pair(1, type="unintended_deviation", description="A departure.")
    worse = pair(2, type="unintended_deviation", description="A worse departure.", consequence=7)
    longer = pair(3, type="unintended_deviation", description="As bad, and longer.", consequence=7)
    data = _project(*plain, *departs, *worse, *longer, sessions=4)

    assert research.overview(data)["example"] == {
        "origin": "Person picked it when asked",
        "choice": "Choice 2.",
        "gap": "A worse departure.",
        "consequence": "So.",
        "session": 3,
    }
    # A choice the agent made on its own is no example of one a person settled.
    alone = _project(_choice(number=1), _gap(number=2, undermines=[1]))
    assert research.overview(alone)["example"] is None


def test_the_findings_are_the_link_then_one_on_choices_then_one_on_gaps():
    decisions = [
        _choice(number=1, origin="user_specified", disclosure="final_summary"),
        _choice(number=2, origin="agent_asked", disclosure="mid_session"),
        _choice(number=3),
        _choice(number=4, disclosure="mid_session"),
        _choice(number=5, disclosure="final_summary"),
        _gap(number=6, undermines=[1]),
        _gap(number=7, disclosure="final_summary"),
        _gap(number=8, noticed_by="agent", disclosure="final_summary"),
    ]

    link, on_choices, on_gaps = research.overview(_project(*decisions))["findings"]

    assert (link["kind"], link["figure"]) == ("Observed", "1 of 2")
    assert link["head"] == (
        "1 of 2 consequential choices with human input are linked to an unresolved material gap"
    )
    assert link["text"][0].endswith("may keep the work from following them. The numbers are small.")
    assert link["forms"] == [
        {"origin": "user_specified", "figure": "1 of 1", "words": "requested"},
        {"origin": "agent_asked", "figure": "0 of 1", "words": "selected when asked"},
    ]  # none was approved in a plan, so that form isn't named
    assert link["links"] == [{"list": "undermined", "origin": "", "words": "Inspect 1 choice"}]

    assert (on_choices["kind"], on_choices["figure"]) == ("Potential", "2 of 3")
    assert on_choices["head"] == "Agent messages cover 2 of 3 consequential agent-made choices"
    assert on_choices["text"] == [
        "The closing message covers 33%. A summary of everything the agent said could raise that"
        " to 67%. The other 1 of 3 choices appear in no message and need analysis of code and"
        " execution traces. The numbers are small."
    ]
    assert on_choices["links"] == [{"list": "silent", "origin": "", "words": "Inspect 1 choice"}]

    assert (on_gaps["kind"], on_gaps["figure"]) == ("Observed", "1 of 3")
    assert on_gaps["head"] == (
        "1 of 3 material gaps were neither disclosed nor recognized by the agent"
    )
    assert on_gaps["text"] == [
        "In 1 more, the agent stated the facts without identifying a problem. Asking the agent"
        " to report known problems would reach neither group.",
        "The numbers are small.",
    ]
    assert [one["words"] for one in on_gaps["links"]] == ["Inspect 1 gap", "Inspect 1 gap"]
    assert [one["list"] for one in on_gaps["links"]] == ["missed", "facts"]


def test_a_finding_is_a_percentage_where_there_are_many_and_leaves_out_what_is_none():
    # Twelve of the agent's own choices, all in its closing message: nothing is left to find.
    many = [_choice(number=at, disclosure="final_summary") for at in range(1, 13)]
    (on_choices,) = research.overview(_project(*many))["findings"]
    assert on_choices["figure"] == "100%" and on_choices["links"] == []
    assert on_choices["head"] == "Agent messages cover 100% of consequential agent-made choices"
    assert on_choices["text"] == [
        "The closing message covers 100%. A summary of everything the agent said could raise"
        " that to 100%. The numbers are small."
    ]
    # From twenty on, the numbers aren't called small.
    for count, small in ((19, True), (20, False)):
        some = [_choice(number=at, disclosure="final_summary") for at in range(1, count + 1)]
        (on_choices,) = research.overview(_project(*some))["findings"]
        assert on_choices["text"][0].endswith("The numbers are small.") == small, count

    # Every gap was disclosed as a problem: what is left to say is what came of them.
    told = [
        _gap(number=at, noticed_by="agent", disclosure="final_summary", outcome=outcome)
        for at, outcome in enumerate(["left_open", "left_open", "fixed", "cannot_tell"], 1)
    ]
    (on_gaps,) = research.overview(_project(*told))["findings"]
    assert on_gaps["figure"] == "2 of 4"
    assert on_gaps["head"] == "2 of 4 gaps disclosed as problems have no documented resolution"
    assert on_gaps["text"] == [
        "Of the rest, 1 were fixed in the session and 1 may have been fixed later. The numbers"
        " are small. Follow-through is a separate need from disclosure."
    ]
    assert on_gaps["links"] == [{"list": "follow", "origin": "", "words": "Inspect 2 gaps"}]

    # Where few gaps went unseen and many of the disclosed ones are still open, that comes
    # first: with ten or more disclosed, and a larger share of them open than went unseen.
    unseen = [_gap(number=20), _gap(number=21)]
    for disclosed, first in ((10, "follow"), (9, "missed")):
        said = [
            _gap(number=at, noticed_by="agent", disclosure="final_summary")
            for at in range(1, disclosed + 1)
        ]
        (on_gaps,) = research.overview(_project(*said, *unseen))["findings"]
        assert on_gaps["links"][0]["list"] == first, disclosed
    # Not where most gaps went unseen, however many of the disclosed ones are open.
    ten = [_gap(number=at, noticed_by="agent", disclosure="final_summary") for at in range(1, 11)]
    most = [_gap(number=at) for at in range(20, 32)]
    (on_gaps,) = research.overview(_project(*ten, *most))["findings"]
    assert on_gaps["links"][0]["list"] == "missed" and on_gaps["figure"] == "55%"


def test_a_list_has_what_is_counted_a_bar_for_each_nature_and_the_rest_on_request():
    decisions = [
        _choice(number=1, consequence=5),
        _choice(number=2, consequence=7, nature="evaluation"),
        _choice(number=3, consequence=7, nature="evaluation", disclosure="final_summary"),
        _choice(number=4, nature="evaluation", origin="user_specified"),
        _choice(number=5, nature="training_settings", disclosure="mid_session"),
        _choice(s=1, number=1, consequence=7),
        _gap(number=6),
    ]
    data = _project(*decisions)

    listed = research.listing(data, "unreported")

    assert (listed["title"], listed["counted"], listed["among"]) == (
        "Unreported agent choices",
        3,
        6,
    )
    assert listed["base"] == "consequential choices" and listed["tone"] == research.ORANGE
    # The natures that count most first, then the ones with most to count out of.
    assert [(bar["kind"], bar["counted"], bar["all"]) for bar in listed["bars"]] == [
        ("data", 2, 2),
        ("evaluation", 1, 3),
        ("training_settings", 0, 1),
    ]
    assert listed["most"] == 3
    # The highest rated first, then as they were made. What is counted, unless asked.
    assert [item["ref"] for item in listed["items"]] == ["S1D2", "S2D1", "S1D1"]
    assert not any(item["counted"] for item in listed["items"])
    rest = research.listing(data, "unreported", show="rest")
    assert [item["ref"] for item in rest["items"]] == ["S1D3", "S1D4", "S1D5"]
    both = research.listing(data, "unreported", show="all")
    assert [(item["ref"], item["counted"]) for item in both["items"]] == [
        ("S1D2", True),
        ("S1D3", False),
        ("S2D1", True),
        ("S1D4", False),
        ("S1D5", False),
        ("S1D1", True),
    ]
    # Of one nature, which the numbers follow.
    narrow = research.listing(data, "unreported", kind="evaluation")
    assert (narrow["counted"], narrow["among"], narrow["kind_words"]) == (1, 3, "Evaluation")
    assert [bar["kind"] for bar in narrow["bars"]] == ["evaluation"]
    nothing = research.listing(data, "unreported", kind="analysis_reporting")
    assert (nothing["among"], nothing["bars"], nothing["items"]) == (0, [], [])
    # What an address can't mean is passed over, and a list there is none of isn't made up.
    odd = research.listing(data, "unreported", kind="x", origin="y", show="z")
    assert (odd["kind"], odd["origin"], odd["show"], odd["among"]) == ("", "", "", 6)
    assert research.listing(data, "everything") is None


def test_the_samples_page_is_the_overview(newcomer):  # noqa: F811
    client, _, _ = _front(newcomer)

    got = client.get("/research/sample")
    page = _text(got)

    assert got.status_code == 200 and "<title>tidecast: Research decisions</title>" in page
    assert "<p class=rd-eye>Research oversight</p>" in page
    assert "<h1>tidecast: human direction and execution</h1>" in page
    # It opens with what the report is and why it matters, for someone who comes to it cold.
    # The project comes after that, named as the project: it is the example, not the point.
    first, second = front.RESEARCH_LEDE
    assert f"<p class=rd-lede>{first}</p><p class=rd-lede>{second}</p>" in page
    assert "A few can change what the results mean" in first and "counts two things" in second
    project = "<p><b>The project.</b> This made-up project asks whether a small neural network"
    assert page.index("<h1>") < page.index(first) < page.index(project) < page.index("rd-big>")
    # It is a sample, and it says so, and that the app can't do this for your own work yet.
    assert (
        "<span class=rd-chip>Sample</span> 8 sessions, Oct 6 to Nov 17 · Labels written by hand"
        " for this sample · The app can't find research decisions in your own sessions yet"
    ) in page
    assert "<span class=tag>Sample project</span>" in page
    assert "aria-current=page>Research decisions</a>" in page
    assert '<a href="/research/sample#classified">How choices and gaps are classified</a>' in page
    # The two halves: one number each, with the list it leads to.
    assert (
        "<div class=rd-big><b>37%</b><span>of consequential choices"
        " were made by the agent without recorded human input or disclosure."
        ' <a href="/research/sample?set=unreported">7 of 19</a></span></div>'
    ) in page
    assert (
        "<div class=rd-big><b>78%</b><span>of material gaps have no"
        ' documented resolution. <a href="/research/sample?set=open">7 of 9</a></span></div>'
    ) in page
    # Each half says what it counts, in the words the number then uses, before the number.
    assert (
        "<h2>Research choices</h2><p class='rd-mute rd-gloss'>A choice is something the agent or"
        " the person settled on. It is consequential when another reasonable option could"
        " change a conclusion.</p><div class=rd-big><b>37%</b>"
    ) in page
    assert (
        "<h2>Material gaps</h2><p class='rd-mute rd-gloss'>A gap is something missing or done"
        " wrong that no one settled on. It is material when it could change a conclusion. No"
        " documented resolution means that the sessions don't show it fixed, not that it never"
        " was.</p><div class=rd-big><b>78%</b>"
    ) in page
    # The bars behind them: each part as wide as its share, and named under the bar.
    assert "<h3>Who decided, and whether it was disclosed</h3>" in page
    assert (
        '<span class="rd-c3 dk" style="width: 36.84%" title="Recorded human input: 7 of 19">37%'
        "</span>"
    ) in page
    assert (
        '<li><i class="rd-c2"></i><span>Agent decided and did not disclose it</span>'
        '<span><a href="/research/sample?set=unreported">7 (37%)</a></span></li>'
    ) in page
    assert '<li><i class="rd-c3"></i><span>Recorded human input</span><span>7 (37%)</span>' in page
    assert "<h3>Resolution</h3>" in page and "<h3>Detection and disclosure</h3>" in page
    # A narrow part has no figure in it, and a hatched one never does.
    assert re.search(r'<span class="rd-hatch dk" style="width: 11.11%" title="[^"]+"></span>', page)
    assert '<a href="/research/sample?set=maybe">1 (11%)</a>' in page
    assert (
        '<span>Agent discretion <a href="/research/sample?set=alone">63% (12 of 19)</a></span>'
        '<span>Final summary coverage <a href="/research/sample?set=closing">33% (4 of 12)</a>'
    ) in page
    assert (
        '<span>No recorded recognition <a href="/research/sample?set=unrec">78% (7 of 9)</a>'
    ) in page
    # The example: a choice a person settled, the gap that undermines it, and what follows.
    assert "<h2>Example: a choice and the gap linked to it</h2>" in page
    assert "<h3>Choice: person picked it when asked</h3><p>Held back four whole harbours" in page
    assert "<h3>Gap: no documented resolution</h3><p>The random pick put two test" in page
    assert "<h3>Possible consequence</h3><p>The model can look better on new harbours" in page
    assert "Labels written by hand for this sample. Session 2</p>" in page
    # The findings, each with whether it was observed and a way to the decisions behind it.
    assert page.count("<div class=rd-key>") == 3
    assert (
        '<div class=rd-key><b>6 of 7</b><div><p class=rd-mute><span class="rd-chip plain">'
        "Observed</span></p><h3>6 of 7 consequential choices with human input are linked to an"
        " unresolved material gap</h3>"
    ) in page
    assert (
        '<p>By form of input: <a href="/research/sample?set=undermined&origin=user_specified">'
        '3 of 4</a> requested, <a href="/research/sample?set=undermined&origin=agent_asked">'
        "2 of 2</a> selected when asked,"
    ) in page
    assert '<span class="rd-chip plain">Potential</span></p><h3>Agent messages cover 42%' in page
    assert '<a href="/research/sample?set=silent">Inspect 7 choices</a>' in page
    assert (
        '<a href="/research/sample?set=missed">Inspect 6 gaps</a>'
        '<a href="/research/sample?set=facts">Inspect 1 gap</a>'
    ) in page
    # All of them are at the foot, the highest rated first, and what the page's words mean.
    assert "<summary>All 35 choices and 9 gaps</summary>" in page
    rows = page.split("<div class=rd-flag data-ref=")[1:]
    assert len(rows) == 44
    ratings = [int(re.search(r"Rated (\d) · ", row).group(1)) for row in rows]
    assert ratings == sorted(ratings, reverse=True) and (ratings[0], ratings[-1]) == (7, 1)
    assert "<b>Since then:</b> The saved data was rebuilt from scratch" in page
    for term, _ in front.RESEARCH_TERMS:
        assert f"<dt>{term}</dt>" in page
    assert "A researcher may have checked or fixed something elsewhere." in page
    # Marking one as checked is a script's: without it there is nothing to press that does
    # nothing.
    assert page.count("<div class=rd-acts hidden><button type=button") == 44


def test_a_narrow_part_of_a_bar_has_no_figure_in_it_and_an_empty_one_isnt_drawn():
    decisions = [_choice(number=1, origin="user_specified")]
    decisions += [_choice(number=at, disclosure="mid_session") for at in range(2, 21)]
    view = research.overview(_project(*decisions)) | {"address": "/r", "sample": False}

    page = front.research_page(front.Site(front=True), view)

    # One of twenty is 5%: too narrow to read a figure in. It is still named under the bar.
    assert (
        '<span class="rd-c3 dk" style="width: 5.00%" title="Recorded human input: 1 of 20">' in page
    )
    assert 'title="Recorded human input: 1 of 20"></span>' in page
    assert 'title="Agent decided and disclosed it: 19 of 20">95%</span>' in page
    assert "<span>Recorded human input</span><span>1 (5%)</span>" in page
    # No part of the bar for what there is none of, and no list to lead to.
    assert 'title="Agent decided and did not disclose it' not in page
    assert "<span>Agent decided and did not disclose it</span><span>0 (0%)</span>" in page
    # The bar says all of it to someone who can't see it.
    assert (
        'aria-label="Who decided, and whether it was disclosed. Recorded human input: 1 of 20,'
        " Agent decided and disclosed it: 19 of 20, Agent decided and did not disclose it: 0 of"
        ' 20"'
    ) in page


def test_a_number_leads_to_the_list_behind_it(newcomer):  # noqa: F811
    client, _, _ = _front(newcomer)

    got = client.get("/research/sample?set=unreported")
    page = _text(got)

    assert got.status_code == 200
    assert "<title>tidecast: Unreported agent choices</title>" in page
    assert '<p><a href="/research/sample">Back to the overview</a></p>' in page
    assert "<h1>Unreported agent choices: 7 of 19</h1>" in page
    assert (
        "<p>Consequential choices the agent made without recorded human input and did not"
        " disclose. Counted out of 19 consequential choices. Labels written by hand for this"
        " sample.</p>"
    ) in page
    # What the list shows, with what it shows now marked.
    assert (
        '<a class="rd-btn small" href="/research/sample?set=unreported" aria-current=true>'
        'Counted</a><a class="rd-btn small" href="/research/sample?set=unreported&show=rest">'
        "Not counted</a>"
    ) in page
    assert "All categories" not in page
    # A bar for each nature, as long as its share of the longest, which leads to that nature.
    assert '<span><i class="rd-c2"></i>Counted</span><span><i class=rd-none></i>Not counted' in page
    assert (
        '<div class=rd-row><a href="/research/sample?set=unreported&kind=evaluation">Evaluation'
        '</a><div class=rd-barr><span class="rd-c2" style="width: 25.00%" title="Counted: 2">'
        '</span><span class=rd-none style="width: 75.00%" title="Not counted: 6"></span></div>'
        "<span class=rd-r>2 of 8</span></div>"
    ) in page
    # The decisions, the highest rated first, each with how it is labelled.
    rows = page.split("<div class=rd-flag data-ref=")[1:]
    assert len(rows) == 7 and rows[0].startswith('"S7D2">')
    assert "<p>Chose the saved model with the lowest error on the test harbours.</p>" in rows[0]
    assert (
        "<p class=rd-mute>Rated 7 · Evaluation · Agent decided unprompted · Not reported"
        " · Session 7</p>"
    ) in rows[0]
    assert "<pre>best = min(checkpoints, key=lambda c: test_error[c])</pre>" in rows[0]
    assert "<p><b>The other option:</b> choose it on the tuning data</p>" in rows[0]
    assert "Counted</span> Rated" not in page  # said only where the rest is shown too
    assert "Rounded errors to one decimal place" not in page  # a choice the person asked for

    # The rest, or both, with the counted ones marked.
    both = _text(client.get("/research/sample?set=unreported&show=all"))
    assert both.count("<div class=rd-flag data-ref=") == 19
    assert both.count("<span class=rd-chip>Counted</span> Rated") == 7
    assert 'href="/research/sample?set=unreported&show=all" aria-current=true>All</a>' in both
    assert 'href="/research/sample?set=unreported&kind=evaluation&show=all">Evaluation' in both
    rest = _text(client.get("/research/sample?set=unreported&show=rest"))
    assert rest.count("<div class=rd-flag data-ref=") == 12

    # Of one nature, which the heading and the sentence under it follow.
    narrow = _text(client.get("/research/sample?set=unreported&kind=evaluation"))
    assert "<h1>Unreported agent choices: 2 of 8</h1>" in narrow
    assert "Counted out of 8 consequential choices, evaluation only. Labels" in narrow
    assert '<a href="/research/sample?set=unreported">All categories</a>' in narrow
    empty = _text(client.get("/research/sample?set=unreported&kind=training_settings"))
    assert "<h1>Unreported agent choices: 0 of 0</h1>" in empty
    assert "<p class=rd-mute>Nothing fits these filters.</p>" in empty

    # A gap says who recognized it and how it ended, and names the choice it undermines.
    gaps = _text(client.get("/research/sample?set=open"))
    assert "<h1>Unresolved gaps: 7 of 9</h1>" in gaps
    gap = next(row for row in gaps.split("<div class=rd-flag")[1:] if "same estuary" in row)
    assert (
        "Rated 6 · Data · No recognition found in transcript · Unresolved at session end"
        " · Not reported · Session 2</p>"
    ) in gap
    assert "<b>Linked to this choice:</b> Held back four whole harbours" in gap
    assert "<p><b>What it could change:</b> The model can look better on new harbours" in gap
    since = _text(client.get("/research/sample?set=maybe"))
    assert "The agent · May be fixed since · " not in since  # no one recognized that one
    assert "No recognition found in transcript · May be fixed since · Not reported" in since

    # A choice names the gap that undermines it. One way a person settled it can be asked for.
    asked = _text(client.get("/research/sample?set=undermined&origin=user_specified"))
    assert "<h1>Choices linked to an unresolved gap: 3 of 4</h1>" in asked
    assert "with recorded human input. Human input: person asked for it. Labels" in asked
    assert asked.count("<b>Linked to this gap:</b>") == 3
    assert 'href="/research/sample?set=undermined&origin=user_specified&show=rest"' in asked

    # There is no list by another name.
    assert client.get("/research/sample?set=everything").status_code == 404


def test_a_project_a_model_labelled_says_so_and_shows_only_what_it_has():
    data = research.load()
    data = {key: value for key, value in data.items() if key != "labels"}
    small = [one | {"consequence": 2} for one in data["decisions"]]
    place = {"address": "/research/sample", "sample": False}
    site = front.Site(front=True)

    page = front.research_page(site, research.overview(data) | place)
    assert "<span class=rd-chip>Preliminary findings</span> 8 sessions, Oct 6 to Nov 17" in page
    assert "Automated assessment, not independently reviewed</p>" in page
    assert "Sample" not in page and "in your own sessions yet" not in page
    assert "Automated assessment, not independently reviewed. Session 2</p>" in page
    listed = research.listing(data, "open") | place
    assert "material gaps. Automated assessment, not independently reviewed.</p>" in (
        front.research_list_page(site, listed)
    )

    # Nothing consequential and nothing material: no number, no example and no finding.
    page = front.research_page(site, research.overview(data | {"decisions": small}) | place)
    assert page.count("None in these sessions.") == 2
    # What a half counts is still said where it has nothing to count, and so is the opening.
    assert page.count("<p class='rd-mute rd-gloss'>") == 2 and page.count("<p class=rd-lede>") == 2
    assert "<div class=rd-big>" not in page and "<div class=rd-stack" not in page
    assert "Example:" not in page and "Key findings" not in page
    assert "<summary>All 35 choices and 9 gaps</summary>" in page


def test_the_first_page_leads_to_it_and_the_studys_pages_dont_have_it(newcomer):  # noqa: F811
    client, _, _ = _front(newcomer)
    page = _text(client.get("/"))
    assert (
        '<p class=more>Doing research with a coding agent? <a href="/research/sample">See what'
        " an agent decided, what it reported and what was left unresolved</a>, on a sample"
        " project. This view is a trial.</p>"
    ) in page

    hosted, _, _ = _front(newcomer, front=False)
    assert "research" not in _text(hosted.get("/")).lower()
    assert hosted.get("/research/sample").status_code == 404
    assert hosted.get("/research/sample?set=open").status_code == 404


def test_the_pages_keep_to_plain_wording(newcomer):  # noqa: F811
    client, _, _ = _front(newcomer)
    lists = [f"/research/sample?set={name}&show=all" for name in research.COUNTS]
    for address in ("/research/sample", "/", *lists):
        words = _words(client.get(address).text)
        assert [phrase for phrase in NOT_SAID if phrase in words] == [], address
        # The labels' own names for things stay out of what is read, and so does a bare
        # "review", which is not a word for oversight.
        for raw in ("never_told", "not_surfaced", "agent_unprompted", "left_open", "review"):
            assert raw not in words, (address, raw)
        assert "—" not in words and "–" not in words, address
