"""The pages as your own machine has them (docs/judge-ui.md).

Someone who opens them wants to know how much of their code a person looked at. So the first
page is the list of projects: the sample the pages come with (sample.py), then this
machine's own, a git repository each (local.py). A project's page is its oversight map: the
scorecard, the review queue and the code reader, as the prototype wrote them, with the list
of the project's sessions beside them. Where there is no map yet, the page is the one form
that makes it: a model, and a button.

The judge's calls on a session (what the person did at each turn) are a step from there, and
every page of the judge's on a project's sessions carries the project's strip, so the map is
a step from them. Sessions from somewhere else have a page (outside data), and so does what
the study itself needs (a Docent key, its calibration sessions, the raters' labels): nobody
who doesn't open that page is asked for any of it.

Everything shown comes in as plain values, as in pages.py: the routes decide what there is.
"""

from __future__ import annotations

from collections.abc import Mapping
from html import escape
from urllib.parse import quote

from comprehension_analysis.judge_ui.pages import (
    FRONT,
    MAP_STATE,
    SENDING,
    UPLOAD_SCRIPT,
    Site,
    _pool_part,
    _token,
    bar,
    document,
    github_part,
    maps_table,
    message,
    own_list,
    own_notice,
    page,
    runs_table,
    setup_card,
    state_badge,
    upload_form,
)

QUESTION = "How much of your code did a person look at?"
WHAT = (
    "Pick a project. Its oversight map lays your sessions with a coding agent over the code,"
    " and shows what you looked at and what nobody did."
)
MANY_PROJECTS = 8  # with more than this, the list has a box to narrow it by
CALLS_WORDS = (
    "After the map, a judge also labels what the person did at each turn of the newest"
    " {most} sessions. It takes longer and asks the model more."
)
SCRATCH_WORDS = (
    "Sessions that ran in a folder that is in no git repository on this machine. There is no"
    " code to lay them over, so they have no oversight map: each can be read, and given to a"
    " judge."
)
COPIED = (
    "Reading a session copies its log into these pages' own folder. Nothing leaves this"
    " machine until a model is asked."
)
# Ticking a list's sessions at once, where there is a box for it: as many as a run takes at
# a time, the newest first, and the page says so where there are more.
TICK_SCRIPT = """
(() => {
  const all = document.getElementById('tick-all');
  if (!all) return;
  const most = Number(all.dataset.most) || Infinity;
  const said = document.getElementById('ticked-some');
  all.addEventListener('change', () => {
    const boxes = [...document.querySelectorAll(
      'table.logs tbody input[type=checkbox]:not([disabled])')];
    boxes.forEach((box, place) => { box.checked = all.checked && place < most; });
    if (said) said.hidden = !(all.checked && boxes.length > most);
  });
})();
"""
# Narrowing the list of projects while a name is typed. Without scripts the form asks the
# page for the same.
FILTER_SCRIPT = """
(() => {
  const box = document.querySelector('form.filter input[type=search]');
  if (!box) return;
  const rows = [...document.querySelectorAll('table.projects tbody tr')];
  const none = document.getElementById('none-match');
  box.addEventListener('input', () => {
    const words = box.value.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);
    let shown = 0;
    for (const row of rows) {
      const hit = words.every(word => row.dataset.words.includes(word));
      row.hidden = !hit;
      shown += hit ? 1 : 0;
    }
    if (none) none.hidden = shown > 0;
  });
})();
"""


def counted(count: int, one: str, many: str = "") -> str:
    """A count with its noun: 1 session, 12 sessions."""
    return f"1 {one}" if count == 1 else f"{count:,} {many or one + 's'}"


def _crumb(*steps: tuple[str, str]) -> str:
    """Where a page is, as the way back: each step a link, the last one plain."""
    parts = [
        f'<a href="{escape(address)}">{escape(text)}</a>' if address else escape(text)
        for text, address in steps
    ]
    return f"<p class=crumb>{' › '.join(parts)}</p>"


def _going(site: Site, view: Mapping) -> str:
    """What is going on right now: a judge reading, or a map being made."""
    said = ""
    if view.get("running"):
        said += (
            '<div class="card warn">A judge is reading sessions now: '
            f'<a href="{site.prefix}/runs/{escape(view["running"])}">watch it</a>.</div>'
        )
    if view.get("making"):
        address, name = view["making"]
        said += (
            f'<div class="card warn">{escape(name)} is being analyzed: '
            f'<a href="{escape(address)}">watch it</a>.</div>'
        )
    return said


