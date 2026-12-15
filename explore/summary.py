"""PROTOTYPE: print aggregate numbers for one judge-pass folder (no content)."""
import collections, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import coverage_viz as cv, judge_pass as jp, scope_pass as sp
STRONG = {"observed", "challenged", "delegated"}
cost = 0
for pat, sid, g in jp.SAMPLE:
    L = json.loads((jp.OUT / f"{sid}.labels.json").read_text()); T = L["turns"]
    SC = {w["id"]: w for w in json.loads((jp.OUT / f"{sid}.scope.json").read_text())["work_items"]}
    ins = {w for w in SC if sp.in_scope(SC[w])}
    R = [r for r in cv.session(jp.find(pat, sid), L)["runs"] if r["wi"] in ins]
    def sh(key, f):
        tot = sum(r[key] for r in R)
        return "-" if not tot else round(100 * sum(r[key] for r in R if f(r)) / tot)
    inf = lambda r: r["rung"] == cv.TOP
    own = lambda r: inf(r) and r["src"] in ("own", "mixed")
    bf = jp.OUT / f"{sid}.behaviours.json"
    B = [w for w in json.loads(bf.read_text())["work_items"] if w["id"] in ins] if bf.exists() else []
    ev = collections.Counter()
    for b in (b for w in B for b in w["behaviours"]):
        e = set(b["evidence"]); ev["checked" if e & STRONG else "specified only" if "specified" in e else "agent alone"] += 1
    print(sid, g, "| turns", len(T), "m1", dict(collections.Counter(t["m1"] for t in T)),
          "| src", dict(collections.Counter(t["source"] for t in T)), "| move_on", sum(t["move_on"] for t in T),
          "| WI", len(SC), "in scope", len(ins), dict(collections.Counter(w["type"] for w in SC.values())),
          "| lines", sum(r["lines"] for r in R), "informed", sh("lines", inf), "own", sh("lines", own),
          "| actions", sum(r["actions"] for r in R), "informed", sh("actions", inf), "own", sh("actions", own),
          "| rungs", dict(collections.Counter(cv.RUNGS[r["rung"]] for r in R)), "| behaviours", dict(ev))
    for f in (f"{sid}.labels.json", f"{sid}.scope.json", f"{sid}.behaviours.json"):
        if (jp.OUT / f).exists():
            m = json.loads((jp.OUT / f).read_text()).get("_meta") or {}
            cost += sum((x or {}).get("cost_usd") or 0 for x in (m if isinstance(m, list) else [m]))
print("cost", round(cost, 2))
