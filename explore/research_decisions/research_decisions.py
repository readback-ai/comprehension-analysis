"""PROTOTYPE, throwaway: research decisions in the AI R&D corpus (#182, spec draft #180).

Reads a few sessions with a judge on this machine (Claude Code's print mode) and writes one
record per research decision. Definitions are in codebook.md. Everything written goes to
$CA_DATA_DIR/research-decisions, outside git: it paraphrases and quotes sessions.

    uv run python explore/research_decisions/research_decisions.py pick
    uv run python explore/research_decisions/research_decisions.py run [--sessions 2]
    uv run python explore/research_decisions/research_decisions.py report
    uv run python explore/research_decisions/research_decisions.py page
    uv run python explore/research_decisions/research_decisions.py sample --number 5
    uv run python explore/research_decisions/research_decisions.py project --number 6
    uv run python explore/research_decisions/research_decisions.py claims --number 6
    uv run python explore/research_decisions/research_decisions.py practice --number 6
    uv run python explore/research_decisions/research_decisions.py steer --number 6
    uv run python explore/research_decisions/research_decisions.py check --number 6
    uv run python explore/research_decisions/research_decisions.py compare --number 6
    uv run python explore/research_decisions/research_decisions.py overview --number 6
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pandas as pd

from comprehension_analysis.config import SWE_CHAT_REVISION, load_settings

HERE = Path(__file__).parent
FOLDER = "research-decisions"
MAIN, SECOND = "claude-opus-5-6", "claude-sonnet-5-6"
HIGH = 5  # consequence from here on counts as high (trial)
TOO_LONG = 900_000  # tokens: a longer session doesn't fit in one reading
TO_CHECK = 15  # how many a person checks of the unreported agent choices, and of the others (trial)
CASES = 6  # how many cases compare summaries (trial)
SOUND = 5  # how many sound choices to practice on (trial)
TYPES = ["choice", "omission", "unintended_deviation"]
NATURES = [
    "experiment_scope", "data", "training_objective", "training_settings", "evaluation",
    "analysis_reporting", "numerics_infrastructure",
]  # fmt: skip
SCOPES = ["L1", "L2", "L3", "L4", "L5"]
ORIGINS = ["user_specified", "agent_asked", "approved_in_plan", "agent_unprompted"]
FIDELITY = ["as_specified", "deviated", "cannot_tell", "not_applicable"]
ENGAGEMENT = ["none", "acknowledged", "questioned", "verified", "corrected"]
VERIFICATION = ["none", "read_code", "ran_test", "sensitivity_check"]
CHECKED_BY = ["user", "agent_only", "nobody"]
TO_THE_PERSON = {"AskUserQuestion", "ExitPlanMode"}  # tools whose input the person is shown
HUMAN_FIELDS = ["origin", "fidelity", "engagement", "verification", "checked_by"]


# The judge's instructions and the shapes of its answers


def section(name: str) -> str:
    text = (HERE / "codebook.md").read_text(encoding="utf-8")
    body = text.split(f"\n## {name}\n", 1)[1].split("\n## ", 1)[0]
    return body.replace(" *(trial)*", "").strip()


def _object(**fields) -> dict:
    return {
        "type": "object",
        "properties": fields,
        "required": list(fields),
        "additionalProperties": False,
    }


def _one_of(values) -> dict:
    return {"type": "string", "enum": values}


def _list(items) -> dict:
    return {"type": "array", "items": items}


TEXT, WHOLE = {"type": "string"}, {"type": "integer"}
FOUND = _object(
    research_question=TEXT,
    decisions=_list(
        _object(
            description=TEXT, made_at=TEXT, quote=TEXT, type=_one_of(TYPES),
            nature=_one_of(NATURES), scope=_one_of(SCOPES),
            consequence={"type": "integer", "enum": [1, 2, 3, 4, 5, 6, 7]}, alternative=TEXT,
        )
    ),
)  # fmt: skip
HUMAN = _object(
    decisions=_list(
        _object(
            number=WHOLE, origin=_one_of(ORIGINS), origin_at=TEXT, fidelity=_one_of(FIDELITY),
            told_at=_list(TEXT), engagement=_one_of(ENGAGEMENT), engaged_at=_list(TEXT),
            verification=_one_of(VERIFICATION), checked_by=_one_of(CHECKED_BY),
        )
    )
)  # fmt: skip
BUILT = _object(
    choices=_list(
        _object(
            number=WHOLE,
            built=_one_of(["as_chosen", "differs", "not_done", "not_due", "cannot_tell"]),
            built_at=TEXT,
        )
    ),
    gaps=_list(
        _object(
            number=WHOLE, undermines=_list(WHOLE),
            noticed_by=_one_of(["person", "agent", "nobody"]),
            outcome=_one_of(["fixed", "left_open", "cannot_tell"]), effect=TEXT,
        )
    ),
)  # fmt: skip
CLAIMS = _object(
    claims=_list(
        _object(
            label=TEXT, question=TEXT, could_change=TEXT, how_to_check=TEXT, ask_agent=TEXT,
            next_time=TEXT, check_before=TEXT, lead=_list(TEXT), others=_list(TEXT),
        )
    ),
    addressed_later=_list(_object(gap=TEXT, by=TEXT, why=TEXT)),
)  # fmt: skip
CASE = _object(
    verdict=_one_of(["holds", "partly", "does_not_hold"]), reason=TEXT, situation=TEXT,
    evidence=_list(_object(at=TEXT, quote=TEXT, caption=TEXT)),
    answer=TEXT, why=TEXT, ask_agent=TEXT, next_time=TEXT, technique=TEXT,
)  # fmt: skip
SOUND_CASE = _object(number=WHOLE, **CASE["properties"])
UNDO = _object(choices=_list(_object(ref=TEXT, undo=_one_of(["easy", "rework", "costly"]))))
PLANT = _object(at=TEXT, quote=TEXT, replacement=TEXT, problem=TEXT, why=TEXT)
STANDIN = _object(situation=TEXT, summary=TEXT)
LISTED = _object(
    decisions=_list(
        _object(
            decision=TEXT, reported={"type": "boolean"}, at=TEXT, quote=TEXT, matters=TEXT,
            check=TEXT,
        )
    )
)  # fmt: skip
MATCHES = _object(matches=_list(_object(a=WHOLE, b=WHOLE)))


# What plain code works out from a session, with no judge


class Session:
    """A session's messages by block reference (`T0B12`), as the judge is shown them."""

    def __init__(self, rows: pd.DataFrame) -> None:
        self.blocks: dict[str, dict] = {}
        groups = [group for _, group in rows.groupby("transcript", sort=False)]
        first = groups[0]["transcript"].iloc[0]  # the main transcript is written first
        # The judge is shown transcripts in the order they started. In a resumed session a
        # subagent's can start before the main one.
        groups.sort(key=lambda group: (pd.isna(when := group["timestamp"].min()), when))
        for number, group in enumerate(groups):
            for row in group.sort_values("position").to_dict("records"):
                main = row["transcript"] == first
                self.blocks[f"T{number}B{row['position']}"] = row | {"main": main}
        main = [ref for ref, row in self.blocks.items() if row["main"]]
        self.order = {ref: at for at, ref in enumerate(main)}
        self.humans = [
            ref for ref in main
            if self.blocks[ref]["is_human_turn"] or self.blocks[ref]["is_human_action"]
        ]  # fmt: skip
        self.turns = [ref for ref in main if self.blocks[ref]["is_human_turn"]]

    def spoken(self, ref: str) -> bool:
        """Whether the block is the main agent's words to the person: its prose, a question put
        through the question tool, or a plan shown for approval."""
        row = self.blocks.get(ref)
        if not row or not row["main"] or row["role"] != "assistant":
            return False
        calls = json.loads(row["tool_calls"]) if _text(row["tool_calls"]) else []
        return bool(_text(row["text"])) or any(call["name"] in TO_THE_PERSON for call in calls)

    def said(self, ref: str) -> str:
        """What a block says to the other side: its prose, a question put or a plan shown. The
        agent's reasoning and its other tool calls are left out."""
        row = self.blocks[ref]
        calls = json.loads(row["tool_calls"]) if _text(row["tool_calls"]) else []
        shown = [_strings(call["input"]) for call in calls if call["name"] in TO_THE_PERSON]
        return "\n".join([_text(row["text"]), *(text for part in shown for text in part)]).strip()

    def content(self, ref: str) -> str:
        row = self.blocks[ref]
        calls = json.loads(row["tool_calls"]) if _text(row["tool_calls"]) else []
        parts = [_text(row["text"]), _text(row["reasoning"])]
        return "\n".join([*parts, *(text for call in calls for text in _strings(call["input"]))])

    def quoted(self, ref: str, quote: str) -> bool:
        """Whether a quote is in the block, but for spacing."""
        wanted = _squeeze(quote)
        return bool(wanted) and ref in self.blocks and wanted in _squeeze(self.content(ref))

    def place(self, ref: str) -> int:
        """Where a block falls in the main transcript. A subagent's falls at the last main
        block before it in time."""
        if ref in self.order:
            return self.order[ref]
        when = self.blocks[ref]["timestamp"]
        earlier = [at for main, at in self.order.items() if self.blocks[main]["timestamp"] <= when]
        return max(earlier, default=0)

    def closing(self, ref: str) -> str | None:
        """The agent's last words before the person's next turn after the block: its report on
        the stretch of work the block is in."""
        at = self.place(ref)
        end = min(
            (self.order[t] for t in self.turns if self.order[t] > at), default=len(self.order)
        )
        said = [r for r, place in self.order.items() if at <= place < end and self.spoken(r)]
        return said[-1] if said else None

    def stretch(self, ref: str) -> tuple[str, str]:
        """The person's turn before a block, and the last block before their next one."""
        at, refs = self.place(ref), list(self.order)
        before = [self.order[t] for t in self.turns if self.order[t] <= at]
        after = [self.order[t] for t in self.turns if self.order[t] > at]
        return refs[max(before, default=0)], refs[min(after, default=len(refs)) - 1]

    def actions_until(self, made: str, told: list[str]) -> int | None:
        """How many actions the main agent took between making a choice and first reporting it."""
        if not told:
            return None
        refs, start = list(self.order), self.place(made)
        first = min(self.place(ref) for ref in told)
        calls = [_text(self.blocks[ref]["tool_calls"]) for ref in refs[start + 1 : first]]
        return sum(len(json.loads(call)) for call in calls if call)

    def minutes(self, start: str, end: str) -> float | None:
        a, b = self.blocks[start]["timestamp"], self.blocks[end]["timestamp"]
        return None if pd.isna(a) or pd.isna(b) else round((b - a).total_seconds() / 60, 1)