# The first page: the projects


def _map_cell(made: Mapping | None) -> str:
    """Where a project's map stands, in its row of the list."""
    if made is None:
        return "<span class=note>Not made yet</span>"
    badge = state_badge(MAP_STATE.get(made["state"], "by-hand"), made["state_words"])
    return f"{badge} <span class=note>{escape(made['when'])}</span>" if made["when"] else badge


def projects_page(site: Site, view: Mapping) -> str:
    """The first page: the projects to pick from. `view` holds the `projects`, each with its
    `address`, `name`, a `tag` (the sample's), what is said `about` it under its name, the
    `count` of its sessions, `when` it was last worked in and its `map` (None: none yet;
    False: it can have none); `typed` (what the list is narrowed by), `where` the sessions
    are kept, `maps` (whether a map is made here at all), `login` (why one can't be made
    yet; empty when it can) and `outside`: whether sessions are loaded from elsewhere."""
    rows = []
    for project in view["projects"]:
        tag = f" <span class=tag>{escape(project['tag'])}</span>" if project.get("tag") else ""
        about = ""
        if project["about"]:
            about = f"<br><span class=note>{escape(project['about'])}</span>"
        words = escape(f"{project['name']} {project['about']}".lower())
        made = ""
        if view.get("maps"):  # where no map is made, the list has no column that says so
            made = "" if project["map"] is False else _map_cell(project["map"])
            made = f"<td>{made}</td>"
        rows.append(
            f'<tr data-words="{words}"><td><a href="{escape(project["address"])}">'
            f"{escape(project['name'])}</a>{tag}{about}</td>"
            f"<td class=num>{project['count']:,}</td><td>{escape(project['when'])}</td>"
            f"{made}</tr>"
        )
    column = "<th>Oversight map</th>" if view.get("maps") else ""
    listed = (
        "<table class='wide projects'><thead><tr><th>Project</th><th class=num>Sessions</th>"
        f"<th>Last worked in</th>{column}</tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
        if rows
        else ""
    )
    none = ""
    if view["typed"] or len(rows) > MANY_PROJECTS:
        none = (
            f"<p class=note id=none-match{'' if not rows else ' hidden'}>No project here goes by"
            " that name.</p>"
        )
        listed = (
            f'<form class=filter method=get action="{site.prefix}/">'
            "<input type=search name=q autocomplete=off spellcheck=false"
            ' placeholder="Filter by name" aria-label="Filter the projects by name"'
            f' value="{escape(view["typed"])}"></form>{listed}'
        )
    empty = ""
    if view.get("where") and not view.get("local"):
        empty = (
            f"<p class=note>No Claude Code session was found in {escape(view['where'])}: Claude"
            " Code writes one each time it is used on this machine.</p>"
        )
    elif not rows and not view["typed"]:
        empty = "<p class=note>This machine&#39;s own projects aren&#39;t listed here.</p>"
    more = []
    if view.get("outside"):
        more.append(f'<a href="{site.prefix}/outside">Load sessions from somewhere else</a>')
    if view.get("file"):
        more.append(f'<a href="{site.prefix}/sessions#file">Bring in a log file</a>')
    links = f"<p class=note>{' · '.join(more)}</p>" if more else ""
    content = (
        f"{_going(site, view)}<h1>{QUESTION}</h1><p class=lede>{WHAT}</p>"
        f"{message(view.get('login') or '', 'warn')}{listed}{none}{empty}{links}"
    )
    return page(FRONT, content, site, FILTER_SCRIPT, current="projects", heading=False)


# One project: this machine's, or the sample


