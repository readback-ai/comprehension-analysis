// PROTOTYPE shared helpers for the standalone pages. Loads after data.js (window.PROJECT, window.META).
// Three levels everywhere in overviews: 2 = checked by you, 1 = checked by AI only, 0 = unchecked.
const P = window.PROJECT, M = window.META;
const LEVELS = ['Unchecked', 'Checked by AI only', 'Checked by you'];
const LEVEL_COLOR = ['#b5b3aa', '#eda100', '#2a78d6'];   // unchecked, AI only, you (validated to be told apart)
const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const pct = x => Math.round(100 * x) + '%';
const fmt = n => Math.round(n).toLocaleString();
const day = ts => ts ? new Date(ts * 1000).toISOString().slice(0, 10) : '';
const levelOf = band => band >= M.inspected ? 2 : band >= M.rank.ai_reviewed ? 1 : 0;
const KIND = {}; Object.keys(M.rank).forEach(k => KIND[k] = M.bands[M.rank[k]]);   // evidence kind -> band name
const AFTER = new Set(M.after);
const BASIS = {own_reading: 'from your own reading of the code', own_run: 'from running it or seeing its output',
  agent_message: 'reacting to the agent’s message', relayed: 'relayed from another reviewer', unclear: ''};

// One line of one file, for judge run 'a' or 'b'.
// Returns null for a blank line; {other:'h'|'x'|'d'|'s'} for human-written / agent with no session here /
// comment or docstring / support code; else {band, level, early, part, idx} where early is the band an
// earlier version of the line had when that was stronger (the line was rewritten after it was inspected).
function lineInfo(f, i, run) {
  if (!f.src[i].trim()) return null;
  const c = f.cls[i];
  if (c < 0) return {other: c === -1 ? 'h' : 'x'};
  if (f.doc && f.doc[i]) return {other: 'd'};
  const part = f.parts[c];
  if (part.role !== 'behaviour') return {other: 's', part, idx: c};
  let prim = 0, early = 0;
  for (const e of part[run].ev) {
    const r = M.rank[e.kind];
    if (!AFTER.has(e.kind) || e.t > f.w1[i]) prim = Math.max(prim, r);
    else if (e.t > f.w0[i]) early = Math.max(early, r);
  }
  if (!prim) prim = part[run].told ? 1 : 0;
  const pr = f.pr[i] ? P.prs[f.pr[i]] : null;
  if (prim < M.rank.ai_reviewed && pr && pr.ai) prim = M.rank.ai_reviewed;
  return {band: prim, level: levelOf(prim), early: early > prim ? early : null, part, idx: c};
}
const OTHER_NAME = {h: 'human-written', x: 'agent-written, no session on this computer', d: 'comment or docstring', s: 'support code'};

// Per-part numbers for a run: [{file, part, idx, area, lines, lv:[nobody, ai, you], first, last, stale, bands:{band:lines}}]
// lines counts behaviour lines only; first/last are 0-based line indexes of the part in the file.
function partStats(run) {
  const out = [];
  for (const f of P.files) {
    const acc = new Map();
    f.src.forEach((_, i) => {
      const li = lineInfo(f, i, run);
      if (!li || li.other) return;
      let a = acc.get(li.idx);
      if (!a) acc.set(li.idx, a = {file: f, part: li.part, idx: li.idx, area: li.part.area, lines: 0, lv: [0, 0, 0], first: i, last: i, stale: 0, bands: {}});
      a.lines++; a.lv[li.level]++; (a.at || (a.at = [])).push(i); a.last = i; a.bands[li.band] = (a.bands[li.band] || 0) + 1; if (li.early != null) a.stale++;
    });
    out.push(...acc.values());
  }
  return out;
}
// Per-area numbers: [{i, name, about, lines, lv, parts:[partStats rows], files:[paths]}], largest first.
function areaStats(run, filter) {
  const rows = P.areas.map((a, i) => ({i, name: a.name, about: a.about, lines: 0, lv: [0, 0, 0], parts: [], files: new Set()}));
  for (const p of partStats(run)) {
    if (filter && !filter(p)) continue;
    const r = rows[p.area] || rows[rows.length - 1];
    r.lines += p.lines; p.lv.forEach((v, k) => r.lv[k] += v); r.parts.push(p); r.files.add(p.file.path);
  }
  rows.forEach(r => r.files = [...r.files]);
  return rows.filter(r => r.lines).sort((a, b) => b.lines - a.lines);
}
const isCore = p => p.file.kind === 'core_logic';
const isTest = p => p.file.kind === 'test';
const turnOf = e => P.turns.find(t => t.s === e.s && t.n === e.n);
const fileByPath = path => P.files.find(f => f.path === path);
const dominantBand = bands => +Object.entries(bands).sort((a, b) => b[1] - a[1])[0][0];
// A three-level stacked bar as HTML. lv = [nobody, ai, you]; drawn you, AI, nobody from the left.
function levelBar(lv, width) {
  const tot = lv[0] + lv[1] + lv[2] || 1;
  return `<span class="lvbar" style="display:inline-flex;gap:2px;height:10px;width:${width || 160}px;vertical-align:middle">` +
    [2, 1, 0].filter(k => lv[k]).map(k => `<i title="${LEVELS[k]}: ${fmt(lv[k])} lines (${pct(lv[k] / tot)})" style="display:block;flex:${lv[k]} 0 0;min-width:2px;background:${LEVEL_COLOR[k]};border-radius:2px"></i>`).join('') + '</span>';
}
// Link to the outline reader at a file and part: reader.html#<path>::<partId>
const readerLink = (path, partId) => 'reader.html#' + encodeURIComponent(path) + (partId ? '::' + encodeURIComponent(partId) : '');

// Where a part's lines actually are, as text: its runs of lines, largest first, e.g. "lines 44–60, 210–230 and 3 more places".
// A part's lines are often not contiguous in the snapshot, so first–last alone overstates it.
function rangeText(p, max) {
  const runs = []; let s0 = null, prev = null;
  for (const i of p.at || []) { if (prev == null || i > prev + 3) { if (s0 != null) runs.push([s0, prev]); s0 = i; } prev = i; }
  if (s0 != null) runs.push([s0, prev]);
  const shown = runs.slice().sort((a, b) => (b[1] - b[0]) - (a[1] - a[0])).slice(0, max || 2).sort((a, b) => a[0] - b[0]);
  const txt = shown.map(r => r[0] === r[1] ? String(r[0] + 1) : (r[0] + 1) + '–' + (r[1] + 1)).join(', ');
  const more = runs.length - shown.length;
  return (runs.length === 1 && runs[0][0] === runs[0][1] ? 'line ' : 'lines ') + txt + (more > 0 ? ` and ${more} more place${more > 1 ? 's' : ''}` : '');
}
