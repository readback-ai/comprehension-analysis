"""The pages as your own machine has them (docs/judge-ui.md).

Someone who opens them wants one of three things: to see what the pages do before anything is
set up, to look at their own work, or to load sessions from somewhere else. The first page
offers those three, and each leads to a page of its own:

- the demo: the sample project the pages come with (sample.py);
- your projects: the Claude Code sessions on this machine, a project at a time (local.py);
- outside data: SWE-chat, what Entire.io saved in a public GitHub repo, a Docent dataset.

A project's page lists all of its sessions. One can be read, the ticked ones given to a judge,
and the oversight map made of the whole project. The results have a page, and so does what
the study itself needs (a Docent key, its calibration sessions, the raters' labels): nobody
who doesn't open that page is asked for any of it.

Everything shown comes in as plain values, as in pages.py: the routes decide what there is.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from html import escape

from comprehension_analysis.judge_ui.pages import (
    FRONT,
    MAP_STATE,
    MAPS,
    SENDING,
    UPLOAD_SCRIPT,
    Site,
    _map_fields,
    _pool_part,
    _size,
    _token,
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

QUESTION = "How closely was the agent's work followed?"
WHAT = (
    "These pages read a coding agent's sessions, as Claude Code keeps them, and show what the"
    " person did with the agent's work: what they asked about, what they checked, and what"
    " went through unread. There are three ways to start."
)
MAP_WORDS = (
    "How much of the project's code somebody looked at, from all of its sessions: a scorecard"
    " by feature area, a review queue of what nobody looked at, and the code with every line"
    " marked."
)
COPIED = (
    "Reading a session, or giving it to a judge, first copies its log into these pages' own"
    " folder and converts it there. Nothing leaves this machine until a judge is asked, and"
    " the page before that says where it goes and what it costs."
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
        slug, name = view["making"]
        said += (
            f'<div class="card warn">The oversight map of {escape(name)} is being made: '
            f'<a href="{site.prefix}/maps/{escape(slug)}">watch it</a>.</div>'
        )
    return said


# The first page


def _start(title: str, does: str, address: str, button: str, first: bool = False) -> str:
    kind = "go" if first else "plain"
    return (
        f"<section class=choice><h2>{escape(title)}</h2><p class=does>{escape(does)}</p>"
        f'<p><a class={kind} href="{escape(address)}">{escape(button)}</a></p></section>'
    )


def home_page(site: Site, view: Mapping) -> str:
    """The first page: the three ways to start, what asking a judge takes here, and the
    latest of what has been made. `view` holds `sample` (the sample project's name), `projects`
    (how many are on this machine, the latest one's name and where they are kept), `outside`
    (the sources there are), `login` (how Claude Code is signed in), and the latest `maps`
    and `runs`."""
    starts = []
    if view.get("sample"):
        starts.append(
            _start(
                "Run the demo",
                f"{view['sample']}: a small made-up project, with its code and two sessions"
                " with a coding agent. It opens as it is, with nothing to set up.",
                f"{site.prefix}/demo",
                "Open the demo",
                first=True,
            )
        )
    projects = view.get("projects")
    if projects is not None:
        if projects["count"]:
            found = (
                f"{counted(projects['count'], 'project')} here;"
                f" {projects['latest']} was worked in latest."
            )
        else:
            found = f"None were found in {projects['where']} yet."
        starts.append(
            _start(
                "Browse your own work",
                f"The Claude Code sessions on this machine, project by project. {found}",
                f"{site.prefix}/projects",
                "Your projects",
            )
        )
    if view.get("outside"):
        starts.append(
            _start(
                "Load outside data",
                f"Sessions from somewhere else: {', '.join(view['outside'])}.",
                f"{site.prefix}/outside",
                "Outside data",
            )
        )
    login = view.get("login")
    if login is None:
        needs = "A judge can't be asked from these pages here: sessions can be read."
    else:
        state = "ok" if login["ok"] else "missing"
        needs = (
            "Reading a session takes nothing but this machine. Having a judge read one asks a"
            " model through Claude Code, under the login Claude Code has here."
            f" <span class={state}>{escape(login['words'])}</span>"
            " Your own work needs no Docent key and no Hugging Face token."
        )
    latest = ""
    if view.get("maps") or view.get("runs"):
        latest = "<h2>Latest results</h2>"
        if view.get("maps"):
            latest += f"<h3>Oversight maps</h3>{maps_table(site, view['maps'])}"
        if view.get("runs"):
            latest += f"<h3>Judge runs</h3>{runs_table(view['runs'], site, '')}"
        latest += f'<p><a class=plain href="{site.prefix}/results">All results</a></p>'
    content = (
        f"{_going(site, view)}<h1>{QUESTION}</h1><p class=lede>{WHAT}</p>"
        f"<div class=choices>{''.join(starts)}</div><p class=needs>{needs}</p>{latest}"
    )
    return page(FRONT, content, site, heading=False)


# Your projects


def projects_page(site: Site, view: Mapping) -> str:
    """The projects with sessions on this machine. `view` holds `where` they are kept,
    `typed` (what the list is narrowed by) and the `projects`, each with its `address`
    among these pages, `name`, `path`, `count` of sessions and `when` it was last worked
    in."""
    lede = (
        "<p class=lede>The projects with Claude Code sessions on this machine, the one worked"
        " in latest first.</p>"
        f"<p class=note>Claude Code keeps a log of every session in {escape(view['where'])}."
        " Looking here reads names and dates, and copies nothing.</p>"
    )
    file = (
        f'<p class=note>A session that isn\'t here? <a href="{site.prefix}/sessions#file">Bring'
        " in a log file</a>.</p>"
    )
    if not view["projects"] and not view["typed"]:
        content = (
            f"{lede}<p>No Claude Code sessions were found there. Claude Code writes one each"
            " time it is used on this machine.</p>"
            + (
                f'<p><a class=go href="{site.prefix}/demo">Run the demo</a>'
                " <span class=note>The same pages, on a sample project.</span></p>"
                if site.sample
                else ""
            )
            + file
        )
        return page("Your projects", content, site, current="projects")
    rows = []
    for project in view["projects"]:
        where = f"<br><span class=note>{escape(project['path'])}</span>" if project["path"] else ""
        words = escape(f"{project['name']} {project['path']}".lower())
        rows.append(
            f'<tr data-words="{words}"><td>'
            f'<a href="{escape(project["address"])}">'
            f"{escape(project['name'])}</a>{where}</td>"
            f"<td class=num>{project['count']:,}</td><td>{escape(project['when'])}</td></tr>"
        )
    none = (
        f"<p class=note id=none-match{'' if not rows else ' hidden'}>No project here goes by"
        " that name.</p>"
    )
    listed = (
        "<table class='wide projects'><thead><tr><th>Project</th><th class=num>Sessions</th>"
        f"<th>Last worked in</th></tr></thead><tbody>{''.join(rows)}</tbody></table>"
        if rows
        else ""
    )
    content = (
        f"{lede}"
        f'<form class=filter method=get action="{site.prefix}/projects">'
        '<input type=search name=q autocomplete=off spellcheck=false placeholder="Filter by name"'
        f' aria-label="Filter the projects by name" value="{escape(view["typed"])}"></form>'
        f"{listed}{none}{file}"
    )
    return page("Your projects", content, site, FILTER_SCRIPT, current="projects")


# One project: this machine's, or the sample


def _made_map(site: Site, made: Mapping) -> str:
    """A map that is here already, as a project's page says it."""
    to = f"{site.prefix}/maps/{escape(made['slug'])}"
    badge = state_badge(MAP_STATE.get(made["state"], "by-hand"), made["state_words"])
    if not made["ready"]:
        return f'<p>{badge} <a href="{to}">See how it stands</a></p>'
    first, *rest = made["pages"]
    opens = (
        f'<a class=go href="{to}/{first[0]}">Open the {escape(first[1].lower())}</a> '
        + " ".join(f'<a class=plain href="{to}/{name}">{escape(words)}</a>' for name, words in rest)
    )
    about = f"{escape(made['judge'])}, {escape(made['when'])}" if made.get("judge") else ""
    more = f' <a class=note href="{to}">{about or "About this map"}</a>'
    return f"<p>{opens}</p><p class=note>{badge}{more}</p>"


def project_page(site: Site, view: Mapping, token: str) -> str:
    """A project's sessions, and what can be made of them. `view` holds the project's
    `name`, its `address` among these pages, `sample` (what the sample is, in a sentence,
    where this is it), `path`, `count`, the `logs` listed (each with its `key`, `when`,
    `size`, how it `starts`, its `number` among the sessions brought in when it is one, and
    the `run` that read it last), the `maps` made of it, the `finished` map the sample comes
    with, `map_fields` for making one (None: it can't be made here, and `no_map` says why),
    the `runs` on its sessions, `most` that can be judged at a time, and `judge`: whether a
    judge can be asked here."""
    address = view["address"]
    notice = message(view.get("problem") or "", "bad")
    if view.get("result"):
        said, notes = view["result"]
        lines = "".join(f"<li>{escape(note)}</li>" for note in notes)
        go_on = ""
        if view.get("go_on"):
            go_on = f'<p><a class=go href="{escape(view["go_on"])}">Go on with the rest</a></p>'
        notice += f"<div class=card><b>{escape(said)}</b><ul>{lines}</ul>{go_on}</div>"
    sessions = counted(view["count"], "session")
    if view.get("sample"):
        crumb = ""
        tag = " <span class=tag>Sample project</span>"
        lede = (
            f"<p class=lede>{escape(view['sample'])}</p>"
            f"<p>It comes with these pages: the code, as a git checkout, and {sessions} with a"
            " coding agent. All of it is made up. What can be done with it here is what can be"
            " done with a project of your own.</p>"
        )
        current = "demo"
    else:
        crumb = _crumb(("Your projects", f"{site.prefix}/projects"), (view["name"], ""))
        tag = ""
        where = f"{escape(view['path'])}. " if view["path"] else ""
        lede = f"<p class=lede>{where}{sessions}, the latest of {escape(view['latest'])}.</p>"
        current = "projects"

    # The oversight map
    made = "".join(_made_map(site, one) for one in view.get("maps") or [])
    finished = view.get("finished")
    if finished and made:  # their own is the one to open: the one that came is still there
        to = f"{site.prefix}/maps/{escape(finished['slug'])}"
        links = ", ".join(
            f'<a href="{to}/{name}">{escape(words.lower())}</a>'
            for name, words in finished["pages"]
        )
        made += (
            f"<p class=note>The map that came with the pages ({escape(finished['by'])}):"
            f" {links}.</p>"
        )
    elif finished:
        to = f"{site.prefix}/maps/{escape(finished['slug'])}"
        first, *rest = finished["pages"]
        made = (
            f'<p><a class=go href="{to}/{first[0]}">Open the {escape(first[1].lower())}</a> '
            + " ".join(f'<a class=plain href="{to}/{name}">{escape(w)}</a>' for name, w in rest)
            + f"</p><p class=note>{escape(finished['note'])}</p>"
        )
    if view.get("map_fields") is not None:
        again = "Make it yourself" if finished and not view.get("maps") else "Make it again"
        button = again if made else "Make the map"
        kind = "plain" if made else "go"
        came = ""
        if view.get("map_from"):
            came = f'<input type=hidden name=from value="{escape(view["map_from"])}">'
        make = (
            f'<form method=post action="{site.prefix}/maps/check">{_token(token)}'
            f"{_map_fields(view['map_fields'])}{came}"
            f"<p><button class={kind}>{button}</button>"
            " <span class=note>First it says what it would read. Nothing is asked or sent"
            " by that.</span></p></form>"
        )
    else:
        make = f"<p class=note>{escape(view.get('no_map') or '')}</p>"
    oversight = f"<h2 id=map>{MAPS}</h2><p>{MAP_WORDS}</p>{made}{make}"

    # Its sessions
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
                f'<a class=note href="{site.prefix}/runs/{escape(name)}">judged {escape(when)}</a>'
            )
        rows.append(
            f'<tr><td><label class=pick><input type=checkbox name=log value="{escape(log["key"])}">'
            f" {escape(log['when'])}</label></td><td class=num>{_size(log['size'])}</td>"
            f"{starts}<td class=act>{run}{' · ' if run else ''}{read}</td></tr>"
        )
    shown = len(view["logs"])
    more = (
        f"<p class=note>The newest {shown:,} of its {view['count']:,} sessions are listed.</p>"
        if view["count"] > shown
        else ""
    )
    if view.get("judge"):
        judge = (
            "<p><button class=go>Judge the ticked sessions</button>"
            f" <span class=note>Up to {view['most']} at a time. The next page says what it would"
            " send and cost.</span></p>"
            f"<p class=note id=ticked-some hidden>The newest {view['most']} are ticked: a run"
            " takes that many at a time.</p>"
        )
    else:
        judge = f"<p class=note>{escape(view.get('no_judge') or '')}</p>"
    listed = (
        f'<form method=post action="{address}/judge">{_token(token)}'
        "<table class='wide logs'><thead><tr>"
        f'<th><label class=pick><input type=checkbox id=tick-all data-most="{view["most"]}"'
        ' aria-label="Tick the sessions"> Last written</label></th><th class=num>Size</th>'
        "<th>How it starts</th><th></th>"
        f"</tr></thead><tbody>{''.join(rows)}</tbody></table>{more}{judge}</form>"
        f"<p class=note>{COPIED}</p>"
    )
    runs = ""
    if view.get("runs"):
        runs = f"<h2 id=runs>Judge runs on these sessions</h2>{runs_table(view['runs'], site, '')}"
    content = (
        f"{crumb}<h1>{escape(view['name'])}{tag}</h1>{lede}{notice}{oversight}"
        f"<h2 id=sessions>Sessions</h2>{listed}{runs}"
    )
    title = f"Demo: {view['name']}" if view.get("sample") else view["name"]
    return page(title, content, site, TICK_SCRIPT, current=current, heading=False)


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
    page was, before the pages opened on the ways to start."""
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
    """What an empty list of runs says, where the pages open on the ways to start."""
    return "No judge has read anything yet. A project's page gives its sessions to one" + (
        ": the demo's, for a start." if sample else "."
    )


def sources(pool: bool, github: bool) -> Sequence[str]:
    """The sources of outside data, as the first page names them."""
    named = ["SWE-chat"] if pool else []
    if github:
        named.append("what Entire.io saved in a public GitHub repo")
    return [*named, "Docent datasets"]
