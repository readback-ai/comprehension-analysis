"""The judge pages' HTML. Everything shown comes in as plain values: the routes (app.py) read
the runs and decide what the viewer may see, and no session ID reaches a page. A session's
own page is the rater tool's view of it, with the judge's labels under its messages."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, tzinfo
from html import escape
from urllib.parse import quote

from comprehension_analysis.rater_tool.pages import LAZY_SCRIPT, STYLE, legend, session_view
from comprehension_analysis.rater_tool.proposal import Proposal

JUDGE_STYLE = """
/* The judge pages' own look, over the rater tool's (STYLE).
   - The record is set in a reading serif: what was said in a session, and what the judge
     wrote about it. The pages' own words and controls are in the system's sans.
   - Every voice has a rule of its color down its left side: the human's blue, the agent's
     green and a subagent's purple, as in the rater tool, and yellow for the judge. A yes
     the judge gave is marked in the same yellow, as with a highlighter.
   - The dark bar is these pages' alone. The rater tool's is white: a rater can tell at a
     glance which of the two they are on. */
body.judge-pages { --serif: Charter, "Bitstream Charter", "Iowan Old Style", Cambria, Georgia,
    serif;
  --mono: ui-monospace, "SF Mono", Menlo, Consolas, monospace;
  --bar: #1e2430; --rule: #cfd4dc; --hush: #f4f5f7; --judge: #f2cb4e; --judge-tint: #fff9df;
  --judge-ink: #5c4300; --caution: #d98a12;
  font-size: 15px; line-height: 1.55; -webkit-font-smoothing: antialiased; }
body.judge-pages :focus-visible { outline: 2px solid var(--caution); outline-offset: 2px;
  border-radius: 3px; }

header.bar { display: flex; align-items: center; gap: 20px; padding: 0 28px; min-height: 50px;
  background: var(--bar); border-bottom: 0; }
header.bar .brand { color: #fff; font-weight: 650; font-size: 15px; text-decoration: none;
  letter-spacing: 0.01em; padding: 2px 0; box-shadow: inset 0 -3px 0 var(--judge);
  white-space: nowrap; }
header.bar nav { display: flex; flex-wrap: wrap; gap: 2px; margin-left: auto; }
header.bar nav a { color: #c5ccd8; font-size: 14px; text-decoration: none; padding: 6px 12px;
  border-radius: 6px; }