def project_bar(site: Site, project: Mapping, tab: str = "", more: str = "") -> str:
    """The strip under the bar on every page of a project: its name, and its pages side by
    side, the oversight map first. `project` holds its `name`, a `tag`, and its `tabs` as
    (name, words, address, count). A page of the judge's on one of its sessions has it too,
    so the map is always one step away."""
    tabs = "".join(
        f'<a href="{escape(address)}"{" aria-current=page" if name == tab else ""}>{escape(words)}'
        + (f" <span class=count>{count:,}</span>" if count is not None else "")
        + "</a>"
        for name, words, address, count in project["tabs"]
    )
    tag = f"<span class=tag>{escape(project['tag'])}</span>" if project.get("tag") else ""
    return (
        f'<div class=projbar><a class=up href="{site.prefix}/">Projects</a>'
        f"<span class=sep>›</span><b>{escape(project['name'])}</b>{tag}"
        f"<nav>{tabs}</nav>{more}</div>"
    )


def _analyze(site: Site, view: Mapping, token: str, again: bool = False) -> str:
    """The form a project is analyzed with: the model, whether the judge's calls are made
    too, and the one button."""
    models = "".join(
        f'<option value="{escape(value)}"{" selected" if value == view["model"] else ""}>'
        f"{escape(words)}</option>"
        for value, words in view["models"]
    )
    calls = ""
    if view.get("calls"):
        calls = (
            f'<label class=also title="{escape(CALLS_WORDS.format(most=view["most"]))}">'
            "<input type=checkbox name=calls> Also the judge&#39;s turn-by-turn calls</label>"
        )
    return (
        f'<form class=analyze method=post action="{escape(view["address"])}/analyze">'
        f"{_token(token)}<label>Model <select name=model>{models}</select></label>{calls}"
        f"<button class=go>{'Analyze again' if again else 'Analyze'}</button></form>"
    )


def _sessions(site: Site, view: Mapping, token: str) -> str:
    """A project's sessions, each to read, and the way to the judge's calls on them."""
    address = view["address"]
    rows = []
    for log in view["logs"]:
        starts = (
            f"<td class=starts>{escape(log['starts'])}</td>"
            if log["starts"]
            else "<td class=note>No typed words in its first lines</td>"
        )
        if log.get("number"):
            read = f'<a href="{site.prefix}/sessions/own/{log["number"]}">Read</a>'
        else:
            read = (
                f'<button class=link name=read value="{escape(log["key"])}"'
                f' formaction="{address}/read">Read</button>'
            )
        run = ""
        if log.get("run"):
            name, when = log["run"]
            run = (
                f'<a href="{site.prefix}/runs/{escape(name)}">Judge&#39;s calls</a>'
                f" <span class=note>{escape(when)}</span> · "
            )
        rows.append(
            f'<tr><td><label class=pick><input type=checkbox name=log value="{escape(log["key"])}">'
            f" {escape(log['when'])}</label></td><td class='where note'>{escape(log['where'])}</td>"
            f"{starts}<td class=act>{run}{read}</td></tr>"
        )
    shown = len(view["logs"])
    more = (
        f"<p class=note>The newest {shown:,} of its {view['count']:,} sessions are listed.</p>"
        if view["count"] > shown
        else ""
    )
    some = (
        f"<p class=note id=ticked-some hidden>The newest {view['most']} are ticked: a run takes"
        " that many at a time.</p>"
    )
    if view.get("judge") and view.get("direct"):
        models = "".join(
            f'<option value="{escape(value)}"{" selected" if value == view["model"] else ""}>'
            f"{escape(words)}</option>"
            for value, words in view["models"]
        )
        judge = (
            f"<p class=calls><label>Model <select name=model>{models}</select></label>"
            " <button class=plain>Get the judge&#39;s calls on the ticked sessions</button>"
            " <button class=link name=first value=1>See what it would send and cost first"
            "</button></p>"
            f"<p class=note>What the person did at each turn, up to {view['most']} sessions at"
            f" a time. {escape(view['sends'])}</p>{some}"
        )
    elif view.get("judge"):
        judge = (
            "<p><button class=plain>Get the judge&#39;s calls on the ticked sessions</button>"
            f" <span class=note>What the person did at each turn. Up to {view['most']} at a"
            f" time; the next page says what it sends and costs.</span></p>{some}"
        )
    else:
        judge = f"<p class=note>{escape(view.get('no_judge') or '')}</p>"
    listed = (
        f'<form method=post action="{address}/judge">{_token(token)}'
        "<table class='wide logs'><thead><tr>"
        f'<th><label class=pick><input type=checkbox id=tick-all data-most="{view["most"]}"'
        ' aria-label="Tick the sessions"> Last written</label></th><th>Where</th>'
        "<th>How it starts</th><th></th>"
        f"</tr></thead><tbody>{''.join(rows)}</tbody></table>{more}{judge}</form>"
    )
    runs = ""
    if view.get("runs"):
        table = runs_table(view["runs"], site, "")
        runs = f"<h2 id=runs>The judge&#39;s calls so far</h2><div class=scroll>{table}</div>"
    lede = ""
    if view.get("scratch"):
        lede = f"<p class=lede>{escape(SCRATCH_WORDS)}</p>"
    return f"{lede}{listed}{runs}<p class=note>{COPIED}</p>"


