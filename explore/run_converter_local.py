"""Ticket 138: run the converter on recent local Claude Code sessions. Aggregates only."""
import glob, json, os, re, sys, traceback
from collections import Counter
from pathlib import Path
import pandas as pd
from comprehension_analysis.converter import convert_transcript
from comprehension_analysis.claude_code import transcript_format, MAIN_TRANSCRIPT

root = Path.home() / ".claude/projects"
files = [Path(p) for p in glob.glob(str(root / "*" / "*.jsonl"))]
def first_ts(p):
    lo = hi = None
    with p.open() as f:
        for line in f:
            try: e = json.loads(line)
            except ValueError: continue
            if isinstance(e, dict) and e.get("type") in ("user", "assistant") and e.get("timestamp"):
                t = e["timestamp"]; lo = t if lo is None or t < lo else lo; hi = t if hi is None or t > hi else hi
    return (lo, hi) if lo else None
cands = []; started_in = 0
for p in files:
    t = first_ts(p)
    if t and t[1] >= "2026-10-01": cands.append((t[1], p)); started_in += t[0] >= "2026-10-01"
cands.sort()
print("main-session files with user/assistant activity on or after 2026-10-01:", len(cands), "| of which started in the window:", started_in)
print("by month:", dict(Counter(t[:7] for t, _ in cands)))

LEAD = re.compile(r"\s*<([A-Za-z_-]+)[\s>]")
agg = Counter(); skipped = Counter(); kinds = Counter(); fails = Counter(); types = Counter()
cross = Counter(); lead = Counter(); entry = Counter(); fmt = Counter(); newkeys = Counter()
tools_of_interest = Counter(); per = []
for t, p in cands:
    raw = []
    for line in p.open():
        try: raw.append(json.loads(line))
        except ValueError: raw.append(None)
    recs = [r for r in raw if isinstance(r, dict)]
    eps = Counter(r.get("entrypoint") for r in recs if r.get("entrypoint"))
    ep = eps.most_common(1)[0][0] if eps else None
    derived = any(r.get("type") == "derived-from" for r in recs)
    f = transcript_format(p); fmt[f] += 1
    if f != "claude_code": continue
    entry[(ep, "cloud-derived" if derived else "local")] += 1
    for r in recs:
        types[r.get("type")] += 1
        for k in ("permissionDecision", "toolDenialKind", "origin", "promptSource", "turnOrigin", "remoteSourced"):
            if k in r: newkeys[k] += 1
    subdir = p.with_suffix("") / "subagents"
    nsub = len(list(subdir.glob("agent-*.jsonl"))) if subdir.is_dir() else 0
    try:
        frame, sk = convert_transcript(p)
    except Exception as e:
        fails[type(e).__name__ + ": " + re.sub(r"[0-9a-f-]{8,}", "<id>", str(e))[:80]] += 1
        per.append(dict(ts=t, ok=False)); continue
    skipped.update(sk)
    main = frame[frame["transcript"] == MAIN_TRANSCRIPT]
    agent = main[main["role"] == "assistant"]
    has_call = agent["tool_calls"].map(lambda c: isinstance(c, str) and len(json.loads(c)) > 0).astype(bool)
    first_action = agent.loc[has_call, "position"].min() if has_call.any() else None
    human = main[main["is_human_turn"]]
    after = int((human["position"] > first_action).sum()) if first_action is not None else 0
    kinds.update(zip(main["role"], main["kind"]))
    for c in agent["tool_calls"].dropna():
        for call in json.loads(c):
            n = call.get("name") or (call.get("function") or {}).get("name")
            if n in ("AskUserQuestion", "ExitPlanMode", "Agent", "Task"): tools_of_interest[n] += 1
    # cross-check is_human_turn against the log's own origin / promptSource where present
    for _, row in main[main["role"] == "user"].iterrows():
        src = [raw[i - 1] for i in row["source_lines"] if 0 < i <= len(raw) and isinstance(raw[i - 1], dict)]
        ok = next((r.get("origin", {}).get("kind") if isinstance(r.get("origin"), dict) else None for r in src if "origin" in r), None)
        ps = next((r.get("promptSource") for r in src if "promptSource" in r), None)
        cross[(bool(row["is_human_turn"]), row["kind"], ok, ps)] += 1
        if row["is_human_turn"] and isinstance(row["text"], str):
            m = LEAD.match(row["text"])
            if m: lead[m.group(1)] += 1
    nsubtr = frame["transcript"].nunique() - 1
    per.append(dict(ts=t, ok=True, ep=ep, derived=derived, rows=len(frame), main_rows=len(main), human=len(human),
                    after=after, actions=int(has_call.sum()), sub_files=nsub, sub_transcripts=nsubtr,
                    human_actions=int(main["is_human_action"].sum()), rejections=int(main["is_permission_rejection"].fillna(False).sum()),
                    no_pm=int(human["permission_mode"].isna().sum()), no_ts=int(main["timestamp"].isna().sum()),
                    no_model=int(agent["model"].isna().sum())))
d = pd.DataFrame([x for x in per if x["ok"]])
print("format:", dict(fmt)); print("failures:", dict(fails)); print("entrypoint x origin:", {f"{a}/{b}": v for (a, b), v in entry.items()})
print("converted:", len(d))
q = d[d["after"] >= 1]
print("qualifying (>=1 human turn after first agent action):", len(q), "by month", dict(Counter(x[:7] for x in q["ts"])))
print("qualifying by entrypoint:", dict(Counter(q["ep"])), "cloud-derived among them:", int(q["derived"].sum()))
for col in ("human", "after", "actions", "main_rows"):
    s = q[col]; print(f"  {col}: median {s.median():.0f}, p25 {s.quantile(.25):.0f}, p75 {s.quantile(.75):.0f}, max {s.max()}")
print("sessions with subagent files:", int((d["sub_files"] > 0).sum()), "total subagent files:", int(d["sub_files"].sum()),
      "| subagent transcripts the converter produced:", int(d["sub_transcripts"].sum()))
print("human turns:", int(d["human"].sum()), "without permission mode:", int(d["no_pm"].sum()),
      "| human actions:", int(d["human_actions"].sum()), "| permission rejections:", int(d["rejections"].sum()))
print("main rows without timestamp:", int(d["no_ts"].sum()), "| assistant rows without model:", int(d["no_model"].sum()))
print("skipped / quirks:", dict(skipped.most_common()))
print("entry types in files:", dict(types.most_common()))
print("new keys (entries carrying them):", dict(newkeys))
print("kinds (role, kind):", {f"{a}:{b}": v for (a, b), v in kinds.most_common()})
print("tool calls of interest:", dict(tools_of_interest))
print("user rows: (is_human_turn, kind, origin.kind, promptSource):")
for k, v in cross.most_common(40): print("   ", k, v)
print("leading tags on rows counted as human turns:", dict(lead.most_common(20)))