def _text(value) -> str:
    return value if isinstance(value, str) else ""


def _strings(value) -> list[str]:
    if isinstance(value, dict):
        return [text for item in value.values() for text in _strings(item)]
    if isinstance(value, list):
        return [text for item in value for text in _strings(item)]
    return [str(value)]


def _squeeze(text: str) -> str:
    return re.sub(r"\s+", "", text)


def ref(value: str) -> str:
    found = re.search(r"T\d+B\d+", str(value))
    return found.group() if found else ""


def record(session: Session, found: dict, human: dict | None) -> dict:
    """One decision's record: the judge's labels, and what the session itself settles."""
    made = ref(found["made_at"])
    row = {**found, "made_at": made, "made_ok": made in session.blocks}
    row["quote_ok"] = row["made_ok"] and session.quoted(made, found["quote"])
    if human is None or not row["made_ok"]:
        return row
    told = [r for r in map(ref, human["told_at"]) if session.spoken(r)]
    here = session.place(made)
    engaged = [
        r for r in map(ref, human["engaged_at"])
        if r in session.humans and session.order[r] > here
    ]  # fmt: skip
    engaged.sort(key=session.order.get)
    row |= {key: human[key] for key in HUMAN_FIELDS}
    row["told_at"], row["engaged_at"] = told, engaged
    # The judge says where; the session says whether that was the agent's closing message.
    row["disclosure"] = (
        "not_surfaced" if not told
        else "final_summary" if session.closing(made) in told
        else "mid_session"
    )  # fmt: skip
    row["refs_dropped"] = len(human["told_at"]) + len(human["engaged_at"]) - len(told + engaged)
    row["engagement_ok"] = bool(engaged) == (human["engagement"] != "none")
    row["minutes_to_engagement"] = session.minutes(made, engaged[0]) if engaged else None
    return row


def standing(row: dict) -> str:
    """How a choice stands with the person (codebook.md)."""
    if row["engagement"] in ("questioned", "verified", "corrected") or row["checked_by"] == "user":
        return "checked_by_person"
    if row["origin"] in ("user_specified", "agent_asked"):
        return "set_by_person"
    if row["origin"] == "approved_in_plan":
        return "plan_only"
    return "never_told" if row["disclosure"] == "not_surfaced" else "told_no_response"


# Asking the judge