STATUS_SCRIPT = """
(() => {
  const at = document.getElementById('making');
  if (!at) return;
  const log = document.getElementById('log'), count = document.getElementById('count');
  async function look() {
    try {
      const status = await (await fetch(at.dataset.status)).json();
      if (!status.running) { location.reload(); return; }
      count.textContent = status.count;
      if (log) log.textContent = status.lines.join('\\n');
    } catch (error) {}
    setTimeout(look, 2000);
  }
  setTimeout(look, 2000);
})();
"""


def project_page(site: Site, view: Mapping, token: str) -> str:
    """One project. Its oversight map is what opens: the scorecard, the review queue and the
    code reader, as the prototype wrote them, each in a frame under the strip. Beside them is
    the list of its sessions. Where there is no map yet, the page is the one form that makes
    it. `view` holds the project's `name`, `address` and `tabs`, the `tab` shown, the `map`
    shown (None: none yet), `can` (whether one can be made here, with `cannot`: why not), the
    `models` and the `model` picked, and for the list of sessions what `_sessions` reads."""
    tab = view["tab"]
    made = view.get("map")
    notice = message(view.get("problem") or "", "bad")
    if view.get("result"):
        said, notes = view["result"]
        lines = "".join(f"<li>{escape(note)}</li>" for note in notes)
        go_on = ""
        if view.get("go_on"):
            go_on = f'<p><a class=go href="{escape(view["go_on"])}">Go on with the rest</a></p>'
        notice += f"<div class=card><b>{escape(said)}</b><ul>{lines}</ul>{go_on}</div>"
    # What is to be said beside the map, and takes nothing's place: a line over the frame,
    # or a card on a page of the pages' own.
    asides = view.get("notices") or []
    cards = "".join(message(text, kind) for text, kind in asides)
    title = f"{view['name']}: {dict((n, w) for n, w, _, _ in view['tabs']).get(tab, '')}"
    ready = bool(made and made["ready"] and not made["running"])
    again = ""
    if view["can"] and ready:
        again = (
            "<details class=again><summary>Analyze again</summary><div class=pop>"
            f"{_analyze(site, view, token, again=True)}"
            f"<p class=note>{escape(view['sends'])}</p></div></details>"
        )
    strip = project_bar(site, view, tab, again)

    if tab == "sessions":
        said = "".join(message(text, kind) for text, kind in asides if kind)
        body = f"{bar(site, 'projects')}{strip}<main class=judge>{notice}{said}"
        body += f"{_sessions(site, view, token)}</main>"
        return document(title, body, TICK_SCRIPT)

    if ready and not notice:
        # The map, as the prototype wrote it. The frame is boxed in: its scripts run in it
        # and reach nothing of these pages.
        to = f"{site.prefix}/maps/{escape(made['slug'])}"
        file = f"{to}/files/{quote(made['key'], safe='')}/{tab}.html"
        about = f' title="{escape(made["about"])}"' if made.get("about") else ""
        said = f"<span class=by{about}>{escape(made['by'])}</span>"
        for text in (made.get("note") or "", *(text for text, _ in asides)):
            said += f"<span class=says>{escape(text)}</span>" if text else ""
        others = "".join(
            f'<a href="{escape(address)}">{escape(words)}</a>' for address, words in view["others"]
        )
        line = (
            f"<div class=mapline>{said}{others}"
            f'<a href="{to}">About this map</a>'
            f'<a class=out href="{file}" target=_blank rel=noopener>Open on its own</a></div>'
        )
        body = (
            f"{bar(site, 'projects')}{strip}{line}"
            f'<iframe class=map sandbox="allow-scripts" src="{file}"'
            f' title="{escape(title)}"></iframe>'
        )
        return document(title, body, framed=True)

    # No map to show: the way to make one, how the one being made stands, or why not.
    if made and made["running"]:
        to = f"{site.prefix}/maps/{escape(made['slug'])}"
        older = ""
        if made["ready"]:
            older = (
                f'<p class=note><a href="{to}/scorecard">Open the map from last time</a>'
                " while this one is made.</p>"
            )
        panel = (
            f"<h1>Analyzing {escape(view['name'])}</h1>"
            f'<p class=lede id=making data-status="{to}/status">'
            f"{state_badge('running', 'Being made')}"
            f" <span id=count>{escape(made['count'])}</span></p>"
            f'<form method=post action="{escape(view["address"])}/stop">{_token(token)}'
            "<p><button class=plain>Stop</button> <span class=note>Stopping keeps the answers it"
            " has. This page can be shut: it goes on for as long as the pages run.</span></p>"
            f"</form>{older}<details class=said><summary>What it is doing</summary>"
            f"<pre class=log id=log>{escape(chr(10).join(made['lines']))}</pre></details>"
        )
    else:
        why = ""
        if made and made.get("why"):
            kind = "bad" if made["state"] == "failed" else "warn"
            why = message(f"The last time: {made['why']}", kind)
        if made and made.get("failed"):
            calls = "1 call" if made["failed"] == 1 else f"{made['failed']:,} calls"
            why += message(
                f"{calls} to the model failed the last time. Analyzing again asks for those,"
                " and again for what was made without them.",
                "warn",
            )
        if view["can"]:
            start = (
                f"{_analyze(site, view, token, again=bool(made))}"
                f"<p class=note>{escape(view['sends'])}</p>"
                f"<details class=said><summary>What it reads, and what it costs</summary>"
                f"{''.join(f'<p>{escape(line)}</p>' for line in view['details'])}"
                f"{view.get('check') or ''}</details>"
            )
        else:
            start = message(view.get("cannot") or "", "warn")
        seen = ""
        if made and made["ready"]:  # a notice took the frame's place: the map is still there
            to = f"{site.prefix}/maps/{escape(made['slug'])}"
            seen = f'<p><a class=plain href="{to}/{tab}">Open the map it has</a></p>'
        panel = (
            f"<h1>How much of {escape(view['name'])}&#39;s code did a person look at?</h1>"
            f"<p class=lede>{escape(view['what'])}</p>{why}{start}{seen}"
        )
    body = f"{bar(site, 'projects')}{strip}<main class='judge start'>{notice}{cards}{panel}</main>"
    return document(title, body, STATUS_SCRIPT)


