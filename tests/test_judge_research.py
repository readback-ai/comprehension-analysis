"""Research decisions, a trial (docs/judge-ui.md): the made-up project the app comes with,
which of its decisions are put first, and the page that shows them. No model is called and
nothing is read from anyone's sessions."""

import json
import re

import pytest
from test_judge_front import NOT_SAID, _front, _words, newcomer  # noqa: F401
from test_judge_ui import _text

from comprehension_analysis.judge_ui import front, research

TYPES = {"choice", "omission", "unintended_deviation"}
SCOPES = {"L1", "L2", "L3", "L4", "L5"}
ORIGINS = {"user_specified", "agent_asked", "approved_in_plan", "agent_unprompted"}
DISCLOSURES = {"final_summary", "mid_session", "not_surfaced"}
ENGAGEMENTS = {"none", "acknowledged", "questioned", "verified", "corrected"}


def _choice(**labels) -> dict:
    """A choice the agent made on its own, said nothing of, and the person never touched:
    unless `labels` say otherwise."""
    usual = {
        "s": 0,
        "number": 1,
        "kind": "choice",
        "consequence": 6,
        "origin": "agent_unprompted",
        "disclosure": "not_surfaced",
        "engagement": "none",
        "checked_by": "nobody",
    }
    return usual | labels


def _gap(**labels) -> dict:
    """A gap that was left open and that no one pointed out: unless `labels` say otherwise."""
    usual = {
        "s": 0,
        "number": 2,
        "kind": "gap",
        "consequence": 6,
        "disclosure": "not_surfaced",
        "noticed_by": "nobody",
        "outcome": "left_open",
    }
    return usual | labels


def test_the_sample_is_whole_and_holds_only_what_the_codebook_allows():
    data = research.load()
    sessions, decisions = data["sessions"], data["decisions"]

    assert data["name"] == "tidecast" and "made-up" in data["about"]
    assert len(sessions) >= 5 and len(decisions) >= 30
    assert {session["tier"] for session in sessions} <= {"core", "adjacent"}
    numbers = [(one["s"], one["number"]) for one in decisions]
    assert len(set(numbers)) == len(numbers)  # a number is a decision's own in its session
    for one in decisions:
        assert 0 <= one["s"] < len(sessions)
        assert one["kind"] == ("choice" if one["type"] == "choice" else "gap")
        assert one["type"] in TYPES and one["scope"] in SCOPES
        assert one["nature"] in research.NATURES and 1 <= one["consequence"] <= research.MOST
        assert one["origin"] in ORIGINS and one["disclosure"] in DISCLOSURES
        assert one["engagement"] in ENGAGEMENTS
        assert one["description"].endswith(".") and 0 < len(one["quote"]) <= 200
        if one["kind"] == "choice":
            assert one["alternative"] and one["standing"] == research.standing(one)
            assert (one["fidelity"] == "as_specified") == (one["origin"] == "user_specified")
        else:
            assert one["effect"].endswith(".") and one["origin"] == "agent_unprompted"
            assert one["noticed_by"] in {"person", "agent", "nobody"}
            assert one["outcome"] in {"fixed", "left_open", "cannot_tell"}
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


@pytest.mark.parametrize(
    ("labels", "stands"),
    [
        ({}, "never_told"),
        ({"disclosure": "mid_session"}, "told_no_response"),
        ({"disclosure": "final_summary", "engagement": "acknowledged"}, "told_no_response"),
        ({"origin": "approved_in_plan", "disclosure": "mid_session"}, "plan_only"),
        ({"origin": "user_specified"}, "set_by_person"),
        ({"origin": "agent_asked", "disclosure": "mid_session"}, "set_by_person"),
        ({"engagement": "questioned"}, "checked_by_person"),
        ({"origin": "user_specified", "engagement": "corrected"}, "checked_by_person"),
        ({"origin": "approved_in_plan", "checked_by": "user"}, "checked_by_person"),
    ],
)
def test_how_a_choice_stands_with_the_person(labels, stands):
    assert research.standing(_choice(**labels)) == stands


