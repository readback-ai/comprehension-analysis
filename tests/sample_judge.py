"""The rule the sample project's ready-made map was answered by (judge_ui/sample.py).

The pages come with a map of their sample project already made, so its three pages can be
opened before anything is set up. No model wrote its answers: this did. It stands in for the
`claude` command, takes each of the prototype's four questions (a file's parts, a session's
claims, what a human turn did about the parts, and the feature areas) and answers it by rule
from the question's own text: a part is a function, a turn that asks why questions the part it
names, a turn that says the tests were run observed them, and what was asked for before it was
written was specified.

A test makes the map again with it and compares the result with the one that ships
(tests/test_judge_front.py), so the two can't drift apart. Run as a program it is the command:
`sample_judge.py -p ...` reads the question on its input and prints the answer as
`claude -p --output-format json` does.
"""

from __future__ import annotations

import json
import re
import sys

# What each function of the sample is for, as a part of the code is described.
WHAT = {
    "smooth": "smooths readings with a moving average",
    "parse_reading": "parses one line of the station's readings",
    "harmonic_height": "estimates height from harmonic constituents",
    "next_high_tide": "finds the next high tide, a flat top counted once",
    "at": "builds a sample reading for the tests",
    "test_parse_reading": "checks that a line of the feed is parsed",
    "test_next_high_tide_takes_a_flat_top_once": "checks the next high tide on a flat top",
    "test_smooth_keeps_times_and_flattens_a_spike": (
        "checks that smoothing keeps times and flattens a spike"
    ),
    "should_alert": "decides whether a height raises an alert, with a cooldown",
    "format_alert": "formats the alert's text",
    "send": "posts the alert to the harbour webhook",
    "main": "reads the command line and runs one check",
}
# A word in what the human asked for, and the word in a part's description it asks for.
ASKED_FOR = {
    "smooth": "smooth",
    "cooldown": "cooldown",
    "webhook": "webhook",
    "command line": "command line",
    "parse": "parses",
    "harmonic": "harmonic",
    "high tide": "high tide",
    "alert": "alert",
}
# The feature area each file of the sample belongs to.
AREAS = {
    "tides.py": ("Tide estimates", "heights, peaks and smoothing"),
    "test_tides.py": ("Tests", "checks on the tide maths"),
    "alerts.py": ("Harbour alerts", "when to alert and how it is sent"),
    "cli.py": ("Command line", "running one check"),
}
A_PART = re.compile(r"[SX]\d+\.F\d+\.\d+$")  # a part's ID, as the prototype lists it
A_LINE = re.compile(r"\s*(\d+)\| (.*)$")  # a line of code, with its number
HEADLINE = "Smoothing cuts the reading-to-reading noise on the sample feed by about 40%"


def parts_of(text: str) -> list[dict]:
    """The parts a question lists, a line each: an ID, a file, when it was written (in a
    question about a turn), and what it does."""
    found = []
    for line in text.splitlines():
        bits = [bit.strip() for bit in line.split(" | ")]
        if len(bits) >= 3 and A_PART.match(bits[0]):
            timed = len(bits) > 3
            found.append(
                {
                    "id": bits[0],
                    "file": bits[1],
                    "when": bits[2] if timed else "",
                    "what": bits[3] if timed else bits[2],
                }
            )
    return found


def between(text: str, tag: str) -> str:
    return text.split(f"<{tag}>")[1].split(f"</{tag}>")[0]