# Outside data


def outside_page(site: Site, view: Mapping, token: str) -> str:
    """The sources of sessions that aren't on this machine. `view` holds `pool` (the list of
    SWE-chat sessions, or None with `no_pool`: why there is none), `hf` (whether a Hugging
    Face token is here), `own` (the sessions brought in, for what a look at a repo found and
    what a pull did; None where no repo is asked, with `no_github`: why not), `pulled` (how
    many sessions on the list are from a repo), and `docent` (what is said of its
    datasets)."""
    lede = (
        "<p class=lede>Sessions from somewhere else. Each source says what it needs: none of it"
        " is needed for your own work.</p>"
    )
    token_here = (
        "There is one here."
        if view.get("hf")
        else "There is none here yet, so nothing can be added until there is."
    )
    lead = (
        "<p>SWE-chat is a public dataset of coding-agent sessions, on Hugging Face"
        " (SALT-NLP/SWE-chat). It is gated: adding from it takes a Hugging Face token from an"
        " account that has accepted its terms, as a line HF_TOKEN=... in your .env."
        f" {token_here}</p>"
    )
    if view.get("pool") is not None:
        if view.get("hf") and view["pool"]["can_add"]:
            lead += (
                f'<p><a class=go href="{site.prefix}/outside/swe-chat">Browse it by project</a>'
                " <span class=note>Pick a repository and see all of its sessions. The first"
                " time, the release's tables are downloaded, which takes a few minutes."
                "</span></p>"
            )
        release = _pool_part(site, view["pool"], token, title="SWE-chat", lead=lead)
    else:
        release = (
            f"<h2 id=release>SWE-chat</h2>{lead}<p class=note>{escape(view.get('no_pool') or '')}"
            "</p>"
        )
    own = view.get("own")
    if own is not None:
        pulled = ""
        if view.get("pulled"):
            pulled = (
                f"<p class=note>{counted(view['pulled'], 'session')} pulled so far:"
                f' <a href="{site.prefix}/sessions#list">see them on the list</a>.</p>'
            )
        hub = (
            f"{own_notice(own, f'{site.prefix}/sessions#list')}"
            "<p>Entire.io keeps a repo's agent sessions beside its code. Where a public repo"
            " uses it, its sessions can be pulled from GitHub: no account and no token is"
            " needed. They join the sessions brought in, each as GitHub session and its"
            " number.</p>"
            f"{github_part(site, own, token, at='#github')}{pulled}"
        )
    else:
        hub = f"<p class=note>{escape(view.get('no_github') or '')}</p>"
    docent = "".join(f"<p>{escape(line)}</p>" for line in view.get("docent") or [])
    content = (
        f"{lede}<div class=source>{release}</div>"
        "<div class=source><h2 id=github>Sessions Entire.io saved in a public GitHub repo</h2>"
        f"{hub}</div>"
        f"<div class=source><h2 id=docent>Docent datasets</h2>{docent}</div>"
        f'<p class=note><a href="{site.prefix}/results#runs">Every judge run so far</a></p>'
    )
    return page("Outside data", content, site, current="outside")


