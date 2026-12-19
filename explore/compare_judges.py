"""PROTOTYPE, throwaway: compare two judges' output over the same sessions. Prints aggregates only.

    uv run python explore/compare_judges.py [--disagreements]
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import coverage_viz as cv  # noqa: E402
import judge_pass as jp  # noqa: E402
import scope_pass as sp  # noqa: E402

BASE = jp.OUT.parent
A, B = BASE / "judge-pass-v2", BASE / "judge-pass-v2-sonnet"
NAMES = ("opus", "sonnet")
SIDS = [s[1] for s in jp.SAMPLE]
STRONG = {"observed", "challenged", "delegated"}


def load(folder: Path, sid: str, kind: str) -> dict | None:
    p = folder / f"{sid}.{kind}.json"
    return json.loads(p.read_text()) if p.exists() else None


def kappa(pairs: list[tuple]) -> tuple[float, float, int]:
    n = len(pairs)
    if not n:
        return float("nan"), float("nan"), 0
    po = sum(a == b for a, b in pairs) / n
    ca, cb = Counter(a for a, _ in pairs), Counter(b for _, b in pairs)
    pe = sum(ca[k] * cb[k] for k in ca) / n**2
    return po, (po - pe) / (1 - pe) if pe < 1 else float("nan"), n


def ari(x: list, y: list) -> float:
    def c2(n: int) -> float:
        return n * (n - 1) / 2
    n = len(x)
    nij, ai, bj = Counter(zip(x, y)), Counter(x), Counter(y)
    s, sa, sb = sum(map(c2, nij.values())), sum(map(c2, ai.values())), sum(map(c2, bj.values()))
    exp = sa * sb / c2(n) if n > 1 else 0
    mx = (sa + sb) / 2
    return (s - exp) / (mx - exp) if mx != exp else float("nan")


def informed(t: dict) -> bool:
    return t["m1"] == "substantive" and t["m6"] == "specific"


def fmt(r: tuple[float, float, int]) -> str:
    return f"{100 * r[0]:5.1f}%  k={r[1]:5.2f}  n={r[2]}"


def confusion(pairs: list[tuple], title: str) -> None:
    cats = sorted({str(a) for a, _ in pairs} | {str(b) for _, b in pairs})
    c = Counter((str(a), str(b)) for a, b in pairs)
    print(f"\nConfusion, {title} (rows {NAMES[0]}, cols {NAMES[1]})")
    print(" " * 16 + "".join(f"{x[:13]:>14}" for x in cats))
    for a in cats:
        print(f"{a[:15]:<16}" + "".join(f"{c[(a, b)]:>14}" for b in cats))


def headline(sid: str, labels: dict, scope: dict | None) -> dict:
    path = jp.find(*next((p, x) for p, x, _ in jp.SAMPLE if x == sid))
    runs = cv.session(path, labels)["runs"]
    sc = {w["id"]: sp.in_scope(w) for w in (scope or {}).get("work_items", [])}
    R = [r for r in runs if sc.get(r["wi"], True)]
    out = {"runs": len(R)}
    for w in ("lines", "actions"):
        tot = sum(r[w] for r in R)
        inf = [r for r in R if r["rung"] == cv.TOP]
        out[w] = tot
        out[w + "_inf"] = sum(r[w] for r in inf) / tot if tot else float("nan")
        out[w + "_own"] = sum(r[w] for r in inf if r["src"] in ("own", "mixed")) / tot if tot else float("nan")
    return out


def main() -> None:
    fields = ["m1", "m5", "m6|both subst", "move_on", "source", "option_pick", "work_kind", "about", "m7",
              "delivery", "informed", "in_scope(turn)"]
    pooled: dict[str, list] = {f: [] for f in fields}
    disagreements = []
    print("== Cost (USD) ==")
    for folder, name in ((A, NAMES[0]), (B, NAMES[1])):
        tot = {}
        for kind in ("labels", "scope", "behaviours"):
            c = 0.0
            for sid in SIDS:
                d = load(folder, sid, kind)
                if d is None:
                    print("  missing", name, sid, kind)
                    continue
                m = d.get("_meta")
                c += sum((x or {}).get("cost_usd") or 0 for x in (m if isinstance(m, list) else [m]))
            tot[kind] = c
        print(f"  {name:7}", {k: round(v, 2) for k, v in tot.items()}, "total", round(sum(tot.values()), 2))

    print("\n== Per session ==")
    heads = {}
    for sid in SIDS:
        la, lb = load(A, sid, "labels"), load(B, sid, "labels")
        if la is None or lb is None:
            print(sid, "missing labels")
            continue
        sa, sb = load(A, sid, "scope"), load(B, sid, "scope")
        ta, tb = {t["n"]: t for t in la["turns"]}, {t["n"]: t for t in lb["turns"]}
        common = sorted(set(ta) & set(tb))
        print(f"\n-- {sid}: turns {NAMES[0]} {len(ta)}, {NAMES[1]} {len(tb)}, matched {len(common)}; "
              f"work items {len(la['work_items'])} vs {len(lb['work_items'])}; "
              f"ARI {ari([ta[n]['work_item'] for n in common], [tb[n]['work_item'] for n in common]):.2f}")
        per: dict[str, list] = {f: [] for f in fields}
        sca = {w["id"]: sp.in_scope(w) for w in (sa or {}).get("work_items", [])}
        scb = {w["id"]: sp.in_scope(w) for w in (sb or {}).get("work_items", [])}
        for n in common:
            a, b = ta[n], tb[n]
            for f in ("m1", "m5", "move_on", "source", "option_pick", "work_kind", "about", "m7", "delivery"):
                per[f].append((a.get(f), b.get(f)))
            if a["m1"] == b["m1"] == "substantive":
                per["m6|both subst"].append((a["m6"], b["m6"]))
            per["informed"].append((informed(a), informed(b)))
            if sa and sb and a["work_item"] in sca and b["work_item"] in scb:
                per["in_scope(turn)"].append((sca[a["work_item"]], scb[b["work_item"]]))
            if a["m1"] != b["m1"] or informed(a) != informed(b):
                disagreements.append((sid, n, a, b))
        for f in fields:
            pooled[f] += per[f]
            print(f"   {f:15} {fmt(kappa(per[f]))}")
        for name, s in ((NAMES[0], sa), (NAMES[1], sb)):
            if s:
                print(f"   scope types {name:7}", dict(Counter(w["type"] + ("+proto" if w.get("prototyping") and w["type"] not in ("implementation", "technical_analysis") else "") for w in s["work_items"])))
        if sa and sb:
            ha, hb = headline(sid, la, sa), headline(sid, lb, sb)
            heads[sid] = (ha, hb)
            for key in ("lines_inf", "lines_own", "actions_inf", "actions_own"):
                print(f"   {key:12} {NAMES[0]} {100 * ha[key]:5.1f}%  {NAMES[1]} {100 * hb[key]:5.1f}%  absdiff {100 * abs(ha[key] - hb[key]):5.1f}pt")
            print(f"   in-scope runs/lines/actions {NAMES[0]} {ha['runs']}/{ha['lines']}/{ha['actions']}  {NAMES[1]} {hb['runs']}/{hb['lines']}/{hb['actions']}")

    print("\n== Pooled ==")
    for f in fields:
        print(f"   {f:15} {fmt(kappa(pooled[f]))}")
    confusion(pooled["m1"], "m1")
    confusion(pooled["source"], "source")
    confusion(pooled["informed"], "informed")
    confusion(pooled["in_scope(turn)"], "turn's work item in scope")
    for i, name in enumerate(NAMES):
        print(f"   m1 marginals {name}", dict(Counter(p[i] for p in pooled["m1"])))
    if heads:
        print("\n   pooled headline (sum over sessions)")
        for w in ("lines", "actions"):
            for k in ("_inf", "_own"):
                vals = []
                for i in (0, 1):
                    tot = sum(h[i][w] for h in heads.values())
                    vals.append(sum(h[i][w] * h[i][w + k] for h in heads.values() if h[i][w]) / tot)
                print(f"   {w + k:12} {NAMES[0]} {100 * vals[0]:5.1f}%  {NAMES[1]} {100 * vals[1]:5.1f}%")

    print("\n== Behaviours ==")
    for folder, name in ((A, NAMES[0]), (B, NAMES[1])):
        tot = Counter()
        for sid in SIDS:
            d = load(folder, sid, "behaviours")
            c = Counter()
            for w in (d or {}).get("work_items", []):
                c["work_items"] += 1
                for b in w.get("behaviours", []):
                    ev = set(b["evidence"])
                    c["n"] += 1
                    c["checked" if ev & STRONG else "specified_only" if "specified" in ev else "agent_alone"] += 1
                    c["origin_" + b["origin"]] += 1
            tot += c
            n = c["n"] or 1
            print(f"   {name:7} {sid} wi {c['work_items']} behaviours {c['n']:3} checked {100 * c['checked'] / n:4.0f}% specified-only {100 * c['specified_only'] / n:4.0f}% agent-alone {100 * c['agent_alone'] / n:4.0f}% human-origin {100 * c['origin_human'] / n:4.0f}%")
        n = tot["n"] or 1
        print(f"   {name:7} POOLED   wi {tot['work_items']} behaviours {tot['n']:3} checked {100 * tot['checked'] / n:4.0f}% specified-only {100 * tot['specified_only'] / n:4.0f}% agent-alone {100 * tot['agent_alone'] / n:4.0f}% human-origin {100 * tot['origin_human'] / n:4.0f}%")

    print(f"\ndisagreements on m1 or informed: {len(disagreements)}", dict(Counter(d[0] for d in disagreements)))
    if "--disagreements" in sys.argv:  # local reading only: prints transcript text
        import random
        random.seed(1)
        by = {}
        for d in disagreements:
            by.setdefault(d[0], []).append(d)
        k = int(sys.argv[sys.argv.index("--disagreements") + 1]) if sys.argv[-1].isdigit() else 3
        for sid, ds in by.items():
            its = jp.items(jp.find(*next((p, x) for p, x, _ in jp.SAMPLE if x == sid)))
            text = {(i["k"], i["n"]): i["text"] for i in its}
            for _, n, a, b in random.sample(ds, min(k, len(ds))):
                print(f"\n##### {sid} H{n}")
                for nm, t in ((NAMES[0], a), (NAMES[1], b)):
                    print(f"  {nm}: m1={t['m1']} m6={t['m6']} m5={t['m5']} about={t['about']} delivery={t['delivery']} src={t['source']} pick={t['option_pick']} | {t['why']}")
                dl = a["delivery"] if a["delivery"] is not None else b["delivery"]
                print("  DELIVERY:", jp.cut(text.get(("A", dl), "(none)"), 399)[:1200])
                print("  HUMAN:", jp.cut(text.get(("H", n), "(missing)"), 399)[:1500])


if __name__ == "__main__":
    main()