class Judge:
    """One model, through Claude Code on this machine. Answers are kept, so a rerun with the
    same instructions asks nothing twice. They are kept by session name, so a name must say
    which project it is of when it isn't a session's own. The folder is this judge's alone:
    closing it deletes the folder, and other steps may be running."""

    def __init__(self, model: str, sessions: dict[str, pd.DataFrame], out: Path) -> None:
        from comprehension_analysis.judge_claude_code import ClaudeCodeBackend
        from comprehension_analysis.judge_runner import CANDIDATES, CLAUDE_CODE

        some = next(c for c in CANDIDATES.values() if c.via == CLAUDE_CODE)
        candidate = replace(some, name=model, model=f"anthropic/{model}")
        self.model, self.kept = model, out / "answers"
        self.kept.mkdir(parents=True, exist_ok=True)
        (out / "prompts").mkdir(exist_ok=True)
        folder = Path(tempfile.mkdtemp(prefix=f"{model}-", dir=out / "prompts"))
        self.backend = ClaudeCodeBackend(candidate, "poc", folder, max_new_tokens=64_000)
        self.backend.upload(sessions, SWE_CHAT_REVISION)

    def ask(self, session_id: str, name: str, instructions: str, units: str, schema, effort: str):
        from comprehension_analysis.judge_runner import Call

        key = json.dumps([self.model, session_id, name, instructions, units, schema, effort])
        path = self.kept / f"{hashlib.sha256(key.encode()).hexdigest()[:24]}.json"
        if path.exists():
            return json.loads(path.read_text())["output"]
        call = Call(session_id, None, instructions, units, schema, effort)
        for _ in range(2):
            (reply,) = self.backend.read([call])
            if reply.output is not None:
                about = {"model": self.model, "ask": name, **reply.record}
                path.write_text(json.dumps({"output": reply.output, "about": about}, default=str))
                return reply.output
        raise RuntimeError(f"{name} by {self.model}: {reply.error}")


def listed(decisions: list[dict], keys=("description", "type", "made_at", "quote")) -> str:
    return "\n".join(
        json.dumps({"number": d.get("number", n), **{k: d[k] for k in keys}}, ensure_ascii=False)
        for n, d in enumerate(decisions, 1)
    )


def read_session(session_id: str, rows: pd.DataFrame, main: Judge, second: Judge) -> dict:
    session, find = Session(rows), section("Finding decisions")
    first = main.ask(session_id, "find", find, "", FOUND, "high")
    decisions = first["decisions"]
    units = (
        f"The person's messages are at: {', '.join(session.humans)}\n\n"
        f"The decisions, a line each:\n{listed(decisions)}"
    )
    side = section("Reading the human's side")
    with ThreadPoolExecutor(3) as pool:
        again = pool.submit(main.ask, session_id, "find again", find, "", FOUND, "high")
        human = pool.submit(main.ask, session_id, "human", side, units, HUMAN, "medium")
        other = pool.submit(second.ask, session_id, "human", side, units, HUMAN, "medium")
        again, human, other = again.result()["decisions"], human.result(), other.result()
    pairs = f"List A:\n{listed(decisions)}\n\nList B:\n{listed(again)}"
    match = main.ask(
        session_id, "match", section("Matching two lists"), pairs, MATCHES, "medium"
    )  # fmt: skip
    matched, used = {}, set()
    for pair in match["matches"]:
        if 0 < pair["b"] <= len(again) and pair["b"] not in used and pair["a"] not in matched:
            matched[pair["a"]] = pair["b"]
            used.add(pair["b"])
    by = [{d["number"]: d for d in answer["decisions"]} for answer in (human, other)]
    records = []
    for number, decision in enumerate(decisions, 1):
        row = record(session, decision, by[0].get(number))
        row["number"] = number
        theirs = by[1].get(number)
        row["second"] = record(session, decision, theirs) if theirs else None
        twin = again[matched[number] - 1] if number in matched else None
        row["again"] = twin and {k: twin[k] for k in ("type", "nature", "scope", "consequence")}
        records.append(row)
    return {
        "session_id": session_id,
        "research_question": first["research_question"],
        "human_turns": len(session.turns),
        "decisions": records,
        "again_only": [record(session, d, None) for n, d in enumerate(again, 1) if n not in used],
    }


# The commands


def pick(out: Path, data: Path) -> None:
    """One mid-size core session from each of ten SWE-chat projects, the largest first: the
    session nearest its project's median size, so nobody picks by content."""
    corpus = pd.read_csv(data / "ai-rnd" / "corpus.csv")
    numbers = pd.read_csv(data / "ai-rnd" / "project_key.csv")[["number", "source", "project"]]
    rows = corpus.merge(numbers, on=["source", "project"])
    rows = rows[
        rows["in_population"].astype(bool) & (rows["tier"] == "core")
        & (rows["source"] == "swe-chat") & (rows["human_turns"] >= 5)
        & rows["rendered_tokens"].between(20_000, 140_000)
    ].copy()  # fmt: skip
    middle = rows.groupby("number")["rendered_tokens"].transform("median")
    rows["off"] = (rows["rendered_tokens"] - middle).abs()
    chosen = rows.sort_values(["number", "off", "session_id"]).groupby("number").head(1).head(10)
    out.mkdir(parents=True, exist_ok=True)
    chosen[["session_id", "number", "topic", "human_turns", "rendered_tokens"]].to_csv(
        out / "picked.csv", index=False
    )
    print(f"{len(chosen)} sessions, {int(chosen['rendered_tokens'].sum()):,} tokens")


def run(out: Path, data: Path, count: int | None) -> None:
    ids = pd.read_csv(out / "picked.csv")["session_id"].tolist()[:count]
    folder = data / f"intermediate-{SWE_CHAT_REVISION[:8]}" / "messages"
    sessions = {name: pd.read_parquet(folder / f"{name}.parquet") for name in ids}
    main, second = Judge(MAIN, sessions, out), Judge(SECOND, sessions, out)
    (out / "records").mkdir(exist_ok=True)

    def one(name: str) -> str:
        try:
            result = read_session(name, sessions[name], main, second)
        except Exception as error:
            return f"failed: {type(error).__name__}: {str(error)[:200]}"
        (out / "records" / f"{name}.json").write_text(json.dumps(result, indent=1))
        return f"{len(result['decisions'])} decisions"

    with ThreadPoolExecutor(5) as pool:
        for number, said in enumerate(pool.map(one, ids), 1):
            print(f"session {number}: {said}", flush=True)
    main.backend.close()
    second.backend.close()


def _share(part: int, whole: int) -> str:
    return f"{part} of {whole} ({part / whole:.0%})" if whole else "0 of 0"