# SWE-chat by project

THE_DATASETS = (
    "The names here are the dataset's own. It is gated, so what is shown here stays with"
    " people who have accepted its terms: the study names no repository, user or session in an"
    " issue, a pull request or a paper."
)


def _span(first: str, last: str) -> str:
    """A stretch of time, as two of its ends or the one they share."""
    return first if first == last else f"{first} to {last}"


def swe_chat_page(site: Site, view: Mapping) -> str:
    """The projects of a SWE-chat release. `view` holds the `release`, what the list is
    narrowed by (`typed`), `problem` (why there is no list), and the `projects`, each with
    its `address` among these pages, `name`, `count` of sessions that can be taken, how many
    of them SWE-chat has `labelled` Claude Code, how many are `listed`, and the `first` and
    `last` month one started."""
    crumb = _crumb(("Outside data", f"{site.prefix}/outside#release"), ("SWE-chat by project", ""))
    if view.get("problem"):
        content = f"{crumb}<h1>SWE-chat by project</h1>{message(view['problem'], 'bad')}"
        return page("SWE-chat by project", content, site, current="outside", heading=False)
    total = sum(project["count"] for project in view["projects"])
    labelled = sum(project["labelled"] for project in view["projects"])
    lede = (
        f"<p class=lede>The projects of SWE-chat release {escape(view['release'])}: each is a"
        " public GitHub repository whose sessions with a coding agent the dataset holds."
        f" {counted(len(view['projects']), 'project')} here, with"
        f" {counted(total, 'session')} that can be taken. {labelled:,} of those are labelled"
        " Claude Code, the kind these pages convert: the project with the most of them is"
        " first.</p>"
        f"<p class=note>{THE_DATASETS}</p>"
    )
    rows = []
    for project in view["projects"]:
        taken = f"{project['listed']:,}" if project["listed"] else ""
        rows.append(
            f'<tr data-words="{escape(project["words"])}"><td>'
            f'<a href="{escape(project["address"])}">{escape(project["name"])}</a></td>'
            f"<td class=num>{project['count']:,}</td>"
            f"<td class=num>{project['labelled']:,}</td><td class=num>{taken}</td>"
            f"<td>{escape(_span(project['first'], project['last']))}</td></tr>"
        )
    none = (
        f"<p class=note id=none-match{'' if not rows else ' hidden'}>No project of the release"
        " goes by that name.</p>"
    )
    listed = (
        "<table class='wide projects'><thead><tr><th>Project</th><th class=num>Sessions</th>"
        '<th class=num title="As SWE-chat labels them. The label is noisy: what is converted'
        ' is what a log itself turns out to be.">Labelled Claude Code</th>'
        "<th class=num>Brought in</th><th>Started</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
        if rows
        else ""
    )
    content = (
        f"{crumb}<h1>SWE-chat by project</h1>{lede}"
        f'<form class=filter method=get action="{site.prefix}/outside/swe-chat">'
        '<input type=search name=q autocomplete=off spellcheck=false placeholder="Filter by name"'
        f' aria-label="Filter the projects by name" value="{escape(view["typed"])}"></form>'
        f"{listed}{none}"
    )
    return page(
        "SWE-chat by project", content, site, FILTER_SCRIPT, current="outside", heading=False
    )