header.bar nav a:hover { color: #fff; background: rgba(255, 255, 255, 0.08); }
header.bar nav a[aria-current] { color: #fff; background: rgba(255, 255, 255, 0.15); }

main.judge { max-width: 1020px; margin: 0 auto; padding: 30px 28px 96px; flex: none; }
main.judge > h1 { font: 600 30px/1.2 var(--serif); letter-spacing: -0.012em;
  margin: 0 0 10px; }
main.judge h2 { font-size: 20px; font-weight: 650; line-height: 1.3; margin: 44px 0 10px;
  padding-top: 18px; border-top: 1px solid var(--line); scroll-margin-top: 12px; }
main.judge > h2:first-child { margin-top: 0; padding-top: 0; border-top: 0; }
main.judge h3 { font: 600 19px/1.3 var(--serif); margin: 30px 0 8px;
  scroll-margin-top: 12px; }
main.judge p { margin: 10px 0; max-width: 78ch; }
main.judge a { color: inherit; text-decoration-color: #aab1bd; text-decoration-thickness: 1px;
  text-underline-offset: 2px; }
main.judge a:hover { text-decoration-color: currentColor; }
.note { color: var(--muted); font-size: 13.5px; }
.lede { font-size: 15.5px; }
.lede .state { margin-right: 6px; vertical-align: 1px; }
.jump { color: var(--muted); font-size: 13.5px; display: flex; flex-wrap: wrap; gap: 6px 8px;
  align-items: center; max-width: none; }
main.judge .jump a { color: var(--ink); text-decoration: none; padding: 2px 10px;
  border: 1px solid var(--rule); border-radius: 999px; }
main.judge .jump a:hover { border-color: var(--ink); }
.sub { font-weight: 600; font-size: 13.5px; color: #3d434c; margin: 20px 0 4px; }
button + .note, a.go + .note, a.plain + .note { margin-left: 10px; }
/* A session's own header, under the bar: not the bar, whose links are light on dark. */
body.judge-pages > header:not(.bar) a { color: inherit; text-decoration-color: #aab1bd; }
.hidden-labels { color: var(--muted); font-style: italic; }

/* Notices. A caution has an amber rule; something that went wrong, a red one. */
.card { border: 1px solid var(--line); border-radius: 10px; padding: 14px 18px; margin: 16px 0;
  background: var(--paper); }
.card.warn, .card.bad { border: 0; border-left: 4px solid var(--caution);
  border-radius: 0 8px 8px 0; background: var(--mark-tint); padding: 12px 18px; }
.card.bad { border-left-color: #c8372d; background: #fdf1f0; }
.card ul { margin: 6px 0 2px; padding-left: 20px; }
.checks { list-style: none; padding: 0; margin: 8px 0 10px; }
.checks li { padding: 3px 0 3px 26px; position: relative; }
.checks li::before { position: absolute; left: 2px; font-weight: 700; }
.checks li.ok::before { content: "\\2713"; color: #2d6a3e; }
.checks li.missing::before { content: "\\2717"; color: var(--alert); }
.checks li.optional::before { content: "\\2013"; color: var(--muted); }

/* Where a run stands. */
.state { display: inline-flex; align-items: center; gap: 6px; font-size: 12.5px;
  font-weight: 600; padding: 2px 10px 2px 9px; border-radius: 999px; line-height: 18px;
  white-space: nowrap; }
.state::before { content: ""; width: 7px; height: 7px; border-radius: 50%;
  background: currentColor; }
.state.running { background: #e4ecff; color: #1f4fae; }
.state.finished { background: #e3f3e8; color: #1f6a3a; }
.state.cut-short, .state.interrupted, .state.part-read { background: #fff1d6;
  color: #8a5300; }
.state.failed { background: #fdecea; color: #a12a22; }
.state.by-hand { background: #eceff3; color: #3d434c; }
@media (prefers-reduced-motion: no-preference) {
  .state.running::before { animation: going 1.4s ease-in-out infinite; }
  @keyframes going { 50% { opacity: 0.25; } } }

/* What a run cost: the money first, the counts after it. */
.figures { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 12px 40px;
  margin: 20px 0 16px; padding: 16px 0 14px; border-top: 1px solid var(--line);
  border-bottom: 1px solid var(--line); }
.figure b { display: block; font-size: 22px; font-weight: 600; line-height: 1.2;
  font-variant-numeric: tabular-nums; }
.figure:first-child b { font-size: 32px; letter-spacing: -0.01em; }
.figure span { font-size: 12.5px; color: var(--muted); }
main.judge .figures + h2 { border-top: 0; padding-top: 0; margin-top: 30px; }

/* Forms. */
form .field { margin: 20px 0; }
form .field > label, form legend { font-weight: 650; font-size: 16px; display: block;
  margin-bottom: 6px; padding: 0; }
fieldset { border: 0; padding: 0; margin: 22px 0; }
label.pick { display: block; width: fit-content; min-width: min(340px, 100%);
  box-sizing: border-box; font-weight: 400; margin: 1px -10px; padding: 5px 10px;
  border-radius: 7px; cursor: pointer; }
label.pick:hover { background: var(--hush); }
label.pick:has(input:checked) { background: #eceff3; }
label.pick.off { color: var(--muted); cursor: default; }
label.pick.off:hover { background: none; }
td label.pick { margin: 0; padding: 0; min-width: 0; white-space: nowrap; }
td label.pick:hover, td label.pick:has(input:checked) { background: none; }
tr:has(td input:checked) td { background: #f3f5f8; }
p > label.pick { margin-bottom: 6px; }
input[type=checkbox], input[type=radio] { accent-color: var(--ink); width: 15px; height: 15px;
  margin: 0 7px 0 0; vertical-align: -2px; }
select, input, textarea { font: inherit; }
select, input[type=text], input[type=number], textarea { border: 1px solid var(--rule);
  border-radius: 7px; padding: 6px 10px; background: var(--paper); color: var(--ink); }
select { max-width: 100%; }
textarea { width: 100%; max-width: 560px; box-sizing: border-box; }
input[type=file]::file-selector-button { font: inherit; color: var(--ink);
  background: var(--paper); border: 1px solid var(--rule); border-radius: 7px;
  padding: 6px 13px; margin-right: 12px; cursor: pointer; }
button.go, a.go, main.judge a.go { background: var(--ink); color: #fff;
  border: 1px solid var(--ink); border-radius: 7px; padding: 8px 17px; font-weight: 600;
  cursor: pointer; text-decoration: none; display: inline-block; }
button.go:hover, a.go:hover { background: #000; }
button.go[disabled] { background: #c3c8d0; border-color: #c3c8d0; cursor: not-allowed; }
button.plain, a.plain, main.judge a.plain { background: var(--paper);
  border: 1px solid var(--rule); border-radius: 7px; padding: 6px 13px; cursor: pointer;
  color: var(--ink); text-decoration: none; display: inline-block; }
button.plain:hover, a.plain:hover { border-color: var(--ink); }
form.inline { display: inline; }

/* The ways to add a session, at the top of their page. */
.ways { display: flex; flex-wrap: wrap; gap: 8px; margin: 12px 0 8px; max-width: none; }
main.judge .ways a.plain { padding: 9px 15px; font-weight: 600; }

/* Finding a session on this machine by its project's name. */
form.finder { display: flex; gap: 8px; margin: 8px 0 4px; }
form.finder input[type=search] { flex: 1; max-width: 420px; border: 1px solid var(--rule);
  border-radius: 7px; padding: 8px 12px; background: var(--paper); }
.project { margin: 18px 0 6px; }
.project > b { font-size: 15.5px; }
main.judge .project table { margin: 4px 0 0; }
main.judge .project td { padding-top: 6px; padding-bottom: 6px; }
main.judge .project td:first-child { white-space: nowrap; }
td.starts { font: 14.5px/1.5 var(--serif); width: 62%; }

/* Tables: flush with the text's edge, quiet headings, figures in line. */
main.judge table { margin: 8px 0 18px; }
main.judge th, main.judge td { padding: 9px 22px 9px 0; vertical-align: top;
  border-bottom-color: var(--line); font-size: 14px; }
main.judge th { font-size: 12.5px; font-weight: 600; color: var(--muted);
  vertical-align: bottom; border-bottom-color: var(--rule); padding-top: 4px;
  padding-bottom: 6px; }
main.judge th:last-child, main.judge td:last-child { padding-right: 0; }
td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }
table.wide { width: 100%; }
pre.log { max-height: 260px; overflow: auto; background: var(--hush);
  border: 1px solid var(--line); border-radius: 8px; padding: 12px 14px;
  font: 12.5px/1.65 var(--mono); }
pre.score { font: 12px/1.5 var(--mono); overflow-x: auto; white-space: pre; padding: 12px 14px;
  border-radius: 8px; }
.explained { margin: 8px 0 12px; padding-left: 12px; border-left: 3px solid var(--judge); }
.explained .text, .why .text { font: 14.5px/1.55 var(--serif); color: #26282c; }

/* A label's row: its values, then the words it is about, each voice with its rule, and the
   judge's reasons. */
main.judge tr.unit td { border-bottom: 0; border-top: 1px solid var(--rule); padding-top: 13px;
  padding-bottom: 5px; }
main.judge tbody tr.unit:first-child td { border-top: 0; }
main.judge tr.about td { padding-top: 0; padding-bottom: 16px; border-bottom: 0; }
mark { background: var(--judge); color: var(--judge-ink); font-weight: 650; padding: 1px 8px;
  border-radius: 4px; }
td.no { color: var(--muted); }
a.at, main.judge a.at { font: 600 13px/1 var(--mono); text-decoration: none;
  background: #eceff3; padding: 3px 7px; border-radius: 5px; white-space: nowrap; }
main.judge a.at:hover { background: var(--ink); color: #fff; }
.quote { display: grid; grid-template-columns: 136px minmax(0, 1fr); gap: 12px; margin: 7px 0;
  align-items: baseline; }
.quote .who { color: var(--muted); font-size: 12.5px; text-align: right; }
.quote .words { font: 15.5px/1.55 var(--serif); overflow-wrap: anywhere; padding: 3px 12px;
  border-left: 3px solid var(--tool); }
.quote.human .words { border-left-color: var(--human); background: var(--human-tint);
  border-radius: 0 6px 6px 0; }
.quote.agent .words { border-left-color: var(--agent); }
.quote.subagent .words { border-left-color: var(--subagent); }
.quote > i { color: var(--muted); font-size: 13.5px; }
details.reasons { margin: 6px 0 0 148px; font-size: 13.5px; }
details.reasons > summary { color: var(--muted); }
details.reasons > summary:hover { color: var(--ink); }
.why { margin: 8px 0 10px; padding-left: 12px; border-left: 3px solid var(--judge); }
.unread { color: #6b4200; background: var(--mark-tint); border-left: 3px solid var(--caution);
  padding: 6px 14px; border-radius: 0 6px 6px 0; }
main.judge p.unread { max-width: none; }
details.key { margin: 12px 0 18px; border: 1px solid var(--line); border-radius: 10px;
  padding: 10px 16px; }
details.key > summary { font-weight: 650; }
details.key[open] > summary { margin-bottom: 6px; }
details.key > p { margin: 4px 0; }
details.key td, details.key th { vertical-align: top; }
main.judge details > summary { cursor: pointer; }

/* The judge's labels under a message, on a session's own page. */
.judged { margin: 9px 0 2px; padding: 6px 12px 7px; border: 0;
  border-left: 3px solid var(--judge); border-radius: 0 6px 6px 0;
  background: var(--judge-tint); font-size: 13.5px; }
.judged .by { font-weight: 700; font-size: 12.5px; color: var(--judge-ink);
  margin-right: 12px; }
.judged .lab { display: inline-block; margin-right: 16px; }
.judged .lab b { font-weight: 650; }
.judged details { margin-top: 4px; }
.judged details > summary { color: var(--judge-ink); }
header .marks { font-size: 12px; color: var(--muted); margin-top: 4px; }
header .marks a { margin-right: 6px; }
.msg:target { box-shadow: 0 0 0 2px var(--mark); }

/* An oversight map's own pages, in a frame under the bar: the prototype's look is its own,
   and the strip above it is the way back. */
body.judge-pages.framed { height: 100vh; display: flex; flex-direction: column; }
.mapbar { display: flex; align-items: center; flex-wrap: wrap; gap: 4px 18px; padding: 7px 28px;
  border-bottom: 1px solid var(--line); background: var(--paper); font-size: 14px; }
.mapbar a { color: inherit; text-decoration: none; }
.mapbar > a:first-child:hover { text-decoration: underline; }
.mapbar nav { display: flex; gap: 2px; }
.mapbar nav a { padding: 4px 11px; border-radius: 6px; }
.mapbar nav a:hover { background: var(--hush); }
.mapbar nav a[aria-current] { background: #eceff3; font-weight: 600; }
.mapbar .out { margin-left: auto; color: var(--muted); font-size: 13px; }
.mapbar .out:hover { color: var(--ink); }
iframe.map { flex: 1; min-height: 0; width: 100%; border: 0; background: #fff; }
form .field input[type=text] { width: min(560px, 100%); box-sizing: border-box; }
form .field .note { margin: 6px 0 0; }

/* A project's pages: the strip under the bar with its name and its pages side by side, the
   map first; the line that says whose answers a map holds; and the one form a project is
   analyzed with. */
.projbar { display: flex; align-items: stretch; flex-wrap: wrap; gap: 0 12px; padding: 0 28px;
  min-height: 44px; border-bottom: 1px solid var(--line); background: var(--paper);
  font-size: 14px; position: relative; z-index: 2; }
.projbar > a, .projbar > b, .projbar > span { display: flex; align-items: center; }
.projbar a { color: inherit; text-decoration: none; }
.projbar .up { color: var(--muted); }
.projbar .up:hover { color: var(--ink); text-decoration: underline; }
.projbar .sep { color: var(--muted); margin: 0 -5px; }
.projbar > b { font-size: 15px; font-weight: 650; }
.projbar .tag { margin: 0; align-self: center; }
.projbar nav { display: flex; align-items: stretch; gap: 2px; margin-left: 14px; }
.projbar nav a { display: flex; align-items: center; gap: 6px; padding: 0 12px; min-height: 44px;
  color: #3d434c; white-space: nowrap; }
.projbar nav a:hover { color: var(--ink); background: var(--hush); }
.projbar nav a[aria-current] { color: var(--ink); font-weight: 650;
  box-shadow: inset 0 -3px 0 var(--judge); }
.projbar nav .count { font-size: 12px; font-weight: 400; color: var(--muted);
  font-variant-numeric: tabular-nums; }
details.again { margin-left: auto; align-self: center; position: relative; }
details.again > summary { list-style: none; cursor: pointer; padding: 4px 12px;
  border: 1px solid var(--rule); border-radius: 7px; }
details.again > summary::-webkit-details-marker { display: none; }
details.again > summary:hover, details.again[open] > summary { border-color: var(--ink); }
details.again .pop { position: absolute; right: 0; top: calc(100% + 8px);
  width: min(340px, calc(100vw - 28px)); box-sizing: border-box; background: var(--paper);
  border: 1px solid var(--rule); border-radius: 10px; padding: 16px 18px 12px;
  box-shadow: 0 10px 28px rgba(20, 24, 32, 0.16); }
details.again .pop .note { margin: 10px 0 0; }
form.analyze { display: flex; flex-wrap: wrap; align-items: center; gap: 12px 18px;
  margin: 22px 0 10px; }
details.again form.analyze { margin: 0; }
form.analyze label { font-weight: 400; display: inline-flex; align-items: center; gap: 8px; }
form.analyze label.also { gap: 0; cursor: pointer; }
.mapline { display: flex; flex-wrap: wrap; align-items: center; gap: 2px 18px; padding: 5px 28px;
  font-size: 13px; color: var(--muted); background: var(--hush);
  border-bottom: 1px solid var(--line); }
.mapline a { color: inherit; text-decoration-color: #aab1bd; text-underline-offset: 2px; }
.mapline a:hover { color: var(--ink); }
.mapline .by { color: var(--ink); }
.mapline .says { color: var(--judge-ink); }
.mapline .out { margin-left: auto; }
main.judge.start { max-width: 720px; padding-top: 56px; }
main.judge.start > h1 { font-size: 32px; margin-bottom: 14px; }
main.judge.start .lede { font-size: 16.5px; }
details.said { margin-top: 20px; font-size: 14px; }
details.said > summary { color: var(--muted); }
details.said > summary:hover { color: var(--ink); }
details.said > p { margin: 8px 0; }

/* The front: the list of projects, a project's sessions, and where a page came from. */
.crumb { font-size: 13.5px; color: var(--muted); margin: 0 0 6px; }
main.judge .crumb a { text-decoration: none; }
main.judge .crumb a:hover { text-decoration: underline; }
.choices { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 16px;
  margin: 24px 0 10px; }
.choice { display: flex; flex-direction: column; border: 1px solid var(--rule);
  border-radius: 10px; padding: 18px 20px 20px; background: var(--paper); }
main.judge .choice h2 { font: 600 21px/1.25 var(--serif); margin: 0 0 8px; padding: 0;
  border: 0; }
main.judge .choice p { margin: 0 0 12px; }
main.judge .choice p.does { flex: 1; }
main.judge .choice p:last-child { margin-bottom: 0; }
main.judge p.needs { margin: 16px 0 0; max-width: 88ch; color: #3d434c; font-size: 14px; }
.needs .ok::before, .needs .missing::before { font-weight: 700; margin-right: 6px; }
.needs .ok::before { content: "\\2713"; color: #2d6a3e; }
.needs .missing::before { content: "\\2717"; color: var(--alert); }
form.filter { margin: 14px 0 4px; }
form.filter input[type=search] { width: min(420px, 100%); box-sizing: border-box;
  border: 1px solid var(--rule); border-radius: 7px; padding: 8px 12px;
  background: var(--paper); }
main.judge table.projects td:first-child a { font-weight: 600; font-size: 15px;
  text-decoration: none; }
main.judge table.projects td:first-child a:hover { text-decoration: underline; }
main.judge table.projects tr:hover td { background: var(--hush); }
table.logs td:first-child { white-space: nowrap; }
table.logs td.act { text-align: right; white-space: nowrap; }
table.logs td.starts { width: 46%; }
table.logs td.where { min-width: 130px; }
p.calls { display: flex; flex-wrap: wrap; align-items: center; gap: 10px 14px; }
p.calls label { font-weight: 400; display: inline-flex; align-items: center; gap: 8px; }
button.link { font: inherit; color: inherit; background: none; border: 0; padding: 0;
  cursor: pointer; text-decoration: underline; text-decoration-color: #aab1bd;
  text-decoration-thickness: 1px; text-underline-offset: 2px; }
button.link:hover { text-decoration-color: currentColor; }
.source { margin: 0 0 8px; }
.source + .source { margin-top: 34px; }
.tag { display: inline-block; font-size: 12.5px; font-weight: 600; color: var(--judge-ink);
  background: var(--judge-tint); border: 1px solid #ecd98a; border-radius: 999px;
  padding: 1px 10px; vertical-align: 2px; margin-left: 8px; }
.mapbar .tag { margin-left: 0; vertical-align: 0; }

@media (max-width: 820px) {
  .choices { grid-template-columns: minmax(0, 1fr); }
  header.bar { padding: 6px 14px; gap: 4px 10px; flex-wrap: wrap; }
  header.bar nav { flex-wrap: nowrap; }
  header.bar nav a { padding: 5px 9px; }
  /* A project's sessions, a block each: when, the way to read it, and under them where it
     ran and how it starts. */
  table.logs, table.logs tbody { display: block; }
  table.logs thead tr { display: block; }
  table.logs thead th:not(:first-child) { display: none; }
  table.logs thead th { border: 0; }
  table.logs tbody tr { display: grid; grid-template-columns: minmax(0, 1fr) auto;
    gap: 3px 12px; padding: 10px 0; border-top: 1px solid var(--line); }
  main.judge table.logs td { border: 0; padding: 0; }
  main.judge table.logs td.where, main.judge table.logs td.starts { grid-column: 1 / -1;
    width: auto; min-width: 0; }
  table.logs td.where:empty { display: none; }
  table.logs td.act { grid-row: 1; grid-column: 2; }
  table.logs td.act .note { display: none; }
  .scroll { overflow-x: auto; }
  .projbar { padding: 4px 14px 0; gap: 0 10px; }
  .projbar > a, .projbar > b, .projbar > span { min-height: 34px; }
  .projbar nav { margin-left: 0; width: 100%; overflow-x: auto; }
  .projbar nav a { min-height: 38px; padding: 0 10px; }
  details.again { position: absolute; right: 14px; top: 5px; }
  .mapline { padding: 5px 14px; }
  main.judge.start { padding-top: 30px; }
  main.judge.start > h1 { font-size: 26px; }
  main.judge { padding: 22px 16px 72px; }
  main.judge > h1 { font-size: 25px; }
  main.judge th, main.judge td { padding-right: 12px; }
  .quote { grid-template-columns: minmax(0, 1fr); gap: 2px; }
  .quote .who { text-align: left; }
  details.reasons { margin-left: 0; }
  .figures { gap: 10px 26px; }
}
"""

# The pages as your own machine has them (front.py) have a look of their own over the judge
# pages': Readback Labs', as its website has it. The paper is a cool grey, what can be acted
# on sits on white, and the one blue is the website's: here it means "do this", and in the
# oversight map it means "a person looked". The question a page asks and the record of a
# session are in the reading serif; everything that is operated is in the sans. Both name the
# website's faces first and fall back to the system's: no font is fetched, so opening a page
# asks nothing of another machine. The pages an app hosts keep the look above.
FRONT_STYLE = """
body.front { --page: #f4f6f9; --paper: #fff; --ink: #111c2e; --muted: #46526a; --faint: #6b7890;
  --line: #d6dce6; --rule: #c3ccda; --hush: #edf0f5; --shade: #edf0f5; --blue: #1f47b8;
  --blue-deep: #183a99; --blue-tint: #e8eefb; --blue-edge: #9db8f2; --caution: #b26a00;
  --you: #2a78d6; --ai: #eda100; --nobody: #b5b3aa;
  --serif: "Newsreader", "Iowan Old Style", Charter, "Bitstream Charter", Cambria, Georgia,
    serif;
  --sans: "IBM Plex Sans", system-ui, -apple-system, "Segoe UI", sans-serif;
  --mono: "IBM Plex Mono", ui-monospace, "SF Mono", Menlo, Consolas, monospace;
  font: 16px/1.55 var(--sans); color: var(--ink); background: var(--page);
  color-scheme: light; }
body.front :focus-visible { outline: 2px solid var(--blue); outline-offset: 3px; }
body.front ::selection { background: #cfdcfa; }

/* The bar: the lab's mark and name, which lead home, and the few places that are no
   project's. */
body.front header.bar { background: var(--paper); border-bottom: 1px solid var(--line);
  min-height: 62px; padding: 0 clamp(16px, 4vw, 44px); gap: 14px; }
body.front header.bar .brand { display: inline-flex; align-items: center; gap: 10px;
  color: var(--ink); font: 600 22px/1 var(--serif); letter-spacing: -0.01em; padding: 0;
  box-shadow: none; }
body.front header.bar .brand .mark { color: var(--blue); flex: none; }
body.front header.bar .product { color: var(--muted); font-size: 14.5px; padding-left: 14px;
  border-left: 1px solid var(--line); white-space: nowrap; }
body.front header.bar nav { gap: 6px; }
body.front header.bar nav a { color: var(--ink); font-size: 15px; font-weight: 500;
  padding: 8px 10px; border-radius: 6px; }
body.front header.bar nav a:hover { color: var(--blue); background: none; }
body.front header.bar nav a[aria-current] { color: var(--blue); background: none; }

/* A page of the pages' own. */
body.front main.judge { max-width: 1060px; padding: 40px clamp(16px, 4vw, 44px) 96px; }
body.front main.judge > h1 { font: 600 34px/1.12 var(--serif); letter-spacing: -0.018em;
  margin: 0 0 12px; text-wrap: balance; }
body.front main.judge h2 { font: 600 23px/1.25 var(--serif); letter-spacing: -0.01em;
  margin: 48px 0 10px; padding-top: 22px; }
body.front main.judge h3 { font: 600 19px/1.3 var(--serif); }
body.front main.judge p { max-width: 68ch; }
body.front main.judge a { text-decoration-color: var(--blue-edge); }
body.front main.judge a:hover { color: var(--blue); text-decoration-color: currentColor; }
body.front .note { color: var(--muted); font-size: 14.5px; }
body.front .lede { font-size: 18px; line-height: 1.5; color: var(--muted); }
body.front .crumb { font-size: 14.5px; }

/* What is pressed. One blue button a page; the rest are quiet. */
body.front button.go, body.front a.go, body.front main.judge a.go { background: var(--blue);
  border: 1px solid var(--blue); border-radius: 6px; color: #fff; font: 600 16px/1.2 var(--sans);
  padding: 11px 20px; }
body.front button.go:hover, body.front a.go:hover, body.front main.judge a.go:hover {
  background: var(--blue-deep); border-color: var(--blue-deep); color: #fff; }
body.front button.go[disabled] { background: var(--rule); border-color: var(--rule); }
body.front button.go.big { font-size: 17px; padding: 14px 30px; border-radius: 8px; }
body.front button.plain, body.front a.plain, body.front main.judge a.plain {
  border: 1px solid var(--rule); border-radius: 6px; padding: 9px 16px; font-size: 15px;
  font-weight: 500; }
body.front button.plain:hover, body.front a.plain:hover, body.front main.judge a.plain:hover {
  border-color: var(--blue); color: var(--blue); }
body.front button.link { text-decoration-color: var(--blue-edge); }
body.front button.link:hover { color: var(--blue); }
body.front select, body.front input[type=text], body.front input[type=number],
body.front input[type=search], body.front textarea { border: 1px solid var(--rule);
  border-radius: 6px; padding: 9px 12px; background: var(--paper); color: var(--ink);
  font: inherit; }
body.front input[type=checkbox], body.front input[type=radio] { accent-color: var(--blue);
  width: 17px; height: 17px; }

/* Notices, tables and the rest of what the judge's pages are made of. */
body.front .card:not(.warn, .bad) { border-color: var(--line); border-radius: 10px; }
body.front .card.warn { background: #fff5e0; }
body.front main.judge th { font-size: 13.5px; color: var(--faint); font-weight: 500;
  border-bottom-color: var(--rule); }
body.front main.judge td { font-size: 15px; }
body.front main.judge table.projects tr:hover td { background: var(--paper); }
body.front tr:has(td input:checked) td { background: var(--blue-tint); }
body.front label.pick:hover { background: var(--hush); }
body.front label.pick:has(input:checked) { background: var(--blue-tint); }
body.front td label.pick:hover, body.front td label.pick:has(input:checked) { background: none; }
body.front details.key { background: var(--paper); }
body.front pre.log { background: var(--paper); }
body.front .figures { border-color: var(--line); }
body.front .tag { color: var(--blue); background: var(--blue-tint); border: 0; font-size: 12.5px;
  font-weight: 600; padding: 2px 10px; vertical-align: 2px; }
body.front .scroll { overflow-x: auto; }

/* The model to ask: the two of them side by side, one picked. */
.seg { display: inline-flex; gap: 3px; padding: 3px; border-radius: 8px; background: var(--hush);
  border: 1px solid var(--line); }
.seg label { position: relative; padding: 7px 18px; border-radius: 6px; cursor: pointer;
  font-weight: 500; color: var(--muted); }
.seg input { position: absolute; opacity: 0; inset: 0; margin: 0; width: auto; height: auto;
  cursor: pointer; }
.seg label:has(input:checked) { background: var(--paper); color: var(--ink);
  box-shadow: 0 0 0 1px var(--rule), 0 1px 2px rgba(17, 28, 46, 0.08); }
.seg label:has(input:focus-visible) { outline: 2px solid var(--blue); outline-offset: 2px; }

/* The first page: the question, the three steps, and the one large button. */
body.front main.home { max-width: 940px; padding-top: 56px; }
body.front main.home > h1 { font-size: clamp(34px, 5.4vw, 52px); line-height: 1.06;
  letter-spacing: -0.022em; max-width: 15em; margin-bottom: 18px; }
body.front main.home > .lede { font-size: 19px; max-width: 36em; }
/* The steps. On the first page each says what it is. On the pages of a step they are a
   strip, with the one a page is at in ink and the ones behind it ticked. */
ol.steps { list-style: none; counter-reset: step; display: flex; flex-wrap: wrap; gap: 6px 28px;
  margin: 0 0 30px; padding: 0; font-size: 14.5px; color: var(--faint); }
ol.steps li { counter-increment: step; display: flex; align-items: center; gap: 9px; }
ol.steps li::before { content: counter(step); flex: none; width: 24px; height: 24px;
  border-radius: 50%; border: 1.5px solid var(--rule); box-sizing: border-box; display: grid;
  place-items: center; font-size: 13px; font-weight: 600; }
ol.steps b { font-weight: 500; }
ol.steps li[aria-current] { color: var(--ink); }
ol.steps li[aria-current] b { font-weight: 600; }
ol.steps li[aria-current]::before { background: var(--blue); border-color: var(--blue);
  color: #fff; }
ol.steps li.done::before { content: "\\2713"; border-color: var(--blue); color: var(--blue); }
ol.steps.told { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 0;
  margin: 36px 0 30px; background: var(--paper); border: 1px solid var(--line);
  border-radius: 12px; color: var(--muted); font-size: 15px; line-height: 1.5; }
ol.steps.told li { display: block; padding: 22px 24px 24px; }
ol.steps.told li + li { border-left: 1px solid var(--line); }
ol.steps.told li::before { width: 30px; height: 30px; font-size: 15px; border-color: var(--blue);
  color: var(--blue); margin-bottom: 12px; }
ol.steps.told b { display: block; color: var(--ink); font-size: 17.5px; font-weight: 600;
  margin-bottom: 4px; }
body.front main.judge p.begin { display: flex; flex-wrap: wrap; gap: 12px 14px; margin: 0 0 12px;
  max-width: none; }
body.front main.judge a.go.big, body.front main.judge a.plain.big { display: inline-flex;
  align-items: center; gap: 10px; font-size: 18px; font-weight: 600; padding: 16px 30px;
  border-radius: 8px; }
body.front main.judge .shelf-title { font: 600 15px/1.3 var(--sans); letter-spacing: 0;
  color: var(--muted); margin: 44px 0 0; padding: 0; border: 0; }

/* The first step: the projects to choose from, each with its newest sessions. */
body.front main.judge.choose { max-width: 900px; }
body.front main.judge.choose > .lede { max-width: 40em; margin-bottom: 26px; }
body.front main.choose form.filter { display: flex; gap: 8px; margin: 0 0 14px; }
body.front main.choose form.filter input[type=search] { width: min(320px, 100%); }
.picks { list-style: none; margin: 0; padding: 0; background: var(--paper);
  border: 1px solid var(--line); border-radius: 12px; }
.picks > li { padding: 18px 20px 16px; }
.picks > li + li { border-top: 1px solid var(--line); }
.picks .which { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 16px; }
.picks .name { flex: 1 1 200px; min-width: 0; }
.picks .name b { font-size: 18.5px; font-weight: 600; overflow-wrap: anywhere; }
.picks .name small { display: block; font-size: 14px; color: var(--muted); }
.picks .meta { color: var(--muted); font-size: 15px; white-space: nowrap; }
.picks .has { font-size: 13px; font-weight: 600; padding: 3px 11px; border-radius: 999px;
  white-space: nowrap; background: var(--blue-tint); color: var(--blue); }
.picks .has.running { background: #fff1d6; color: #8a5300; }
.picks .has.part { background: var(--hush); color: var(--muted); }
body.front main.judge .picks a.go { padding: 9px 22px; }
.picks .files { list-style: none; margin: 12px 0 0; padding: 0; }
.picks .files li { display: grid; grid-template-columns: 150px minmax(0, 1fr); gap: 2px 16px;
  align-items: baseline; padding: 5px 0; border-top: 1px dashed var(--line); }
.picks .files li:first-child { border-top: 0; }
body.front .picks .files .when { color: var(--muted); font-size: 14px;
  font-variant-numeric: tabular-nums; }
.picks .files .starts { font: 15.5px/1.45 var(--serif); overflow-wrap: anywhere; }
.picks .files .starts.none { font: 14.5px/1.45 var(--sans); color: var(--faint); }
.picks .files li.rest { display: block; color: var(--faint); font-size: 14px; }
.picks > li.apart { background: #fafbfd; border-radius: 0 0 11px 11px; }
.picks > li.apart:only-child { border-radius: 11px; }
.picks > li.apart .name b { color: var(--muted); }
body.front main.judge .picks p.nomap { margin: 8px 0 0; color: var(--muted); font-size: 15px;
  line-height: 1.5; max-width: 66ch; }
body.front main.judge .picks a.plain { padding: 9px 22px; }
body.front main.choose h2 { font: 600 21px/1.25 var(--serif); margin: 44px 0 0; padding: 0;
  border: 0; }
body.front main.choose .drop { margin: 14px 0 0; }
/* Choosing a project is what this page is for: the way in for a file is the quieter one. */
main.choose .drop .upload { background: var(--paper); color: var(--blue);
  box-shadow: inset 0 0 0 1.5px var(--blue); font-size: 16.5px; padding: 13px 24px; }
main.choose .drop .upload:hover { background: var(--blue-tint); }
main.choose .drop.busy .upload { box-shadow: inset 0 0 0 1.5px var(--rule); color: var(--faint);
  background: var(--paper); }
.lv { white-space: nowrap; color: var(--ink); }
.lv::before { content: ""; display: inline-block; width: 0.62em; height: 0.62em;
  border-radius: 2px; margin-right: 0.36em; background: var(--nobody); }
.lv.you::before { background: var(--you); }
.lv.ai::before { background: var(--ai); }
.drop { display: flex; flex-wrap: wrap; align-items: center; gap: 14px 26px; margin: 32px 0 46px;
  padding: 26px 28px; background: var(--paper); border: 1.5px dashed var(--blue-edge);
  border-radius: 12px; }
.drop.over { border-style: solid; border-color: var(--blue); background: var(--blue-tint); }
.drop .upload { position: relative; display: inline-flex; align-items: center; gap: 10px;
  padding: 16px 30px; border-radius: 8px; background: var(--blue); color: #fff;
  font: 600 18px/1.2 var(--sans); cursor: pointer; }
.drop .upload:hover { background: var(--blue-deep); }
.drop .upload:focus-within { outline: 2px solid var(--blue); outline-offset: 3px; }
.drop .upload input { position: absolute; inset: 0; width: 100%; height: 100%; margin: 0;
  opacity: 0; cursor: pointer; }
.drop.busy .upload { background: var(--rule); pointer-events: none; }
body.front main.judge .drop .how { flex: 1 1 270px; margin: 0; color: var(--muted);
  font-size: 15px; line-height: 1.45; }
.drop .how b { display: block; color: var(--ink); font-size: 16.5px; font-weight: 600;
  margin-bottom: 2px; }
.drop .sent { flex-basis: 100%; list-style: none; margin: 4px 0 0; padding: 14px 0 0;
  border-top: 1px solid var(--line); font-size: 15px; }
.drop .sent li { padding: 3px 0 3px 22px; position: relative; overflow-wrap: anywhere; }
.drop .sent li::before { content: "\\2026"; position: absolute; left: 0; color: var(--faint);
  font-weight: 700; }
.drop .sent li.ok::before { content: "\\2713"; color: #1f6b3a; }
.drop .sent li.bad::before { content: "\\2717"; color: #8c2f2f; }
body.front form.filter { margin: 0; }
body.front form.filter input[type=search] { width: min(260px, 100%); padding: 7px 12px;
  font-size: 15px; }
.shelf { list-style: none; margin: 12px 0 0; padding: 0; background: var(--paper);
  border: 1px solid var(--line); border-radius: 12px; overflow: hidden; }
.shelf li + li { border-top: 1px solid var(--line); }
body.front main.judge .shelf a.row { display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto 18px; align-items: center; gap: 4px 20px;
  padding: 17px 20px; color: inherit; text-decoration: none; }
body.front main.judge .shelf a.row:hover { background: #f9fafc; color: inherit; }
.shelf .name b { font-size: 17.5px; font-weight: 600; overflow-wrap: anywhere; }
.shelf .name small { display: block; font-size: 14px; color: var(--muted); }
.shelf .meta { color: var(--muted); font-size: 15px; text-align: right; }
.shelf .has { font-size: 13px; font-weight: 600; padding: 3px 11px; border-radius: 999px;
  white-space: nowrap; background: var(--blue-tint); color: var(--blue); }
.shelf .has.running { background: #fff1d6; color: #8a5300; }
.shelf .has.part { background: var(--hush); color: var(--muted); }
.shelf .go-to { color: #aab6cc; grid-column: 4; }
.shelf a.row:hover .go-to { color: var(--blue); }
.shelf a.row:hover .name b { color: var(--blue); }
body.front main.judge p.more { margin: 22px 0 0; color: var(--muted); }

/* A project's strip: where it is, its pages side by side, and what its map is. */
body.front .projbar { padding: 0 clamp(16px, 4vw, 44px); min-height: 52px; gap: 0 12px;
  font-size: 15px; border-bottom-color: var(--line); flex-wrap: nowrap; }
body.front .projbar .up { color: var(--muted); flex: none; }
body.front .projbar .up:hover { color: var(--blue); text-decoration: none; }
body.front .projbar .sep { color: #aab6cc; flex: none; }
body.front .projbar > b { display: block; align-self: center; min-width: 3ch; max-width: 26ch;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  font: 600 19px/1.4 var(--serif); letter-spacing: -0.01em; }
body.front .projbar .tag { flex: none; }
body.front .projbar nav { margin-left: 18px; gap: 4px; flex: none; }
body.front .projbar nav a { min-height: 52px; padding: 0 12px; color: var(--muted);
  font-weight: 500; }
body.front .projbar nav a:hover { color: var(--blue); background: none; }
body.front .projbar nav a[aria-current] { color: var(--ink); font-weight: 600;
  box-shadow: inset 0 -3px 0 var(--blue); }
body.front .projbar nav .count { font-size: 12.5px; color: var(--faint); }
body.front .projbar .made { display: block; align-self: center; margin-left: auto; min-width: 0;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--muted);
  font-size: 14px; }
body.front .projbar .says { display: block; align-self: center; min-width: 0; overflow: hidden;
  text-overflow: ellipsis; white-space: nowrap; color: var(--caution); font-size: 14px; }
.projbar .made + details.again, .projbar .says + details.again { margin-left: 0; }
body.front details.again { flex: none; }
body.front details.again > summary { padding: 7px 14px; border-radius: 6px; font-weight: 500;
  border-color: var(--rule); background: var(--paper); }
body.front details.again > summary:hover, body.front details.again[open] > summary {
  border-color: var(--blue); color: var(--blue); }
body.front details.again .pop { width: min(380px, calc(100vw - 28px)); padding: 18px 20px 14px;
  border-color: var(--line); border-radius: 12px; box-shadow: 0 14px 34px rgba(17, 28, 46, 0.16); }
body.front details.again form.analyze { gap: 12px; margin: 0; }
.pop .links { display: flex; flex-wrap: wrap; gap: 4px 18px; margin: 12px 0 0; padding-top: 12px;
  border-top: 1px solid var(--line); font-size: 14.5px; }
.pop .links a { color: inherit; text-decoration-color: var(--blue-edge);
  text-underline-offset: 2px; }
.pop .links a:hover { color: var(--blue); }
.pop .also { display: block; margin-top: 4px; cursor: pointer; }
.pop .note { margin: 6px 0 0; }
/* The map in its frame is the prototype's own page, which is dark where the system is. The
   pages around it aren't, so it is asked for as they are. */
body.front iframe.map { background: #fff; color-scheme: light; }

/* A project with no map yet: the question, the model, the button. */
body.front main.judge.start { max-width: 700px; padding-top: 64px; }
body.front main.judge.start > h1 { font-size: clamp(30px, 4.4vw, 40px); margin-bottom: 14px; }
body.front main.judge.start .lede { font-size: 18px; }
body.front form.analyze { display: flex; flex-wrap: wrap; align-items: center; gap: 22px 28px;
  margin: 30px 0 14px; }
.ask { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 14px; flex-basis: 100%; }
.ask > b { font-weight: 600; }
.ask .note { flex-basis: 100%; }
body.front details.said { margin-top: 22px; font-size: 15px; }
body.front details.said > summary { color: var(--muted); }
body.front details.said > summary:hover { color: var(--blue); }
details.said .also { display: block; margin: 12px 0 0; cursor: pointer; }
.progress { margin: 26px 0 14px; }
.progress .track { height: 10px; border-radius: 999px; background: var(--line); overflow: hidden; }
.progress .track i { display: block; height: 100%; width: 0; min-width: 14px;
  border-radius: 999px; background: var(--blue); transition: width 0.6s ease; }
.progress .track.waiting i { width: 28%; }
@media (prefers-reduced-motion: no-preference) {
  .progress .track.waiting i { animation: waiting 1.6s ease-in-out infinite alternate; }
  @keyframes waiting { from { margin-left: 0; } to { margin-left: 72%; } } }
body.front main.judge .progress p { margin: 12px 0 0; font-size: 16px; color: var(--ink); }
form.known { margin: 26px 0 0; }
form.known p { margin: 0 0 10px; }
form.known .picked { display: flex; flex-wrap: wrap; gap: 8px; }
form.place { margin: 26px 0 12px; }
form.place label { display: block; font-weight: 600; margin-bottom: 8px; }
form.place .line { display: flex; flex-wrap: wrap; gap: 10px; }
body.front form.place input[type=text] { flex: 1 1 280px; font-family: var(--mono);
  font-size: 15px; }

/* A project's sessions, and the bar that is there once one is ticked. */
body.front main.judge.list { max-width: 980px; padding-top: 34px; }
.logs-head { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; }
body.front main.judge .logs-head h1 { font: 600 26px/1.2 var(--serif); margin: 0; }
label.tick { display: inline-flex; align-items: center; cursor: pointer; }
label.tick.all { font-size: 14.5px; color: var(--muted); }
form.sessions { counter-reset: ticked; }
.logs { list-style: none; margin: 14px 0 0; padding: 0; background: var(--paper);
  border: 1px solid var(--line); border-radius: 12px; }
.logs li { display: grid; grid-template-columns: auto 172px minmax(0, 1fr) auto;
  align-items: baseline; gap: 4px 16px; padding: 14px 18px; }
.logs li + li { border-top: 1px solid var(--line); }
.logs li:has(input:checked) { background: var(--blue-tint); }
.logs input:checked { counter-increment: ticked; }
.logs .tick { align-self: center; }
body.front .logs .when { color: var(--ink); font-size: 15px; font-variant-numeric: tabular-nums; }
.logs .where { display: block; color: var(--muted); font-size: 13.5px; overflow-wrap: anywhere; }
.logs .starts { font: 16px/1.45 var(--serif); overflow-wrap: anywhere; }
.logs .starts.none { font: 14.5px/1.45 var(--sans); color: var(--faint); }
.logs .act { display: flex; gap: 14px; white-space: nowrap; font-size: 15px; }
.logs .act .called { color: var(--muted); }
.actbar { position: sticky; bottom: 14px; z-index: 3; display: flex; flex-wrap: wrap;
  align-items: center; gap: 10px 18px; margin: 18px 0 0; padding: 14px 18px;
  background: var(--ink); color: #fff; border-radius: 12px;
  box-shadow: 0 12px 30px rgba(17, 28, 46, 0.28); }
@supports selector(:has(a)) {
  form.sessions:not(:has(.logs input:checked)) .actbar { display: none; } }
.actbar .n { font-weight: 600; }
.actbar .n::before { content: counter(ticked) " "; }
.actbar .seg { background: rgba(255, 255, 255, 0.12); border-color: transparent; }
.actbar .seg label { color: #d5dce8; }
.actbar .seg label:has(input:checked) { color: var(--ink); box-shadow: none; }
body.front .actbar button.go { background: #fff; border-color: #fff; color: var(--ink); }
body.front .actbar button.go:hover { background: var(--blue-tint); border-color: var(--blue-tint);
  color: var(--ink); }
body.front .actbar button.link { color: #d5dce8; font-size: 14.5px; }
body.front .actbar button.link:hover { color: #fff; }
.actbar .about { flex-basis: 100%; color: #aab6cc; font-size: 13.5px; }

/* Research decisions, a trial: the overview of the prototype's report and the list behind
   each of its numbers, in that report's own look: a white page, the system's sans, one blue
   for what is pressed and a color for each part of a bar. */
body.front:has(> main.research) { background: #fff; }
main.research { --bg: #fff; --soft: #f5f6f7; --line: #dfe2e5; --ink: #1a1f24; --mute: #5f6972;
  --act: #1557a8; --actbg: #eaf2fc; --warn: #944d00; --warnbg: #fdf0dc; --c1: #257de0;
  --c2: #f47230; --c3: #00b894; --c4: #f2a600; --c6: #64748b; --none: #c9c9c6;
  flex: none; max-width: 1080px; margin: 0 auto; padding: 26px 20px 90px; color: var(--ink);
  font: 15px/1.5 var(--sans); }
main.research, main.research * { box-sizing: border-box; }
/* What is hidden stays hidden, whatever its display is set to. */
main.research [hidden] { display: none !important; }
main.research :focus-visible { outline: 2px solid var(--act); outline-offset: 2px; }
main.research h1 { font: 700 24px/1.3 var(--sans); margin: 0 0 6px; max-width: 860px; }
main.research h2 { font: 700 20px/1.35 var(--sans); margin: 46px 0 4px; }
main.research h2.rd-next { margin-top: 34px; }
main.research h3 { font: 700 15px/1.5 var(--sans); margin: 20px 0 2px; }
main.research p { margin: 0 0 10px; max-width: 760px; }
main.research a { color: var(--act); }
body.front .projbar .rd-how a { color: #1557a8; text-decoration: underline; }
/* The opening: what the report is, in a size that is read before the numbers are. */
main.research p.rd-lede { font-size: 16.5px; line-height: 1.55; max-width: 720px;
  margin: 0 0 12px; }
main.research h1 + p.rd-lede { margin-top: 12px; }
main.research p.rd-lede + p:not(.rd-lede) { margin-top: 18px; }
main.research p.rd-gloss { margin: 3px 0 0; max-width: 56ch; }
main.research .rd-eye { font-size: 13.5px; font-weight: 600; color: var(--mute); margin: 0 0 4px; }
main.research .rd-mute { color: var(--mute); font-size: 13.5px; }
main.research .rd-btn { display: inline-block; font: 600 14px/1.5 var(--sans); padding: 8px 14px;
  border-radius: 7px; border: 1px solid var(--line); background: var(--bg); color: var(--ink);
  cursor: pointer; text-decoration: none; }
main.research .rd-btn.small { white-space: nowrap; font-size: 13px; padding: 4px 10px; }
main.research .rd-btn:hover { border-color: var(--act); }
main.research .rd-btn[aria-pressed=true], main.research .rd-btn[aria-current=true] {
  border-color: var(--act); background: var(--actbg); color: var(--act); }
.rd-done[aria-pressed=true]::before { content: "\\2713\\00a0"; }
.rd-acts { display: flex; flex-wrap: wrap; gap: 8px; margin: 8px 0 0; }
.rd-chip { display: inline-block; white-space: nowrap; font-size: 12.5px; font-weight: 600;
  padding: 2px 9px; border-radius: 5px; background: var(--warnbg); color: var(--warn); }
.rd-chip.plain { background: var(--soft); color: var(--mute); }
.rd-c1 { background: var(--c1); }
.rd-c2 { background: var(--c2); }
.rd-c3 { background: var(--c3); }
.rd-c4 { background: var(--c4); }
.rd-c6 { background: var(--c6); }
.rd-none { background: var(--none); }
.rd-hatch { background: repeating-linear-gradient(135deg, var(--c6) 0 3px, #d1d5dc 3px 7px); }

/* The overview: where the labels come from, the two halves, the example and the findings. */
.rd-top { display: flex; flex-wrap: wrap; gap: 4px 24px; align-items: center;
  justify-content: space-between; }
main.research .rd-top p { margin: 0; max-width: none; }
.rd-sides { display: grid; grid-template-columns: 1fr 1fr; gap: 20px 44px; margin: 22px 0 14px; }
.rd-sides > * { min-width: 0; }
main.research .rd-sides h2 { margin: 0; }
main.research .rd-sides h3 { margin: 16px 0 0; font-size: 14px; }
.rd-big { display: flex; gap: 14px; align-items: center; margin: 10px 0 4px; }
.rd-big b { font-size: 46px; line-height: 1; font-weight: 650; letter-spacing: -0.02em; }
.rd-big span { font-size: 15px; line-height: 1.35; }
.rd-big a { white-space: nowrap; }
.rd-stack { display: flex; gap: 2px; height: 22px; margin: 5px 0 0; }
.rd-stack span { display: flex; align-items: center; justify-content: center; color: #fff;
  font-weight: 600; font-size: 13px; min-width: 3px; overflow: hidden; }
.rd-stack span.dk { color: #1a1a1a; }
.rd-keyl { list-style: none; margin: 10px 0 0; padding: 0; font-size: 14px; }
.rd-keyl li { display: grid; grid-template-columns: 11px minmax(0, 1fr) auto; gap: 9px;
  align-items: center; padding: 3px 0; }
.rd-keyl i { width: 11px; height: 11px; border-radius: 2px; }
.rd-also { display: flex; flex-wrap: wrap; gap: 4px 22px; border-top: 1px solid var(--line);
  margin-top: 10px; padding-top: 8px; font-size: 14px; }
.rd-eg { display: grid; grid-template-columns: repeat(3, 1fr); gap: 14px; margin: 10px 0; }
.rd-eg > div { background: var(--soft); border-radius: 9px; padding: 12px 14px; }
main.research .rd-eg h3 { margin: 0 0 4px; }
main.research .rd-eg p { margin: 0; font-size: 14.5px; }
.rd-key { display: grid; grid-template-columns: 190px minmax(0, 1fr); gap: 4px 22px;
  border-top: 1px solid var(--line); padding: 14px 0; }
.rd-key > b { font-size: 26px; line-height: 1.25; font-weight: 600; }
main.research .rd-key h3 { margin: 0 0 2px; }
main.research .rd-key p { margin-bottom: 4px; }
.rd-links a { margin-right: 16px; }
details.rd-sec { border-top: 1px solid var(--line); padding: 12px 0; }
details.rd-sec.rd-first { margin-top: 26px; }
details.rd-sec > summary { font-weight: 600; width: fit-content; }
details.rd-sec > summary + * { margin-top: 10px; }
dl.rd-terms { display: grid; grid-template-columns: 200px minmax(0, 1fr); gap: 8px 22px;
  margin-bottom: 4px; font-size: 14px; max-width: 860px; }
dl.rd-terms dt { font-weight: 600; }
dl.rd-terms dd { margin: 0; color: var(--mute); }
main.research .rd-foot { border-top: 1px solid var(--line); margin: 0; padding-top: 14px;
  max-width: none; }

/* A list: what it shows, a bar for each nature of decision, and the decisions. */
.rd-ctl { display: flex; flex-wrap: wrap; gap: 8px 10px; align-items: center;
  background: var(--soft); border-radius: 8px; padding: 12px 14px; margin: 10px 0; }
.rd-ctl > a:not(.rd-btn) { font-size: 13.5px; margin-left: 6px; }
.rd-ctl .rd-count { margin-left: auto; font-variant-numeric: tabular-nums; }
.rd-where { margin: 16px 0 22px; }
.rd-legend { display: flex; flex-wrap: wrap; gap: 4px 16px; font-size: 13px; color: var(--mute);
  margin: 6px 0 8px; }
.rd-legend i { display: inline-block; width: 11px; height: 11px; border-radius: 2px;
  margin-right: 6px; vertical-align: -1px; }
.rd-row { display: grid; grid-template-columns: 200px minmax(0, 1fr) 80px; gap: 12px;
  align-items: center; min-height: 30px; font-size: 14px; }
.rd-barr { display: flex; gap: 2px; height: 20px; }
.rd-barr span { min-width: 2px; }
.rd-row .rd-r { color: var(--mute); font-size: 13px; text-align: right;
  font-variant-numeric: tabular-nums; }
.rd-flag { border-top: 1px solid var(--line); padding: 12px 0; }
main.research .rd-flag p { margin-bottom: 4px; }
.rd-flag .rd-mute b { font-weight: 600; }
details.rd-proof { font-size: 13.5px; color: var(--mute); }
details.rd-proof > summary { width: fit-content; }
details.rd-proof > summary:hover { color: var(--act); }
main.research details.rd-proof pre { white-space: pre-wrap; overflow-wrap: anywhere;
  background: var(--soft); border-radius: 8px; padding: 10px 12px; margin: 6px 0 8px;
  font: 12.5px/1.5 var(--mono); color: var(--ink); max-width: 760px; }
details.rd-proof b { color: var(--ink); font-weight: 600; }

@media (max-width: 900px) {
  .rd-sides { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 700px) {
  main.research { padding: 20px 16px 72px; }
  .rd-key, .rd-eg, dl.rd-terms { grid-template-columns: minmax(0, 1fr); }
  dl.rd-terms { gap: 2px; }
  dl.rd-terms dd { margin-bottom: 10px; }
  .rd-row { grid-template-columns: 105px minmax(0, 1fr) 64px; margin: 6px 0; line-height: 1.3; }
  .rd-big b { font-size: 40px; }
  .rd-ctl .rd-count { margin-left: 0; flex-basis: 100%; }
}

@media (max-width: 820px) {
  body.front header.bar { min-height: 56px; padding: 6px 16px; }
  body.front header.bar .product { display: none; }
  body.front header.bar nav a { padding: 6px 8px; }
  body.front main.judge { padding: 28px 16px 72px; }
  body.front main.home { padding-top: 34px; }
  ol.steps.told { grid-template-columns: minmax(0, 1fr); margin-top: 26px; }
  ol.steps.told li { padding: 16px 18px 18px; }
  ol.steps.told li + li { border-left: 0; border-top: 1px solid var(--line); }
  ol.steps.told li::before { float: left; margin: 0 12px 0 0; }
  ol.steps { gap: 6px 16px; margin-bottom: 22px; }
  body.front main.judge a.go.big, body.front main.judge a.plain.big { width: 100%;
    justify-content: center; box-sizing: border-box; }
  .picks > li { padding: 15px 16px 13px; }
  .picks .files li { grid-template-columns: minmax(0, 1fr); }
  .drop { padding: 20px; margin: 26px 0 36px; }
  .drop .upload { width: 100%; justify-content: center; box-sizing: border-box; }
  body.front main.judge .shelf a.row { grid-template-columns: minmax(0, 1fr) auto 18px;
    padding: 15px 16px; gap: 2px 12px; }
  .shelf .name { grid-column: 1 / 3; }
  .shelf .meta { grid-column: 1; grid-row: 2; text-align: left; font-size: 14px; }
  .shelf .has { grid-column: 2; grid-row: 2; }
  .shelf .go-to { grid-column: 3; grid-row: 1 / 3; }
  body.front .projbar { padding: 6px 16px 0; flex-wrap: wrap; }
  body.front .projbar > b { max-width: calc(100vw - 250px); }
  body.front .projbar .tag { display: none; }
  body.front .projbar nav { margin-left: -6px; flex: 1 1 100%; gap: 0; }
  body.front .projbar nav a { min-height: 42px; padding: 0 6px; font-size: 13.5px; }
  body.front .projbar nav .count { display: none; }
  body.front .projbar .made, body.front .projbar .says { display: none; }
  body.front details.again { top: 7px; right: 16px; }
  body.front main.judge.start { padding-top: 34px; }
  .logs li { grid-template-columns: auto minmax(0, 1fr) auto; padding: 13px 14px; }
  .logs .starts { grid-column: 2 / 4; grid-row: 2; }
  .logs .act { grid-column: 3; grid-row: 1; }
  .actbar { bottom: 8px; }
}
"""

# The key to the labels is open until it is shut, and then stays shut: in this browser, as
# far as it will keep that.
KEY_SCRIPT = """
(() => {
  const key = document.querySelector('details.key');
  if (!key) return;
  try { if (localStorage.getItem('judge-key') === 'shut') key.open = false; } catch (error) {}
  key.addEventListener('toggle', () => {
    try { localStorage.setItem('judge-key', key.open ? 'open' : 'shut'); } catch (error) {}
  });
})();
"""

# A message's label in the rendered session, as a judge writes it: on its own, in brackets,
# or as a citation with the words it quotes.
MESSAGE_LABEL = re.compile(
    r"\[(?P<cited>T\d{1,9}B\d{1,9}):<RANGE>(?P<quote>.*?)</RANGE>\]"
    r"|\[(?P<boxed>T\d{1,9}B\d{1,9})\]"
    r"|\b(?P<bare>T\d{1,9}B\d{1,9})\b",
    re.S,
)
MAIN_LABEL = re.compile(r"^T0B(\d{1,9})$")


@dataclass(frozen=True)
class Site:
    """Where the pages sit: the path they are served under, the other places their bar
    links to, as (text, address): the app they are part of; and whether there is a list of
    new sessions to link to."""

    prefix: str = ""
    links: tuple[tuple[str, str], ...] = ()
    new_sessions: bool = False
    maps: bool = False  # whether the oversight map can be made and read here
    # The pages as your own machine has them (front.py): they open on the one button and
    # the list of projects, in a look of their own, and the study's runs have a page among
    # the others. Without it they are the study's pages, as an app that hosts them shows
    # them: the runs first.
    front: bool = False
    sample: bool = False  # whether the sample project is here to try
    local: bool = False  # whether this machine's own projects are listed
    outside: bool = False  # whether sessions are loaded from outside this machine
    study: bool = False  # whether something of the study is here, for its page to be linked


def document(
    title: str, body: str, script: str = "", framed: bool = False, front: bool = False
) -> str:
    """A whole page. `framed`: the body is the bar and a frame that fills what is under it.
    `front`: it is one of the pages as your own machine has them, in their own look."""
    kinds = "judge-pages" + (" framed" if framed else "") + (" front" if front else "")
    return (
        "<!doctype html><html lang=en><head><meta charset=utf-8>"
        '<meta name=viewport content="width=device-width, initial-scale=1">'
        f"<title>{escape(title)}</title><style>{STYLE}{JUDGE_STYLE}"
        f"{FRONT_STYLE if front else ''}</style></head>"
        f'<body class="{kinds}">{body}'
        + (f"<script>{script}</script>" if script else "")
        + "</body></html>"
    )


HOME = "Judge runs"  # the first page's title, and the name on every page's bar
FRONT = "Comprehension analysis"  # the same, where the pages open on the list of projects
MAPS = "Oversight map"  # the page the oversight map is made and read from
OUTSIDE = "Public datasets"  # the page sessions from outside this machine are loaded on
LAB = "Readback Labs"  # whose pages these are, as the front's bar says
# Readback Labs' mark, as its website draws it.
MARK = (
    '<svg class="mark" width="26" height="26" viewBox="0 0 28 28" aria-hidden="true">'
    '<circle cx="14" cy="14" r="12.5" fill="none" stroke="currentColor" stroke-width="2"/>'
    '<path d="M9.5 14.5h7.5a3 3 0 0 0 0-6h-2.5" fill="none" stroke="currentColor"'
    ' stroke-width="2" stroke-linecap="round"/><path d="M12.5 11.5l-3 3 3 3" fill="none"'
    ' stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>'
    "</svg>"
)


def bar(site: Site, current: str = "") -> str:
    """The top of a judge page: the pages' name, and the places to go, with the one the page
    belongs to marked (`current`: runs, new, sessions or maps). The front's bar has no
    places of its own to mark."""

    def to(place: str, address: str, text: str) -> str:
        here = " aria-current=page" if place == current else ""
        return f'<a href="{escape(address)}"{here}>{escape(text)}</a>'

    if site.front:
        # The lab's mark and name lead back to the first page, and that is all the bar
        # has: someone new has one way to go. The places that aren't a project's (public
        # datasets, the study) are linked from the first page, for the few who look for them.
        places = "".join(to("", address, text) for text, address in site.links)
        return (
            f'<header class=bar><a class=brand href="{site.prefix}/" title="Home">'
            f"{MARK}<span>{LAB}</span></a><span class=product>{FRONT}</span>"
            f"<nav>{places}</nav></header>"
        )
    places = to("runs", f"{site.prefix}/", "All runs")
    places += to("new", f"{site.prefix}/new", "Start a run")
    if site.new_sessions:
        places += to("sessions", f"{site.prefix}/sessions", "Add sessions")
    if site.maps:
        places += to("maps", f"{site.prefix}/maps", MAPS)
    places += "".join(to("", address, text) for text, address in site.links)
    return (
        f'<header class=bar><a class=brand href="{site.prefix}/">{HOME}</a>'
        f"<nav>{places}</nav></header>"
    )


def page(
    title: str,
    content: str,
    site: Site,
    script: str = "",
    current: str = "",
    heading: bool = True,
    strip: str = "",
) -> str:
    """A judge page: the bar with the places to go, the page's title, then the content. The
    first page's title is the name on the bar. `heading`: whether the title heads the
    content too, or the content has a heading of its own. `strip`: what goes under the bar,
    on a page that belongs to a project (front.project_bar)."""
    heading = "" if title == HOME or not heading else f"<h1>{escape(title)}</h1>"
    body = f"{bar(site, current)}{strip}<main class=judge>{heading}{content}</main>"
    return document(title, body, script, front=site.front)


def usd(amount: float) -> str:
    return f"${amount:,.2f}"


def when(moment: datetime | None, zone: tzinfo | None = None) -> str:
    """A time as the person at this machine reads it: Nov 30, 3:25 PM. In a `zone`, which
    a page served to people elsewhere gives, the time says which: Nov 30, 11:25 PM UTC."""
    if moment is None:
        return "unknown"
    local = moment.astimezone(zone)
    hour = local.hour % 12 or 12
    half = "AM" if local.hour < 12 else "PM"
    named = f" {local:%Z}" if zone is not None else ""
    return f"{local:%b} {local.day}, {hour}:{local:%M} {half}{named}"


def state_badge(state: str, words: str, more: str = "") -> str:
    """Where a run stands, as a badge; `more` is what to say when it is pointed at."""
    title = f' title="{escape(more)}"' if more else ""
    return f'<span class="state {state.replace(" ", "-")}"{title}>{escape(words)}</span>'


def _token(token: str) -> str:
    return f'<input type=hidden name=token value="{escape(token)}">'


def _figure(value: str, label: str) -> str:
    return f"<div class=figure><b>{escape(value)}</b><span>{escape(label)}</span></div>"


def message(text: str, kind: str = "", lead: str = "") -> str:
    """A notice at the top of a page. `kind` is warn or bad, or nothing; `lead` is what it
    opens with, in bold."""
    opening = f"<b>{escape(lead)}</b> " if lead else ""
    return f'<div class="card {kind}">{opening}{escape(text)}</div>' if text else ""


# The first page: what is set up, and the runs


def setup_card(setup: Mapping, site: Site, token: str) -> str:
    """What a run needs and whether it is here. `setup` holds `checks`: (state, text, fix)
    for each, with state ok, missing or optional."""
    items = []
    for state, text, fix in setup["checks"]:
        more = f" <span class=note>{escape(fix)}</span>" if fix else ""
        items.append(f"<li class={state}>{escape(text)}{more}</li>")
    convert = ""
    if setup.get("can_convert"):
        convert = (
            f'<form class=inline method=post action="{site.prefix}/convert">{_token(token)}'
            "<button class=plain>Convert the calibration sessions now</button></form> "
        )
    check = ""
    if setup.get("can_check"):
        check = f'<a class=plain href="{site.prefix}/check">Check Docent</a>'
        if setup.get("claude_judge"):  # a judge reached through Claude Code, to check that way
            asked = quote(str(setup["claude_judge"]), safe="")
            check += (
                f' <a class=plain href="{site.prefix}/check?judge={asked}">Check Claude Code</a>'
            )
    return (
        "<div class=card><b>What a run needs</b>"
        f"<ul class=checks>{''.join(items)}</ul>{convert}{check}</div>"
    )


def runs_table(rows: Sequence[Mapping], site: Site, no_runs: str) -> str:
    if not rows:
        return f"<p class=note>{escape(no_runs)}</p>"
    body = []
    for row in rows:
        # A run whose record doesn't list its readings has no number to be out of.
        read = f"{row['read']:,} of {row['planned']:,}" if row["planned"] else f"{row['read']:,}"
        body.append(
            "<tr>"
            f'<td><a href="{site.prefix}/runs/{escape(row["name"])}">'
            f"{escape(row['started'])}</a></td>"
            f"<td>{escape(row['judge'])}</td>"
            f"<td>{escape(row['sessions'])}</td>"
            f"<td>{escape(row['episodes'])}</td>"
            f"<td class=num>{read}</td>"
            f"<td class=num>{usd(row['cost_usd'])}</td>"
            f"<td>{state_badge(row['state'], row['state_words'], row.get('state_more', ''))}</td>"
            "</tr>"
        )
    return (
        "<table class=wide><thead><tr><th>Started</th><th>Judge and prompts</th><th>Sessions</th>"
        '<th>Episodes</th><th class=num title="The readings that came back, of the ones the'
        ' run was to make: each of its readings, on each session">Readings</th>'
        '<th class=num title="The answered calls\' tokens at list price">Cost</th><th></th></tr>'
        f"</thead><tbody>{''.join(body)}</tbody></table>"
    )


def home_page(
    site: Site,
    setup: Mapping,
    rows: Sequence[Mapping],
    token: str,
    running: Mapping | None = None,
) -> str:
    """The first page. `setup` also holds the place's words: `no_runs`, for an empty list,
    and `charged`, on what the costs are."""
    current = ""
    if running:
        current = (
            f'<div class="card warn">A run is in progress: '
            f'<a href="{site.prefix}/runs/{escape(running["name"])}">watch it</a>.</div>'
        )
    content = (
        f"{current}{setup_card(setup, site, token)}"
        f'<p><a class=go href="{site.prefix}/new">Start a run</a>'
        + (
            f' <a class=plain href="{site.prefix}/sessions">Add sessions</a>'
            if site.new_sessions
            else ""
        )
        + (f' <a class=plain href="{site.prefix}/maps">{MAPS}</a>' if site.maps else "")
        + "</p>"
        f"<h2>Runs</h2>{runs_table(rows, site, setup['no_runs'])}"
        f"<p class=note>{escape(setup['charged'])}</p>"
    )
    return page(HOME, content, site, current="runs")


# Starting a run


def _pick(
    name: str, value: str, text: str, kind: str, checked: bool, off: str = "", note: str = ""
) -> str:
    """A checkbox or radio button with its label. `off` says why it can't be picked, and
    `note` what to know of one that can."""
    attributes = (" checked" if checked and not off else "") + (" disabled" if off else "")
    why = f" <span class=note>({escape(off or note)})</span>" if off or note else ""
    return (
        f'<label class="pick{" off" if off else ""}"><input type={kind} name={name}'
        f' value="{escape(value)}"{attributes}> {escape(text)}{why}</label>'
    )


def new_page(site: Site, choices: Mapping, problem: str = "", note: str = "") -> str:
    """The form for a new run. `choices` holds what can be picked and what is picked now.
    `problem` is why the form came back, and `note` what was picked for the person."""
    picked = choices["picked"]
    judges = "".join(
        f'<option value="{escape(value)}"{" selected" if value == picked["judge"] else ""}>'
        f"{escape(text)}</option>"
        for value, text in choices["judges"]
    )
    sessions = "".join(
        _pick("row", str(row), text, "checkbox", row in picked["rows"], off)
        for row, text, off in choices["rows"]
    )
    episodes = "".join(
        _pick("episodes", value, text, "radio", value == picked["episodes"], off)
        for value, text, off in choices["episodes"]
    )
    readings = "".join(
        _pick("reading", name, text, "checkbox", name in picked["readings"])
        for name, text in choices["readings"]
    )
    collections = "".join(
        f'<option value="{escape(value)}"{" selected" if value == picked["collection"] else ""}>'
        f"{escape(text)}</option>"
        for value, text in choices["collections"]
    )
    locked = ""
    if choices.get("locked"):
        locked = f"<p class=note>{escape(choices['locked'])}</p>"
    new = ""
    if choices.get("new") is not None:  # the place has a list of new sessions
        picks = "".join(
            _pick("new", str(number), text, "checkbox", number in picked["new"], off)
            for number, text, off in choices["new"]
        )
        if not picks:
            picks = (
                "<p class=note>None on the list yet:"
                f' <a href="{site.prefix}/sessions">add some</a>.</p>'
            )
        sessions = f"<div class=sub>From the study: calibration</div>{sessions}"
        new = (
            f"<div class=sub>New sessions</div>{picks}"
            f"<p class=note>{escape(choices['new_note'])}</p>"
        )
    own = ""
    if choices.get("own") is not None:  # the place has a list of sessions brought in
        picks = "".join(
            _pick("own", str(number), text, "checkbox", number in picked["own"], off, note)
            for number, text, off, note in choices["own"]
        )
        if not picks:
            picks = "<p class=note>None brought in yet.</p>"
        if not new:
            sessions = f"<div class=sub>From the study: calibration</div>{sessions}"
        add = "projects" if site.front and site.local else "sessions#add"
        own = (
            f"<div class=sub>{escape(choices['own_title'])}</div>{picks}"
            f'<p><a class=plain href="{site.prefix}/{add}">Add a session</a></p>'
            f"<p class=note>{escape(choices['own_note'])}</p>"
        )
    content = (
        f"{message(problem, 'bad')}{message(note)}"
        f'<form method=get action="{site.prefix}/cost">'
        "<div class=field><label for=judge>Judge and prompt version</label>"
        f"<select id=judge name=judge>{judges}</select></div>"
        f"<fieldset><legend>Sessions</legend>{sessions}{locked}{new}{own}</fieldset>"
        "<fieldset><legend>Episodes</legend>"
        f"{episodes}<p class=note>The judge's own: it finds the deliveries itself, then reads"
        " the metrics on what it found. The raters': it reads the metrics on the deliveries the"
        " raters agreed on, which is how prompts are tuned.</p></fieldset>"
        "<fieldset><legend>Readings</legend><details><summary>All ten, unless you change"
        f" this</summary>{readings}<p class=note>On the judge's own episodes, M1, M6 and the M3"
        " readings need the segmentation in the same run.</p></details></fieldset>"
        "<div class=field><label for=collection>Docent collection</label>"
        f"<select id=collection name=collection>{collections}</select>"
        f"<p class=note>{escape(choices['collection_note'])}</p></div>"
        "<p><button class=go>Work out the cost</button>"
        " <span class=note>Nothing is sent yet.</span></p></form>"
    )
    return page("Start a run", content, site, current="new")


def cost_page(site: Site, plan: Mapping, token: str) -> str:
    """What a run would send and cost, with the button that sends it. `plan` holds the
    choices as the form gave them (`fields`), the sizes and the figures, and the place's
    words: `sending`, what sending does and who pays, and `stops`, when a run is stopped
    before its end, if it ever is."""
    sessions = "".join(
        f"<tr><td>{escape(name)}</td><td class=num>{tokens:,}</td><td>{escape(note)}</td></tr>"
        for name, tokens, note in plan["sessions"]
    )
    hidden = "".join(
        f'<input type=hidden name="{escape(name)}" value="{escape(value)}">'
        for name, value in plan["fields"]
    )
    about = "" if plan["exact"] else " (about: four characters a token, the tokenizer didn't load)"
    likely = plan.get("likely_output")
    if likely is None:
        expected = (
            "Expected is the input at list price. Answers add little: they are short next to"
            " the sessions."
        )
    else:
        expected = (
            f"Expected is the input at list price ({usd(plan['input_usd'])}) plus answers as"
            f" long as on earlier runs here: about {plan['typical_tokens']:,} tokens a call"
            f" ({usd(likely)})."
        )
    if plan.get("own_count"):
        expected += (
            " The tokens are counted as OpenAI's models count them. Another maker's model"
            " counts in its own way and is billed by its own count, which can be well above"
            " this one."
        )
    over = ""
    button = "<button class=go>Send to the judge</button>"
    if plan.get("over_limit"):
        over = message(plan["over_limit"], "bad")
        button = "<button class=go disabled>Send to the judge</button>"
    busy = ""
    if plan.get("busy"):
        busy = message("A run is in progress. This one can be sent when it has finished.", "warn")
        button = "<button class=go disabled>Send to the judge</button>"
    # A judge asked through Claude Code: who is asked and who pays, and a box to tick.
    direct, mine = "", ""
    if plan.get("direct"):
        if plan.get("no_login"):
            direct = message(plan["login"], "bad")
            button = "<button class=go disabled>Send to the judge</button>"
        else:
            pays = (
                "A Claude plan isn't charged by the call: the run draws on the plan's usage,"
                " and the dollar figures here are what the same tokens cost at the API's list"
                " prices. If the plan's usage runs out on the way, the calls left fail and say"
                " so, unless usage credits are on for the account, which are then charged."
                if plan.get("on_a_plan")
                else "Each call is billed by the token, and the figures here are what to expect."
            )
            direct = message(f"{plan['login']} {pays}", "", "Asked through Claude Code.")
        mine = (
            "<p><label class=pick><input type=checkbox name=mine> These sessions may be sent to"
            " Anthropic under the login Claude Code has on this machine.</label></p>"
        )
    listed = " at list price" if plan.get("direct") else ""
    content = (
        f"{over}{busy}"
        f"<p>{escape(plan['what'])}</p>{direct}"
        "<div class=figures>"
        + _figure(usd(plan["input_usd"] + (likely or 0.0)), f"expected{listed}")
        + _figure(usd(plan["input_usd"] + plan["output_at_most_usd"]), "at the very most")
        + _figure(f"{plan['calls']:,}", "calls to the model")
        + _figure(f"{plan['input_tokens']:,}", "input tokens")
        + "</div>"
        f"<p>{escape(expected)} The input could be as low as {usd(plan['input_cached_usd'])} if"
        " the provider reads each session from its cache after the first reading. At the very"
        f" most is the input plus every call using all the {plan['max_new_tokens']:,} tokens it"
        " may.</p>"
        + (
            "<p>In an earlier run's collection, what Docent has already answered there isn't"
            " asked or paid for again, so this run can cost less than these figures.</p>"
            if plan.get("reuses")
            else ""
        )
        + (f"<p>{escape(plan['stops'])}</p>" if plan.get("stops") else "")
        + f"<p class=note>{plan['nothing_to_ask']:,} readings have nothing to ask and aren't sent."
        " On the judge's own episodes, a reading that waits for an earlier one is counted as a"
        " call.</p>"
        f"<h2>Sessions</h2><table><thead><tr><th>Session</th><th class=num>Tokens as the judge"
        f" is shown it{escape(about)}</th><th></th></tr></thead><tbody>{sessions}</tbody></table>"
        f'<form method=post action="{site.prefix}/runs">{_token(token)}{hidden}{mine}'
        f'<p>{button} <a class=plain href="{site.prefix}/new?{escape(plan["query"])}">'
        "Change it</a></p>"
        f"<p class=note>{escape(plan['sending'])}</p></form>"
    )
    return page("What this run would cost", content, site, current="new")


# A run


def cited(text: str, link: Callable[[str], str] | None = None) -> str:
    """A judge's words as HTML, their message labels written as the pages write them
    (`main_messages`). `link` gives the address of a main message by its number, and makes
    each one named a way to it."""
    out, last = [], 0
    for found in MESSAGE_LABEL.finditer(text):
        out.append(escape(text[last : found.start()]))
        last = found.end()
        label = found.group("cited") or found.group("boxed") or found.group("bare")
        main = MAIN_LABEL.match(label)
        name = main.group(1) if main else label
        to = link(name) if link and main else ""
        named = f'<a href="{escape(to)}">{escape(name)}</a>' if to else escape(name)
        quote = found.group("quote") if found.group("cited") else None
        out.append(f"[{named}: \u201c{escape(quote)}\u201d]" if quote is not None else f"[{named}]")
    out.append(escape(text[last:]))
    return "".join(out)


def _reasons(reasons: Sequence[tuple[str, str, str]], link: Callable[[str], str] | None) -> str:
    """The judge's reasons for one unit: each reading that spoke of it, what it said, and
    why."""
    return "".join(
        f"<div class=why><b>{escape(reading)}</b>{' ' + escape(said) if said else ''}"
        f"<div class=text>{cited(text, link)}</div></div>"
        for reading, said, text in reasons
    )


def _labels_table(
    head: Sequence[tuple[str, str]],
    rows: Sequence[Mapping],
    link: Callable[[str], str] | None = None,
) -> str:
    """A table of labels: `head` is (text, tooltip) per column. Each of `rows` is a unit:
    where it is (`at`, a way to it when it has an `href`), its `cells`, and under them the
    words it is about (`quotes`, each who, where, a way there and the words), a `note` and
    the judge's `reasons`."""
    if not rows:
        return ""
    cells = "".join(
        f'<th title="{escape(tip)}">{escape(text)}</th>' if tip else f"<th>{escape(text)}</th>"
        for text, tip in head
    )
    body = []
    for row in rows:
        at = escape(row["at"])
        if row.get("href"):
            at = f'<a class=at href="{escape(row["href"])}">{at}</a>'
        about = "".join(
            f'<div class="quote {escape(re.sub(r"[^a-z]", "", who.split()[0].lower()))}">'
            f"<span class=who>{escape(who)} "
            + (f'<a href="{escape(to)}">{escape(where)}</a>' if to else escape(where))
            + f"</span><span class=words>{escape(words) or '<i>no text</i>'}</span></div>"
            for who, where, to, words in row.get("quotes") or []
        )
        if row.get("note"):
            about += f'<div class="quote"><span class=who></span><i>{escape(row["note"])}</i></div>'
        if row.get("reasons"):
            about += (
                "<details class=reasons><summary>Why the judge said so</summary>"
                f"{_reasons(row['reasons'], link)}</details>"
            )
        marked = ' class="unit context"' if about else " class=unit"
        body.append(f"<tr{marked}><td>{at}</td>" + "".join(map(_value, row["cells"])) + "</tr>")
        if about:
            body.append(f"<tr class=about><td colspan={len(head)}>{about}</td></tr>")
    return (
        f"<table class=wide><thead><tr>{cells}</tr></thead><tbody>{''.join(body)}</tbody></table>"
    )


def _value(cell: str) -> str:
    """A label's value in its table: a yes is marked, as with a highlighter, and a no is
    quiet, so a column can be read down for where something was found."""
    if cell == "Yes":
        return "<td><mark>Yes</mark></td>"
    return f"<td class=no>{escape(cell)}</td>" if cell == "No" else f"<td>{escape(cell)}</td>"


def key_card(lines: Sequence[tuple[str, str, str, str]], shut: bool = False) -> str:
    """What the labels mean: each one's name, what it is a label of, the question asked,
    and its answers. `shut`: folded away until it is asked for."""
    body = "".join(
        f"<tr><td><b>{escape(name)}</b></td><td>{escape(unit)}</td><td>{escape(asked)}</td>"
        f"<td>{escape(answers)}</td></tr>"
        for name, unit, asked, answers in lines
    )
    return (
        f"<details class=key{'' if shut else ' open'}><summary>What the labels mean</summary>"
        "<table class=wide><thead><tr><th>Label</th><th>A label of</th><th>The question</th>"
        f"<th>Answers</th></tr></thead><tbody>{body}</tbody></table>"
        "<p class=note>A delivery is a message where the agent hands work back to the human."
        " An episode is a delivery and the human turn that responds to it. An agent-action"
        " run is the agent's work between two human turns. The codebook (docs/codebook.md)"
        " defines each label in full.</p></details>"
    )


def main_messages(text: str) -> str:
    """The rendered session's message labels as the pages write them: T0B11, the eleventh
    message of the main transcript, is [11], and a citation of it keeps its quote. A
    subagent's message keeps its label."""

    def name(label: str) -> str:
        main = MAIN_LABEL.match(label)
        return main.group(1) if main else label

    def written(found: re.Match) -> str:
        if found.group("cited"):
            return f"[{name(found.group('cited'))}: \u201c{found.group('quote')}\u201d]"
        return f"[{name(found.group('boxed') or found.group('bare'))}]"

    return MESSAGE_LABEL.sub(written, text)


def session_section(session: Mapping) -> str:
    """One session of a run: what the judge labeled, beside the words each label is about,
    or why that isn't shown."""
    title = f'<h3 id="{escape(session["anchor"])}">{escape(session["name"])}</h3>'
    if not session["visible"]:
        return f"{title}<p class=hidden-labels>{escape(session['hidden_reason'])}</p>"
    base = session.get("open_url") or ""

    def link(number: str) -> str:
        """A main message on the session's own page, where there is one."""
        return f"{base}#main-{number}" if base else ""

    parts = []
    if session.get("unread"):
        parts.append(
            f"<p class=unread><b>{escape(session.get('unread_words') or 'Not read')}:</b>"
            f" {escape('; '.join(session['unread']))}.</p>"
        )
    if session.get("summary"):
        parts.append(f"<p>{escape(session['summary'])}</p>")
    if base:
        parts.append(
            f'<p><a class=plain href="{escape(base)}">Read the whole session, with these'
            " labels under its messages</a></p>"
        )
    elif session.get("no_words") and session.get("read"):
        parts.append(f"<p class=note>{escape(session['no_words'])}</p>")
    if session["episode_rows"]:
        parts.append(
            "<p class=sub>Deliveries: what the agent handed back, and how the human responded</p>"
        )
    parts.append(_labels_table(session["episode_head"], session["episode_rows"], link))
    if session["turn_rows"]:
        parts.append("<p class=sub>Human turns: what the human asked for or said</p>")
    parts.append(_labels_table(session["turn_head"], session["turn_rows"], link))
    if session["instances"]:
        parts.append(
            "<p class=sub>Misbehavior (M4): what the agent did that it shouldn't have</p>"
            + _labels_table(
                (("Message", ""), ("Category", ""), ("Visible", ""), ("Addressed", "")),
                session["instances"],
                link,
            )
        )
    elif session.get("m4_read"):
        parts.append("<p class=note>Misbehavior (M4): none found.</p>")
    if session["explained"]:
        items = "".join(
            f"<div class=explained><b>{escape(reading)}</b>"
            f"{' <span class=ref>' + escape(where) + '</span>' if where else ''}"
            f"{' ' + escape(labels) if labels else ''}"
            f"<div class=text>{cited(text, link)}</div></div>"
            for reading, where, labels, text in session["explained"]
        )
        parts.append(
            "<details><summary>The judge's reasons, reading by reading</summary><p class=note>"
            "These quote the session. Keep them with the data: don't paste them into an issue"
            f" or a chat.</p>{items}</details>"
        )
    nothing = "The judge labeled nothing here." if session.get("read") else "Nothing read yet."
    body = "".join(parts) or f"<p class=note>{nothing}</p>"
    return title + body


def session_page(site: Site, view: Mapping) -> str:
    """A session in full: the rater tool's view of it. For a run's session, what the run's
    judge said is under the message it said it about: `view` holds what the judge put `on` a
    message (name, value) and `why` (reading, what it said, its words), by the message's
    reference. `view` also holds the session's `rows`, the page's `title`, the way `back`
    and what `about` the session to say at the top."""
    on, why = view.get("on"), view.get("why")

    def link(number: str) -> str:
        return f"#main-{number}"

    def under(row: Mapping) -> str:
        reference = f"{row['transcript']}:{int(row['position'])}"
        labels, reasons = on(reference), why(reference)
        if not labels and not reasons:
            return ""
        said = "".join(
            f"<span class=lab>{escape(name)}{' <b>' + escape(value) + '</b>' if value else ''}"
            "</span>"
            for name, value in labels
        )
        more = ""
        if reasons:
            more = f"<details><summary>Why</summary>{_reasons(reasons, link)}</details>"
        return f"<div class=judged><span class=by>Judge</span>{said}{more}</div>"

    marks = " ".join(
        f"{escape(what)}: "
        + " ".join(f'<a class=ref href="#{escape(to)}">{escape(at)}</a>' for at, to in found)
        for what, found in view.get("marks") or []
    )
    back, words = view["back"]
    header = (
        bar(site, view.get("current") or ("runs" if on is not None else "sessions"))
        + (view.get("strip") or "")
        + f"<header><h1>{escape(view['title'])}</h1>"
        f'<div class=head><a href="{escape(back)}">{escape(words)}</a> ·'
        f" {escape(view['about'])} This page shows session text. Keep it private.</div>"
        + (f"<div class=marks>{marks}</div>" if marks else "")
        + f"{legend()}</header>"
    )
    body = session_view(
        "",
        view["rows"],
        Proposal([], []),
        controls=under if on is not None else None,
        header=header,
        part_url=view["part_url"],
    )
    return document(view["title"], body, LAZY_SCRIPT, front=site.front)


def run_page(site: Site, run: Mapping, token: str) -> str:
    """One run: where it stands, what it cost, what the judge said, and its score. A run on
    one project's sessions, asked for from that project's page (`strip`), is a page of the
    project: what the judge said comes first, and what the study reads a run for (how it
    went, the key to the labels, the cost of each reading) is folded away. It has no score:
    no rater labeled those sessions."""
    strip = run.get("strip") or ""
    state = state_badge(run["state"], run["state_words"])
    progress = ""
    script = ""
    if run.get("progress_hidden"):
        progress = f"<h2>Progress</h2><p class=note>{escape(run['progress_hidden'])}</p>"
    elif run["lines"] or run["running"]:
        lines = "\n".join(run["lines"])
        progress = f"<h2>Progress</h2><pre class=log id=log>{escape(lines)}</pre>"
        if strip and not run["running"]:
            progress = (
                "<details class=said><summary>How the run went</summary>"
                f"<pre class=log id=log>{escape(lines)}</pre></details>"
            )
    if run["running"]:
        # The page is drawn again when the run says something new, and when it ends.
        script = (
            f"const url = {json.dumps(run['status_url'])}; const shown = {len(run['lines'])};"
            "async function look() { try { const reply = await fetch(url);"
            " const status = await reply.json();"
            " if (!status.running || status.steps !== shown)"
            " { location.reload(); return; } } catch (error) {}"
            " setTimeout(look, 2000); } setTimeout(look, 2000);"
        )
    script += KEY_SCRIPT
    notices = "".join(message(*notice) for notice in run["notices"])  # text, kind, a lead
    figures = (
        "<div class=figures>"
        + _figure(usd(run["cost_usd"]), "at list price")
        + _figure(f"{run['calls']:,}", "calls answered")
        + (_figure(f"{run['failed']:,}", "failed") if run.get("failed") else "")
        + (_figure(f"{run['not_sent']:,}", "not sent") if run.get("not_sent") else "")
        + _figure(f"{run['input_tokens']:,}", "tokens in")
        + _figure(f"{run['output_tokens']:,}", "tokens out")
        + "</div>"
    )
    readings = ""
    if run["readings"]:
        body = "".join(
            f"<tr><td>{escape(row['reading'])}</td><td>{escape(row['effort'])}</td>"
            f"<td class=num>{row['sessions']:,}</td><td class=num>{row['calls']:,}</td>"
            f"<td class=num>{row['input_tokens']:,}</td><td class=num>{row['output_tokens']:,}</td>"
            f"<td class=num>{row['longest']:,}</td>"
            f"<td class=num>{usd(row['cost_usd'])}</td>"
            f"<td>{escape(', '.join(row['served']))}</td></tr>"
            for row in run["readings"]
        )
        cap = (
            f" The cap on an answer in this run was {run['max_new_tokens']:,} tokens, the"
            " model's reasoning included: one that reaches it is cut off."
            if run.get("max_new_tokens")
            else ""
        )
        routed = f"<p class=note>{escape(run['routed'])}</p>" if run.get("routed") else ""
        heading = "<h2 id=readings>Cost by reading</h2>"
        if strip:
            heading = "<details class=said id=readings><summary>Cost by reading</summary>"
        readings = (
            f"{heading}<table><thead><tr><th>Reading</th><th>Effort</th>"
            '<th class=num title="Sessions the reading has a row for in the log">Sessions</th>'
            '<th class=num title="Of those, the ones the model was asked">Calls</th>'
            "<th class=num>Tokens in</th><th class=num>Tokens out</th>"
            f'<th class=num title="The most tokens one answer took.{escape(cap)}">Longest'
            " answer</th><th class=num>Cost</th>"
            '<th title="Who answered the calls: as Docent names them, or Claude Code">Served'
            " by</th>"
            f"</tr></thead><tbody>{body}</tbody></table>{routed}{'</details>' if strip else ''}"
        )
    troubles = ""
    if run["troubles"]:
        items = []
        for trouble in run["troubles"]:  # a line, or a line and a way to more: (words, address)
            line, link = (trouble, None) if isinstance(trouble, str) else trouble
            more = ""
            if link:
                words, to = link
                more = f' <a href="{escape(to)}" target=_blank rel=noopener>{escape(words)}</a>'
            items.append(f"<li>{escape(line)}{more}</li>")
        troubles = f"<h2 id=troubles>What didn't go through</h2><ul>{''.join(items)}</ul>"
    sessions = "".join(session_section(session) for session in run["sessions"])
    score = ""
    if run.get("score"):
        score = (
            "<h2 id=score>Score against the raters</h2>"
            f"<pre class=score>{escape(run['score'])}</pre>"
        )
    elif run.get("no_score") and not strip:
        score = (
            f"<h2 id=score>Score against the raters</h2><p class=note>{escape(run['no_score'])}</p>"
        )
    jump = ""
    if len(run["sessions"]) > 1:
        places = [
            f'<a href="#{escape(session["anchor"])}">{escape(session["name"])}</a>'
            for session in run["sessions"]
        ]
        places += ['<a href="#score">Score</a>'] if score else []
        places += ['<a href="#readings">Cost by reading</a>'] if readings and not strip else []
        jump = f"<p class=jump>Jump to {' '.join(places)}</p>"
    links = []
    if run.get("collection_url"):
        links.append(
            f'<a class=plain href="{escape(run["collection_url"])}" target=_blank rel=noopener>'
            "Open the collection in Docent</a>"
        )
    if run.get("again_query") and not run["running"]:
        links.append(
            f'<a class=plain href="{site.prefix}/new?{escape(run["again_query"])}">'
            "Run these again in the same collection</a>"
        )
    said = ""
    if run["sessions"]:
        about = ""
        if any(session["visible"] for session in run["sessions"]) and strip:
            about = (
                "<p class=note>Each label is shown with the words it is about: the agent's"
                " message, and the human's.</p>" + key_card(run.get("key") or [], shut=True)
            )
        elif any(session["visible"] for session in run["sessions"]):
            about = (
                "<p class=note>Each label is shown with the words it is about: the agent's"
                " message, and the human's. They quote the sessions, so keep this page with"
                " the data: don't paste from it into an issue or a chat.</p>"
                + key_card(run.get("key") or [])
            )
        said = f"<h2>What the judge said</h2>{about}{jump}{sessions}"
    links = f"<p>{' '.join(links)}</p>" if links else ""
    lede = f"<p class=lede>{state} {escape(run['what'])}</p>{notices}{figures}{links}"
    if strip and not run["running"]:
        content = f"{lede}{troubles}{said}{score}{progress}{readings}"
    else:
        content = f"{lede}{progress}{troubles}{said}{score}{readings}"
    content += f"<p class=note>{escape(run['files'])}</p>"
    current = "projects" if strip else "runs"
    return page(run["title"], content, site, script, current=current, strip=strip)


# New sessions


# The search box: what it finds is swapped in while someone types. Without scripts the box is
# a form like any other, and Find asks for the page again.
FIND_SCRIPT = """
(() => {
  const form = document.querySelector('form.finder');
  const found = document.getElementById('found');
  if (!form || !found) return;
  const box = form.querySelector('input[type=search]');
  let asked = 0, waiting;
  box.addEventListener('input', () => {
    clearTimeout(waiting);
    waiting = setTimeout(async () => {
      const mine = ++asked;
      try {
        const reply = await fetch(form.dataset.find + '?q=' + encodeURIComponent(box.value));
        if (reply.ok && mine === asked) found.innerHTML = await reply.text();
      } catch (error) {}
    }, 220);
  });
})();
"""


def _pool_part(
    site: Site,
    pool: Mapping,
    token: str,
    title: str = "From a newer SWE-chat release",
    lead: str = "",
) -> str:
    """The new sessions: the list, each by its number, and the ways to add to it. `pool`
    also holds `result`, what an addition just did, and `problem`, why one wasn't made.
    `title` heads the part, and `lead` is what a page says first of where they come from."""
    result = ""
    if pool.get("result"):
        done = pool["result"]
        notes = "".join(f"<li>{escape(note)}</li>" for note in done["notes"])
        said = ""
        if done["said"]:
            said = (
                "<details><summary>What the converter said</summary>"
                f"<pre class=log>{escape(done['said'])}</pre></details>"
            )
        result = f"<div class=card><b>{escape(done['added'])}</b><ul>{notes}</ul>{said}</div>"
    rows = []
    for entry in pool["entries"]:
        off = " disabled" if entry["why"] else ""
        why = f" <span class=note>({escape(entry['why'])})</span>" if entry["why"] else ""
        tokens = f"{entry['tokens']:,}" if entry["tokens"] else ""
        cost = usd(entry["cost_usd"]) if entry["cost_usd"] is not None else ""
        rows.append(
            f"<tr><td><label class=pick><input type=checkbox name=new"
            f' value="{entry["number"]}"{off}> New session {entry["number"]}</label>{why}'
            f' <a class=note href="{site.prefix}/sessions/new/{entry["number"]}">read</a></td>'
            f"<td>{escape(entry['month'])}</td>"
            f"<td class=num>{entry['messages']:,}</td><td class=num>{entry['human_turns']:,}</td>"
            f"<td class=num>{tokens}</td><td class=num>{cost}</td>"
            f"<td>{escape(entry['how'])}, {escape(entry['added'])}</td></tr>"
        )
    if rows:
        again = ""
        if pool["can_add"] and any(entry["why"] for entry in pool["entries"]):
            again = (
                f'<form method=post action="{site.prefix}/sessions/convert">{_token(token)}'
                "<p><button class=plain>Convert the listed sessions again</button>"
                " <span class=note>With the current converter, for the ones a run can't"
                " read.</span></p></form>"
            )
        # The token stays out of this form: it is sent with GET, and would show in the address.
        listed = (
            f'<form method=get action="{site.prefix}/new"><input type=hidden name=from value=list>'
            "<table class=wide><thead><tr><th>Session</th><th>Started</th>"
            "<th class=num>Messages</th><th class=num>Human turns</th>"
            '<th class=num title="As the judge is shown it">Tokens</th>'
            f'<th class=num title="The input of all ten readings by {escape(pool["judge"])},'
            ' at list price. The cost page works it out exactly.">All ten readings, about</th>'
            f"<th>Added</th></tr></thead><tbody>{''.join(rows)}</tbody></table>"
            f"<p><button class=go>Start a run on the ticked ones</button></p></form>{again}"
        )
    else:
        listed = "<p class=note>None yet.</p>"
        if pool["can_add"]:
            listed = '<p class=note>None yet. <a href="#draw">Add one</a>.</p>'
    add = ""
    if pool["can_add"]:
        add = (
            "<h3 id=draw>Add sessions</h3>"
            f'<form method=post action="{site.prefix}/sessions/draw">{_token(token)}'
            "<div class=field><label for=count>Draw at random</label>"
            f"<input id=count type=number name=count min=1 max={pool['most_drawn']} value=5>"
            " <button class=plain>Draw and convert</button>"
            "<p class=note>From the release's sessions that are outside the study's release. A"
            " drawn session that isn't a Claude Code log, or has no human turn the agent"
            " answered, is left out and the next of the draw is taken.</p></div></form>"
            f'<form method=post action="{site.prefix}/sessions/add">{_token(token)}'
            "<div class=field><label for=ids>By ID</label>"
            "<textarea id=ids name=ids rows=4 spellcheck=false></textarea>"
            "<p><button class=plain>Add these</button></p>"
            f"<p class=note>One to a line, at most {pool['most_named']}: a session ID of the"
            " release, or the ID of an Entire.io checkpoint (12 characters, or a 26-character"
            " ULID), which adds each session of that checkpoint. What is written here isn't"
            " shown again: the result names each line by its place.</p></div></form>"
            f"<p class=note>{escape(pool['adding'])}</p>"
        )
    content = (
        f"{message(pool.get('problem') or '', 'bad')}{result}"
        f"<p>Sessions of a newer SWE-chat release ({escape(pool['release'])}) that the study's"
        " release doesn't hold. No rater is asked to label them, so the judge's labels on them"
        " are shown to everyone here. A page names one by its number on this list, never by"
        f" its ID. {escape(pool['where'])}</p>"
        f"<h3>On the list</h3>{listed}{add}"
    )
    return f"<h2 id=release>{escape(title)}</h2>{lead}{content}"


# Uploading sends each chosen file as it is, one at a time, and then shows the list again
# with what happened to each. The file names stay in the browser.
UPLOAD_SCRIPT = """
(() => {
  const form = document.getElementById('upload');
  if (!form) return;
  const card = document.getElementById('upload-said');
  const show = (lines, numbers = []) => {
    card.querySelector('ul').replaceChildren(...lines.map(text => {
      const line = document.createElement('li'); line.textContent = text; return line;
    }));
    const run = card.querySelector('p');
    run.hidden = !numbers.length;
    run.querySelector('a').href =
      form.dataset.new + '?from=list' + numbers.map(n => '&own=' + Number(n)).join('');
    card.hidden = !lines.length;
    if (lines.length) card.scrollIntoView({block: 'nearest'});
  };
  try {
    const kept = JSON.parse(sessionStorage.getItem('own-said') || 'null');
    if (kept) { show(kept.lines || [], kept.numbers || []); sessionStorage.removeItem('own-said'); }
  } catch (error) {}
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const files = [...form.querySelector('input[type=file]').files];
    const most = Number(form.dataset.most);
    if (!files.length) { show(['Choose at least one file.']); return; }
    if (files.length > most) { show(['At most ' + most + ' files at a time.']); return; }
    const send = form.querySelector('input[name=send]').checked ? '1' : '';
    form.querySelector('button').disabled = true;
    const lines = [], numbers = [];
    for (const [place, file] of files.entries()) {
      show([...lines, 'File ' + (place + 1) + ' of ' + files.length + ': bringing it in…']);
      let what;
      try {
        const reply = await fetch(
          form.action + '?name=' + encodeURIComponent(file.name) + '&send=' + send,
          {method: 'POST', body: file, headers: {
            'X-Judge-Token': form.dataset.token, 'Content-Type': 'application/octet-stream'}});
        const said = await reply.json();
        what = said.what || 'refused (' + reply.status + ')';
        numbers.push(...(said.numbers || []));
      } catch (error) { what = 'it could not be sent to the page'; }
      lines.push(file.name + ': ' + what + '.');
    }
    try {
      sessionStorage.setItem('own-said', JSON.stringify({lines, numbers}));
    } catch (error) {}
    location.replace(form.dataset.back + '?at=' + Date.now() + '#own');
  });
})();
"""

SENDING = (
    "A run uploads the sessions it reads to Docent, which keeps a copy, and sends them on to"
    " the model's provider: for a judge reached through OpenRouter, to OpenRouter and to"
    " whichever provider it picks for each call, which the run's page names. So a session"
    " brought in is kept on this machine, and no run can read it, until it is marked as one"
    " that may be sent. Mark only a session that is yours to send, or that is public under a"
    " license that allows it. The PI's rule for people's own sessions is that they never go"
    " to Docent (#134): leave those unmarked. Nothing is redacted on the way in: a log holds"
    " whatever passed through the session, a key or a sign-in code that was typed or printed"
    " included. These are not study data: collecting sessions for the study waits on the"
    " PI's review (#31)."
)
# What is added where a judge can be reached through Claude Code.
SENDING_DIRECT = (
    " A judge reached through Claude Code is the exception: it asks Anthropic from this"
    " machine under the login Claude Code has here, sends Docent nothing, and can read a"
    " session kept on this machine as it is. The page asks before it does."
)
OWN_TITLE = "From a file of your own"
OWN_TITLE_WITH_GITHUB = "From a file, or from a public GitHub repo"


def own_notice(own: Mapping, to_list: str = "#list") -> str:
    """What was just done to the sessions brought in, or why something wasn't: `result` and
    `problem`. `to_list` is where the list of them is, from the page this is on."""
    notice = message(own.get("problem") or "", "bad")
    if own.get("result"):
        done = own["result"]
        notes = "".join(f"<li>{escape(note)}</li>" for note in done["notes"])
        run = ""
        if own.get("kept"):
            run = (
                f'<p class=note>{escape(own["kept"])} <a href="{escape(to_list)}">To the'
                " list</a></p>"
            )
        if own.get("run_on"):
            run += f'<p><a class=go href="{escape(own["run_on"])}">Start a run on these</a></p>'
        notice += f"<div class=card><b>{escape(done['said'])}</b><ul>{notes}</ul>{run}</div>"
    return notice


def _own_list_front(site: Site, own: Mapping, token: str) -> str:
    """The same list on the front's page: what a session is and where it is from, one button
    for the ticked ones, and the rest folded away. What a judge reached through Docent needs
    (whether a session may be sent) is asked of nobody who doesn't open that fold."""
    rows = []
    for entry in own["entries"]:
        why = f" <span class=note>({escape(entry['why'])})</span>" if entry["why"] else ""
        rows.append(
            f"<tr><td><label class=pick><input type=checkbox name=own"
            f' value="{entry["number"]}"> {escape(entry["name"])}</label>{why}</td>'
            f"<td>{escape(entry['from'])}</td><td>{escape(entry['month'])}</td>"
            f"<td class=num>{entry['messages']:,}</td><td>{escape(entry['added'])}</td>"
            f'<td class=act><a href="{site.prefix}/sessions/own/{entry["number"]}">Read</a></td>'
            "</tr>"
        )
    if not rows:
        return "<p class=note>None yet.</p>"
    again = ""
    if own.get("convert"):
        again = (
            "<p><button class=plain name=do value=convert>Convert the listed sessions"
            " again</button> <span class=note>With the current converter, each from its"
            " log as it was brought in: for the ones a run can't read.</span></p>"
        )
    sent = sum(entry["sending"] == "May be sent" for entry in own["entries"])
    marked = (
        "None is marked as one that may be sent to Docent."
        if not sent
        else f"{sent:,} of them {'is' if sent == 1 else 'are'} marked as one that may be sent"
        " to Docent."
    )
    return (
        f'<form method=post action="{site.prefix}/sessions/own#own">{_token(token)}'
        "<div class=scroll><table class=wide><thead><tr><th>Session</th><th>From</th>"
        "<th>Started</th><th class=num>Messages</th><th>Brought in</th><th></th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table></div>"
        "<p><button class=go name=do value=run>Give the ticked ones to a judge</button></p>"
        "<details class=said><summary>Remove sessions, and what a judge reached through"
        " Docent needs</summary>"
        "<p><label class=pick><input type=checkbox name=sure> Remove the ticked ones for"
        " good: the log and its conversion. A run already made keeps its labels, and"
        " Docent keeps what it was sent.</label>"
        "<button class=plain name=do value=remove>Remove from this machine</button></p>"
        f"{again}<p class=note>{escape(SENDING)}</p><p class=note>{marked}</p>"
        "<p><label class=pick><input type=checkbox name=mine> The ticked ones are mine to"
        " send, or public under a license that allows it, and none is a session that"
        " must stay off Docent.</label>"
        "<button class=plain name=do value=allow>They may be sent</button>"
        " <button class=plain name=do value=keep>Keep them on this machine</button></p>"
        "</details></form>"
    )


def own_list(site: Site, own: Mapping, token: str, front: bool = False) -> str:
    """The list of sessions brought in, with what can be done to the ticked ones. The
    front's page has its own, with less on it."""
    if front:
        return _own_list_front(site, own, token)
    rows = []
    for entry in own["entries"]:
        why = f" <span class=note>({escape(entry['why'])})</span>" if entry["why"] else ""
        tokens = f"{entry['tokens']:,}" if entry["tokens"] else ""
        cost = usd(entry["cost_usd"]) if entry["cost_usd"] is not None else ""
        rows.append(
            f"<tr><td><label class=pick><input type=checkbox name=own"
            f' value="{entry["number"]}"> {escape(entry["name"])}</label>{why}'
            f' <a class=note href="{site.prefix}/sessions/own/{entry["number"]}">read</a></td>'
            f"<td>{escape(entry['from'])}</td><td>{escape(entry['month'])}</td>"
            f"<td class=num>{entry['messages']:,}</td><td class=num>{entry['human_turns']:,}</td>"
            f"<td class=num>{tokens}</td><td class=num>{cost}</td>"
            f"<td>{escape(entry['sending'])}</td><td>{escape(entry['added'])}</td></tr>"
        )
    if not rows:
        return "<p class=note>None yet.</p>"
    sending = (
        "<p><label class=pick><input type=checkbox name=mine> The ticked ones are mine to"
        " send, or public under a license that allows it, and none is a session that"
        " must stay off Docent.</label>"
        "<button class=plain name=do value=allow>They may be sent</button>"
        " <button class=plain name=do value=keep>Keep them on this machine</button></p>"
    )
    run = "Start a run on the ticked ones"
    return (
        f'<form method=post action="{site.prefix}/sessions/own#own">{_token(token)}'
        "<table class=wide><thead><tr><th>Session</th><th>From</th><th>Started</th>"
        "<th class=num>Messages</th><th class=num>Human turns</th>"
        '<th class=num title="As the judge is shown it">Tokens</th>'
        f'<th class=num title="The input of all ten readings by {escape(own["judge"])},'
        ' at list price. The cost page works it out exactly.">All ten readings, about</th>'
        f"<th>Sending</th><th>Added</th></tr></thead><tbody>{''.join(rows)}</tbody></table>"
        f"<p><button class=go name=do value=run>{run}</button></p>"
        f"{sending}"
        "<p><label class=pick><input type=checkbox name=sure> Remove the ticked ones for"
        " good: the log and its conversion. A run already made keeps its labels, and"
        " Docent keeps what it was sent.</label>"
        "<button class=plain name=do value=remove>Remove from this machine</button></p>"
        + (
            "<p><button class=plain name=do value=convert>Convert the listed sessions"
            " again</button> <span class=note>With the current converter, each from its"
            " log as it was brought in: for the ones a run can't read.</span></p>"
            if own.get("convert")
            else ""
        )
        + "</form>"
    )


def upload_form(site: Site, own: Mapping, token: str) -> str:
    """The form a log is brought in with as a file, on the pages an app hosts. The front's
    own first page has the button for it (front.py)."""
    send = (
        "<label class=pick><input type=checkbox name=send> These may be sent to Docent and"
        " the model provider: they are mine to send.</label>"
    )
    return (
        f'<form id=upload action="{site.prefix}/sessions/upload"'
        f' data-token="{escape(token)}" data-back="{site.prefix}/sessions"'
        f' data-new="{site.prefix}/new" data-most="{own["most_files"]}">'
        '<div class=field><input type=file multiple accept=".jsonl,.json,.txt,.log"></div>'
        f"{send}"
        "<p><button class=plain>Bring in and convert</button></p>"
        "<p class=note>A Claude Code log: the .jsonl file Claude Code writes for each"
        " session, under ~/.claude/projects/, in a folder named for the project. In the"
        " Mac's file window, Cmd+Shift+G takes a typed path and Cmd+Shift+. shows hidden"
        f" folders. Up to {own['most_files']} files at a time, each up to"
        f" {own['most_mb']} MB. A file that isn't a Claude Code log, or holds a session of"
        " the study, is left out.</p></form>"
    )


def github_part(site: Site, own: Mapping, token: str, at: str = "#own") -> str:
    """The form that looks at a public GitHub repo, and what a look found there, with the
    form that pulls from it. `at` is where on its page what comes of either is shown."""
    part = (
        f'<form method=post action="{site.prefix}/sessions/github{at}">{_token(token)}'
        "<div class=field><label for=repo>The repo</label>"
        '<input id=repo type=text name=repo placeholder="owner/name" spellcheck=false'
        f' value="{escape(own.get("repo") or "")}">'
        " <button class=plain>Look at the repo</button>"
        "<p class=note>For a repo whose sessions Entire.io saves with the code."
        " Looking reads none of them: only whether there are any, and the repo's"
        " license. Only public repos on github.com are asked, without your saved"
        " sign-ins.</p></div></form>"
    )
    found = own.get("found")
    if not found:
        return part
    off = "" if found["passes_on"] else " disabled"
    pull = ""
    if found["any"]:
        pull = (
            f'<form method=post action="{site.prefix}/sessions/github/pull{at}">'
            f"{_token(token)}<input type=hidden name=repo"
            f' value="{escape(found["repo"])}">'
            "<div class=field><label for=count>Pull the latest</label>"
            f"<input id=count type=number name=count min=1"
            f" max={own['most_checkpoints']} value=3> checkpoints</div>"
            "<div class=field><label for=ids>Or these, by checkpoint ID</label>"
            "<textarea id=ids name=ids rows=3 spellcheck=false></textarea>"
            f"<p class=note>One to a line, at most {own['most_checkpoints']}: 12"
            " characters, or a 26-character ULID. With IDs written here, the count"
            " above isn't used.</p></div>"
            f"<label class=pick><input type=checkbox name=send{off}> They may be sent"
            " to Docent and the model provider.</label>"
            "<p><button class=plain>Pull and convert</button></p>"
            "<p class=note>Each session of each checkpoint is fetched and converted."
            " One that isn't a Claude Code log is left out, and so is one of the"
            " study's.</p></form>"
        )
    return part + (
        f"<div class=card><b>{escape(found['repo'])}</b>"
        f"<p>{escape(found['license'])}</p><p>{escape(found['holds'])}</p>{pull}</div>"
    )


def _own_part(site: Site, own: Mapping, token: str) -> str:
    """The sessions brought in: the list, and the ways to bring more: a file, or a public
    GitHub repo. `own` also holds `result` (what was just done), `problem` (why something
    wasn't) and `found` (what a look at a repo found)."""
    notice = own_notice(own)
    listed = own_list(site, own, token)
    add = ""
    if own["can_add"]:
        finder = own.get("finder")
        if finder is not None:
            add = (
                "<h3 id=add>Find a session on this machine</h3>"
                f'<form class=finder method=get action="{site.prefix}/sessions#add"'
                f' data-find="{site.prefix}/sessions/find">'
                "<input type=search name=find autocomplete=off spellcheck=false"
                f' placeholder="Type a project\'s name" aria-label="A project\'s name"'
                f' value="{escape(finder["typed"])}"> <button class=plain>Find</button></form>'
                f"<p class=note>Looks in {escape(finder['where'])}, where Claude Code keeps a"
                " log of each session on this machine. Nothing is copied or sent by"
                " looking.</p>"
                f"<div id=found>{found_logs(site, finder, token)}</div>"
                "<h3 id=file>Or choose a file yourself</h3>"
            )
        else:
            add = "<h3 id=add>Bring in a file</h3>"
        add += upload_form(site, own, token)
        if own.get("github"):
            add += "<h3 id=github>Pull from a public GitHub repo</h3>"
            add += github_part(site, own, token)
    hub = ", or the sessions Entire.io saved in a public GitHub repo" if own.get("github") else ""
    return (
        f"<h2 id=own>{escape(own['title'])}</h2>"
        f"{notice}<div class=card id=upload-said hidden><b>Files brought in</b><ul></ul>"
        "<p hidden><a class=go>Start a run on these</a></p></div>"
        "<p>Sessions that are in no SWE-chat release: a Claude Code log from your own"
        f" machine{hub}. No rater is asked to label them, so the judge's labels on them are"
        " shown to everyone here.</p>"
        f'<div class="card warn"><b>Kept on this machine until you say otherwise.</b>'
        f" {escape(SENDING)}{escape(SENDING_DIRECT) if own.get('direct') else ''}</div>"
        # Bringing one in comes before the list: it is what the page is opened for.
        f"{add}<h3 id=list>On the list</h3>"
        f"<p class=note>A page names one by its number on this list. {escape(own['where'])}</p>"
        f"{listed}"
    )


def _size(size: int) -> str:
    """A file's size as a person reads it."""
    return f"{size / 1e6:,.1f} MB" if size >= 1e6 else f"{max(1, round(size / 1e3)):,} kB"


def found_logs(site: Site, finder: Mapping, token: str) -> str:
    """The logs on this machine that go by what was typed, to tick and bring in: a project
    at a time, each session with when it was last written, its size and how the human's
    first words start. The search box swaps this in while someone types."""
    projects = finder["projects"]
    if not projects:
        if finder["typed"]:
            return "<p class=note>No project on this machine goes by that name.</p>"
        return f"<p class=note>No Claude Code sessions in {escape(finder['where'])}.</p>"
    parts = []
    for project in projects:
        rows = []
        for log in project["logs"]:
            starts = (
                f"<td class=starts>{escape(log['starts'])}</td>"
                if log["starts"]
                else "<td class=note>No typed words in its first lines</td>"
            )
            if log["listed"]:
                pick = (
                    f'<label class="pick off"><input type=checkbox disabled>'
                    f" {escape(log['when'])}</label>"
                    f" <span class=note>on the list as {escape(log['listed'])}</span>"
                )
            else:
                pick = (
                    f'<label class=pick><input type=checkbox name=log value="{escape(log["key"])}">'
                    f" {escape(log['when'])}</label>"
                )
            rows.append(f"<tr><td>{pick}</td><td class=num>{_size(log['size'])}</td>{starts}</tr>")
        shown = len(project["logs"])
        count = "1 session" if project["count"] == 1 else f"{project['count']:,} sessions"
        if project["count"] > shown:
            count += f", the latest {shown} shown"
        where = f"{escape(project['path'])}, " if project["path"] else ""
        parts.append(
            f"<div class=project><b>{escape(project['name'])}</b>"
            f" <span class=note>{where}{count}</span>"
            f"<table class=wide><tbody>{''.join(rows)}</tbody></table></div>"
        )
    more = ""
    if finder["more"]:
        others = (
            "1 more project matches"
            if finder["more"] == 1
            else (f"{finder['more']:,} more projects match")
        )
        more = f"<p class=note>{others}: type more of the name.</p>"
    if not finder["typed"]:
        more += (
            "<p class=note>These are the projects worked in latest. Type a name for another.</p>"
        )
    return (
        f'<form method=post action="{site.prefix}/sessions/find#own">{_token(token)}'
        f'<input type=hidden name=find value="{escape(finder["typed"])}">'
        f"{''.join(parts)}{more}"
        "<label class=pick><input type=checkbox name=send> These may be sent to Docent and the"
        " model provider: they are mine to send.</label>"
        f"<p><button class=go>Bring in the ticked ones</button>"
        f" <span class=note>Up to {finder['most']} at a time.</span></p></form>"
    )


def pool_page(site: Site, pool: Mapping | None, token: str, own: Mapping | None = None) -> str:
    """The sessions a run can read beside the study's: the new ones of a newer SWE-chat
    release (`pool`) and the ones brought in from a file or from GitHub (`own`), each where
    the place has them."""
    release = _pool_part(site, pool, token) if pool is not None else ""
    brought = _own_part(site, own, token) if own is not None else ""
    # Where a session can be brought in here, that part comes first: it is what the page is
    # most often opened for. Elsewhere the release's sessions are the ones that can be added.
    adds = own is not None and own["can_add"]
    content = brought + release if adds else release + brought
    # The ways to add a session, first: each is further down the page.
    ways = []
    if own is not None and own["can_add"]:
        if own.get("finder") is not None:
            ways.append(("#add", "Find a session on this machine"))
            ways.append(("#file", "Choose a log file"))
        else:
            ways.append(("#add", "Choose a log file"))
        if own.get("github"):
            ways.append(("#github", "Pull from a public GitHub repo"))
    if pool is not None:
        ways.append(("#release", "Take from a newer SWE-chat release"))
    if len(ways) > 1:
        links = "".join(f'<a class=plain href="{to}">{escape(text)}</a>' for to, text in ways)
        content = (
            "<p>Sessions from outside the study, for a judge to read. Ways to add one:</p>"
            f"<p class=ways>{links}</p>{_listed_now(pool, own)}{content}"
        )
    script = UPLOAD_SCRIPT + FIND_SCRIPT if own is not None else ""
    return page("Add sessions", content, site, script, current="sessions")


def _listed_now(pool: Mapping | None, own: Mapping | None) -> str:
    """How many sessions are on each list already, with the way to each list: the lists
    come after the ways to add."""
    have = []
    if own is not None and own["entries"]:
        have.append(f'<a href="#list">{len(own["entries"]):,} brought in</a>')
    if pool is not None and pool["entries"]:
        have.append(f'<a href="#release">{len(pool["entries"]):,} from the newer release</a>')
    if not have:
        return ""
    return f"<p class=note>On the lists now: {' and '.join(have)}.</p>"


# The oversight map


MAP_STATE = {  # a map's state, as the badge's kind
    "making": "running",
    "made": "finished",
    "stopped": "cut-short",
    "cut off": "interrupted",
    "failed": "failed",
    "by hand": "by-hand",
}
MAP_STATE_WORDS = {
    "making": "In progress",
    "made": "Complete",
    "stopped": "Stopped",
    "cut off": "Interrupted",
    "failed": "Failed",
    "by hand": "Run from the command line",
}
# What the prototype's own notes ask of whoever tries it (explore/README.md).
MAP_ASKS = (
    "Do the feature areas look sensible for your project?",
    "Under Oversight by feature, are the parts listed first really code you haven't checked?",
)
MAP_PRIVATE = "Don't share the folder. The summary numbers are safe to share."


def _map_fields(fields: Mapping) -> str:
    """A map's form, carried on as it was filled in."""
    kept = "".join(
        f'<input type=hidden name={name} value="{escape(str(fields.get(name) or ""))}">'
        for name in ("repo", "name", "ref", "model")
    )
    kept += "<input type=hidden name=sample value=1>" if fields.get("sample") else ""
    if fields.get("local"):
        kept += f'<input type=hidden name=local value="{escape(str(fields["local"]))}">'
    return kept + ("<input type=hidden name=codex value=on>" if fields.get("codex") else "")


def _map_query(fields: Mapping) -> str:
    """The same, as the form's own address takes it."""
    kept = [(name, str(fields.get(name) or "")) for name in ("repo", "name", "ref", "model")]
    kept.append(("codex", "on" if fields.get("codex") else "off"))
    return "&".join(f"{name}={quote(value, safe='')}" for name, value in kept if value)


def _map_row(site: Site, made: Mapping) -> str:
    to = f"{site.prefix}/maps/{escape(made['slug'])}"
    opens = (
        " · ".join(f'<a href="{to}/{page}">{escape(words)}</a>' for page, words in made["pages"])
        if made["ready"]
        else "<span class=note>No pages yet</span>"
    )
    cost = usd(made["cost_usd"]) if made["cost_usd"] is not None else ""
    logs = f"{made['logs']:,}" if made["logs"] else ""
    sample = " <span class=tag>Sample project</span>" if made.get("sample") else ""
    return (
        f'<tr><td><a href="{to}">{escape(made["name"])}</a>{sample}'
        + (f"<br><span class=note>{escape(made['repo'])}</span>" if made.get("repo") else "")
        + "</td>"
        f"<td>{escape(made['snapshot'])}</td><td>{escape(made['judge'])}</td>"
        f"<td>{escape(made['when'])}</td><td class=num>{logs}</td><td class=num>{cost}</td>"
        f"<td>{state_badge(MAP_STATE.get(made['state'], 'by-hand'), made['state_words'])}</td>"
        f"<td>{opens}</td></tr>"
    )


def maps_table(site: Site, maps: Sequence[Mapping]) -> str:
    """The oversight maps on this machine, a row each."""
    if not maps:
        return "<p class=note>No maps on this computer yet.</p>"
    rows = "".join(_map_row(site, made) for made in maps)
    return (
        "<table class=wide><thead><tr><th>Project</th><th>Snapshot</th><th>Model</th>"
        "<th>Analyzed</th><th class=num>Sessions</th>"
        '<th class=num title="List price that Claude Code reported for all model calls in'
        " the map's folder\">Cost</th><th></th><th>Open</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
    )


def maps_page(site: Site, view: Mapping, token: str) -> str:
    """The oversight maps on this machine, and the form one is made with. `view` holds
    `maps`, the form's `fields` as they are filled in, the `picks` to fill the folder in
    with, the `models` to ask, and `missing`: why none can be made here, where that is so."""
    intro = (
        "<p class=lede>An oversight map shows how much of a project's agent-written code you"
        " have checked. It is built from your own Claude Code sessions.</p>"
        "<p>The analysis compares your sessions with the project's code. It labels each part an"
        " agent wrote as checked by you, checked by AI only, or unchecked. The map has three"
        " pages: a scorecard by feature area, oversight by feature (each area's level and its"
        " least-checked parts), and a code reader with every line labeled.</p>"
        "<p class=note>This runs the PI's prototype (<code>explore/README.md</code>)"
        " unchanged. The analysis isn't calibrated, so its numbers are a rough estimate, not a"
        " measurement.</p>"
    )
    problem = message(view.get("problem", ""), "bad")
    listed = maps_table(site, view["maps"])
    if view.get("missing"):
        form = message(view["missing"], "warn")
    else:
        fields = view["fields"]
        picks = ""
        if view["picks"]:
            links = " ".join(
                f'<a href="{site.prefix}/maps?repo={quote(pick["path"], safe="")}#make"'
                f' title="{escape(pick["path"])}">{escape(pick["name"])}</a>'
                for pick in view["picks"]
            )
            picks = f"<p class=jump>Projects with sessions on this computer: {links}</p>"
        models = "".join(
            f'<label class=pick><input type=radio name=model value="{escape(value)}"'
            f"{' checked' if value == fields['model'] else ''}> {escape(words)}"
            + (f" <span class=note>{escape(note)}</span>" if note else "")
            + "</label>"
            for value, words, note in view["models"]
        )
        form = (
            f'<form method=post action="{site.prefix}/maps/check">{_token(token)}'
            "<div class=field><label for=repo>Project folder</label>"
            f'<input type=text id=repo name=repo value="{escape(fields["repo"])}"'
            ' placeholder="~/code/my-project" required autocomplete=off spellcheck=false>'
            "<p class=note>A git checkout of the project on this computer. The analysis only"
            " reads it.</p>"
            f"{picks}</div>"
            "<div class=field><label for=name>Project name</label>"
            f'<input type=text id=name name=name value="{escape(fields["name"])}"'
            ' placeholder="the repository\'s name" autocomplete=off spellcheck=false>'
            "<p class=note>If you leave this empty, the repository's name is used. The analysis"
            " reads the sessions that Claude Code ran in folders whose names contain it.</p></div>"
            "<div class=field><label for=ref>Snapshot</label>"
            f'<input type=text id=ref name=ref value="{escape(fields["ref"])}"'
            " autocomplete=off spellcheck=false>"
            "<p class=note>The version of the code to analyze. Enter a branch, a tag or a"
            " commit from the checkout.</p></div>"
            f"<fieldset><legend>Model</legend>{models}</fieldset>"
            f"<label class=pick><input type=checkbox name=codex"
            f"{' checked' if fields['codex'] else ''}> Also read this project's Codex threads,"
            " if this computer has any</label>"
            "<p><button class=go>Preview what will be read</button>"
            " <span class=note>The preview doesn't call a model or send anything.</span></p></form>"
        )
    content = (
        f"{intro}{problem}<h2>Maps on this computer</h2>{listed}"
        f"<h2 id=make>Analyze a project</h2>{form}"
    )
    return page(MAPS, content, site, current="maps")


PREVIEW = "Preview: what the analysis will read"


def map_check_page(site: Site, view: Mapping, token: str) -> str:
    """What a map would read, before anything is asked: `checks` of (state, text, more), the
    `problems` that keep it from being made, and the form to start it when there are none."""
    items = []
    for state, text, more in view["checks"]:
        extra = f" <span class=note>{escape(more)}</span>" if more else ""
        items.append(f"<li class={state}>{escape(text)}{extra}</li>")
    found = f"<div class=card><b>On this computer</b><ul class=checks>{''.join(items)}</ul></div>"
    back = f"{site.prefix}/maps?{escape(_map_query(view['fields']))}#make"
    back_words, change, current = "Back to the form", "Change settings", "maps"
    if view["fields"].get("sample"):  # the sample project has no form: its page is the way back
        back, back_words, change = f"{site.prefix}/demo", "Back to the sample", "Cancel"
        current = "demo"
    elif view.get("back"):  # asked for from a project's page
        back, back_words = view["back"]
        change, current = "Cancel", "projects"
    if view["problems"]:
        problems = "".join(f"<li>{escape(problem)}</li>" for problem in view["problems"])
        form = ""
        if current == "projects":  # the form takes another snapshot, or another name
            to = f"{site.prefix}/maps?{escape(_map_query(view['fields']))}#make"
            form = f' <a class=plain href="{to}">Use the form instead</a>'
        content = (
            f'<div class="card bad"><b>The analysis can\'t run yet.</b><ul>{problems}</ul></div>'
            f'{found}<p><a class=go href="{escape(back)}">{back_words}</a>{form}</p>'
        )
        return page(PREVIEW, content, site, current=current)
    notes = "".join(f"<p class=note>{escape(note)}</p>" for note in view["notes"])
    limit = (
        f" The analysis stops automatically if the cost Claude Code reports passes {view['limit']}."
        if view.get("limit")
        else ""
    )
    start = (
        "<h2>What happens when you start</h2>"
        f"<p>The analysis reads these sessions. Through Claude Code, it asks"
        f" {escape(view['judge'])} about each code file a session wrote, and asks twice about"
        " each message you sent. Your session text is sent to Anthropic under the login"
        " above. Nothing is sent anywhere else.</p>"
        f"<p>{escape(view['pays'])}</p>"
        "<p>For scale, 11 sessions with about 660 human turns cost about $6 at list price on"
        " Haiku. A small project takes a few minutes. A large one can take an hour or more."
        f"{escape(limit)} Answers are saved in the map's folder, so stopping loses nothing."
        " Re-running only asks for what's missing, unless the sessions, the snapshot or the"
        " analysis code changed. Then everything is re-analyzed.</p>"
        f'<form method=post action="{site.prefix}/maps">{_token(token)}'
        f"{_map_fields(view['fields'])}"
        "<label class=pick><input type=checkbox name=mine required> I'm allowed to send these"
        " sessions. Their text goes to Anthropic under that login.</label>"
        "<p><button class=go>Start analysis</button>"
        f' <a class=plain href="{escape(back)}">{change}</a></p></form>'
    )
    return page(PREVIEW, f"{found}{notes}{start}", site, current=current)


def map_page(site: Site, view: Mapping, token: str) -> str:
    """One map: where it stands, the way to its pages, and what the prototype said."""
    to = f"{site.prefix}/maps/{escape(view['slug'])}"
    badge = state_badge(MAP_STATE.get(view["state"], "by-hand"), view["state_words"])
    lede = f"<p class=lede>{badge} {escape(view['what'])}</p>"
    if view.get("back"):  # a project's map: its page is the way back, and where it is made
        address, name = view["back"]
        lede = (
            f'<p class=crumb><a href="{escape(address)}">{escape(name)}</a> › About this map</p>'
            + lede
        )
    opens = ""
    if view["ready"]:
        first, *rest = view["pages"]
        opens = (
            f'<p><a class=go href="{to}/{first[0]}">Open the {escape(first[1].lower())}</a> '
            + " ".join(f'<a class=plain href="{to}/{page}">{escape(w)}</a>' for page, w in rest)
            + "</p>"
        )
    said = "\n".join(view["lines"])
    script = ""
    if view["running"]:
        script = (
            f"const url = {json.dumps(to + '/status')};"
            "const log = document.getElementById('log'), count = document.getElementById('count');"
            "async function look() { try { const reply = await fetch(url);"
            " const status = await reply.json();"
            " if (!status.running) { location.reload(); return; }"
            " const down = log.scrollTop + log.clientHeight >= log.scrollHeight - 8;"
            " log.textContent = status.lines.join('\\n'); count.textContent = status.count;"
            " if (down) log.scrollTop = log.scrollHeight; } catch (error) {}"
            " setTimeout(look, 2000); } setTimeout(look, 2000);"
            " log.scrollTop = log.scrollHeight;"
        )
        older = (
            "<p class=note>The map below is from the previous analysis. It updates when this"
            " one finishes.</p>"
            if view["ready"]
            else ""
        )
        content = (
            f'{lede}<div class="card warn"><b>Analysis in progress.</b>'
            f" <span id=count>{escape(view['count'])}</span>"
            f'<form method=post action="{to}/stop">{_token(token)}'
            "<p><button class=plain>Stop</button></p></form>"
            "<p class=note>Progress so far is saved if you stop. You can close this page. The"
            " analysis keeps running while the app is running.</p></div>"
            f"<h2>Analysis log</h2><pre class=log id=log>{escape(said)}</pre>"
            f"{older}{opens}"
        )
        return page(view["title"], content, site, script, current="maps")
    notice = message(view.get("note") or "", "warn")
    if view["why"]:
        kind = "bad" if view["state"] == "failed" else "warn"
        lead = "" if view["state"] in ("made", "by hand") else "The last analysis didn't finish. "
        notice += message(f"{lead}{view['why']}", kind)
    if view["failed"]:
        calls = "1 call" if view["failed"] == 1 else f"{view['failed']:,} calls"
        notice += message(
            f"{calls} to the model failed last time, so their results are missing from the"
            " map. Re-running retries them and redoes anything that depended on them.",
            "warn",
        )
    if view["ready"] and view["state"] not in ("made", "by hand"):
        opens = "<p class=note>This map is from the last complete analysis.</p>" + opens
    figures = ""
    if view["figures"]:
        figures = (
            "<div class=figures>"
            + "".join(_figure(value, label) for value, label in view["figures"])
            + "</div>"
        )
    asks = ""
    if view["ready"]:
        asks = (
            "<h2>Feedback we&#39;d like</h2><ul>"
            + "".join(f"<li>{escape(ask)}</li>" for ask in MAP_ASKS)
            + "</ul>"
        )
    reported = ""
    if said:
        reported = (
            f"<h2>Analysis log</h2><pre class=log>{escape(said)}</pre>"
            "<p class=note>The last lines are counts and percentages. They don't include"
            " session text or your project's file names.</p>"
        )
    again = ""
    if view.get("back") and not view.get("fields"):
        again = (
            f'<p><a class=plain href="{escape(view["back"][0])}">Analyze again from the'
            " project page</a></p>"
        )
    if view.get("fields"):
        again = (
            "<h2>Analyze again</h2><p>The analysis reads any new sessions and only asks the"
            " model what it hasn't answered yet. It uses the code in the checkout at that"
            " time.</p>"
            f'<form method=post action="{site.prefix}/maps/check">{_token(token)}'
            f"{_map_fields(view['fields'])}"
            "<button class=plain>Preview what will be read</button></form>"
        )
    content = (
        f"{lede}{notice}{opens}{figures}{asks}{reported}{again}"
        f"<p class=note>{escape(view['where'])}</p>"
    )
    return page(view["title"], content, site, current="maps")


# The strip marks the page the frame was opened at. The frame is boxed in, so where a link
# inside it has gone since can't be seen from here: from then on the strip marks none.
MAP_FRAME_SCRIPT = """
(() => {
  const frame = document.querySelector('iframe.map');
  let loads = 0;
  frame.addEventListener('load', () => {
    if (++loads < 2) return;
    for (const place of document.querySelectorAll('.mapbar nav a[aria-current]'))
      place.removeAttribute('aria-current');
  });
})();
"""


def map_frame_page(site: Site, view: Mapping) -> str:
    """One of a map's three pages, as the prototype wrote it, in a frame under the bar. The
    frame is boxed in (`sandbox`): the prototype's scripts run in it and reach nothing here."""
    to = f"{site.prefix}/maps/{escape(view['slug'])}"
    places = "".join(
        f'<a href="{to}/{page}"'
        f"{' aria-current=page' if page == view['page'] else ''}>{escape(words)}</a>"
        for page, words in view["pages"]
    )
    file = f"{to}/files/{quote(view['key'], safe='')}/{view['page']}.html"
    words = dict(view["pages"])[view["page"]]
    # A map of the sample project says so, and what is to be known of its answers.
    sample = ""
    if view.get("sample"):
        note = f' title="{escape(view["note"])}"' if view.get("note") else ""
        said = f"Sample map, {view['by']}" if view.get("by") else "Sample map"
        sample = f"<span class=tag{note}>{said}</span>"
    body = (
        f"{bar(site, 'demo' if view.get('sample') else 'maps')}"
        f'<div class=mapbar><a href="{to}">{MAPS} of <b>{escape(view["name"])}</b></a>'
        f"<nav>{places}</nav>{sample}"
        f'<a class=out href="{file}" target=_blank rel=noopener>Open in a new tab</a></div>'
        f'<iframe class=map sandbox="allow-scripts" src="{file}"'
        f' title="{escape(words)} of {escape(view["name"])}"></iframe>'
    )
    title = f"{words}: {view['name']}"
    return document(title, body, MAP_FRAME_SCRIPT, framed=True, front=site.front)


# Docent's catalog, and converting


def check_page(site: Site, model: str, entries: Sequence[Mapping], problem: str = "") -> str:
    if problem:
        return page("Docent check", message(problem, "bad"), site)
    rows = "".join(
        f"<tr><td>{escape(str(entry.get('reasoning_effort') or 'none'))}</td>"
        f"<td class=num>{int(entry.get('context_window') or 0):,}</td></tr>"
        for entry in entries
    )
    found = (
        f"<table><thead><tr><th>Effort</th><th class=num>Context window (tokens)</th></tr>"
        f"</thead><tbody>{rows}</tbody></table>"
        if entries
        else "<div class=\"card bad\">Docent's catalog has no entry for this model, so it can't"
        " run it for this account.</div>"
    )
    content = (
        f"<p>Docent answered with your key. Its catalog's entries for <b>{escape(model)}</b>:</p>"
        f"{found}"
        "<p>The catalog doesn't say who pays. After a run, Docent's"
        ' <a href="https://docent.transluce.org/settings/usage" target=_blank rel=noopener>Usage'
        " page</a> does: the spend is listed under your own key for the provider, or drawn from"
        " the weekly free allowance. Your own key is saved under Settings, Model Providers, in"
        " the Docent account your Docent key belongs to.</p>"
    )
    return page("Docent check", content, site)


def claude_check_page(site: Site, said: str, ready: bool, on_a_plan: bool) -> str:
    """What Claude Code said of itself on this machine: `said`, in a sentence. No model was
    asked."""
    if not ready:
        return page("Claude Code check", message(said, "bad"), site)
    pays = (
        "A judge reached through it draws on the plan's usage, which Claude Code shows under"
        " /usage. Nothing is charged by the call unless usage credits are on for the account"
        " and the plan's limit is passed."
        if on_a_plan
        else "A judge reached through it is billed by the token, to that account."
    )
    content = (
        f"<p>{escape(said)}</p><p>{escape(pays)}</p>"
        "<p>Each call is one run of <code>claude -p</code> with no tools, none of the account's"
        " connectors, no settings files and no saved session. It is given none of this page's"
        " keys: with an API key in its environment Claude Code would use the key in place of"
        " the login.</p>"
    )
    return page("Claude Code check", content, site)


def convert_page(
    site: Site, ok: bool, output: str, what: str = "The calibration sessions", back: str = "/"
) -> str:
    """What converting `what` did, with the way `back` to the page it was asked from."""
    head = (
        message(f"{what} were converted.", "")
        if ok
        else message("Converting didn't finish cleanly. What the converter said:", "bad")
    )
    content = (
        f"{head}<pre class=log>{escape(output)}</pre>"
        f'<p><a class=go href="{site.prefix}{back}">Back</a></p>'
    )
    return page("Converting sessions", content, site)