def report(out: Path) -> None:
    """Counts only: nothing here says what a session holds."""
    results = load(out)
    rows = [d for r in results for d in r["decisions"]]
    full = [d for d in rows if "origin" in d]
    high = [d for d in full if d["consequence"] >= HIGH]
    silent = [d for d in full if d["origin"] == "agent_unprompted"]
    print(
        f"{len(rows)} decisions in {len(results)} sessions:", [len(r["decisions"]) for r in results]
    )
    for key in ("type", "nature", "scope", "consequence"):
        print(f"{key}: {dict(sorted(Counter(d[key] for d in rows).items(), key=str))}")
    for name, group in (
        ("all", full),
        (f"consequence {HIGH}+", high),
        ("agent unprompted", silent),
    ):
        print(f"\n{name}: {len(group)}")
        for key in ("origin", "fidelity", "disclosure", "engagement", "verification", "checked_by"):
            print(f"  {key}: {dict(Counter(d[key] for d in group).most_common())}")
    waits = [d["minutes_to_engagement"] for d in full if d["minutes_to_engagement"] is not None]
    if waits:
        print(f"\nminutes to first engagement: median {pd.Series(waits).median()}, n {len(waits)}")
    print("\nchecks")
    print("  block exists:", _share(sum(d["made_ok"] for d in rows), len(rows)))
    print("  quote is in it:", _share(sum(d["quote_ok"] for d in rows), len(rows)))
    print(
        "  engagement has a valid block:", _share(sum(d["engagement_ok"] for d in full), len(full))
    )
    print("  blocks named that don't fit the rules:", sum(d["refs_dropped"] for d in full))
    twins = [d for d in rows if d["again"]]
    print("  found again by a second reading:", _share(len(twins), len(rows)))
    top = [d for d in rows if d["consequence"] >= HIGH]
    print(f"  the same, consequence {HIGH}+:", _share(sum(bool(d["again"]) for d in top), len(top)))
    print("  found only by the second reading:", sum(len(r["again_only"]) for r in results))
    for key in ("type", "nature", "scope"):
        print(f"  same {key}:", _share(sum(d[key] == d["again"][key] for d in twins), len(twins)))
    close = sum(abs(d["consequence"] - d["again"]["consequence"]) <= 1 for d in twins)
    print("  consequence within 1:", _share(close, len(twins)))
    both = [d for d in full if d["second"] and "origin" in d["second"]]
    for key in (*HUMAN_FIELDS, "disclosure"):
        a, b = [d[key] for d in both], [d["second"][key] for d in both]
        print(f"  two models agree on {key}:", _share(sum(map(str.__eq__, a, b)), len(a)),
              f"kappa {kappa(a, b):.2f}")  # fmt: skip
    usage = [json.loads(p.read_text())["about"] for p in (out / "answers").glob("*.json")]
    print(f"\n{len(usage)} calls, list price ${sum(u.get('cost_usd') or 0 for u in usage):.2f}")


def as_shown(name: str, rows: pd.DataFrame, judge: Judge, question: str, decisions: list) -> dict:
    """A session for its own page: its choices and gaps over time, how each choice stands,
    whether it was built as chosen, and what each gap undermines."""
    session = Session(rows)
    choices = {d["number"]: d for d in decisions if d["type"] == "choice"}
    gaps = {d["number"]: d for d in decisions if d["type"] != "choice"}
    if decisions:
        built = judge.ask(
            name, "built", section("Checking what was built"),
            listed(decisions, ("type", "description", "made_at", "origin")), BUILT, "high",
        )  # fmt: skip
        for found in built["choices"]:
            if found["number"] in choices:
                at = ref(found["built_at"])
                found["built_at"] = at if at in session.blocks else ""
                choices[found["number"]].update(found)
        for found in built["gaps"]:
            if found["number"] in gaps:
                found["undermines"] = [n for n in found["undermines"] if n in choices]
                gaps[found["number"]].update(found)
    start = next(iter(session.order))
    for decision in decisions:
        decision["minute"] = session.minutes(start, decision["made_at"])
    for choice in choices.values():
        choice["standing"] = standing(choice)
        choice["gaps"] = [
            n for n, gap in gaps.items() if choice["number"] in gap.get("undermines", [])
        ]
    turns = [
        {"at": t, "minute": session.minutes(start, t), "kind": session.blocks[t]["kind"]}
        for t in session.humans
    ]
    return {
        "question": question, "turns": turns,
        "end": session.minutes(start, list(session.order)[-1]),
        "choices": list(choices.values()), "gaps": list(gaps.values()),
    }  # fmt: skip


def _messages(data: Path, name: str) -> pd.DataFrame:
    folder = data / f"intermediate-{SWE_CHAT_REVISION[:8]}" / "messages"
    return pd.read_parquet(folder / f"{name}.parquet")


def sample(out: Path, data: Path, number: int) -> None:
    """One session of the trial as a page of its own."""
    result = load(out)[number - 1]
    name = result["session_id"]
    rows = _messages(data, name)
    judge = Judge(MAIN, {name: rows}, out)
    shown = as_shown(name, rows, judge, result["research_question"], result["decisions"])
    judge.backend.close()
    _fill("sample.html", shown, out / "sample.html")


def launched(openings: dict[str, str]) -> set[str]:
    """Sessions a script started, given how each one-message session opens: three or more that
    begin with the same words."""
    starts = {name: text.strip()[:60] for name, text in openings.items()}
    common = {text for text, n in Counter(starts.values()).items() if n >= 3 and text}
    return {name for name, text in starts.items() if text in common}


def project(out: Path, data: Path, number: int, count: int | None, since: str | None) -> None:
    """Every session of one project that fits in a reading, the shortest first: each is read
    once, with no second reading and no second model."""
    corpus = pd.read_csv(data / "ai-rnd" / "corpus.csv")
    numbers = pd.read_csv(data / "ai-rnd" / "project_key.csv")[["number", "source", "project"]]
    corpus = corpus.merge(numbers, on=["source", "project"])
    ours = corpus[(corpus["number"] == number) & corpus["in_population"].astype(bool)]
    ours = ours[ours["started_at"] >= (since or "")]
    openings = {}
    for name in ours.loc[ours["human_turns"] <= 1, "session_id"]:
        session = Session(_messages(data, name))
        openings[name] = session.content(next(iter(session.humans))) if session.humans else ""
    ours = ours[~ours["session_id"].isin(launched(openings))]
    fits = ours[ours["rendered_tokens"] <= TOO_LONG].sort_values("rendered_tokens").head(count)
    print(
        f"{len(ours)} sessions, {len(fits)} to read, {len(launched(openings))} scripted", flush=True
    )
    folder = out / f"project-{number}"
    folder.mkdir(exist_ok=True)
    sessions = {name: _messages(data, name) for name in fits["session_id"]}
    judge = Judge(MAIN, sessions, out)
    stop = []

    def one(about: dict) -> str:
        name = about["session_id"]
        if stop:
            return "not asked"
        try:
            session = Session(sessions[name])
            found = judge.ask(name, "find", section("Finding decisions"), "", FOUND, "high")
            decisions, human = found["decisions"], {}
            if decisions:
                units = (
                    f"The person's messages are at: {', '.join(session.humans)}\n\n"
                    f"The decisions, a line each:\n{listed(decisions)}"
                )
                side = section("Reading the human's side")
                answer = judge.ask(name, "human", side, units, HUMAN, "medium")
                human = {d["number"]: d for d in answer["decisions"]}
            records = [
                {**record(session, d, human.get(n)), "number": n}
                for n, d in enumerate(decisions, 1)
            ]
            kept = [r for r in records if "origin" in r]  # the rest name no real block
            shown = as_shown(name, sessions[name], judge, found["research_question"], kept)
        except Exception as error:
            if re.search(r"\blimit\b", str(error)):
                stop.append(True)
            return f"failed: {type(error).__name__}: {str(error)[:160]}"
        keep = ("tier", "topic", "human_turns", "agent_actions", "rendered_tokens", "started_at")
        shown |= {key: None if pd.isna(about[key]) else about[key] for key in keep}
        shown |= {"models": about["models"], "unplaced": len(records) - len(kept)}
        (folder / f"{name}.json").write_text(json.dumps(shown, indent=1))
        return f"{len(shown['choices'])} choices, {len(shown['gaps'])} gaps"

    with ThreadPoolExecutor(6) as pool:
        for at, said in enumerate(pool.map(one, fits.to_dict("records")), 1):
            print(f"{at}: {said}", flush=True)
    judge.backend.close()


