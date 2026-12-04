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

from comprehension_analysis.rater_tool.pages import LAZY_SCRIPT, STYLE, legend, session_view
from comprehension_analysis.rater_tool.proposal import Proposal

JUDGE_STYLE = """
header.bar { display: flex; align-items: center; gap: 18px; }
header.bar h1 { flex: 1; }
header.bar a { font-size: 13px; }
main.judge { max-width: 980px; margin: 0 auto; padding: 14px 24px 80px; flex: none; }
main.judge h2 { font-size: 15px; margin: 26px 0 8px; }
main.judge h3 { font-size: 14px; margin: 18px 0 6px; }
.note { color: var(--muted); font-size: 13px; }
.card { border: 1px solid var(--line); border-radius: 8px; padding: 10px 16px; margin: 12px 0;
  background: var(--paper); }
.card.warn { border-color: #ecd6a6; background: var(--mark-tint); }
.card.bad { border-color: #f1b9b7; background: #fdf1f0; }
.checks { list-style: none; padding: 0; margin: 6px 0; }
.checks li { padding: 3px 0 3px 24px; position: relative; }
.checks li::before { position: absolute; left: 2px; font-weight: 700; }
.checks li.ok::before { content: "\\2713"; color: #2d6a3e; }
.checks li.missing::before { content: "\\2717"; color: var(--alert); }
.checks li.optional::before { content: "\\2013"; color: var(--muted); }
.state { display: inline-block; font-size: 12px; font-weight: 600; padding: 0 8px;
  border-radius: 9px; line-height: 20px; white-space: nowrap; }
.state.running { background: #e4ecff; color: #1f4fae; }
.state.finished { background: #e3f3e8; color: #1f6a3a; }
.state.cut-short, .state.interrupted, .state.part-read { background: #fff1d6;
  color: #8a5300; }
.figures { display: flex; flex-wrap: wrap; gap: 10px 32px; margin: 10px 0; }
.figure b { display: block; font-size: 20px; font-weight: 650;
  font-variant-numeric: tabular-nums; }
.figure span { font-size: 12px; color: var(--muted); }
form .field { margin: 16px 0; }
form .field > label, form legend { font-weight: 600; display: block; margin-bottom: 4px;
  padding: 0; }
fieldset { border: 0; padding: 0; margin: 16px 0; }
label.pick { display: block; font-weight: 400; margin: 3px 0; }
label.pick.off { color: var(--muted); }
select, input { font: inherit; }
button.go, a.go { background: var(--human); color: #fff; border: 0; border-radius: 6px;
  padding: 7px 14px; cursor: pointer; text-decoration: none; display: inline-block; }
button.go[disabled] { background: #b8c2d6; cursor: not-allowed; }
button.plain, a.plain { background: var(--shade); border: 1px solid var(--line);
  border-radius: 6px; padding: 5px 12px; cursor: pointer; color: var(--ink);
  text-decoration: none; display: inline-block; }
form.inline { display: inline; }
td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }
table.wide { width: 100%; }
pre.log { max-height: 260px; overflow: auto; }
pre.score { font-size: 12px; overflow-x: auto; white-space: pre; }
.hidden-labels { color: var(--muted); font-style: italic; }
.sub { font-weight: 600; font-size: 13px; margin: 12px 0 2px; }
textarea { font: inherit; width: 100%; max-width: 560px; box-sizing: border-box; }
td label.pick { margin: 0; white-space: nowrap; }
.explained { margin: 6px 0 10px; }
main.judge table { margin: 6px 0 14px; }
main.judge h3, main.judge h2 { scroll-margin-top: 12px; }
/* A label's row, then the words it is about and the judge's reasons. */
tr.unit.context td { border-bottom: 0; padding-bottom: 2px; }
tr.about td { padding-top: 0; padding-bottom: 10px; }
.quote { display: flex; gap: 10px; margin: 3px 0; align-items: baseline; }
.quote .who { flex: none; width: 132px; color: var(--muted); font-size: 12px; }
.quote .words { flex: 1; min-width: 0; overflow-wrap: anywhere; padding: 2px 8px;
  border-left: 3px solid var(--tool); border-radius: 0 4px 4px 0; }
.quote.human .words { border-left-color: var(--human); background: var(--human-tint); }
.quote.agent .words { border-left-color: var(--agent); }
.quote.subagent .words { border-left-color: var(--subagent); }
.why { margin: 4px 0 8px; }
.why .text { color: #333; }
details.reasons { margin: 2px 0 0 142px; font-size: 13px; }
.unread { color: #8a5300; }
details.reasons > summary { color: var(--muted); }
details.key { margin: 8px 0 14px; }
details.key > p { margin: 4px 0; }
details.key > summary { font-weight: 600; }
details.key td, details.key th { vertical-align: top; }
a.at { font-family: ui-monospace, monospace; font-weight: 600; }
/* The judge's labels under a message, on a session's own page. */
.judged { margin: 8px 0 2px; padding: 5px 10px 6px; border: 1px solid #ecd6a6;
  border-radius: 6px; background: var(--mark-tint); font-size: 13px; }
.judged .by { font-weight: 700; font-size: 11px; letter-spacing: 0.04em; color: #7a4a00;
  text-transform: uppercase; margin-right: 10px; }
.judged .lab { display: inline-block; margin-right: 16px; }
.judged .lab b { font-weight: 650; }
.judged details { margin-top: 4px; }
.judged details > summary { color: #7a4a00; }
header .marks { font-size: 12px; color: var(--muted); margin-top: 4px; }
header .marks a { margin-right: 6px; }
.msg:target { box-shadow: 0 0 0 2px var(--mark); }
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


def document(title: str, body: str, script: str = "") -> str:
    return (
        "<!doctype html><html lang=en><head><meta charset=utf-8>"
        '<meta name=viewport content="width=device-width, initial-scale=1">'
        f"<title>{escape(title)}</title><style>{STYLE}{JUDGE_STYLE}</style></head>"
        f"<body>{body}" + (f"<script>{script}</script>" if script else "") + "</body></html>"
    )


def bar(title: str, site: Site) -> str:
    """The top of a judge page: its title, and the places to go."""
    more = "".join(f'<a href="{escape(to)}">{escape(text)}</a>' for text, to in site.links)
    new = f'<a href="{site.prefix}/sessions">New sessions</a>' if site.new_sessions else ""
    return (
        f"<header class=bar><h1>{escape(title)}</h1>"
        f'<a href="{site.prefix}/">All runs</a><a href="{site.prefix}/new">Start a run</a>'
        f"{new}{more}</header>"
    )


def page(title: str, content: str, site: Site, script: str = "") -> str:
    """A judge page: the bar with the places to go, then the content."""
    return document(title, f"{bar(title, site)}<main class=judge>{content}</main>", script)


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
        f'<p><a class=go href="{site.prefix}/new">Start a run</a></p>'
        f"<h2>Runs</h2>{runs_table(rows, site, setup['no_runs'])}"
        f"<p class=note>{escape(setup['charged'])}</p>"
    )
    return page("Judge runs", content, site)


# Starting a run


def _pick(name: str, value: str, text: str, kind: str, checked: bool, off: str = "") -> str:
    """A checkbox or radio button with its label. `off` says why it can't be picked."""
    attributes = (" checked" if checked and not off else "") + (" disabled" if off else "")
    why = f" <span class=note>({escape(off)})</span>" if off else ""
    return (
        f'<label class="pick{" off" if off else ""}"><input type={kind} name={name}'
        f' value="{escape(value)}"{attributes}> {escape(text)}{why}</label>'
    )