def swe_chat_project_page(site: Site, view: Mapping, token: str) -> str:
    """One project of the release: its sessions, to read or to give to a judge. `view` holds
    the `release`, the project's `name` and `address` among these pages, how many of its
    sessions are `labelled` Claude Code, the `rows` (each
    with its `place`, `when` it started, SWE-chat's label for its `agent`, its `prompts`,
    its `number` on the list of new sessions when it is there, and the `run` that read it
    last), `held` (how many more are the study's), `first` and `last`, `most` that are taken
    at a time, `can_add`, and what was just done: `problem`, or `result` with `go_on`."""
    address = view["address"]
    crumb = _crumb(
        ("Outside data", f"{site.prefix}/outside#release"),
        ("SWE-chat by project", f"{site.prefix}/outside/swe-chat"),
        (view["name"], ""),
    )
    notice = message(view.get("problem") or "", "bad")
    if view.get("result"):
        said, notes = view["result"]
        lines = "".join(f"<li>{escape(note)}</li>" for note in notes)
        go_on = ""
        if view.get("go_on"):
            go_on = f'<p><a class=go href="{escape(view["go_on"])}">Go on with the rest</a></p>'
        notice += f"<div class=card><b>{escape(said)}</b><ul>{lines}</ul>{go_on}</div>"
    span = f", started {escape(_span(view['first'], view['last']))}" if view["first"] else ""
    held = ""
    if view["held"]:
        held = (
            f" {counted(view['held'], 'more is', 'more are')} in the study's release, where a"
            " rater may be asked to label them: those aren't offered here."
        )
    lede = (
        f"<p class=lede>{counted(view['count'], 'session')} of SWE-chat release"
        f" {escape(view['release'])}{span}, {view['labelled']:,} of them labelled Claude Code."
        f"{held}</p>"
    )
    rows = []
    for row in view["rows"]:
        prompts = f"{row['prompts']:,}" if row["prompts"] is not None else ""
        if row["number"]:
            to = f"{site.prefix}/sessions/new/{row['number']}"
            read = f'<a href="{to}">Read</a>'
            name = f" <span class=tag>New session {row['number']}</span>"
        elif view["can_add"]:
            read = (
                f'<button class=link name=read value="{row["place"]}"'
                f' formaction="{address}/read">Read</button>'
            )
            name = ""
        else:
            read = name = ""
        run = ""
        if row.get("run"):
            run_name, when = row["run"]
            run = (
                f'<a class=note href="{site.prefix}/runs/{escape(run_name)}">judged'
                f" {escape(when)}</a>"
            )
        off = "" if view["can_add"] or row["number"] else " disabled"
        rows.append(
            f"<tr><td><label class=pick><input type=checkbox name=session"
            f' value="{row["place"]}"{off}> {escape(row["when"])}{name}</label></td>'
            f"<td>{escape(row['agent'])}</td><td class=num>{prompts}</td>"
            f"<td class=act>{run}{' · ' if run and read else ''}{read}</td></tr>"
        )
    shown = len(view["rows"])
    more = (
        f"<p class=note>The newest {shown:,} of its {view['count']:,} sessions are listed.</p>"
        if view["count"] > shown
        else ""
    )
    judge = (
        "<p><button class=go>Judge the ticked sessions</button>"
        f" <span class=note>Up to {view['most']} at a time. The next page says what a run would"
        " send and cost.</span></p>"
        f"<p class=note id=ticked-some hidden>The newest {view['most']} are ticked: that many"
        " are taken at a time.</p>"
    )
    listed = (
        f'<form method=post action="{address}/judge">{_token(token)}'
        "<table class='wide logs'><thead><tr>"
        f'<th><label class=pick><input type=checkbox id=tick-all data-most="{view["most"]}"'
        ' aria-label="Tick the sessions"> Started</label></th>'
        '<th title="As SWE-chat labels it. The label is noisy: what is converted is what the'
        ' log itself turns out to be.">Agent</th><th class=num>Prompts</th><th></th>'
        f"</tr></thead><tbody>{''.join(rows)}</tbody></table>{more}{judge}</form>"
        "<p class=note>Reading a session, or giving it to a judge, first downloads its log from"
        " Hugging Face with the token in your .env and converts it here. From then on it is on"
        " the list of new sessions, and the pages call it by its number there, never by its"
        " ID. Only a Claude Code log can be converted. Nothing goes to a model until a judge is"
        " asked, and the page before that says where it goes and what it costs.</p>"
        f"<p class=note>{THE_DATASETS}</p>"
    )
    content = (
        f"{crumb}<h1>{escape(view['name'])}</h1>{lede}{notice}<h2 id=sessions>Sessions</h2>{listed}"
    )
    return page(view["name"], content, site, TICK_SCRIPT, current="outside", heading=False)