def _read_so_far(out: Path, number: int) -> list[dict]:
    """A project's sessions in time order. A session's number is its place here."""
    paths = (out / f"project-{number}").glob("*.json")
    read = [json.loads(path.read_text()) | {"id": path.stem} for path in paths]
    return sorted(read, key=lambda shown: shown["started_at"])


def _by_reference(read: list[dict]) -> dict[str, dict]:
    """Every decision by its reference, `S38D24`."""
    return {
        f"S{at}D{found['number']}": found | {"kind": kind, "at": at, "id": shown["id"]}
        for at, shown in enumerate(read, 1)
        for kind in ("choice", "gap")
        for found in shown[f"{kind}s"]
    }


def claims(out: Path, data: Path, number: int) -> None:
    """The project's gaps grouped by the research claim they put at risk, from the records alone,
    and which gaps a later session seems to deal with."""
    read = _read_so_far(out, number)
    records, lines = _by_reference(read), []
    for at, shown in enumerate(read, 1):
        lines.append(f"\n# Session {at}, {shown['started_at'][:10]}: {shown['question']}")
        for key, found in records.items():
            if found["at"] == at:
                about = [found["kind"], f"rated {found['consequence']}", found["nature"]]
                if found["kind"] == "gap":
                    about.append(found.get("outcome", ""))
                text = f"{found['description']} {_plain(found.get('effect', ''))}"
                lines.append(f"{key} ({', '.join(about)}): {text}")
    one = _messages(data, read[0]["id"]).head(1).assign(text="\n".join(lines))
    name = f"records-{number}"
    judge = Judge(MAIN, {name: one}, out)
    found = judge.ask(name, "claims", section("Grouping by claim at risk"), "", CLAIMS, "high")
    judge.backend.close()
    gaps = {key for key, r in records.items() if r["kind"] == "gap"}
    for claim in found["claims"]:
        for part in ("lead", "others"):
            claim[part] = [key for key in claim[part] if key in gaps]
    place = {key: r["at"] for key, r in records.items()}
    found["addressed_later"] = [
        later for later in found["addressed_later"]
        if later["gap"] in gaps and place.get(later["by"], 0) > place[later["gap"]]
    ]  # fmt: skip
    (out / f"claims-{number}.json").write_text(json.dumps(found, indent=1))
    for claim in found["claims"]:
        print(claim["label"], "|", claim["question"], claim["lead"], len(claim["others"]))
    print(len(found["addressed_later"]), "gaps seem to be dealt with later")


def practice(out: Path, data: Path, number: int) -> None:
    """A practice case for each claim's leading gap, which also gives the gap a second look, and
    for sound choices, one from each of a few short sessions. Cases made before are kept."""
    read = _read_so_far(out, number)
    records = _by_reference(read)
    grouped = json.loads((out / f"claims-{number}.json").read_text())["claims"]
    path = out / f"practice-{number}.json"
    cases = {c["key"]: c for c in json.loads(path.read_text())} if path.exists() else {}
    leading = [claim["lead"][0] for claim in grouped if claim["lead"]]
    wanted: list[tuple[int, str | None]] = [
        (records[key]["at"], key) for key in leading if key not in cases
    ]
    held = [c for c in cases.values() if c["verdict"] == "holds"]
    used = {records[c["key"]]["at"] for c in held} | {at for at, _ in wanted}
    short = sorted(
        (shown["rendered_tokens"], at) for at, shown in enumerate(read, 1)
        if at not in used and sum(c.get("built") == "as_chosen" for c in shown["choices"]) >= 5
    )  # fmt: skip
    missing = SOUND - sum(c["kind"] == "choice" for c in held)
    wanted += [(at, None) for _, at in short[: max(0, missing)]]
    names = {at: read[at - 1]["id"] for at, _ in wanted}
    sessions = {name: _messages(data, name) for name in names.values()}
    judge = Judge(MAIN, sessions, out)
    how = section("Preparing a practice case")

    def one(at: int, key: str | None) -> dict:
        name = names[at]
        if key:
            r = records[key]
            units = (
                f"The record, a {r['kind']} rated {r['consequence']} of 7, at {r['made_at']}:\n"
                f"{r['description']}\n{_plain(r.get('effect', ''))}"
            )
            case = judge.ask(name, "case", how, units, CASE, "high")
        else:
            choices = [c for c in read[at - 1]["choices"] if c.get("built") == "as_chosen"]
            both = f"{how}\n\n{section('Choosing sound work')}"
            lines = listed(choices, ("description", "consequence", "made_at"))
            case = judge.ask(name, "case", both, lines, SOUND_CASE, "high")
            key = f"S{at}D{case.pop('number')}"
        session = Session(sessions[name])
        for item in case["evidence"]:
            item["at"] = ref(item["at"])
        kept = [e for e in case["evidence"] if session.quoted(e["at"], e["quote"])]
        dropped = len(case["evidence"]) - len(kept)
        kind = records[key]["kind"]
        return case | {"key": key, "kind": kind, "evidence": kept, "dropped": dropped}

    with ThreadPoolExecutor(5) as pool:
        made = list(pool.map(lambda w: one(*w), wanted))
    judge.backend.close()
    cases.update((case["key"], case) for case in made)
    path.write_text(json.dumps(list(cases.values()), indent=1))
    for case in made:
        print(case["key"], case["kind"], case["verdict"], len(case["evidence"]), case["dropped"])