def new_page(site: Site, choices: Mapping, problem: str = "") -> str:
    """The form for a new run. `choices` holds what can be picked and what is picked now."""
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
            _pick("own", str(number), text, "checkbox", number in picked["own"], off)
            for number, text, off in choices["own"]
        )
        if not picks:
            picks = (
                "<p class=note>None brought in yet:"
                f' <a href="{site.prefix}/sessions#own">bring some in</a>.</p>'
            )
        if not new:
            sessions = f"<div class=sub>From the study: calibration</div>{sessions}"
        own = (
            f"<div class=sub>{escape(choices['own_title'])}</div>{picks}"
            f"<p class=note>{escape(choices['own_note'])}</p>"
        )
    content = (
        f"{message(problem, 'bad')}"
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
    return page("Start a run", content, site)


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
    content = (
        f"{over}{busy}"
        f"<p>{escape(plan['what'])}</p>"
        "<div class=figures>"
        + _figure(usd(plan["input_usd"] + (likely or 0.0)), "expected")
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
        f'<form method=post action="{site.prefix}/runs">{_token(token)}{hidden}'
        f'<p>{button} <a class=plain href="{site.prefix}/new?{escape(plan["query"])}">'
        "Change it</a></p>"
        f"<p class=note>{escape(plan['sending'])}</p></form>"
    )
    return page("What this run would cost", content, site)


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
        body.append(
            f"<tr{marked}><td>{at}</td>"
            + "".join(f"<td>{escape(cell)}</td>" for cell in row["cells"])
            + "</tr>"
        )
        if about:
            body.append(f"<tr class=about><td colspan={len(head)}>{about}</td></tr>")
    return (
        f"<table class=wide><thead><tr>{cells}</tr></thead><tbody>{''.join(body)}</tbody></table>"
    )


def key_card(lines: Sequence[tuple[str, str, str, str]]) -> str:
    """What the labels mean: each one's name, what it is a label of, the question asked,
    and its answers."""
    body = "".join(
        f"<tr><td><b>{escape(name)}</b></td><td>{escape(unit)}</td><td>{escape(asked)}</td>"
        f"<td>{escape(answers)}</td></tr>"
        for name, unit, asked, answers in lines
    )
    return (
        "<details class=key open><summary>What the labels mean</summary>"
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
        bar(view["title"], site)
        + f'<header><div class=head><a href="{escape(back)}">{escape(words)}</a> ·'
        f" {escape(view['about'])} This page quotes the session: keep it with the data.</div>"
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
    return document(view["title"], body, LAZY_SCRIPT)


def run_page(site: Site, run: Mapping, token: str) -> str:
    """One run: where it stands, what it cost, what the judge said, and its score."""
    state = state_badge(run["state"], run["state_words"])
    progress = ""
    script = ""
    if run.get("progress_hidden"):
        progress = f"<h2>Progress</h2><p class=note>{escape(run['progress_hidden'])}</p>"
    elif run["lines"] or run["running"]:
        lines = "\n".join(run["lines"])
        progress = f"<h2>Progress</h2><pre class=log id=log>{escape(lines)}</pre>"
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
        readings = (
            "<h2 id=readings>Cost by reading</h2><table><thead><tr><th>Reading</th><th>Effort</th>"
            '<th class=num title="Sessions the reading has a row for in the log">Sessions</th>'
            '<th class=num title="Of those, the ones the model was asked">Calls</th>'
            "<th class=num>Tokens in</th><th class=num>Tokens out</th>"
            f'<th class=num title="The most tokens one answer took.{escape(cap)}">Longest'
            " answer</th><th class=num>Cost</th>"
            '<th title="Who answered the calls, as Docent names them">Served by</th>'
            f"</tr></thead><tbody>{body}</tbody></table>{routed}"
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
    elif run.get("no_score"):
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
        places += ['<a href="#readings">Cost by reading</a>'] if readings else []
        jump = f"<p class=note>Jump to: {' · '.join(places)}</p>"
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
        if any(session["visible"] for session in run["sessions"]):
            about = (
                "<p class=note>Each label is shown with the words it is about: the agent's"
                " message, and the human's. They quote the sessions, so keep this page with"
                " the data: don't paste from it into an issue or a chat.</p>"
                + key_card(run.get("key") or [])
            )
        said = f"<h2>What the judge said</h2>{about}{jump}{sessions}"
    content = (
        f"<p>{state} {escape(run['what'])}</p>{notices}{figures}"
        f"<p>{' '.join(links)}</p>"
        f"{progress}{troubles}{said}{score}{readings}"
        f"<p class=note>{escape(run['files'])}</p>"
    )
    return page(run["title"], content, site, script)


# New sessions


def _pool_part(site: Site, pool: Mapping, token: str) -> str:
    """The new sessions: the list, each by its number, and the ways to add to it. `pool`
    also holds `result`, what an addition just did, and `problem`, why one wasn't made."""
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
    add = ""
    if pool["can_add"]:
        add = (
            "<h3>Add sessions</h3>"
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
    return f"<h2 id=release>From a newer SWE-chat release</h2>{content}"


# Uploading sends each chosen file as it is, one at a time, and then shows the list again
# with what happened to each. The file names stay in the browser.
UPLOAD_SCRIPT = """
(() => {
  const form = document.getElementById('upload');
  if (!form) return;
  const card = document.getElementById('upload-said');
  const show = lines => {
    card.querySelector('ul').replaceChildren(...lines.map(text => {
      const line = document.createElement('li'); line.textContent = text; return line;
    }));
    card.hidden = !lines.length;
    if (lines.length) card.scrollIntoView({block: 'nearest'});
  };
  try {
    const kept = sessionStorage.getItem('own-said');
    if (kept) { show(JSON.parse(kept)); sessionStorage.removeItem('own-said'); }
  } catch (error) {}
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const files = [...form.querySelector('input[type=file]').files];
    const most = Number(form.dataset.most);
    if (!files.length) { show(['Choose at least one file.']); return; }
    if (files.length > most) { show(['At most ' + most + ' files at a time.']); return; }
    const send = form.querySelector('input[name=send]').checked ? '1' : '';
    form.querySelector('button').disabled = true;
    const lines = [];
    for (const [place, file] of files.entries()) {
      show([...lines, 'File ' + (place + 1) + ' of ' + files.length + ': bringing it in…']);
      let what;
      try {
        const reply = await fetch(
          form.action + '?name=' + encodeURIComponent(file.name) + '&send=' + send,
          {method: 'POST', body: file, headers: {
            'X-Judge-Token': form.dataset.token, 'Content-Type': 'application/octet-stream'}});
        what = (await reply.json()).what || 'refused (' + reply.status + ')';
      } catch (error) { what = 'it could not be sent to the page'; }
      lines.push(file.name + ': ' + what + '.');
    }
    try { sessionStorage.setItem('own-said', JSON.stringify(lines)); } catch (error) {}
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
OWN_TITLE = "From a file of your own"


def _own_part(site: Site, own: Mapping, token: str) -> str:
    """The sessions brought in: the list, and the way to bring more: a file. `own` also
    holds `result` (what was just done) and `problem` (why something wasn't)."""
    notice = message(own.get("problem") or "", "bad")
    if own.get("result"):
        done = own["result"]
        notes = "".join(f"<li>{escape(note)}</li>" for note in done["notes"])
        notice += f"<div class=card><b>{escape(done['said'])}</b><ul>{notes}</ul></div>"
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
    if rows:
        listed = (
            f'<form method=post action="{site.prefix}/sessions/own#own">{_token(token)}'
            "<table class=wide><thead><tr><th>Session</th><th>From</th><th>Started</th>"
            "<th class=num>Messages</th><th class=num>Human turns</th>"
            '<th class=num title="As the judge is shown it">Tokens</th>'
            f'<th class=num title="The input of all ten readings by {escape(own["judge"])},'
            ' at list price. The cost page works it out exactly.">All ten readings, about</th>'
            f"<th>Sending</th><th>Added</th></tr></thead><tbody>{''.join(rows)}</tbody></table>"
            "<p><button class=go name=do value=run>Start a run on the ticked ones</button></p>"
            "<p><label class=pick><input type=checkbox name=mine> The ticked ones are mine to"
            " send, or public under a license that allows it, and none is a session that"
            " must stay off Docent.</label>"
            "<button class=plain name=do value=allow>They may be sent</button>"
            " <button class=plain name=do value=keep>Keep them on this machine</button></p>"
            "<p><label class=pick><input type=checkbox name=sure> Remove the ticked ones for"
            " good: the log and its conversion. A run already made keeps its labels, and"
            " Docent keeps what it was sent.</label>"
            "<button class=plain name=do value=remove>Remove from this machine</button></p>"
            "</form>"
        )
    else:
        listed = "<p class=note>None yet.</p>"
    add = ""
    if own["can_add"]:
        add = (
            "<h3>Bring in a file</h3>"
            f'<form id=upload action="{site.prefix}/sessions/upload"'
            f' data-token="{escape(token)}" data-back="{site.prefix}/sessions"'
            f' data-most="{own["most_files"]}">'
            '<div class=field><input type=file multiple accept=".jsonl,.json,.txt,.log"></div>'
            "<label class=pick><input type=checkbox name=send> These may be sent to Docent and"
            " the model provider: they are mine to send.</label>"
            "<p><button class=plain>Bring in and convert</button></p>"
            "<p class=note>A Claude Code log: the .jsonl file Claude Code writes for each"
            " session, under ~/.claude/projects/, in a folder named for the project. In the"
            " Mac's file window, Cmd+Shift+G takes a typed path and Cmd+Shift+. shows hidden"
            f" folders. Up to {own['most_files']} files at a time, each up to"
            f" {own['most_mb']} MB. A file that isn't a Claude Code log, or holds a session of"
            " the study, is left out.</p></form>"
        )
    return (
        f"<h2 id=own>{escape(own['title'])}</h2>"
        f"{notice}<div class=card id=upload-said hidden><b>Files brought in</b><ul></ul></div>"
        "<p>Sessions that are in no SWE-chat release: a Claude Code log from your own"
        " machine. No rater is asked to label them, so the judge's labels on them are"
        " shown to everyone here. A page names one by its number on this list."
        f" {escape(own['where'])}</p>"
        f'<div class="card warn"><b>Kept on this machine until you say otherwise.</b>'
        f" {escape(SENDING)}</div>"
        f"<h3>On the list</h3>{listed}{add}"
    )


def pool_page(site: Site, pool: Mapping | None, token: str, own: Mapping | None = None) -> str:
    """The sessions a run can read beside the study's: the new ones of a newer SWE-chat
    release (`pool`) and the ones brought in from a file (`own`), each where
    the place has them."""
    content = (_pool_part(site, pool, token) if pool is not None else "") + (
        _own_part(site, own, token) if own is not None else ""
    )
    if pool is not None and own is not None:
        content = (
            '<p class=note>On this page: <a href="#release">From a newer SWE-chat release</a>'
            f' · <a href="#own">{escape(own["title"])}</a></p>' + content
        )
    return page("New sessions", content, site, UPLOAD_SCRIPT if own is not None else "")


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
