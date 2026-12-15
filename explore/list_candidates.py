"""PROTOTYPE: list candidate sessions (counts and dates only, no content)."""
import glob, os, sys, json
from comprehension_analysis.converter import convert_transcript
root = os.path.expanduser("~/.claude/projects")
pats = sys.argv[1:]
for d in sorted(os.listdir(root)):
    if not any(p in d for p in pats): continue
    for f in sorted(glob.glob(os.path.join(root, d, "[0-9a-f]*-*.jsonl"))):
        if os.path.getsize(f) < 50_000: continue
        try:
            df, _ = convert_transcript(__import__("pathlib").Path(f))
        except Exception as e:
            print(d[-40:], os.path.basename(f)[:8], "ERR", type(e).__name__); continue
        ts = df["timestamp"].dropna()
        ver = ""
        with open(f) as fh:
            for line in fh:
                v = json.loads(line).get("version")
                if v: ver = v; break
        print(d[-45:], os.path.basename(f)[:8], str(ts.min())[:10], str(ts.max())[:10],
              "turns=%d" % int(df["is_human_turn"].sum()), "rows=%d" % len(df), ver, sep="\t")
