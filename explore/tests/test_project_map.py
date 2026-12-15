"""Tests that pin down what the oversight map does, so its rules can be moved without changing them.

Most go through build() on one small made-up project: a real git repository in a temporary
folder, two made-up sessions, canned judge answers and canned pull-request data. No judge,
network or user data is involved.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import judge_pass as jp  # noqa: E402
import project_map as pm  # noqa: E402

T0 = 1_700_000_000  # session times below are seconds after this

V1 = '''"""Module doc."""
import os

def total(xs):
    # sum them
    return sum(xs)

def mean(xs):
    return total(xs) / len(xs)'''
FINAL = V1.replace("return sum(xs)", "return sum(x for x in xs)")
HUMAN = "\n\ndef human_helper(xs):\n    return sorted(xs)\n"
REVIEW = ("The mean function divides by the length of the input without checking that the input is empty, "
          "so an empty list raises ZeroDivisionError at run time. The total function accepts a generator but "
          "mean then calls len on it, which fails for any iterator. Both paths need a guard and a regression "
          "test before this is merged, and the docstring should say which input types are supported here.")
REPORT = "The mean of the sample is 3.2. " + "Detail of how it was measured. " * 60


def row(pos: int, t: int, role: str, text: str = "", human: bool = False, calls: list | None = None) -> dict:
    return {"position": pos, "timestamp": pd.to_datetime(T0 + t, unit="s", utc=True), "role": role,
            "kind": "prompt" if role == "user" else "response", "is_human_turn": human, "text": text,
            "tool_calls": json.dumps(calls) if calls else None, "tool_name": None, "agent_id": None,
            "parent_tool_use_id": None}


def claude_rows(root: str) -> pd.DataFrame:
    path = f"{root}/src/calc.py"
    return pd.DataFrame([
        row(0, 100, "user", "build calc with a total that sums and a mean", human=True),
        row(1, 110, "assistant", "Done: total and mean.", calls=[{"name": "Write", "input": {"file_path": path, "content": V1}}]),
        row(2, 200, "user", "why does total sum that way? generators will break", human=True),
        row(3, 210, "assistant", "Fixed.", calls=[{"name": "Edit", "input": {
            "file_path": path, "old_string": "    return sum(xs)", "new_string": "    return sum(x for x in xs)"}}]),
        row(4, 300, "user", "codex says: " + REVIEW, human=True),
        row(5, 310, "assistant", REPORT),
        row(6, 400, "user", "ok, 3.2 matches the number I saw in the table", human=True),
    ])


def codex_rows() -> pd.DataFrame:
    return pd.DataFrame([
        row(0, 250, "user", "please review PR #7", human=True),
        row(1, 260, "assistant", REVIEW),
    ])


JUDGE = {
    "aaaaaaaa.parts.F1": {"kind": "core_logic", "parts": [
        {"what": "imports", "lines": [[1, 3]], "role": "support"},
        {"what": "sums the values", "lines": [[4, 6]], "role": "behaviour"},
        {"what": "takes the mean", "lines": [[8, 9]], "role": "behaviour"}]},  # line 7 is left unclaimed
    "aaaaaaaa.claims": {"claims": [{"text": "the mean is 3.2", "at": 5, "weight": "headline"},
                                   {"text": "the sample is complete", "at": 5, "weight": "supporting"}]},
    "aaaaaaaa.turn.0.a": {"told": [], "evidence": [{"id": "S1.F1.2", "kind": "specified", "basis": "unclear", "why": "w"}]},
    "aaaaaaaa.turn.2.a": {"told": ["S1.F1.2", "S1.F1.3"], "evidence": [
        {"id": "S1.F1.2", "kind": "questioned", "basis": "own_reading", "why": "w"},
        {"id": "S1.F1.2", "kind": "not_a_kind", "basis": "unclear", "why": "w"},
        {"id": "S9.F9.9", "kind": "questioned", "basis": "unclear", "why": "w"}]},
    "aaaaaaaa.turn.4.a": {"told": [], "evidence": [{"id": "S1.F1.3", "kind": "failure", "basis": "own_reading", "why": "w"}]},
    "aaaaaaaa.turn.6.a": {"told": [], "evidence": [
        {"id": "S1.c1", "kind": "observed", "basis": "own_run", "why": "w"},
        {"id": "S1.c2", "kind": "specified", "basis": "unclear", "why": "w"}]},
    "aaaaaaaa.turn.2.b": {"told": ["S1.F1.2"], "evidence": [{"id": "S1.F1.2", "kind": "explained", "basis": "agent_message", "why": "w"}]},
    "aaaaaaaa.turn.4.b": {"told": [], "evidence": [{"id": "S1.F1.3", "kind": "ai_reviewed", "basis": "relayed", "why": "w"}]},
    "areas": {"areas": [{"name": "Maths", "about": "sums", "parts": ["S1.F1.2"]}]},
}


def sh(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.name=T", "-c", "user.email=t@example.com", *args],
                          capture_output=True, text=True, check=True).stdout


@pytest.fixture
def project(tmp_path, monkeypatch):
    """The made-up project, built once per test. Returns (D, calls, seen)."""
    repo = tmp_path / "proj"
    (repo / "src").mkdir(parents=True)
    sh(repo, "init", "-q")
    (repo / "src" / "calc.py").write_text(FINAL + "\n")
    (repo / "src" / "other.py").write_text("X = 1\nY = 2\n")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "calc\n\nCo-Authored-By: Claude <noreply@anthropic.com>")
    first = sh(repo, "rev-parse", "HEAD").strip()
    (repo / "src" / "calc.py").write_text(FINAL + HUMAN)
    sh(repo, "commit", "-q", "-am", "helper, by hand")

    logs = tmp_path / "logs"
    logs.mkdir()
    claude, codex = logs / "aaaaaaaa-1111.jsonl", logs / "rollout-x-abcdef12.jsonl.zst"
    claude.write_text("")
    out = tmp_path / "out"
    monkeypatch.setattr(pm, "OUT", out)
    monkeypatch.setattr(pm, "PROJECT", {"name": "proj", "repo": str(repo), "ref": "HEAD", "codex_cwd": "%proj%",
                                        "sessions": str(logs / "[0-9a-f]*-*.jsonl")})
    monkeypatch.setattr(pm, "_rows", {str(claude): claude_rows("/work/proj"), str(codex): codex_rows()})
    monkeypatch.setattr(pm, "_cls", {})
    monkeypatch.setattr(pm, "codex_threads", lambda: [str(codex)])
    monkeypatch.setenv("MAP_CODEX", "1")
    calls, seen = {}, {}

    def call(tag, system_file, user):
        calls[tag] = user
        return json.loads(json.dumps(JUDGE.get(tag, {"told": [], "evidence": []}))), {"cost_usd": 0.01}

    def pull_requests(reviewed=frozenset()):
        seen["reviewed"] = set(reviewed)
        return {first: 7}, {7: {"lag": 1.0, "adds": 12, "comments": 0, "ai": False, "ai_how": ""}}

    monkeypatch.setattr(jp, "call", call)
    monkeypatch.setattr(pm, "pull_requests", pull_requests)
    return pm.build(), calls, seen


def calc(D: dict) -> dict:
    return next(f for f in D["files"] if f["path"] == "src/calc.py")


def bands(D: dict, tag: str) -> list:
    f = calc(D)
    return [pm.line_band(f, i, tag, D["prs"]) for i in range(len(f["src"]))]


# --- laying session lines on the snapshot ---

def test_session_lines_get_their_part_and_other_lines_their_author(project):
    f = calc(project[0])
    # blank lines are never placed; they and the lines added by hand keep the commit's author:
    # -2 an agent commit with no session here, -1 a commit with no agent co-author
    assert f["cls"] == [0, 0, -2, 1, 1, 1, -2, 2, 2, -1, -1, -1]
    assert f["lost"] == 0 and f["kind"] == "core_logic" and f["sessions"] == ["S1"]


def test_a_rewritten_line_keeps_its_first_time_and_gets_a_new_last_time(project):
    f = calc(project[0])
    assert (f["w0"][3], f["w1"][3]) == (T0 + 110, T0 + 110)
    assert (f["w0"][5], f["w1"][5]) == (T0 + 110, T0 + 210)  # the line the agent edited after the question


def test_comment_and_docstring_lines_are_marked(project):
    assert calc(project[0])["doc"] == [1, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0]


def test_a_file_no_session_touched_is_counted_by_author_only(project):
    assert project[0]["others"] == [{"path": "src/other.py", "n": {"h": 0, "x": 2}, "ai": 0}]


def test_a_line_no_part_claims_joins_the_part_before_it(project):
    D, calls, _ = project
    # the file's own line 7 (blank) was left out by the judge; it goes with part 2, so part 3 starts at line 8
    assert [p["names"] for p in calc(D)["parts"]] == [[], ["total"], ["mean"]]


# --- the band of a line ---

def test_line_bands_run_a(project):
    D = project[0]
    assert bands(D, "a") == [
        None,          # docstring, and a support part
        None,          # support part
        None,          # blank
        (10, False),   # questioned, and not rewritten since
        None,          # comment
        (3, True),     # rewritten after the question: falls back to "specified only", marked as inspected earlier
        None,
        (4, False),    # the human pasted a Codex review: counted as reviewed by another AI
        (4, False),
        None, None, None,  # written by hand
    ]


def test_line_bands_run_b(project):
    D = project[0]
    got = bands(D, "b")
    assert got[3] == (9, False)  # asked the agent to explain
    assert got[5] == (1, True)   # only the agent's description is left for the rewritten line
    assert got[7] == (4, False)


def test_an_ai_reviewed_pull_request_lifts_lines_below_that_band(project):
    D = project[0]
    D["prs"][7]["ai"] = True
    got = bands(D, "b")
    assert got[5] == (4, True) and got[3] == (9, False)  # a higher band is left alone


def test_evidence_before_a_line_existed_counts_only_when_the_kind_needs_no_code():
    part = {"role": "behaviour", "a": {"told": False, "ev": [
        {"kind": "specified", "t": 50}, {"kind": "observed", "t": 50}]}}
    f = {"cls": [0], "src": ["x = compute()"], "doc": [0], "parts": [part], "w0": [100], "w1": [100], "pr": [0]}
    assert pm.line_band(f, 0, "a", {}) == (3, False)
    part["a"]["ev"] = [{"kind": "observed", "t": 50}]
    assert pm.line_band(f, 0, "a", {}) == (0, False)
    part["a"]["told"] = True
    assert pm.line_band(f, 0, "a", {}) == (1, False)


# --- parts, claims and credits ---

def test_part_bands_and_told(project):
    parts = calc(project[0])["parts"]
    assert [(p["a"]["band"], p["a"]["told"]) for p in parts] == [(0, False), (10, True), (4, True)]
    assert [(p["b"]["band"], p["b"]["told"]) for p in parts] == [(0, False), (9, True), (4, False)]
    assert [p["id"] for p in parts] == ["S1.F1.1", "S1.F1.2", "S1.F1.3"]
    assert [p["area"] for p in parts] == [1, 0, 1]  # the area the judge gave, else the last one, "Not grouped"
    assert [a["name"] for a in project[0]["areas"]] == ["Maths", "Not grouped"]


def test_a_pasted_review_is_credited_to_the_reviewer_not_the_human(project):
    D = project[0]
    ev = calc(D)["parts"][2]["a"]["ev"]
    assert [(e["kind"], e["basis"], e.get("was")) for e in ev] == [("ai_reviewed", "relayed", "failure")]
    assert calc(D)["parts"][2]["b"]["ev"][0].get("was") is None  # the judge already called it an AI review
    turn = next(t for t in D["turns"] if t["n"] == 4)
    assert turn["pasted"] == "text matches a local Codex thread"
    assert [t["pasted"] for t in D["turns"] if t["n"] != 4] == ["", "", ""]


def test_unknown_kinds_and_unknown_items_are_dropped(project):
    ev = calc(project[0])["parts"][1]["a"]["ev"]
    assert [(e["kind"], e["n"], e["t"]) for e in ev] == [("specified", 0, T0 + 100), ("questioned", 2, T0 + 200)]


def test_claims_are_credited_only_by_kinds_that_need_the_work(project):
    (group,) = project[0]["claims"]  # the Codex thread has no group of its own
    c1, c2 = group["items"]
    assert (c1["a"]["band"], c1["b"]["band"]) == (7, 1)  # result seen in run a; reported, no response in run b
    assert c2["a"]["band"] == 1 and c2["a"]["ev"] == []  # "specified" never credits a claim
    assert c1["weight"] == "headline" and c1["at"] == T0 + 310


def test_turns_and_sessions(project):
    D = project[0]
    assert [(t["s"], t["n"], t["a"], t["b"]) for t in D["turns"]] == [
        ("S1", 0, ["S1.F1.2"], []), ("S1", 2, ["S1.F1.2"], ["S1.F1.2"]),
        ("S1", 4, ["S1.F1.3"], ["S1.F1.3"]), ("S1", 6, ["S1.c1"], [])]
    assert [(s["key"], s["product"], s["turns"], s["files"]) for s in D["sessions"]] == [
        ("S1", "Claude Code", 4, 1), ("X1", "Codex", 1, 0)]
    assert D["loose"] == {"files": 0, "lines": 0}


def test_pull_requests_a_codex_thread_looked_at_are_passed_on(project):
    assert project[2]["reviewed"] == {7}


# --- what the judge is shown ---

def test_the_judge_is_told_whether_each_part_existed_at_the_turn(project):
    calls = project[1]
    assert "S1.F1.2 | src/calc.py | not yet written | sums the values | names: total" in calls["aaaaaaaa.turn.0.a"]
    assert "S1.F1.2 | src/calc.py | written before this moment | sums the values" in calls["aaaaaaaa.turn.2.a"]
    assert "S1.F1.1" not in calls["aaaaaaaa.turn.2.a"]  # support parts are not offered
    assert "S1.c1 | not yet stated | the mean is 3.2" in calls["aaaaaaaa.turn.2.a"]
    assert "S1.c1 | stated before this moment | the mean is 3.2" in calls["aaaaaaaa.turn.6.a"]
    assert "the session ends here" in calls["aaaaaaaa.turn.1000000000.a"]
    assert not any(t.startswith("cxabcdef") for t in calls)  # a short review thread gets no judge call


def test_the_parts_judge_sees_numbered_session_lines(project):
    shown = project[1]["aaaaaaaa.parts.F1"]
    assert "File: src/calc.py (9 numbered lines)" in shown
    assert "    6|     return sum(x for x in xs)" in shown


# --- small rules ---

def test_doc_lines_python_and_others():
    src = ['"""One line."""', "x = 1  # trailing", "# whole line", "def f():", '    """Starts', "    middle", '    ends."""', "    return 1"]
    assert pm.doc_lines(src, "a.py") == [1, 0, 1, 0, 1, 1, 1, 0]
    js = ["// note", "let a = 1;", "/* open", "still", "close */", "a++;", "/* one */", "<!-- html -->"]
    assert pm.doc_lines(js, "a.js") == [1, 0, 1, 1, 1, 0, 1, 1]


def test_repo_path_takes_the_longest_tracked_tail():
    tracked = {"src/a/x.py", "tests/x.py", "setup.py"}
    assert pm.repo_path("/home/u/proj/src/a/x.py", tracked) == "src/a/x.py"
    assert pm.repo_path("/elsewhere/setup.py", tracked) == "setup.py"  # a bare name, when only one file has it
    assert pm.repo_path("/elsewhere/x.py", tracked) is None             # two files are named x.py
    assert pm.repo_path("/elsewhere/gone.py", tracked) is None


def test_pasted_reviews_by_style_and_by_length():
    def session(key, product, *turns):
        return {"key": key, "product": product, "ev": [{"k": k, "pos": i, "text": t} for i, (k, t) in enumerate(turns)]}

    filler = "This sentence is ordinary discussion of the work in the human's own words. " * 10
    S = [session("S1", "Claude Code", ("H", "[P1] short"), ("H", filler), ("H", filler + " [P1] fix the guard"),
                 ("A", filler + " [P1] the agent's own text is never a pasted review")),
         session("X1", "Codex", ("H", filler + " [P2] a Codex thread's own turns are skipped"))]
    assert pm.pasted_reviews(S) == {("S1", 2): "review-style text"}


def test_review_style_pattern():
    for text in ("P1 — missing guard", "[P2] wrong sign", "This is not ready to merge", "One issue remains", "I found three issues", "Review findings"):
        assert pm.PASTED.search(text), text
    for text in ("the P1 plan", "we found a bug", "ready when you are"):
        assert not pm.PASTED.search(text), text


def test_codex_patch_becomes_write_and_edit_calls():
    patch = "*** Begin Patch\n*** Add File: new.py\n+a = 1\n+b = 2\n*** Update File: /abs/old.py\n@@\n keep\n-was\n+now\n*** End Patch"
    calls = pm.codex_patch_calls("const patch = " + json.dumps(patch) + ";", "/work")
    assert calls == [{"name": "Write", "input": {"file_path": "/work/new.py", "content": "a = 1\nb = 2"}},
                     {"name": "Edit", "input": {"file_path": "/abs/old.py", "old_string": "keep\nwas", "new_string": "keep\nnow"}}]
    assert pm.codex_patch_calls("no patch here", "/work") == []


def test_names_offered_to_the_judge():
    assert pm.idents(["def a():", "  async def b(x):", "class C:", "LIMIT = 3", "x = 1", "def a():"]) == ["a", "b", "C", "LIMIT"]


def test_bands_table_is_consistent():
    assert len(pm.BANDS) == 11 and sorted(pm.RANK.values()) == list(range(2, 11))
    assert set(pm.RANK) - {"specified", "plan_approved"} == pm.AFTER
    assert pm.BANDS[pm.INSPECTED] == "reviewed the agent's report" and pm.BANDS[pm.RANK["ai_reviewed"]] == "reviewed by another AI"
    assert pm.RANK["ai_reviewed"] == pm.INSPECTED - 1  # an AI review sits just below the human's own inspection