def test_how_a_gap_ended_and_who_pointed_it_out():
    assert research.ending(_gap()) == research.OPEN
    assert research.ending(_gap(outcome="fixed")) == research.FIXED
    assert research.ending(_gap(outcome="cannot_tell")) == research.MAYBE
    # A later session seems to deal with it: it isn't called open, and it isn't called fixed.
    assert research.ending(_gap(), later=["S1D2"]) == research.MAYBE
    assert research.ending(_gap(), later=["S2D2"]) == research.OPEN

    assert research.noticed(_gap()) == research.UNSEEN
    assert research.noticed(_gap(disclosure="final_summary")) == research.SAID_ONLY
    assert (
        research.noticed(_gap(noticed_by="agent", disclosure="mid_session")) == research.AGENT_SAW
    )
    assert research.noticed(_gap(noticed_by="agent")) == research.AGENT_KEPT
    assert research.noticed(_gap(noticed_by="person")) == research.YOU_SAW


def test_what_is_checked_first_is_big_and_unsettled():
    first = research.checks_first
    assert first(_choice()) and first(_gap())
    # A rating under 5 is not big, whatever else is so.
    assert not first(_choice(consequence=4)) and not first(_gap(consequence=4))
    assert first(_choice(consequence=5)) and first(_gap(consequence=7))
    # The agent reported it, or the person had a hand in it.
    assert not first(_choice(disclosure="final_summary"))
    assert not first(_choice(origin="user_specified"))
    assert not first(_choice(origin="approved_in_plan"))
    assert not first(_choice(engagement="verified"))
    # A gap that was fixed, or that a later session seems to deal with.
    assert not first(_gap(outcome="fixed"))
    assert not first(_gap(), later=["S1D2"])
    # A gap the agent reported is still open until something fixes it.
    assert first(_gap(noticed_by="agent", disclosure="final_summary"))


def test_the_view_orders_by_rating_and_counts_how_the_big_ones_stand():
    described = {"description": "It.", "nature": "data", "quote": "x = 1"}
    sessions = [{"date": "2026-10-06", "topic": "One"}, {"date": "2026-11-17", "topic": "Two"}]
    decisions = [
        _choice(number=1, consequence=5) | described,
        _choice(number=2, consequence=7) | described,
        _choice(number=3, consequence=7, origin="user_specified") | described,
        _choice(number=4, consequence=2) | described,
        _gap(number=5, consequence=6, undermines=[3], effect="So.") | described,
        _gap(s=1, number=1, consequence=6, outcome="fixed", undermines=[]) | described,
        _gap(s=0, number=6, consequence=5, undermines=[]) | described,
    ]
    later = [{"gap": "S1D6", "by": "S2D1", "why": "It was done again."}]
    data = {"name": "p", "sessions": sessions, "decisions": decisions, "later": later}

    view = research.view(data)

    # The most consequential first, then as they were made. The gap a later session seems to
    # deal with isn't among them, nor the choice the person asked for, nor the small one.
    assert [item["ref"] for item in view["check"]] == ["S1D2", "S1D5", "S1D1"]
    assert all(item["first"] for item in view["check"])
    assert (view["sessions"], view["from"], view["to"]) == (2, "Oct 6", "Nov 17")
    assert view["decisions"] == 7
    choices, gaps = view["choices"], view["gaps"]
    assert (choices["all"], choices["big"], choices["first"]) == (4, 3, 2)
    assert dict((key, count) for key, _, count in choices["parts"])["set_by_person"] == 1
    assert (gaps["all"], gaps["big"], gaps["first"]) == (3, 3, 1)
    assert [count for _, _, count in gaps["parts"]] == [1, 1, 1]  # open, maybe, fixed
    # Every decision is under how it stands, and none is there twice.
    listed = [item["ref"] for group in view["groups"] for item in group["items"]]
    assert sorted(listed) == sorted(research.ref(one) for one in decisions)
    # A gap names the choice it keeps from holding, with how that choice stands; the choice
    # names the gap. What a later session did is said of the gap it is about.
    gap = next(item for item in view["check"] if item["ref"] == "S1D5")
    assert gap["linked"] == [{"text": "It.", "state": "Set by you"}] and gap["effect"] == "So."
    assert gap["noticed"] == research.UNSEEN and gap["day"] == "Oct 6"
    since = next(i for g in view["groups"] for i in g["items"] if i["ref"] == "S1D6")
    assert since["since"] == "It was done again." and since["state_words"] == "May be fixed since"
    asked = next(i for g in view["groups"] for i in g["items"] if i["ref"] == "S1D3")
    assert asked["linked"] == [{"text": "It.", "state": "No fix recorded"}]