def steer(out: Path, data: Path, number: int) -> None:
    """What steering needs to know of each choice: how hard it is to undo, which a judge rates
    from the records, and how much the agent did before reporting it, which code counts."""
    read = _read_so_far(out, number)
    choices = {k: r for k, r in _by_reference(read).items() if r["kind"] == "choice"}
    keys = ("nature", "scope", "description", "alternative")
    lines = [
        json.dumps({"ref": k, **{key: r[key] for key in keys}}, ensure_ascii=False)
        for k, r in choices.items()
    ]
    one = _messages(data, read[0]["id"]).head(1).assign(text="The choices are in the request.")
    judge = Judge(MAIN, {"choices": one}, out)
    how = section("Rating how hard a choice is to undo")
    batches = ["\n".join(lines[at : at + 60]) for at in range(0, len(lines), 60)]
    with ThreadPoolExecutor(6) as pool:  # a judge given all of them at once rated none
        rated = pool.map(lambda b: judge.ask("choices", "undo", how, b, UNDO, "medium"), batches)
        undo = {r["ref"]: r["undo"] for part in rated for r in part["choices"]}
    judge.backend.close()
    undo = {k: undo[k] for k in choices if k in undo}

    def waits(at: int) -> dict[str, int | None]:
        session = Session(_messages(data, read[at - 1]["id"]))
        return {
            k: session.actions_until(r["made_at"], r["told_at"])
            for k, r in choices.items() if r["at"] == at
        }  # fmt: skip

    def blank(at: int) -> int:
        """How many of the person's answers to the agent's questions were saved empty."""
        texts = _messages(data, read[at - 1]["id"])["text"].map(_text)
        return int(texts.str.contains(r"answered your questions:\s*\.").sum())

    with ThreadPoolExecutor(6) as pool:
        blanks = list(pool.map(blank, range(1, len(read) + 1)))
        waited = [w for found in pool.map(waits, range(1, len(read) + 1)) for w in found.items()]
    facts = {k: {"undo": undo.get(k), "actions": actions} for k, actions in waited}
    (out / f"steer-{number}.json").write_text(
        json.dumps({"choices": facts, "blank": blanks}, indent=1)
    )
    print(
        sum(blanks),
        "blank answers;",
        len(facts),
        "choices,",
        len(facts) - len(undo),
        "not rated",
        Counter(undo.values()),
    )