def about_a_turn(prompt: str) -> dict:
    """What a thing the human said did about each part: questioned it, observed it, or
    specified it before it was written."""
    listed = parts_of(between(prompt, "parts"))
    claims = [line.split(" | ") for line in between(prompt, "claims").splitlines() if " | " in line]
    turn = between(prompt, "human_turn").lower()
    written = [part for part in listed if part["when"].startswith("written")]
    told = [part["id"] for part in written]
    if "session ends here" in turn:
        return {"told": told, "evidence": []}
    evidence = []

    def saw(found_id: str, kind: str, basis: str, why: str) -> None:
        if not any((one["id"], one["kind"]) == (found_id, kind) for one in evidence):
            evidence.append({"id": found_id, "kind": kind, "basis": basis, "why": why})

    asks_why, ran_it = "why does" in turn, "i ran" in turn
    if asks_why:
        for part in written:
            if "high tide" in part["what"]:
                why = "asks why the comparison is done that way"
                saw(part["id"], "questioned", "own_reading", why)
    if ran_it:
        for part in written:
            if "test" in part["file"] or "smooth" in part["what"]:
                saw(part["id"], "observed", "own_run", "ran the tests and saw them pass")
    if "where does it come from" in turn:
        for claim in claims:
            if "40%" in claim[-1] and claim[1].strip().startswith("stated"):
                why = "doubts the figure rests on one calm day"
                saw(claim[0].strip(), "questioned", "agent_message", why)
    if not asks_why and not ran_it:
        for word, held in ASKED_FOR.items():
            if word not in turn:
                continue
            for part in listed:
                if held in part["what"] and part["when"] == "not yet written":
                    saw(part["id"], "specified", "unclear", "asked for before it was written")
    return {"told": told, "evidence": evidence}


def about_a_file(prompt: str) -> dict:
    """A file's parts: what comes before its first function, then a part a function."""
    name = prompt.splitlines()[0].split("File: ")[1].split(" (")[0].rsplit("/", 1)[-1]
    parts: list[dict] = []
    for line in between(prompt, "code").splitlines():
        numbered = A_LINE.match(line)
        if not numbered:
            continue
        number, text = int(numbered.group(1)), numbered.group(2)
        started = re.match(r"(?:def|class) (\w+)", text)
        if started or not parts:
            what, role = "imports and constants", "support"
            if started:
                what = WHAT.get(started.group(1), "does what the file is for")
                role = "support" if started.group(1) == "at" else "behaviour"
            parts.append({"what": what, "role": role, "lines": [[number, number]]})
        parts[-1]["lines"][0][1] = number
    kind = "test" if name.startswith("test_") else "core_logic"
    return {"kind": kind, "parts": parts[:8]}


def about_a_report(prompt: str) -> dict:
    """What the agent's long message claims: its figure, and that the tests pass."""
    at = int(re.match(r"\[A (\d+)\]", prompt.lstrip()).group(1))
    return {
        "claims": [
            {"text": HEADLINE, "at": at, "weight": "headline"},
            {"text": "All six tests pass", "at": at, "weight": "supporting"},
        ]
    }


def about_the_areas(prompt: str) -> dict:
    """The feature areas: a file's parts go to the file's area."""
    areas: dict[str, dict] = {}
    for part in parts_of(prompt):
        name, about = AREAS.get(part["file"].rsplit("/", 1)[-1], ("Other", "the rest"))
        areas.setdefault(name, {"name": name, "about": about, "parts": []})["parts"].append(
            part["id"]
        )
    return {"areas": list(areas.values())}


def answer(prompt: str) -> dict:
    """The answer to one of the prototype's questions, by which one it is."""
    if "<human_turn>" in prompt:
        return about_a_turn(prompt)
    if "<code>" in prompt:
        return about_a_file(prompt)
    if prompt.lstrip().startswith("[A "):
        return about_a_report(prompt)
    return about_the_areas(prompt)


def main(args: list[str]) -> int:
    if args == ["--version"]:
        print("0.0.0 (the sample's rule, standing in for Claude Code)")
        return 0
    if args == ["auth", "status"]:
        print(json.dumps({"loggedIn": True, "authMethod": "claude.ai"}))
        return 0
    prompt = sys.stdin.read()
    said = {"result": json.dumps(answer(prompt)), "total_cost_usd": 0.0, "usage": {}}
    print(json.dumps(said))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
