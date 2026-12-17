"""The pages as your own machine has them (docs/judge-ui.md).

Someone who opens them wants to know how much of their code a person looked at, and may
never have seen these pages. So they are three steps, each a page with one thing to press,
and each page says which step it is. The first page asks the question, says the steps, and
has the one large button that starts on the first. That button leads to the sessions Claude
Code has saved on this machine, a project at a time, a git repository each (local.py), with
how each project's newest sessions start: choosing one is the first step. A session's file
from another machine is brought in on the same page.

The second step is the project's page: the one form that makes its oversight map, a model
and a button, and then how far the making is. What is asked of fewer people is folded away
under it. The third is the same page once the map is made: the scorecard, the review queue
and the code reader, as the prototype wrote them, with the list of the project's sessions
beside them.

The judge's calls on a session (what the person did at each turn) are a step from there, and
every page of the judge's on a project's sessions carries the project's strip, so the map is
a step from them. Sessions from public datasets have a page, and so does what the study
itself needs (a Docent key, its calibration sessions, the raters' labels): nobody who doesn't
open that page is asked for any of it.

Everything shown comes in as plain values, as in pages.py: the routes decide what there is.
"""

from __future__ import annotations

from collections.abc import Mapping
from html import escape
from urllib.parse import quote

from comprehension_analysis.judge_ui.pages import (
    FRONT,
    OUTSIDE,
    SENDING,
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
)

