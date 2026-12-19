"""PROTOTYPE, throwaway: coverage page from the rough judge pass.

Reads the judge labels in the data folder, measures the agent's work between human turns,
and writes coverage.html beside them (outside git: it contains task titles).

    uv run python explore/coverage_viz.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import judge_pass as jp  # noqa: E402
from comprehension_analysis.converter import convert_transcript  # noqa: E402

RUNGS = ["no comment", "acceptance", "option pick", "substantive generic", "verification", "substantive specific"]
TOP = len(RUNGS) - 1
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}


def rung(t: dict | None) -> int:
    if t is None:
        return 0
    if t["m1"] == "substantive":
        if t["m6"] == "specific":
            return TOP
        return 2 if t.get("option_pick", "none") != "none" else 3
    return {"verification": 4, "acceptance": 1}.get(t["m1"], 0)


def lines_changed(call: dict) -> int:
    name, a = call.get("name") or call.get("function"), call.get("input") or call.get("arguments") or {}
    if name not in EDIT_TOOLS or not isinstance(a, dict):
        return 0
    n = 0
    for e in a.get("edits") or [a]:
        for key in ("new_string", "content", "new_source"):
            if isinstance(e.get(key), str):
                n += e[key].count("\n") + 1
    return n


def session(path: Path, labels: dict) -> dict:
    df = jp.load_rows(path)
    main = df[df["agent_id"].isna() & df["parent_tool_use_id"].isna()]
    turns = sorted((t for t in labels["turns"] if t.get("source") != "not_human"), key=lambda t: t["n"])
    titles = {w["id"]: w["title"] for w in labels.get("work_items", [])}
    runs = []
    for i, t in enumerate(turns):
        nxt = turns[i + 1] if i + 1 < len(turns) else None
        seg = main[(main["position"] > t["n"]) & (main["position"] < (nxt["n"] if nxt else 10**9))]
        seg = seg[seg["role"] == "assistant"]
        chars = actions = lines = 0
        for r in seg.itertuples():
            chars += len(r.text) if isinstance(r.text, str) else 0
            if isinstance(r.tool_calls, str):
                try:
                    calls = json.loads(r.tool_calls)
                except ValueError:
                    calls = []
                chars += len(r.tool_calls)
                actions += len(calls)
                lines += sum(lines_changed(c) for c in calls if isinstance(c, dict))
        if not chars:
            continue
        resp = nxt if nxt and nxt.get("about") != "earlier" else None
        runs.append({"turn": t["n"], "wi": t["work_item"], "task": t["task"], "phase": t.get("work_kind", "other"),
                     "chars": chars, "actions": actions, "lines": lines, "rung": rung(resp), "src": (resp or {}).get("source", ""),
                     "why": (resp or {}).get("why", "session ended" if nxt is None else "")})
        if nxt and nxt.get("about") == "earlier":  # credit the earlier work it is about
            earlier = [r for r in runs[:-1] if r["wi"] == nxt["work_item"]]
            if earlier and rung(nxt) > earlier[-1]["rung"]:
                earlier[-1]["rung"], earlier[-1]["why"] = rung(nxt), "(later feedback) " + nxt.get("why", "")
                earlier[-1]["src"] = nxt.get("source", "")
    return {"runs": runs, "titles": titles}


PAGE = """<!doctype html><meta charset=utf-8><title>Oversight coverage (PROTOTYPE)</title>
<style>
:root{--surface:#fcfcfb;--ink:#0b0b0b;--ink2:#52514e;--grid:#e1e0d9;
 --r0:#d5d4cc;--r1:#86b6ef;--r2:#5598e7;--r3:#2a78d6;--r4:#1c5cab;--r5:#0d366b}
.relayed_review{background-image:repeating-linear-gradient(45deg,transparent 0 4px,#fcfcfb 4px 6px)!important}
.pasted_output{background-image:repeating-linear-gradient(135deg,transparent 0 2px,#fcfcfb 2px 4px)!important}
.chip{display:inline-block;border:1px solid var(--grid);border-radius:10px;padding:0 7px;font-size:11.5px;margin-right:3px;color:var(--ink2)}
.chip.strong{background:var(--r5);color:#fff;border-color:var(--r5)}.chip.mid{background:var(--r1);color:var(--ink);border-color:var(--r1)}
.bh{margin:14px 0 4px;font-weight:600}.bt{display:grid;grid-template-columns:minmax(0,1fr) 70px 300px;gap:10px;padding:3px 0;border-bottom:1px solid var(--grid)}
body{font:14px/1.45 system-ui;margin:0;background:var(--surface);color:var(--ink)}
header{position:sticky;top:0;background:var(--surface);border-bottom:1px solid var(--grid);padding:10px 20px;z-index:3;display:flex;gap:16px;align-items:center;flex-wrap:wrap}
main{padding:8px 20px 60px;max-width:1200px}
h2{font-size:15px;margin:28px 0 2px}.sub{color:var(--ink2);font-size:12.5px;margin:0 0 10px}
.tiles{display:flex;gap:12px;flex-wrap:wrap;margin-top:14px}
.tile{border:1px solid var(--grid);border-radius:8px;padding:10px 14px;min-width:170px}
.tile b{font-size:26px;display:block}.tile span{color:var(--ink2);font-size:12.5px}
.legend{display:flex;gap:14px;font-size:12.5px;color:var(--ink2);flex-wrap:wrap}
.sw{display:inline-block;width:12px;height:12px;border-radius:3px;vertical-align:-2px;margin-right:5px}
.strip{display:flex;height:34px;gap:1px;border-radius:4px;overflow:hidden}
.strip div,.bar div{min-width:1px;cursor:default}
.row{display:grid;grid-template-columns:300px minmax(0,1fr) 150px;gap:10px;align-items:center;padding:3px 0;border-bottom:1px solid var(--grid)}
.row .t{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.row .v{color:var(--ink2);font-size:12.5px;text-align:right;font-variant-numeric:tabular-nums}
.bar{display:flex;height:16px;gap:1px}.bar div:last-child{border-radius:0 4px 4px 0}
.ph{color:var(--ink2);font-size:11.5px}
#tip{position:fixed;pointer-events:none;background:#fff;border:1px solid #bbb;border-radius:6px;padding:7px 9px;font-size:12.5px;max-width:340px;box-shadow:0 2px 8px #0002;display:none;z-index:9}
svg text{font:11.5px system-ui;fill:var(--ink2)}
select,button{font:inherit}
.seg button{border:1px solid var(--grid);background:none;padding:3px 9px;cursor:pointer}
.seg button.on{background:var(--ink);color:#fff}
</style>
<header><b>Oversight coverage</b><span class=sub style="margin:0">prototype · one uncalibrated judge</span>
 <select id=sess></select>
 <span class=seg>Weight work by <button data-w=lines>lines changed</button><button data-w=actions>tool calls</button><button data-w=chars>output size</button></span>
 <label><input type=checkbox id=scope checked> implementation and technical analysis only</label>
 <span class=legend id=legend></span></header>
<main>
<div class=tiles id=tiles></div>
<p class=sub id=scopenote></p>
<h2>Where in the session the human engaged</h2>
<p class=sub>Each block is the agent's work between two human turns, in session order. Width is the amount of work; shade is how the human responded to it.</p>
<div class=strip id=strip></div>
<h2>By kind of work</h2>
<p class=sub>Each bar is all the work of one kind in this session, split by how the human responded. The number is the amount of work.</p>
<div id=kinds></div>
<h2>Work items, largest first</h2>
<p class=sub>Bar length is the work item's share of the session's work. The right column gives its size and the share of it that got a substantive, specific response.</p>
<div id=items></div>
<h2>Behaviours of the five largest work items</h2>
<p class=sub>The judge's list of what each work item is supposed to do, and what evidence the human has for each. "Checked" means the human observed or challenged it, or a delegated reviewer checked it.</p>
<div id=beh></div>
<h2>Size against coverage, all sessions</h2>
<p class=sub>One dot per work item. Filled dots are the selected session. Bottom right is large work with little informed response.</p>
<svg id=sc width=1100 height=360></svg>
</main><div id=tip></div>
<script>
const DATA=__DATA__, RUNGS=__RUNGS__;
const UNIT={lines:'lines changed',actions:'tool calls',chars:'characters of output'};
let W='lines';
const inScope=(S,wi)=>!$('scope').checked||!S.scope||!S.scope[wi]||S.scope[wi].in;
const TYPE=(S,wi)=>S.scope&&S.scope[wi]?S.scope[wi].type.replace(/_/g,' ')+(S.scope[wi].proto?' + prototype':''):'';const $=id=>document.getElementById(id), tip=$('tip');
const sel=$('sess');Object.keys(DATA).forEach(s=>sel.add(new Option(s+' · '+DATA[s].group,s)));
$('legend').innerHTML=RUNGS.map((r,i)=>`<span><i class=sw style="background:var(--r${i})"></i>${r}</span>`).join('')+
 `<span><i class="sw relayed_review" style="background-color:var(--r5)"></i>specific, relayed review</span><span><i class="sw pasted_output" style="background-color:var(--r5)"></i>specific, pasted output</span>`;
const TOP=RUNGS.length-1, SRC={relayed_review:'relayed review',pasted_output:'pasted output',own:'own words',mixed:'own words plus pasted'};
const fmt=n=>n>=1e4?(n/1e3).toFixed(0)+'k':n.toLocaleString(), pct=x=>isFinite(x)?Math.round(100*x)+'%':'–';
const esc=t=>{const d=document.createElement('div');d.textContent=t??'';return d.innerHTML};
function hover(el,html){el.onmousemove=e=>{tip.innerHTML=html;tip.style.display='block';
  tip.style.left=Math.min(e.clientX+14,innerWidth-360)+'px';tip.style.top=(e.clientY+14)+'px'};el.onmouseleave=()=>tip.style.display='none'}
function runTip(S,r){return `<b>${esc(r.wi)} ${esc(S.titles[r.wi])}</b><br>${esc(r.task)} <span class=ph>(${r.phase})</span><br>${fmt(r[W])} ${UNIT[W]}<br><b>${RUNGS[r.rung]}</b>${r.rung&&SRC[r.src]?' · '+SRC[r.src]:''}${r.why?'<br>'+esc(r.why):''}`}
function groups(S){const g={};S.runs.filter(r=>inScope(S,r.wi)).forEach(r=>{(g[r.wi]=g[r.wi]||{id:r.wi,runs:[]}).runs.push(r)});
  return Object.values(g).map(x=>{x.w=x.runs.reduce((a,r)=>a+r[W],0);x.inf=x.runs.filter(r=>r.rung==TOP).reduce((a,r)=>a+r[W],0);
    x.top=Math.max(...x.runs.map(r=>r.rung));x.ph={};x.runs.forEach(r=>x.ph[r.phase]=(x.ph[r.phase]||0)+1);return x})}
function seg(S,r,tot){const d=document.createElement('div');d.style.cssText=`flex:${r[W]} 0 0;background-color:var(--r${r.rung})`;if(r.rung==TOP&&(r.src=='relayed_review'||r.src=='pasted_output'))d.className=r.src;hover(d,runTip(S,r));return d}
function draw(){
  document.querySelectorAll('.seg button').forEach(b=>b.classList.toggle('on',b.dataset.w==W));
  const S=DATA[sel.value],R=S.runs.filter(r=>inScope(S,r.wi)),tot=R.reduce((a,r)=>a+r[W],0),G=groups(S).sort((a,b)=>b.w-a.w);
  const inf=R.filter(r=>r.rung==TOP), wInf=inf.reduce((a,r)=>a+r[W],0), gi=G.filter(g=>g.top==TOP);
  const own=inf.filter(r=>r.src=='own'||r.src=='mixed').reduce((a,r)=>a+r[W],0);
  $('tiles').innerHTML=[[pct(inf.length/R.length),'of deliveries got an informed response (unweighted)'],
   [pct(wInf/tot),'of work got an informed response, by '+UNIT[W]],
   [pct(own/tot),'of work got one in your own words (not relayed review or pasted output)'],
   [pct(gi.reduce((a,g)=>a+g.w,0)/tot),'of work sits in a work item with any informed response'],
   [gi.length+' of '+G.length,'work items have an informed response']].map(t=>`<div class=tile><b>${t[0]}</b><span>${t[1]}</span></div>`).join('');
  if(S.scope){const out=Object.entries(S.scope).filter(([k,v])=>!v.in),c={};out.forEach(([k,v])=>c[v.type.replace(/_/g,' ')]=(c[v.type.replace(/_/g,' ')]||0)+1);
    $('scopenote').textContent=$('scope').checked?`Left out: ${out.length} of ${Object.keys(S.scope).length} work items (${Object.entries(c).map(([k,n])=>n+' '+k).join(', ')||'none'}). ${Object.values(S.scope).filter(v=>v.else).length} work items specify something built outside this session.`:'All work items shown.'}
  const st=$('strip');st.innerHTML='';R.filter(r=>r[W]>0).forEach(r=>st.appendChild(seg(S,r,tot)));
  const box=$('items');box.innerHTML='';const mx=G[0]?G[0].w:1;
  G.forEach(g=>{const row=document.createElement('div');row.className='row';
    const ph=Object.entries(g.ph).sort((a,b)=>b[1]-a[1]).map(p=>p[0]).slice(0,2).join(', ');
    row.innerHTML=`<div class=t title="${esc(S.titles[g.id])}">${esc(g.id)} ${esc(S.titles[g.id])} <span class=ph>${TYPE(S,g.id)||ph}</span></div><div><div class=bar style="width:${Math.max(0.3,100*g.w/mx)}%"></div></div><div class=v>${fmt(g.w)} · ${g.w?pct(g.inf/g.w):'–'} informed</div>`;
    const bar=row.querySelector('.bar');g.runs.filter(r=>r[W]>0).forEach(r=>bar.appendChild(seg(S,r,g.w)));
    if(!g.w)bar.outerHTML='<span class=ph>none by this weight; '+g.runs.length+' deliveries, highest response: '+RUNGS[g.top]+'</span>';
    box.appendChild(row)});
  const K={};R.forEach(r=>{(K[r.phase]=K[r.phase]||[]).push(r)});const kb=$('kinds');kb.innerHTML='';
  Object.entries(K).map(([k,rs])=>[k,rs,rs.reduce((a,r)=>a+r[W],0)]).sort((a,b)=>b[2]-a[2]).forEach(([k,rs,w])=>{
    const row=document.createElement('div');row.className='row';const byr=RUNGS.map((_,i)=>rs.filter(r=>r.rung==i));
    row.innerHTML=`<div class=t>${k}</div><div><div class=bar style="width:100%"></div></div><div class=v>${fmt(w)} · ${w?pct(rs.filter(r=>r.rung==TOP).reduce((a,r)=>a+r[W],0)/w):'–'} informed</div>`;
    const bar=row.querySelector('.bar');if(w)byr.forEach((g,i)=>{const gw=g.reduce((a,r)=>a+r[W],0);if(!gw)return;const d=document.createElement('div');
      d.style.cssText=`flex:${gw} 0 0;background-color:var(--r${i})`;hover(d,`<b>${k}</b><br>${RUNGS[i]}: ${fmt(gw)} ${UNIT[W]} (${pct(gw/w)}), ${g.length} deliveries`);bar.appendChild(d)});
    else bar.outerHTML='<span class=ph>none by this weight</span>';kb.appendChild(row)});
  const bh=$('beh');bh.innerHTML='';const STRONG=['observed','challenged','delegated'];
  (S.behaviours||[]).filter(wi=>inScope(S,wi.id)).forEach(wi=>{const bs=wi.behaviours||[],chk=bs.filter(b=>b.evidence.some(e=>STRONG.includes(e))).length,sp=bs.filter(b=>b.evidence.includes('specified')).length;
    let h=`<div class=bh>${esc(wi.id)} ${esc(S.titles[wi.id])} <span class=ph>${bs.length} behaviours · ${chk} checked · ${sp} specified by you · ${bs.filter(b=>!b.evidence.some(e=>STRONG.includes(e))&&!b.evidence.includes('specified')).length} resting on the agent alone</span></div>`;
    bs.forEach(b=>{h+=`<div class=bt><div>${esc(b.text)}</div><div class=ph>${b.origin}</div><div>${b.evidence.map(e=>`<span class="chip ${STRONG.includes(e)?'strong':e=='specified'?'mid':''}">${e.replace('_',' ')}</span>`).join('')}</div></div>`});
    const d=document.createElement('div');d.innerHTML=h;bh.appendChild(d)});
  if(!(S.behaviours||[]).length)bh.innerHTML='<span class=ph>No behaviour pass for this session yet.</span>';
  // scatter
  const sv=$('sc'),Wd=1100,H=360,L=50,B=36,T=10,Rr=20;let all=[];
  Object.entries(DATA).forEach(([s,S2])=>groups(S2).forEach(g=>{if(g.w>0)all.push({s,S:S2,g})}));
  const xmax=Math.log10(Math.max(...all.map(a=>a.g.w))+1),x=v=>L+(Wd-L-Rr)*Math.log10(v+1)/xmax,y=v=>T+(H-T-B)*(1-v);
  let h='';[0,.25,.5,.75,1].forEach(v=>h+=`<line x1=${L} x2=${Wd-Rr} y1=${y(v)} y2=${y(v)} stroke="var(--grid)"/><text x=${L-6} y=${y(v)+4} text-anchor=end>${pct(v)}</text>`);
  for(let p=0;p<=xmax;p++)h+=`<text x=${x(10**p-1)} y=${H-B+16} text-anchor=middle>${fmt(10**p)}</text>`;
  h+=`<text x=${(Wd+L)/2} y=${H-4} text-anchor=middle>work item size, ${UNIT[W]} (log scale)</text><text x=12 y=${T+8}>share informed</text>`;
  sv.innerHTML=h;
  all.sort((a,b)=>(a.s==sel.value)-(b.s==sel.value)).forEach(a=>{const c=document.createElementNS('http://www.w3.org/2000/svg','circle'),on=a.s==sel.value;
    c.setAttribute('cx',x(a.g.w));c.setAttribute('cy',y(a.g.inf/a.g.w));c.setAttribute('r',on?6:4.5);
    c.setAttribute('fill',on?'var(--r3)':'none');c.setAttribute('stroke',on?'var(--surface)':'#9a998f');c.setAttribute('stroke-width',on?2:1.2);
    hover(c,`<b>${esc(a.g.id)} ${esc(a.S.titles[a.g.id])}</b><br>${a.s} · ${a.S.group}<br>${fmt(a.g.w)} ${UNIT[W]}, ${pct(a.g.inf/a.g.w)} informed<br>highest response: ${RUNGS[a.g.top]}`);sv.appendChild(c)});
}
sel.onchange=draw;$('scope').onchange=draw;document.querySelectorAll('.seg button').forEach(b=>b.onclick=()=>{W=b.dataset.w;draw()});draw();
</script>"""


def main() -> None:
    data = {}
    for pattern, prefix, group in jp.SAMPLE:
        labels = json.loads((jp.OUT / f"{prefix}.labels.json").read_text())
        data[prefix] = {"group": group, **session(jp.find(pattern, prefix), labels)}
        bfile = jp.OUT / f"{prefix}.behaviours.json"
        if bfile.exists():
            data[prefix]["behaviours"] = json.loads(bfile.read_text()).get("work_items", [])
        sfile = jp.OUT / f"{prefix}.scope.json"
        if sfile.exists():
            import scope_pass as sp
            data[prefix]["scope"] = {w["id"]: {"type": w["type"], "proto": bool(w.get("prototyping")),
                                               "else": bool(w.get("built_elsewhere")), "in": sp.in_scope(w),
                                               "why": w.get("why", "")}
                                     for w in json.loads(sfile.read_text())["work_items"]}
        runs = data[prefix]["runs"]
        tot = sum(r["lines"] for r in runs) or 1
        print(prefix, "runs", len(runs), "lines", tot, "informed by lines %.2f" %
              (sum(r["lines"] for r in runs if r["rung"] == TOP) / tot))
    page = PAGE.replace("__DATA__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
    page = page.replace("__RUNGS__", json.dumps(RUNGS))
    out = jp.OUT / "coverage.html"
    out.write_text(page)
    print("page:", out)


if __name__ == "__main__":
    main()