# The sessions brought in


def brought_page(site: Site, own: Mapping, token: str) -> str:
    """Every session these pages have copied in and converted, and the form a log file is
    brought in with."""
    add = ""
    if own["can_add"]:
        add = (
            "<h2 id=file>Bring in a log file</h2>"
            "<p>For a session that isn't in one of this machine's projects: its log, as"
            " Claude Code wrote it.</p>"
            f"{upload_form(site, own, token, front=True)}"
        )
    content = (
        "<p class=lede>Every session these pages have copied in and converted: from one of"
        " your projects, from a log file, or from a public repo.</p>"
        f"{own_notice(own)}<div class=card id=upload-said hidden><b>Files brought in</b><ul></ul>"
        "<p hidden><a class=go>Start a run on these</a></p></div>"
        f"<h2 id=list>On the list</h2>"
        f"<p class=note>A page names one by its number on this list. {escape(own['where'])}"
        " A session stays on this machine until a judge is asked to read it, and a judge asked"
        " through Claude Code reads it as it is.</p>"
        f"<div id=own>{own_list(site, own, token, front=True)}</div>{add}"
    )
    return page("Sessions brought in", content, site, UPLOAD_SCRIPT, current="projects")


# The study's own page


def study_page(site: Site, setup: Mapping, token: str, running: str = "") -> str:
    """What a run on the study's own sessions needs, and whether it is here: what the first
    page was, before the pages opened on the projects."""
    content = (
        f"{_going(site, {'running': running})}"
        "<p class=lede>The study these pages were built for tries judge models against people"
        " who labeled the same sessions by hand. Its runs read the calibration sessions, go"
        " through Docent, and are scored against the raters' labels.</p>"
        "<p class=note>None of this is needed to look at your own work.</p>"
        f"{setup_card(setup, site, token)}"
        f'<p><a class=go href="{site.prefix}/new">Start a run</a>'
        f' <a class=plain href="{site.prefix}/results#runs">The runs so far</a></p>'
        f"<p class=note>{escape(SENDING)}</p>"
    )
    return page("The study", content, site, current="study")


# What has been made


def results_page(site: Site, view: Mapping) -> str:
    """The oversight maps and the judge runs on this machine. `view` holds `maps` (None:
    none are made here), `runs`, `no_runs` and `charged`: the place's words for an empty
    list and for what the costs are."""
    maps = ""
    if view.get("maps") is not None:
        maps = (
            f"<h2 id=maps>Oversight maps</h2>{maps_table(site, view['maps'])}"
            f'<p><a class=plain href="{site.prefix}/maps#make">Make a map of any folder</a>'
            " <span class=note>A project's own page makes its map with nothing to fill"
            " in.</span></p>"
        )
    content = (
        f"{_going(site, view)}"
        "<p class=lede>What has been made on this machine: the maps of a project, and the"
        " judge's readings of sessions.</p>"
        f"{maps}<h2 id=runs>Judge runs</h2>{runs_table(view['runs'], site, view['no_runs'])}"
        f"<p class=note>{escape(view['charged'])}</p>"
    )
    return page("Results", content, site, current="results")


def no_runs_words(sample: bool) -> str:
    """What an empty list of runs says, where the pages open on the projects."""
    return "No judge has read anything yet. A project's page gives its sessions to one" + (
        ": the demo's, for a start." if sample else "."
    )