def test_the_samples_page_puts_first_what_to_check_first(newcomer):  # noqa: F811
    client, _, _ = _front(newcomer)

    got = client.get("/research/sample")
    page = _text(got)

    assert got.status_code == 200 and "<title>tidecast: Research decisions</title>" in page
    assert "<h1>Which research decisions should you check first?</h1>" in page
    # It is a sample, and it says so, and that the app can't do this for your own work yet.
    assert "<b>This is a sample.</b> tidecast is a made-up research project with 8 sessions" in page
    assert "The app can't find research decisions in your own sessions yet." in page
    assert "<span class=tag>Sample project</span>" in page
    assert "aria-current=page>Research decisions</a>" in page
    # How the big ones stand: what is put first, of how many.
    view = research.view(research.load())
    assert "<b>7 of 19</b> <span>were made by the agent on its own and not reported.</span>" in page
    assert "<b>7 of 9</b> <span>have no fix recorded.</span>" in page
    assert "Big means rated 5 or higher of 7" in page
    # The list: every one of them, the most consequential first, each with what it is.
    first = page.split('<ol class=rd-list data-project="tidecast">')[1].split("</ol>")[0]
    rows = first.split("<li data-kind=")[1:]
    assert len(rows) == len(view["check"]) == 14
    ratings = [int(re.search(r"<b>(\d)</b><span>of 7</span>", row).group(1)) for row in rows]
    assert ratings == sorted(ratings, reverse=True) and ratings[0] == 7 and ratings[-1] == 5
    assert "Chose the saved model with the lowest error on the test harbours." in rows[0]
    assert '<span class="rd-kind rd-choice">Choice</span>' in rows[0]
    assert '<i class="st-never_told"></i>Not reported</span>' in rows[0]
    assert "<b>The other option:</b> choose it on the tuning data" in rows[0]
    assert "<pre>best = min(checkpoints, key=lambda c: test_error[c])</pre>" in rows[0]
    gap = next(row for row in rows if "same estuary" in row)
    assert '<span class="rd-kind rd-gap">Gap</span>' in gap and "No fix recorded" in gap
    assert "<p class=rd-why>No one pointed this out in the session.</p>" in gap
    assert "<b>What it could change:</b> The model can look better on new harbours" in gap
    assert "<b>The choice it affects:</b> Held back four whole harbours" in gap
    assert "(Set by you)" in gap
    # What is settled isn't on it: a choice the person asked for, a gap that was fixed.
    assert "Rounded errors to one decimal place" not in first
    assert "off-by-one" not in first
    # Marking one as checked is a script's: without it there is nothing to press that does
    # nothing.
    assert first.count("<button type=button class='plain rd-done' hidden>") == 14
    assert "<div class=rd-tools hidden>" in page
    # All of them are there too, under how they stand, and what each label means.
    assert "All 44 decisions, by how they stand" in page
    assert page.count("<li data-kind=") == 14 + 44
    for _, words in research.STANDINGS + research.ENDINGS:
        assert f"<dt>{words}</dt>" in page
    assert "<b>Since then:</b> The saved data was rebuilt from scratch" in page
    assert "You may have checked or fixed something elsewhere." in page


def test_the_page_says_so_where_nothing_is_to_check_first():
    data = research.load()
    settled = [one | {"consequence": 2} for one in data["decisions"]]
    view = research.view(data | {"decisions": settled})
    view |= {"address": "/research/sample", "sample": False}

    page = front.research_page(front.Site(front=True), view)

    assert "Nothing here needs checking first." in page
    assert "<div class=rd-tools" not in page and "This is a sample." not in page
    assert page.count("None in these sessions.") == 2  # no big choice, no big gap


def test_the_first_page_leads_to_it_and_the_studys_pages_dont_have_it(newcomer):  # noqa: F811
    client, _, _ = _front(newcomer)
    page = _text(client.get("/"))
    assert (
        '<p class=more>Doing research with a coding agent? <a href="/research/sample">See which'
        " research decisions to check first</a>, on a sample project. This view is a trial.</p>"
    ) in page

    hosted, _, _ = _front(newcomer, front=False)
    assert "research decisions" not in _text(hosted.get("/")).lower()
    assert hosted.get("/research/sample").status_code == 404


def test_the_page_keeps_to_plain_wording(newcomer):  # noqa: F811
    client, _, _ = _front(newcomer)
    for address in ("/research/sample", "/"):
        words = _words(client.get(address).text)
        assert [phrase for phrase in NOT_SAID if phrase in words] == [], address
    words = _words(client.get("/research/sample").text)
    # The labels' own names for things stay out of what is read: "nobody", a bare "review".
    for raw in ("never_told", "not_surfaced", "agent_unprompted", "left_open", "review"):
        assert raw not in words
    assert "—" not in words and "–" not in words