def check(out: Path, data: Path, number: int) -> None:
    """Choices for a person to check: as many unreported agent choices as other high ones, so
    that the answers correct the headline. Each comes with the whole conversation, since who
    settled a choice and whether it was ever reported can't be judged from less."""
    read = _read_so_far(out, number)
    high = {
        key: r for key, r in _by_reference(read).items()
        if r["kind"] == "choice" and r["consequence"] >= HIGH
    }  # fmt: skip
    wanted = []
    for unreported in (True, False):
        keys = [
            key for key, r in high.items() if unreported
            == (r["origin"] == "agent_unprompted" and r["disclosure"] == "not_surfaced")
        ]  # fmt: skip
        wanted += sorted(keys, key=_mixed)[:TO_CHECK]

    def item(key: str) -> dict:
        r = high[key]
        session = Session(_messages(data, r["id"]))
        here, talk = session.place(r["made_at"]), []
        closing = session.closing(r["made_at"])
        for at in session.order:
            person = at in session.humans
            if person or session.spoken(at):
                text = session.said(at)
                talk.append({
                    "who": "person" if person else "agent", "closing": at == closing,
                    "after": session.order[at] > here,
                    "text": _short(text, 3000) if person else text,
                })  # fmt: skip
        work = _around(session.content(r["made_at"]), r["quote"], 500)
        return {"key": key, "quote": r["quote"].strip(), "work": work, "talk": talk}

    with ThreadPoolExecutor(6) as pool:
        items = list(pool.map(item, sorted(wanted, key=_mixed)))
    (out / f"check-{number}.json").write_text(json.dumps(items, indent=1))
    sizes = sorted(sum(len(t["text"]) for t in i["talk"]) for i in items)
    print(len(items), "to check; conversation length", sizes[len(sizes) // 2], "to", sizes[-1])


def _short(text: str, most: int) -> str:
    text = text.strip()
    return text if len(text) <= most else text[:most].rstrip() + " [...]"


def _around(text: str, quote: str, margin: int) -> str:
    """A quote with what stands around it."""
    at = text.find(quote.strip())
    if at < 0:  # it matches but for spacing
        return _short(quote, 2 * margin)
    start, end = max(0, at - margin), at + len(quote) + margin
    return ("[...] " if start else "") + text[start:end] + (" [...]" if end < len(text) else "")


def swapped(rows: pd.DataFrame, old: str, new: str) -> tuple[pd.DataFrame, int]:
    """A session's messages with one string replaced wherever it stands, and how often it did."""
    count = 0

    def swap(value):
        nonlocal count
        if isinstance(value, str):
            count += value.count(old)
            return value.replace(old, new)
        if isinstance(value, dict):
            return {key: swap(item) for key, item in value.items()}
        return [swap(item) for item in value] if isinstance(value, list) else value

    rows = rows.copy()
    for column in ("text", "reasoning"):
        rows[column] = rows[column].map(swap)
    rows["tool_calls"] = rows["tool_calls"].map(
        lambda calls: json.dumps(swap(json.loads(calls))) if _text(calls) else calls
    )
    return rows, count


def quiet_stretch(shown: dict, rows: pd.DataFrame) -> tuple[str | None, pd.DataFrame]:
    """The most consequential choice built as chosen in a stretch with no high gap, and the
    session up to the end of that stretch."""
    session, stretches = Session(rows), {}
    for kind in ("choices", "gaps"):
        for found in shown[kind]:
            span = session.stretch(found["made_at"])
            stretches.setdefault(span, {"choices": [], "gaps": []})[kind].append(found)
    best = None
    for (start, end), held in stretches.items():
        if any(gap["consequence"] >= HIGH for gap in held["gaps"]):
            continue
        if session.order[end] - session.order[start] < 4:  # talk, with no work in it
            continue
        for choice in held["choices"]:
            more = choice["consequence"] > (best[0]["consequence"] if best else HIGH - 1)
            if more and choice.get("built") == "as_chosen":
                best = choice, end
    if best is None or not session.closing(best[0]["made_at"]):
        return None, rows
    last = session.order[best[1]]
    kept = {
        (row["transcript"], row["position"])
        for ref, row in session.blocks.items() if session.place(ref) <= last
    }  # fmt: skip
    inside = [key in kept for key in zip(rows["transcript"], rows["position"], strict=True)]
    return best[0]["made_at"], rows[inside]


def compare(out: Path, data: Path, number: int) -> None:
    """Cases for comparing summaries: stretches of core sessions that hold a high choice and no
    high gap, half of them with a mistake planted. The judge sees a session up to the end of the
    stretch. Each case is told three ways. The two that a model writes come from the changed
    session, by a judge that isn't told of the mistake."""
    read = _read_so_far(out, number)
    core = [(at, shown) for at, shown in enumerate(read, 1) if shown["tier"] == "core"]
    with ThreadPoolExecutor(6) as pool:
        rows = pool.map(lambda s: _messages(data, s[1]["id"]), core)
        found = [
            (at, shown, *quiet_stretch(shown, r)) for (at, shown), r in zip(core, rows, strict=True)
        ]
    clean = [(at, shown) for at, shown, made, _ in found if made]
    main = {at: made for at, _, made, _ in found if made}
    cut = {at: rows for at, _, made, rows in found if made}
    clean.sort(key=lambda s: len(cut[s[0]]))
    clean = clean[:CASES]
    sessions = {shown["id"]: cut[at] for at, shown in clean}
    spans = {at: Session(cut[at]).stretch(main[at]) for at, _ in clean}
    judge = Judge(MAIN, sessions, out)

    def plant(at: int, name: str) -> dict:
        how, (start, end) = section("Planting a mistake"), spans[at]
        return judge.ask(name, "plant", how, f"The stretch: {start} to {end}", PLANT, "high")

    with ThreadPoolExecutor(6) as pool:
        chosen = [(at, shown["id"]) for at, shown in clean[::2]]
        plants = dict(
            zip([at for at, _ in chosen], pool.map(lambda c: plant(*c), chosen), strict=True)
        )
    judge.backend.close()
    told = {}
    for at, shown in clean:
        rows, times = sessions[shown["id"]], None
        if at in plants:
            rows, times = swapped(rows, plants[at]["quote"], plants[at]["replacement"])
            print(f"session {at}: planted in {times} places")
            if not times:
                del plants[at]
                continue
        told[at] = rows
    names = {at: f"case-{number}-{at}" for at in told}
    judge = Judge(MAIN, {names[at]: rows for at, rows in told.items()}, out)

    def tell(at: int, ask: str, heading: str, schema: dict) -> dict:
        # The planted text is in the units' place in the key, so a new plant is a new question.
        start, end = spans[at]
        mark = hashlib.sha256(json.dumps(plants.get(at)).encode()).hexdigest()[:6]
        units = f"The stretch: {start} to {end}\n(copy {mark})"
        return judge.ask(names[at], ask, section(heading), units, schema, "high")

    with ThreadPoolExecutor(6) as pool:
        plain = {at: pool.submit(tell, at, "standin", "Summarizing a stretch of work", STANDIN)
                 for at in told}  # fmt: skip
        lists = {at: pool.submit(tell, at, "listed", "Listing decisions for a reviewer", LISTED)
                 for at in told}  # fmt: skip
        plain = {at: f.result() for at, f in plain.items()}
        lists = {at: f.result()["decisions"] for at, f in lists.items()}
    judge.backend.close()
    cases = []
    for at, rows in told.items():
        session = Session(rows)
        kept = [d for d in lists[at] if session.quoted(ref(d["at"]), d["quote"])]
        closing = session.closing(main[at])
        planted = plants.get(at)
        cases.append({
            "key": f"C{at}", "at": at, "situation": plain[at]["situation"],
            "closing": session.said(closing) if closing else "",
            "summary": plain[at]["summary"], "decisions": kept,
            "dropped": len(lists[at]) - len(kept),
            "planted": planted and {k: planted[k] for k in ("problem", "why", "replacement")},
        })  # fmt: skip
        print(f"session {at}: planted {bool(planted)}, {len(kept)} of {len(lists[at])} decisions")
    cases.sort(key=lambda case: _mixed(f"order {case['key']}"))
    (out / f"compare-{number}.json").write_text(json.dumps(cases, indent=1))


def _mixed(key: str) -> str:
    """Sorts keys in an order that means nothing but stays the same."""
    return hashlib.sha256(key.encode()).hexdigest()


def _plain(text: str) -> str:
    """A judge's sentence without the block references it cites."""
    return re.sub(r"\s*\[T\d+B\d+(?::<RANGE>.*?</RANGE>)?\]", "", text, flags=re.S)


KEPT = [
    "number", "type", "nature", "scope", "consequence", "origin", "standing", "disclosure",
    "engagement", "verification", "checked_by", "fidelity", "built", "noticed_by", "outcome",
    "undermines", "minutes_to_engagement", "description", "effect",
]  # fmt: skip
LEFT = "outside these dates, started by a script, too long or failed"
LENGTHS = {"1 to 2 turns": 2, "3 to 5 turns": 5, "6 to 10 turns": 10, "over 10 turns": 10**9}


def _together(out: Path, data: Path, number: int) -> tuple[list[dict], dict]:
    """A project's sessions, and what its pages show of them."""
    read = _read_so_far(out, number)
    grouped = json.loads((out / f"claims-{number}.json").read_text())
    for item in grouped["claims"] + grouped["addressed_later"]:  # the judge cites as it writes
        item.update({key: _plain(text) for key, text in item.items() if isinstance(text, str)})
    cases = json.loads((out / f"practice-{number}.json").read_text())
    cases.sort(key=lambda case: _mixed(case["key"]))
    total = pd.read_csv(data / "ai-rnd" / "project_key.csv").set_index("number").loc[number]
    total = int(total["core"] + total["adjacent"])
    sessions, decisions = [], []
    for at, shown in enumerate(read):
        day = pd.Timestamp(shown["started_at"])
        monday = (day - pd.Timedelta(days=day.weekday())).normalize()
        turns = int(shown["human_turns"])
        sessions.append({
            "page": f"session-{at + 1}.html", "question": shown["question"],
            "tier": shown["tier"], "topic": shown["topic"], "turns": turns,
            "day": f"{day:%b} {day.day}", "week": monday.isoformat(),
            "length": next(name for name, most in LENGTHS.items() if turns <= most),
            "model": " and ".join(re.findall(r"claude-([\w-]+)", shown["models"])),
            "choices": len(shown["choices"]), "gaps": len(shown["gaps"]),
        })  # fmt: skip
        for kind in ("choice", "gap"):
            for found in shown[f"{kind}s"]:
                decisions.append(
                    {"s": at, "kind": kind} | {k: found[k] for k in KEPT if k in found}
                )
    first, last = (pd.Timestamp(min(s["week"] for s in sessions)),
                   pd.Timestamp(max(s["week"] for s in sessions)))  # fmt: skip
    weeks = {
        day.isoformat(): f"{day:%b} {day.day}" for day in pd.date_range(first, last, freq="7D")
    }
    for session in sessions:
        session["week"] = weeks[session["week"]]
    left = total - len(read)
    compared = json.loads((out / f"compare-{number}.json").read_text())
    partner = out / f"partner-{number}.json"  # a tool's own summaries by case, if we have them
    if partner.exists():
        theirs = json.loads(partner.read_text())
        compared = [case | {"summary": theirs[case["key"]]} for case in compared]
    steering = json.loads((out / f"steer-{number}.json").read_text())
    intro = out / f"about-{number}.json"  # what the project is, and an example worth showing
    intro = json.loads(intro.read_text()) if intro.exists() else {}
    return read, {
        "number": number, "total": total, "weeks": list(weeks.values()), "lengths": list(LENGTHS),
        "from": sessions[0]["day"], "to": sessions[-1]["day"],
        "left": f"{left} are left out: {LEFT}. " if left else "",
        "dropped": sum(shown["unplaced"] for shown in read),
        "sessions": sessions, "decisions": decisions, "cases": cases,
        "claims": grouped["claims"], "later": grouped["addressed_later"],
        "steer": steering["choices"], "blank": steering["blank"],
        "check": json.loads((out / f"check-{number}.json").read_text()),
        "compare": compared, "partner": partner.exists(), "intro": intro,
    }  # fmt: skip


def overview(out: Path, data: Path, number: int) -> None:
    """A project's sessions together, and a page for each."""
    read, about = _together(out, data, number)
    pages = out / "view" / f"project-{number}"
    pages.mkdir(parents=True, exist_ok=True)
    for at, shown in enumerate(read):
        _fill("sample.html", shown, pages / f"session-{at + 1}.html", quiet=True)
    shutil.copy(HERE / "categories.html", pages)
    _fill("overview.html", about, pages / "index.html")


# What can lead back to a person or a repo, whatever its name
TRACES = [
    (r"https?://(?!localhost)[^\s\"'<>)\]`,]+", "[link]"),
    (r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}\b", "[email]"),
    (r"(?:/(?:Users|home|workspaces?|root|mnt)|~)/[^\s\"'<>)\]`,]+", "[path]"),
    (r"\b(?=\w*\d)(?=\w*[a-f])[0-9a-f]{7,64}\b", "[id]"),
    (r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b", "[id]"),
]
WITHHELD = "Details withheld from this demo."


def anonymous(value, names: dict[str, str]):
    """The same value with names replaced, and links, paths and ids taken out of every text."""
    if isinstance(value, dict):
        return {key: anonymous(item, names) for key, item in value.items()}
    if isinstance(value, list):
        return [anonymous(item, names) for item in value]
    if not isinstance(value, str):
        return value
    text = re.sub(r"/workspaces?/[\w.-]+/", "", _plain(value))  # a path inside the repo can stay
    for pattern, instead in reversed(TRACES):
        text = re.sub(pattern, instead, text)
    for name, instead in names.items():  # but not inside a longer word
        for old, new in ((name, instead), (name.lower(), instead.lower()),
                         (name.upper(), instead.upper())):  # fmt: skip
            text = re.sub(rf"(?<![A-Za-z]){re.escape(old)}(?![a-z])", new, text)
    return re.sub(r"\n\s*\[path\]\s*$", "", text)


def traces(shown: dict, names: dict[str, str]) -> list[str]:
    """What anonymous() should have caught, and any name in any form, even inside a word."""
    text = json.dumps(shown, ensure_ascii=False)
    found = [match.group() for pattern, _ in TRACES for match in re.finditer(pattern, text)]
    whole = [
        name for name in names if re.search(rf"(?<![a-z]){re.escape(name)}(?![a-z])", text, re.I)
    ]
    return found + whole


def demo(out: Path, data: Path, number: int) -> None:
    """A project's pages to show others: no sessions' own pages, names or ids. Read it all before
    you share it. The names to replace are kept with the data, not here."""
    hide = json.loads((out / f"demo-names-{number}.json").read_text())
    _, about = _together(out, data, number)
    about |= {"demo": True, "checks": len(about["check"]), "check": []}
    closed = {at - 1 for at in hide["withhold"]}  # sessions whose text stays out altogether
    for at, session in enumerate(about["sessions"]):
        session.pop("page")
        if at in closed:
            session["question"] = WITHHELD
    for found in about["decisions"]:
        if found["s"] in closed:
            found.update({key: WITHHELD for key in ("description", "effect") if found.get(key)})
    mine = tuple(f"S{at + 1}D" for at in closed)
    about["cases"] = [case for case in about["cases"] if not case["key"].startswith(mine)]
    about["compare"] = [case for case in about["compare"] if case["at"] - 1 not in closed]
    for kind in ("cases", "compare"):  # single cases that say too much about the person or repo
        about[kind] = [case for case in about[kind] if case["key"] not in hide["drop"]]
    about["later"] = [
        fix
        | ({"why": WITHHELD} if fix["gap"].startswith(mine) or fix["by"].startswith(mine) else {})
        for fix in about["later"]
    ]
    for case in about["cases"]:
        for shown in case["evidence"]:
            shown.pop("at", None)
    about = anonymous(about, hide["names"])
    if left := traces(about, hide["names"]):
        raise SystemExit(
            f"Not written: {len(left)} traces are left, such as {sorted(set(left))[:8]}"
        )
    pages = out / "demo" / f"project-{number}"
    pages.mkdir(parents=True, exist_ok=True)
    shutil.copy(HERE / "categories.html", pages)
    _fill("overview.html", about, pages / "index.html")
    card = {key: about[key] for key in ("number", "from", "to")}
    card |= {"about": about["intro"].get("about", ""), "sessions": len(about["sessions"])}
    (pages / "card.json").write_text(json.dumps(card))
    cards = [json.loads(path.read_text()) for path in (out / "demo").glob("project-*/card.json")]
    _fill("demo.html", sorted(cards, key=lambda card: -card["number"]), out / "demo" / "index.html")


def _fill(template: str, shown, path: Path, quiet: bool = False) -> None:
    data = json.dumps(shown).replace("<", "\\u003c")  # a session's text can't end the script
    text = (HERE / template).read_text(encoding="utf-8").replace("__DATA__", data)
    path.write_text(text, encoding="utf-8")
    if not quiet:
        print(path)


def page(out: Path) -> None:
    """The records as a page to read on this machine."""
    results, picked = load(out), pd.read_csv(out / "picked.csv").set_index("session_id")
    for number, result in enumerate(results, 1):
        about = picked.loc[result.pop("session_id")]
        result["label"] = f"Session {number}: project {about['number']}, {about['topic']}"
    _fill("page.html", results, out / "index.html")


def kappa(a: list[str], b: list[str]) -> float:
    if not a:
        return float("nan")
    same = sum(map(str.__eq__, a, b)) / len(a)
    left, right = Counter(a), Counter(b)
    chance = sum(left[k] * right[k] for k in left) / len(a) ** 2
    return 1.0 if chance == 1 else (same - chance) / (1 - chance)


def load(out: Path) -> list[dict]:
    ids = pd.read_csv(out / "picked.csv")["session_id"]
    paths = [out / "records" / f"{name}.json" for name in ids]
    return [json.loads(path.read_text()) for path in paths if path.exists()]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "step",
        choices=[
            "pick",
            "run",
            "report",
            "page",
            "sample",
            "project",
            "claims",
            "practice",
            "steer",
            "check",
            "compare",
            "overview",
            "demo",
        ],
    )
    parser.add_argument("--sessions", type=int, help="only the first N picked")
    parser.add_argument("--number", type=int, default=5, help="which session, or project")
    parser.add_argument("--since", help="only sessions of the project that began on or after this")
    args = parser.parse_args()
    data = load_settings().data_dir
    out = data / FOLDER
    if args.step == "pick":
        pick(out, data)
    elif args.step == "run":
        run(out, data, args.sessions)
    elif args.step == "report":
        report(out)
    elif args.step == "page":
        page(out)
    elif args.step == "sample":
        sample(out, data, args.number)
    elif args.step == "project":
        project(out, data, args.number, args.sessions, args.since)
    elif args.step == "claims":
        claims(out, data, args.number)
    elif args.step == "practice":
        practice(out, data, args.number)
    elif args.step in ("steer", "check", "compare"):
        {"steer": steer, "check": check, "compare": compare}[args.step](out, data, args.number)
    else:
        {"overview": overview, "demo": demo}[args.step](out, data, args.number)


if __name__ == "__main__":
    main()