QUESTION = "How much of your code did a person actually look at?"
WHAT = (
    "When a coding agent writes code for you, you read some of it, another AI checks some,"
    " and some nobody looks at. This shows you which is which."
)
# The way through the pages, in the order it is gone: what each step is called on the strip
# of steps, what the first page calls it, and what the first page says of it. The map's three
# levels are named where it is first said what a map is, each with the color the map gives it.
STEPS = (
    (
        "Upload sessions",
        "Upload your sessions",
        "A session is one conversation with Claude Code. It saves each one on your machine,"
        " and the next page finds them for you.",
    ),
    (
        "Analyze",
        "Press Analyze",
        "A Claude model reads the sessions next to the project&#39;s code. A small project"
        " takes a few minutes.",
    ),
    (
        "Read the map",
        "Read your oversight map",
        "Every part of the code, marked: <span class='lv you'>looked at by you</span>,"
        " <span class='lv ai'>checked only by another AI</span>, or"
        " <span class='lv nobody'>seen by nobody</span>.",
    ),
)
UPLOAD = "Upload sessions"
STAYS = "Everything stays on this machine until you press Analyze."
PICK = "Which project do you want to check?"
PICK_WORDS = (
    "These are the sessions Claude Code has saved on this machine, a project at a time, with"
    " how each one starts. Pick the project to check. Looking copies nothing and sends"
    " nothing."
)
NO_GIT = (
    "These ran in folders that aren&#39;t git projects. A map lays sessions over a"
    " project&#39;s code as git has it, so there is none for these: each can still be read."
    " To map one, make its folder a git project first."
)
ELSEWHERE = "Sessions from another machine"
ELSEWHERE_WORDS = (
    "Claude Code keeps a session as a file that ends in .jsonl. Up to {most} at a time: each"
    " goes to the project its session ran in."
)
MODEL_WORDS = "Haiku is quicker and uses less. Sonnet is the larger model."
CALLS_WORDS = (
    "After the map, a judge also labels what the person did at each turn of the newest"
    " {most} sessions. It takes longer and asks the model more."
)
SCRATCH_WORDS = (
    "Sessions that ran in a folder that is in no git repository on this machine. There is no"
    " code to lay them over, so they have no oversight map: each can be read, and given to a"
    " judge."
)
NO_CODE_WORDS = (
    "These sessions were uploaded, and no folder on this machine was found for their"
    " project. The oversight map lays sessions over the code they wrote, so it needs the"
    " code: say where it is."
)
COPIED = (
    "Reading a session copies its log into these pages' own folder. Nothing leaves this"
    " machine until a model is asked."
)
UP = (
    '<svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true"><path d="M10 14V4m0 0'
    'L5.5 8.5M10 4l4.5 4.5M4 16.5h12" fill="none" stroke="currentColor" stroke-width="2"'
    ' stroke-linecap="round" stroke-linejoin="round"/></svg>'
)
CHEVRON = (
    '<svg class="go-to" width="18" height="18" viewBox="0 0 18 18" aria-hidden="true"><path'
    ' d="M7 4l5 5-5 5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"'
    ' stroke-linejoin="round"/></svg>'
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
      '.logs li input[type=checkbox]:not([disabled]),'
      + ' table.logs tbody input[type=checkbox]:not([disabled])')];
    boxes.forEach((box, place) => { box.checked = all.checked && place < most; });
    if (said) said.hidden = !(all.checked && boxes.length > most);
  });
})();
"""
# Narrowing the list of projects while a name is typed. Without scripts the form asks the
# page for the same. The list is looked up as it is when a letter is typed: an upload puts a
# new one in its place.
FILTER_SCRIPT = """
document.addEventListener('input', event => {
  const box = event.target;
  if (!box.matches || !box.matches('form.filter input[type=search]')) return;
  const rows = [...document.querySelectorAll('.shelf > li, table.projects tbody tr')];
  const none = document.getElementById('none-match');
  const words = box.value.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);
  let shown = 0;
  for (const row of rows) {
    const hit = words.every(word => row.dataset.words.includes(word));
    row.hidden = !hit;
    shown += hit ? 1 : 0;
  }
  if (none) none.hidden = shown > 0;
});
"""
# Uploading from the first page. Choosing files, or dropping them anywhere on the page, sends
# them at once, one at a time, and each line says what became of its file. When they all went
# to one project its page is next; otherwise the lines stay, each with the way to its project.
# A file's name is shown here and never leaves the browser's own page.
UPLOAD_SCRIPT = """
(() => {
  const zone = document.getElementById('drop');
  if (!zone) return;
  const input = zone.querySelector('input[type=file]');
  const list = document.getElementById('sent');
  const most = Number(zone.dataset.most) || 20;
  let busy = false;
  const line = (text, kind) => {
    const item = document.createElement('li');
    item.textContent = text;
    item.className = kind || '';
    list.append(item);
    list.hidden = false;
    return item;
  };
  async function send(files) {
    if (busy || !files.length) return;
    list.replaceChildren();
    if (files.length > most) { line('At most ' + most + ' files at a time.', 'bad'); return; }
    busy = true;
    zone.classList.add('busy');
    const places = new Map();
    let left = 0;
    for (const file of files) {
      const item = line(file.name + ': uploading…');
      let said = null;
      try {
        const reply = await fetch(zone.dataset.to + '?name=' + encodeURIComponent(file.name), {
          method: 'POST', body: file, headers: {
            'X-Judge-Token': zone.dataset.token, 'Content-Type': 'application/octet-stream'}});
        said = await reply.json();
      } catch (error) {}
      item.textContent = file.name + ': ' + ((said && said.what) || 'it could not be sent') + '.';
      if (said && said.project) {
        places.set(said.project.address, (places.get(said.project.address) || 0) + 1);
        item.className = 'ok';
        const open = document.createElement('a');
        open.href = said.project.address;
        open.textContent = 'Open ' + said.project.name;
        item.append(' ', open);
      } else {
        left += 1;
        item.className = 'bad';
      }
    }
    busy = false;
    zone.classList.remove('busy');
    input.value = '';
    if (places.size === 1 && !left) {
      const [[address, count]] = [...places];
      location.assign(address + '?up=' + count);
      return;
    }
    if (!places.size) return;
    try {  // the list under the button, with what was just uploaded in it
      const page = new DOMParser().parseFromString(
        await (await fetch(location.href)).text(), 'text/html');
      const now = page.getElementById('projects'), was = document.getElementById('projects');
      if (now && was) was.replaceWith(now);
    } catch (error) {}
  }
  input.addEventListener('change', () => send([...input.files]));
  const files = event => event.dataTransfer && [...event.dataTransfer.types].includes('Files');
  let over = 0;
  addEventListener('dragenter', event => {
    if (!files(event)) return;
    event.preventDefault();
    over += 1;
    zone.classList.add('over');
  });
  addEventListener('dragover', event => { if (files(event)) event.preventDefault(); });
  addEventListener('dragleave', event => {
    if (!files(event)) return;
    over = Math.max(0, over - 1);
    if (!over) zone.classList.remove('over');
  });
  addEventListener('drop', event => {
    if (!files(event)) return;
    event.preventDefault();
    over = 0;
    zone.classList.remove('over');
    send([...event.dataTransfer.files]);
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


# The first page, and the first step: choosing sessions


def steps(at: int = 0) -> str:
    """The three steps, side by side, with the one a page is at marked (1 to 3): where
    someone is, and what comes next. Without one marked, each says what it is: the first
    page's."""
    if not at:
        items = "".join(f"<li><b>{title}</b><span>{words}</span></li>" for _, title, words in STEPS)
        return f"<ol class='steps told'>{items}</ol>"
    items = "".join(
        f"<li{' aria-current=step' if place == at else ' class=done' if place < at else ''}>"
        f"<b>{name}</b></li>"
        for place, (name, _, _) in enumerate(STEPS, 1)
    )
    return f"<ol class=steps>{items}</ol>"


def _project_row(project: Mapping) -> str:
    """A project in a list: its name, how much work it holds, and whether it has a map."""
    tag = f"<span class=tag>{escape(project['tag'])}</span>" if project.get("tag") else ""
    note = f"<small>{escape(project['note'])}</small>" if project.get("note") else ""
    meta = counted(project["count"], "session")
    if project["when"]:
        meta += f", the last on {escape(project['when'])}"
    has = ""
    if project.get("map"):
        kind, words = project["map"]
        has = f'<span class="has {escape(kind)}">{escape(words)}</span>'
    return (
        f'<li data-words="{escape(project["name"].lower())}">'
        f'<a class=row href="{escape(project["address"])}">'
        f"<span class=name><b>{escape(project['name'])}</b>{tag}{note}</span>"
        f"<span class=meta>{meta}</span>{has}{CHEVRON}</a></li>"
    )


def _for_researchers(site: Site, view: Mapping) -> str:
    """The places that aren't a project's, for the few who look for them."""
    links = []
    if view.get("outside"):
        links.append(f'<a href="{site.prefix}/outside">public datasets</a>')
    if view.get("study"):
        links.append(f'<a href="{site.prefix}/study">the study&#39;s own runs</a>')
    return f"<p class=more>For researchers: {' and '.join(links)}.</p>" if links else ""


def projects_page(site: Site, view: Mapping) -> str:
    """The first page: the question, the three steps, and the one button that starts on the
    first of them. `view` holds `choose` (where that button leads; empty where this
    machine's sessions aren't listed), how many sessions were `found` on the machine,
    `upload` (whether a session's file is taken from elsewhere), the `sample` project's
    address (empty: there is none), and the `projects` someone has brought this far already,
    each as `_project_row` reads it."""
    start = ""
    if view.get("choose"):
        if view["found"]:
            found = (
                f"{counted(view['found'], 'Claude Code session')}"
                f" {'was' if view['found'] == 1 else 'were'} found on this machine."
            )
        else:
            found = "No Claude Code session was found on this machine yet"
            found += (
                ": a session file from another one can still be uploaded."
                if view.get("upload")
                else "."
            )
        start = f'<a class="go big" href="{escape(view["choose"])}">{UP}<span>{UPLOAD}</span></a>'
    else:
        found = "This machine&#39;s own projects aren&#39;t listed here."
    sample = ""
    if view.get("sample"):
        sample = f'<a class="plain big" href="{escape(view["sample"])}">See a sample map first</a>'
    rows = "".join(_project_row(project) for project in view["projects"])
    mine = ""
    if rows:
        mine = f"<h2 class=shelf-title>Your projects</h2><ul class=shelf>{rows}</ul>"
    begin = f"<p class=begin>{start}{sample}</p>" if start or sample else ""
    content = (
        f"{_going(site, view)}<h1>{QUESTION}</h1><p class=lede>{WHAT}</p>{steps()}"
        f"{begin}<p class=note>{found} {STAYS}</p>{mine}{_for_researchers(site, view)}"
    )
    body = f"{bar(site, 'projects')}<main class='judge home'>{content}</main>"
    return document(FRONT, body, front=True)


def _files(site: Site, upload: Mapping, token: str) -> str:
    """Where a session's file from somewhere else is brought in: a button that opens the
    machine's own file window, and the page itself, which takes what is dropped on it."""
    what = ELSEWHERE_WORDS.format(most=upload["most_files"])
    return (
        f"<h2 id=file>{ELSEWHERE}</h2>"
        f'<section class=drop id=drop data-to="{site.prefix}/sessions/upload"'
        f' data-token="{escape(token)}" data-most="{upload["most_files"]}">'
        f"<label class=upload>{UP}<span>Browse for files</span>"
        '<input type=file multiple accept=".jsonl,.json,.txt,.log"></label>'
        f"<p class=how><b>or drop them anywhere on this page</b>{escape(what)}</p>"
        "<ul class=sent id=sent hidden aria-live=polite></ul></section>"
    )


def _newest(project: Mapping) -> str:
    """A project's newest sessions, each as when it was written and how it starts."""
    files = "".join(
        f"<li><span class=when>{escape(file['when'])}</span>"
        + (
            f"<span class=starts>{escape(file['starts'])}</span>"
            if file["starts"]
            else "<span class='starts none'>No typed words in its first lines</span>"
        )
        + "</li>"
        for file in project["files"]
    )
    earlier = project["count"] - len(project["files"])
    if earlier > 0:
        files += f"<li class=rest>and {counted(earlier, 'earlier session')}</li>"
    return f"<ul class=files>{files}</ul>"


def _choice(project: Mapping) -> str:
    """A project to choose, with its newest sessions as their files' first words show them,
    and the one button that takes it."""
    tag = f"<span class=tag>{escape(project['tag'])}</span>" if project.get("tag") else ""
    note = f"<small>{escape(project['note'])}</small>" if project.get("note") else ""
    has, press = "", "Choose"
    if project.get("map"):
        kind, words = project["map"]
        has = f'<span class="has {escape(kind)}">{escape(words)}</span>'
        press = "Open"
    return (
        f'<li data-words="{escape(project["name"].lower())}"><div class=which>'
        f"<span class=name><b>{escape(project['name'])}</b>{tag}{note}</span>"
        f"<span class=meta>{counted(project['count'], 'session')}</span>{has}"
        f'<a class=go href="{escape(project["address"])}"'
        f' aria-label="{press} {escape(project["name"])}">{press}</a></div>'
        f"{_newest(project)}</li>"
    )


def _apart(row: Mapping) -> str:
    """The sessions that ran in no git project, as the last of the list: they are on the
    machine like the rest, so they are shown like the rest, with why none of them has a map
    and what would give one."""
    return (
        "<li class=apart><div class=which>"
        f"<span class=name><b>{escape(row['name'])}</b></span>"
        f"<span class=meta>{counted(row['count'], 'session')}</span>"
        f'<a class=plain href="{escape(row["address"])}"'
        f' aria-label="Read the sessions that are {escape(row["name"].lower())}">Read</a></div>'
        f"<p class=nomap>{NO_GIT}</p>{_newest(row)}</li>"
    )


def choose_page(site: Site, view: Mapping, token: str) -> str:
    """The first step: which sessions. `view` holds the `projects` to choose from, each as
    `_project_row` reads it with its newest `files` (when each was written and how it
    starts); how many `more` match than are listed; `typed` (what the list is narrowed by);
    the row of what ran in no git project, with its newest `files` too (`scratch`, or None);
    `where` the machine's sessions are kept; `login` (why nothing can be analyzed yet; empty
    when it can); and `upload` (what an upload takes; None where none is taken)."""
    rows = "".join(_choice(project) for project in view["projects"])
    apart = _apart(view["scratch"]) if view.get("scratch") else ""
    listed = f"<ul class=picks>{rows}{apart}</ul>" if rows or apart else ""
    search = more = ""
    if view["typed"] or view["more"]:
        search = (
            f'<form class=filter method=get action="{site.prefix}/upload">'
            "<input type=search name=q autocomplete=off spellcheck=false"
            ' placeholder="Find a project by name" aria-label="Find a project by name"'
            f' value="{escape(view["typed"])}"><button class=plain>Find</button></form>'
        )
    if view["more"]:
        more = (
            f"<p class=note>These are the {len(view['projects'])} worked in latest."
            f" {counted(view['more'], 'more project')} can be found by name.</p>"
        )
    if not rows and view["typed"]:
        more = "<p class=note>No project on this machine goes by that name.</p>"
    elif not listed:
        more = (
            f"<p class=note>No Claude Code session was found in {escape(view['where'])}: Claude"
            " Code writes one each time it is used on this machine.</p>"
        )
    files = _files(site, view["upload"], token) if view.get("upload") else ""
    sample = ""
    if view.get("sample"):
        sample = (
            f'<p class=more>Not ready to use your own? <a href="{escape(view["sample"])}">See'
            " a sample map</a>.</p>"
        )
    content = (
        f"{steps(1)}{_going(site, view)}<h1>{PICK}</h1><p class=lede>{PICK_WORDS}</p>"
        f"{message(view.get('login') or '', 'warn', 'Before a project can be analyzed:')}"
        f"<div id=projects>{search}{listed}{more}</div>{files}{sample}"
        f"{_for_researchers(site, view)}"
    )
    body = f"{bar(site, 'projects')}<main class='judge choose'>{content}</main>"
    return document(f"{UPLOAD}: {FRONT}", body, UPLOAD_SCRIPT if files else "", front=True)


# One project: this machine's, uploaded sessions, or the sample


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
        f"<nav>{tabs}</nav>{TAB_SCRIPT}{more}</div>"
    )


# On a narrow screen a project's pages don't all fit side by side: the one that is open is
# brought into view.
TAB_SCRIPT = (
    "<script>(() => { const open = document.currentScript.previousElementSibling"
    ".querySelector('a[aria-current]'); if (open && open.scrollIntoView)"
    " open.scrollIntoView({block: 'nearest', inline: 'nearest'}); })();</script>"
)


def _models(view: Mapping) -> str:
    """The model to ask: the two of them side by side, one picked."""
    picks = "".join(
        f'<label><input type=radio name=model value="{escape(value)}"'
        f"{' checked' if value == view['model'] else ''}> {escape(words)}</label>"
        for value, words in view["models"]
    )
    return f"<span class=seg role=radiogroup aria-label=Model>{picks}</span>"


def _also_calls(view: Mapping, form: str = "") -> str:
    """The box that asks for the judge's turn-by-turn calls after the map. `form`: the form
    it belongs to, where it isn't written inside it."""
    if not view.get("calls"):
        return ""
    of = f" form={form}" if form else ""
    return (
        f"<label class=also><input type=checkbox name=calls{of}> Also the judge&#39;s"
        " turn-by-turn calls</label>"
        f"<p class=note>{escape(CALLS_WORDS.format(most=view['most']))}</p>"
    )


def _sessions(site: Site, view: Mapping, token: str) -> str:
    """A project's sessions, each to read, and the way to the judge's calls on them: a bar
    that is there once a session is ticked."""
    address = view["address"]
    rows = []
    for log in view["logs"]:
        starts = (
            f"<span class=starts>{escape(log['starts'])}</span>"
            if log["starts"]
            else "<span class='starts none'>No typed words in its first lines</span>"
        )
        if log.get("number"):
            read = f'<a class=read href="{site.prefix}/sessions/own/{log["number"]}">Read</a>'
        else:
            read = (
                f'<button class="link read" name=read value="{escape(log["key"])}"'
                f' formaction="{address}/read">Read</button>'
            )
        run = ""
        if log.get("run"):
            name, when = log["run"]
            run = (
                f'<a class=called href="{site.prefix}/runs/{escape(name)}"'
                f' title="{escape(when)}">Judge&#39;s calls</a>'
            )
        where = f"<span class=where>{escape(log['where'])}</span>" if log["where"] else ""
        rows.append(
            f'<li><label class=tick><input type=checkbox name=log value="{escape(log["key"])}"'
            f' aria-label="Tick the session of {escape(log["when"])}"></label>'
            f"<span class=when>{escape(log['when'])}{where}</span>{starts}"
            f"<span class=act>{run}{read}</span></li>"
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
        bar_ = (
            f"<div class=actbar><span class=n>ticked</span>{_models(view)}"
            "<button class=go>Get the judge&#39;s calls</button>"
            "<button class=link name=first value=1>See what it would send and cost first"
            f"</button><span class=about>What the person did at each turn, up to {view['most']}"
            f" sessions at a time. {escape(view['sends'])}</span></div>"
        )
    elif view.get("judge"):
        bar_ = (
            "<div class=actbar><span class=n>ticked</span>"
            "<button class=go>Get the judge&#39;s calls</button>"
            f"<span class=about>What the person did at each turn. Up to {view['most']} at a"
            " time; the next page says what it sends and costs.</span></div>"
        )
    else:
        bar_ = f"<p class=note>{escape(view.get('no_judge') or '')}</p>"
    all_ = ""
    if view.get("judge") and rows:
        all_ = (
            f'<label class="tick all"><input type=checkbox id=tick-all data-most="{view["most"]}">'
            " Tick them all</label>"
        )
    listed = (
        f'<form class=sessions method=post action="{address}/judge">{_token(token)}'
        f"<div class=logs-head><h1>Sessions</h1>{all_}</div>"
        f"<ul class=logs>{''.join(rows)}</ul>{more}{some}{bar_}</form>"
    )
    runs = ""
    if view.get("runs"):
        table = runs_table(view["runs"], site, "")
        runs = f"<h2 id=runs>The judge&#39;s calls so far</h2><div class=scroll>{table}</div>"
    lede = ""
    if view.get("scratch"):
        lede = f"<p class=lede>{escape(SCRATCH_WORDS)}</p>"
    placed = ""
    if view.get("placed"):
        one = view["placed"] == 1
        placed = (
            f'<form class=inline method=post action="{address}/uncode">{_token(token)}'
            f"<p class=note>{counted(view['placed'], 'uploaded session')}"
            f" {'is' if one else 'are'} here because this project was given as"
            f" {'its' if one else 'their'} code. <button class=link>Take"
            f" {'it' if one else 'them'} out</button></p></form>"
        )
    remove = ""
    if view.get("uploaded"):
        one = view["uploaded"] == 1
        all_ = view["uploaded"] == view["count"]
        which = (
            ("this uploaded session" if one else f"these {view['uploaded']:,} uploaded sessions")
            if all_
            else (
                "the 1 uploaded session" if one else f"the {view['uploaded']:,} uploaded sessions"
            )
        )
        remove = (
            "<details class=said><summary>Remove what was uploaded</summary>"
            f'<form method=post action="{address}/forget">{_token(token)}'
            f"<p><label class=pick><input type=checkbox name=sure> Remove {which} from these"
            " pages for good: the copies kept here, and their conversions. The files they"
            " were uploaded from aren&#39;t touched, and a run already made keeps its"
            " labels.</label><button class=plain>Remove</button></p></form></details>"
        )
    return f"{lede}{listed}{placed}{runs}<p class=note>{COPIED}</p>{remove}"


STATUS_SCRIPT = """
(() => {
  const at = document.getElementById('making');
  if (!at) return;
  const log = document.getElementById('log'), count = document.getElementById('count');
  const part = document.getElementById('part'), stage = document.getElementById('stage');
  async function look() {
    try {
      const status = await (await fetch(at.dataset.status)).json();
      if (!status.running) { location.reload(); return; }
      if (count) count.textContent = status.count;
      if (stage && status.stage) stage.textContent = status.stage;
      if (part && status.part != null) {
        part.parentElement.classList.remove('waiting');
        part.style.width = status.part + '%';
      }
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
    it; where the project is uploaded sessions whose code isn't here, the one field that says
    where it is. `view` holds the project's `name`, `address` and `tabs`, the `tab` shown,
    the `map` shown (None: none yet), `can` (whether one can be made here, with `cannot`: why
    not), `no_code` (whether what is missing is where its code is), the `models` and the
    `model` picked, and for the list of sessions what `_sessions` reads."""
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
    # What is to be said beside the map, and takes nothing's place: a word on the strip, or
    # a card on a page of the pages' own.
    asides = view.get("notices") or []
    cards = "".join(message(text, kind) for text, kind in asides)
    title = f"{view['name']}: {dict((n, w) for n, w, _, _ in view['tabs']).get(tab, '')}"
    ready = bool(made and made["ready"] and not made["running"])
    more = ""
    if ready:
        to = f"{site.prefix}/maps/{escape(made['slug'])}"
        shown = "scorecard" if tab == "sessions" else tab
        file = f"{to}/files/{quote(made['key'], safe='')}/{shown}.html"
        about = f' title="{escape(made["about"])}"' if made.get("about") else ""
        more = f"<span class=made{about}>{escape(made['by'])}</span>"
        for text in (made.get("note") or "", *(text for text, _ in asides)):
            more += f"<span class=says>{escape(text)}</span>" if text else ""
        others = "".join(
            f'<a href="{escape(address)}">{escape(words)}</a>' for address, words in view["others"]
        )
        again = ""
        if view["can"]:
            again = (
                f'<form class=analyze method=post action="{escape(view["address"])}/analyze">'
                f"{_token(token)}{_models(view)}<button class=go>Analyze again</button>"
                f"{_also_calls(view)}</form><p class=note>{escape(view['sends'])}</p>"
            )
        more += (
            f"<details class=again><summary>{'Analyze again' if again else 'About this map'}"
            f"</summary><div class=pop>{again}<p class=links>"
            f'<a href="{to}">About this map</a>'
            f'<a href="{file}" target=_blank rel=noopener>Open it on its own</a>{others}</p>'
            "</div></details>"
        )
    strip = project_bar(site, view, tab, more)

    if tab == "sessions":
        said = "".join(message(text, kind) for text, kind in asides if kind)
        body = f"{bar(site, 'projects')}{strip}<main class='judge list'>{notice}{said}"
        body += f"{_sessions(site, view, token)}</main>"
        return document(title, body, TICK_SCRIPT, front=True)

    if ready and not notice:
        # The map, as the prototype wrote it. The frame is boxed in: its scripts run in it
        # and reach nothing of these pages.
        to = f"{site.prefix}/maps/{escape(made['slug'])}"
        file = f"{to}/files/{quote(made['key'], safe='')}/{tab}.html"
        body = (
            f"{bar(site, 'projects')}{strip}"
            f'<iframe class=map sandbox="allow-scripts" src="{file}"'
            f' title="{escape(title)}"></iframe>'
        )
        return document(title, body, framed=True, front=True)

    # No map to show: the way to make one, how the one being made stands, or why not. Until
    # a project has had a map, the page says which of the three steps this is.
    first = steps(2) if not (made and made["ready"]) else ""
    if made and made["running"]:
        to = f"{site.prefix}/maps/{escape(made['slug'])}"
        older = ""
        if made["ready"]:
            older = (
                f'<p class=note><a href="{to}/scorecard">Open the map from last time</a>'
                " while this one is made.</p>"
            )
        part = made.get("part")
        track = (
            f'<div class=track><i id=part style="width: {part}%"></i></div>'
            if part is not None
            else "<div class='track waiting'><i id=part></i></div>"
        )
        panel = (
            f"<h1>Analyzing {escape(view['name'])}</h1>"
            f'<div class=progress id=making data-status="{to}/status">{track}'
            f"<p id=stage>{escape(made.get('stage') or made['count'])}</p></div>"
            "<p class=note>This page keeps itself up to date, and becomes the map when it is"
            " done. It can be shut: the analysis goes on for as long as the pages run.</p>"
            f'<form method=post action="{escape(view["address"])}/stop">{_token(token)}'
            "<p><button class=plain>Stop</button> <span class=note>Stopping keeps the answers it"
            f" has.</span></p></form>{older}"
            "<details class=said><summary>What it is doing</summary>"
            f"<p class=note id=count>{escape(made['count'])}</p>"
            f"<pre class=log id=log>{escape(chr(10).join(made['lines']))}</pre></details>"
        )
    elif view.get("no_code"):
        known = ""
        if view.get("known"):
            picks = "".join(
                f'<button class=plain name=project value="{escape(key)}">{escape(name)}</button>'
                for key, name in view["known"]
            )
            known = (
                f'<form class=known method=post action="{escape(view["address"])}/code">'
                f"{_token(token)}<p><b>Is it one of the projects on this machine?</b></p>"
                f"<p class=picked>{picks}</p></form>"
            )
        asks = "Or type the folder" if known else "The folder"
        panel = (
            f"<h1>Where is {escape(view['name'])}&#39;s code?</h1>"
            f"<p class=lede>{escape(NO_CODE_WORDS)}</p>{known}"
            f'<form class=place method=post action="{escape(view["address"])}/code">'
            f"{_token(token)}<label for=folder>{asks} of its git repository on this"
            " machine</label><div class=line><input id=folder type=text name=folder"
            f' spellcheck=false autocomplete=off placeholder="~/code/{escape(view["name"])}"'
            f' value="{escape(view.get("typed") or "")}"><button class=go>Use this folder'
            "</button></div></form>"
            "<p class=note>The code stays where it is, and the map reads it from there. Without"
            " it, each session can still be read, and given to a judge, under Sessions.</p>"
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
            folded = _also_calls(view, form="analyze")
            folded += "".join(f"<p>{escape(line)}</p>" for line in view["details"])
            start = (
                f"<form class=analyze id=analyze method=post"
                f' action="{escape(view["address"])}/analyze">{_token(token)}'
                f"<div class=ask><b>Model</b>{_models(view)}"
                f"<span class=note>{escape(MODEL_WORDS)}</span></div>"
                f"<button class='go big'>{'Analyze again' if made else 'Analyze'}</button></form>"
                f"<p class=note>{escape(view['sends'])}</p>"
                f"<details class=said><summary>More options, and what it costs</summary>"
                f"{folded}{view.get('check') or ''}</details>"
            )
        else:
            start = message(view.get("cannot") or "", "warn", "Before this can be analyzed:")
        seen = ""
        if made and made["ready"]:  # a notice took the frame's place: the map is still there
            to = f"{site.prefix}/maps/{escape(made['slug'])}"
            seen = f'<p><a class=plain href="{to}/{tab}">Open the map it has</a></p>'
        panel = (
            f"<h1>Analyze {escape(view['name'])}</h1>"
            f"<p class=lede>{escape(view['what'])}</p>{why}{start}{seen}"
        )
    body = (
        f"{bar(site, 'projects')}{strip}<main class='judge start'>{first}{notice}{cards}{panel}"
        "</main>"
    )
    return document(title, body, STATUS_SCRIPT, front=True)


# Outside data


def outside_page(site: Site, view: Mapping, token: str) -> str:
    """The sources of sessions that aren't on this machine. `view` holds `pool` (the list of
    SWE-chat sessions, or None with `no_pool`: why there is none), `hf` (whether a Hugging
    Face token is here), `own` (the sessions brought in, for what a look at a repo found and
    what a pull did; None where no repo is asked, with `no_github`: why not), `pulled` (how
    many sessions on the list are from a repo), and `docent` (what is said of its
    datasets)."""
    lede = (
        "<p class=lede>Sessions other people made public, to try the pages on. Each source says"
        " what it needs: none of it is needed for your own work.</p>"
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
    return page(OUTSIDE, content, site, current="outside")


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
    crumb = _crumb((OUTSIDE, f"{site.prefix}/outside#release"), ("SWE-chat by project", ""))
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
        (OUTSIDE, f"{site.prefix}/outside#release"),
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
    """Every session these pages hold a copy of. Uploading is on the first page, where what
    is uploaded goes to its project: this is the list behind that, and where the sessions
    pulled from a public repo are."""
    content = (
        "<p class=lede>The sessions these pages hold a converted copy of: the ones opened to"
        " read or given to a judge, and the ones pulled from a public repo.</p>"
        f"{own_notice(own)}<div id=own>{own_list(site, own, token, front=True)}</div>"
        f"<p class=note>A page names one by its number here. {escape(own['where'])} A session"
        " stays on this machine until a judge is asked to read it. To add sessions of your"
        f' own, <a href="{site.prefix}/">upload them on the first page</a>.</p>'
    )
    return page("Sessions brought in", content, site, current="projects")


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
