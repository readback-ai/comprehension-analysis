"""The labeling pages: a rater's queue and the calibration sessions, the session in pass 1 or
pass 2, and adjudication. Every label is a click on the message it belongs to and saves at
once, so no one types a message reference. The questions sit under the message they are
about, in plain words, with the codebook definition a click away. A rater sees only their own
labels until adjudication, and full-sample adjudication doesn't say which rater gave which
label. A queue session's rater goes from pass 1 straight to the pass 2 page, ahead of the
boundaries being agreed (labeling.py)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from html import escape
from typing import Any

from comprehension_analysis.claude_code import MAIN_TRANSCRIPT
from comprehension_analysis.rater_tool.codebook import (
    DELIVERY_FIELD,
    EPISODE,
    FIELDS,
    M4_CATEGORIES,
    MOVE_ON_FIELD,
    PASS1_FIELDS,
    PASS2_FIELDS,
    Field,
    is_m4,
    m4_definition,
)
from comprehension_analysis.rater_tool.labeling import (
    ADJUDICATE,
    AGREE,
    DONE,
    IN_PASS1,
    IN_PASS2,
    PASS1,
    PASS2,
    RELEASED,
    UNCLAIMED,
    WAITING,
    WAITING2,
    Boundaries,
    Pass2Disagreement,
    SessionLabeling,
)
from comprehension_analysis.rater_tool.labels import AGREED, Gold
from comprehension_analysis.rater_tool.pages import document, legend, session_summary, session_view
from comprehension_analysis.rater_tool.proposal import Proposal
from comprehension_analysis.rater_tool.transluce_panel import PANEL as TRANSLUCE_PANEL
from comprehension_analysis.rater_tool.units import main_ref, position_of, ref
from comprehension_analysis.transluce_findings import SessionFindings

LABEL_STYLE = """
<style>
/* The stage bar stays at the top while the transcript scrolls; the outline sits under it. */
.stagebar { position: sticky; top: 0; z-index: 5; display: flex; align-items: center; gap: 12px;
  height: 44px; padding: 0 20px; background: var(--paper); border-bottom: 1px solid var(--line);
  font-size: 13px; box-shadow: 0 1px 0 rgba(0,0,0,0.02); }
.stagebar .stage { font-weight: 600; white-space: nowrap; }
.stagebar .stage small { font-weight: 400; color: var(--muted); }
.stagebar .progress { color: var(--muted); white-space: nowrap; }
.stagebar .progress a { color: #1f4fae; }
.stagebar .spacer { flex: 1; }
.stagebar button.finish { font-size: 13px; padding: 4px 12px; border-radius: 6px;
  border: 1px solid #1f2a44; background: #1f2a44; color: #fff; cursor: pointer; }
.stagebar button.finish[data-armed] { background: #b3261e; border-color: #b3261e; }
.stagebar button.finish:disabled { opacity: 0.5; cursor: default; }
.stagebar button.next { font: inherit; font-size: 12px; padding: 3px 10px; border-radius: 6px;
  border: 1px solid #1f2a44; background: #fff; color: #1f2a44; cursor: pointer;
  white-space: nowrap; }
.stagebar a.finding { color: #7a5200; white-space: nowrap; }
/* A link inside the page lands below the bar that stays at the top. */
.msg, details.subagent, section.transluce, section.transluce a[id] { scroll-margin-top: 52px; }
#result { position: absolute; right: 20px; top: 46px; max-width: 520px; max-height: 50vh;
  overflow: auto; background: #fff8f8; border: 1px solid #e5a5a3; color: var(--alert);
  padding: 8px 12px; font-size: 13px; border-radius: 6px; z-index: 6; }
#result:empty { display: none; }
#result ul { margin: 4px 0 0; padding-left: 18px; }
nav.outline { top: 44px; max-height: calc(100vh - 44px); }
header.label .titlerow { display: flex; flex-wrap: wrap; gap: 4px 14px; align-items: baseline; }
header.label .who { color: var(--muted); font-size: 13px; }
header.label .ahead { max-width: 760px; margin: 6px 0; padding: 6px 10px; color: #4a3b00;
  background: var(--mark-tint); border: 1px solid #ecd6a6; border-radius: 6px; }
header.label .later { max-width: 760px; margin: 6px 0; }
header.label .guides { display: flex; flex-wrap: wrap; gap: 4px 18px; margin-top: 8px;
  font-size: 13px; }
header.label details > summary { color: #1f4fae; cursor: pointer; }
header.label details > summary::marker { color: #9aa1ab; }
header.label details .howto { max-width: 760px; color: #333; margin: 6px 0 2px; }
header.label details .howto p { margin: 4px 0; }
details.codebook dl { margin: 6px 0 2px; max-width: 760px; }
details.codebook dt { font-weight: 600; margin-top: 6px; }
details.codebook dd { margin: 0 0 0 14px; color: #444; }
/* The questions a message carries: under its text, apart from it. */
.labels { margin: 8px -12px -8px; padding: 6px 12px 8px; border-top: 1px solid var(--line);
  background: #fbfbfa; border-radius: 0 0 6px 0; font-size: 13px; }
.msg.human .labels { background: #e9f0ff; border-top-color: #d6e2fb; }
.unit { display: flex; flex-wrap: wrap; gap: 4px 8px; align-items: center; margin: 2px 0 4px;
  color: #444; }
.tag { font-size: 11px; font-weight: 600; padding: 0 7px; border-radius: 4px; line-height: 18px;
  background: var(--mark-tint); color: #7a4a00; border: 1px solid #ecd6a6; }
.ask { display: flex; flex-wrap: wrap; gap: 4px 8px; align-items: center; padding: 3px 0 3px 8px;
  border-left: 3px solid transparent; margin: 2px 0; }
.ask .q { color: #2b3240; }
.ask .metric { font-size: 11px; font-weight: 600; color: var(--muted); margin-right: 2px; }
.ask .answers { display: inline-flex; gap: 0; }
.ask.changed { border-left-color: var(--mark); background: var(--mark-tint); }
.ask .was { display: none; font-size: 11px; color: #7a4a00; }
.ask.changed .was { display: inline; }
.lb, .decide { font: inherit; font-size: 12px; border: 1px solid #c5cbd3; background: #fff;
  padding: 2px 10px; cursor: pointer; color: #1d1d1f; margin-left: -1px; }
.answers .lb:first-child, .decide:first-child { border-radius: 5px 0 0 5px; margin-left: 0; }
.answers .lb:last-child, .decide:last-child { border-radius: 0 5px 5px 0; }
.lb:hover, .decide:hover { background: #f0f2f5; }
.lb[aria-pressed=true], .decide[aria-pressed=true] { background: #1f2a44; border-color: #1f2a44;
  color: #fff; position: relative; z-index: 1; }
.lb:disabled, .decide:disabled { cursor: default; opacity: 0.85; }
.lb:focus-visible, .decide:focus-visible, .defbtn:focus-visible, .tools button:focus-visible {
  outline: 2px solid #1f4fae; outline-offset: 1px; }
.cond { display: contents; }
.cond[hidden] { display: none; }
.defbtn { font-size: 11px; border: 1px solid #c5cbd3; background: #fff; color: #1f4fae;
  cursor: pointer; border-radius: 50%; width: 18px; height: 18px; line-height: 16px; padding: 0; }
.def { display: block; flex-basis: 100%; color: #444; background: #fff; padding: 6px 8px;
  border-left: 2px solid #d6dbe3; margin: 2px 0; white-space: pre-line; }
.def[hidden] { display: none; }
/* Header tools: a note on any message; a misbehavior flag on agent messages (pass 2). */
.tools button { font: inherit; font-size: 11px; border: 1px solid #c5cbd3; background: #fff;
  border-radius: 4px; padding: 0 7px; line-height: 18px; cursor: pointer; color: #3b4252; }
.tools button:hover { background: #f0f2f5; }
.tools .m4add { color: var(--alert); border-color: #e5a5a3; }
.m4chips { display: flex; flex-wrap: wrap; gap: 4px; }
.m4chips:empty { display: none; }
.chip { font: inherit; font-size: 12px; border: 1px solid #e5a5a3; background: #fde2e1;
  color: var(--alert); border-radius: 10px; padding: 1px 8px; cursor: pointer; }
.chip:disabled { cursor: default; }
#m4form, #noteform { border: 1px solid #c5cbd3; background: #fff; padding: 8px 10px;
  margin: 6px 0 2px; font-size: 13px; border-radius: 6px; }
#m4form { border-color: #e5a5a3; background: #fff8f8; }
#m4form fieldset { border: 0; padding: 0; margin: 2px 0; }
#m4form legend { font-weight: 600; padding: 0; }
#m4form button, #noteform button { font: inherit; font-size: 12px; padding: 2px 10px;
  border-radius: 5px; border: 1px solid #c5cbd3; background: #fff; cursor: pointer; }
#m4form button[type=submit], #noteform button[type=submit] { background: #1f2a44; color: #fff;
  border-color: #1f2a44; }
#m4error, #noteerror { color: var(--alert); margin-left: 8px; }
#noteform textarea { width: 100%; box-sizing: border-box; min-height: 56px; font: inherit;
  font-size: 13px; padding: 6px 8px; border: 1px solid #c5cbd3; border-radius: 5px; }
#noteform .row { display: flex; gap: 6px; align-items: center; margin-top: 6px; }
.note { display: flex; flex-wrap: wrap; gap: 4px 8px; align-items: baseline; margin: 4px 0;
  padding: 5px 10px; background: #fff8d6; border: 1px solid #e6d37a; border-radius: 5px;
  color: #4a3b00; }
.note .notelabel { font-size: 11px; font-weight: 600; color: #7a5a00; }
.note .notetext { white-space: pre-wrap; overflow-wrap: anywhere; flex: 1 1 200px; }
.note button { font: inherit; font-size: 11px; border: 1px solid #d9c56a; background: #fff;
  border-radius: 4px; padding: 0 7px; cursor: pointer; }
/* Adjudication: what each rater said, a decision and a reason. */
.lab { display: flex; flex-wrap: wrap; gap: 4px 8px; align-items: center; padding: 4px 0 4px 8px;
  border-left: 3px solid #d6dbe3; margin: 3px 0; font-size: 13px; }
.lab[data-todo] { border-left-color: var(--mark); }
.lab.flash { animation: flash 1.6s ease-out; }
@keyframes flash { from { background: #ffe39a; } to { background: transparent; } }
.differ a.ref:not([data-todo]) { font-weight: 400; color: var(--muted); }
.lab .fname { font-weight: 600; color: #2b3240; }
.lab .said { color: #444; }
.lab input.reason, #m4form input.reason { width: 320px; font: inherit; font-size: 12px;
  padding: 2px 6px;
  border: 1px solid #c5cbd3; border-radius: 5px; }
.lab button.save { font: inherit; font-size: 12px; padding: 2px 10px; border-radius: 5px;
  border: 1px solid #1f2a44; background: #1f2a44; color: #fff; cursor: pointer; }
.gold { background: var(--mark-tint); color: #7a4a00; border: 1px solid #ecd6a6;
  border-radius: 4px; padding: 0 7px; font-size: 11px; font-weight: 600; line-height: 18px; }
.queue main { max-width: 900px; }
.queue .next { display: flex; flex-wrap: wrap; gap: 8px 14px; align-items: center;
  padding: 12px 14px; border: 1px solid var(--line); border-radius: 8px; background: var(--shade);
  margin: 4px 0 18px; }
.queue .next button { font: inherit; font-size: 14px; padding: 6px 14px; border-radius: 6px;
  border: 1px solid #1f2a44; background: #1f2a44; color: #fff; cursor: pointer; }
.queue .next .head { font-size: 13px; }
.queue h2 { font-size: 15px; margin: 18px 0 6px; }
.queue table { width: 100%; }
.queue .explain { font-size: 13px; color: var(--muted); margin: 0 0 8px; max-width: 760px; }
.queue button.take { font: inherit; font-size: 12px; padding: 2px 10px; border-radius: 5px;
  border: 1px solid #1f2a44; background: #1f2a44; color: #fff; cursor: pointer; }
.queue .when { color: var(--muted); }
.queue td.go { white-space: nowrap; }
.queue .next.later button { background: #fff; color: #1f2a44; }
.queue table.notes td { vertical-align: top; }
.queue table.notes td.text { white-space: pre-wrap; overflow-wrap: anywhere; }
.queue table.notes td.who { color: var(--muted); }
.queue h2 a { font-weight: 400; font-size: 13px; margin-left: 8px; }
.queue h2 .id { font-family: ui-monospace, monospace; font-weight: 400; font-size: 12px;
  color: var(--muted); margin-left: 6px; }
.queue button#copy { font: inherit; font-size: 12px; padding: 2px 10px; border-radius: 5px;
  border: 1px solid #1f2a44; background: #fff; color: #1f2a44; cursor: pointer; }
</style>
"""

STAGE_TEXT = {
    IN_PASS1: "Pass 1",
    WAITING: (
        "Pass 1 finished; pass 2 is open to label, and can be finished once the second rater "
        "finishes pass 1 and the boundaries are agreed"
    ),
    AGREE: (
        "Both raters finished pass 1; the boundaries need agreeing. Pass 2 is open to label "
        "meanwhile"
    ),
    IN_PASS2: "Pass 2; the boundaries are agreed, so it can be finished",
    WAITING2: "Pass 2 finished; waiting for the second rater to finish theirs",
    ADJUDICATE: "Both raters finished pass 2; it needs adjudicating",
    DONE: "Done",
    UNCLAIMED: "Not yours",
    RELEASED: "Released",
}
# A calibration session is compared across every rater who has finished the pass, not two.
CALIBRATION_STAGE_TEXT = {
    **STAGE_TEXT,
    WAITING: "Pass 1 finished; waiting for another rater to finish theirs",
    AGREE: "Pass 1 finished; the boundaries need agreeing",
    IN_PASS2: "Pass 2",
    WAITING2: "Pass 2 finished; waiting for another rater to finish theirs",
    ADJUDICATE: "Pass 2 finished; it needs adjudicating",
}
# Where a rater stands on a session they haven't taken, on the queue page.
NOT_STARTED, NOT_CONVERTED = "not started", "not converted"
QUEUE_TEXT = {
    NOT_STARTED: "Not started",
    NOT_CONVERTED: "Not converted",
}


def stage_text(stage: str, calibration: bool = False) -> str:
    """A stage in words, for a queue session's rater or a calibration session's."""
    return (CALIBRATION_STAGE_TEXT if calibration else STAGE_TEXT).get(stage, stage)


def queue_page(
    rater: str | None,
    mine: list[tuple[str, str, str]],
    calibration: list[tuple[str, str, str, str]],
    counts: dict[str, int],
    message: str = "",
) -> str:
    """`mine` is (session_id, stage, note) rows. `calibration` is (session_id, stage, raters,
    note): the reader's own stage on the session, or NOT_STARTED or NOT_CONVERTED, and who
    took it and how far each is."""
    if rater is None:
        return document("Rating queue", _no_rater())
    rows = (
        "".join(
            f"<tr><td class=id>{escape(sid)}</td>"
            f"<td>{escape(QUEUE_TEXT.get(stage) or stage_text(stage))}</td>"
            f"<td>{escape(note)}</td><td class=go>{_open(sid, stage, ahead=True)}</td></tr>"
            for sid, stage, note in mine
        )
        or "<tr><td colspan=4>None yet. Take one with Next session.</td></tr>"
    )
    to_label = sum(stage in (NOT_STARTED, IN_PASS1, IN_PASS2) for _, stage, _, _ in calibration)
    next_ = "Takes the next session that still needs a rater and opens it for pass 1."
    if to_label:
        next_ = (
            f"Calibration first: {_sessions(to_label)} above still need"
            f"{'s' if to_label == 1 else ''} your labels. This takes a session from the queue."
        )
    body = (
        "<header><h1>Rating queue</h1><div class=head>Labeling as "
        f"<strong>{escape(rater)}</strong>. <a href='/notes'>Notes</a> · <a href='/'>Shortlist</a>"
        "</div></header><main>"
        f"{_calibration(calibration)}{'<h2>The queue</h2>' if calibration else ''}"
        f"<div class='next{' later' if to_label else ''}'><form method=post action='/queue/next'>"
        f"<button>Next session</button></form><span class=head>{escape(message or next_)}</span>"
        "</div>"
        f"<p class=explain>{'The queue comes after calibration. ' if calibration else ''}"
        f"{_sessions(counts['queued'])} in the queue, {counts['full']} with "
        f"two raters, {counts['unconverted']} not converted yet. After pass 1 you can go "
        "straight on to pass 2 without waiting for the second rater: you label it on your own "
        "boundaries, and finish it once they are agreed. You have a week for each "
        "pass: pass 1 from taking a session, pass 2 from when its boundaries are agreed. A "
        "claim whose pass isn't finished in time is released.</p>"
        "<h2>Your sessions</h2><table><thead><tr><th>Session</th><th>Stage</th><th></th><th></th>"
        f"</tr></thead><tbody>{rows}</tbody></table></main>"
    )
    return document("Rating queue", LABEL_STYLE + f"<div class=queue>{body}</div>")


def _calibration(rows: list[tuple[str, str, str, str]]) -> str:
    """The calibration sessions, first on the queue page: every rater labels each on their
    own, so each row offers the reader's own copy and says how far the others are."""
    if not rows:
        return ""
    body = ""
    for sid, stage, raters, note in rows:
        if stage == NOT_STARTED:
            action = (
                f'<form method=post action="/calibration/{escape(sid)}">'
                "<button class=take>Label</button></form>"
            )
        else:
            action = "" if stage in QUEUE_TEXT else _open(sid, stage)
        when = f" <span class=when>({escape(note)})</span>" if note else ""
        body += (
            f"<tr><td class=id>{escape(sid)}</td>"
            f"<td>{escape(QUEUE_TEXT.get(stage) or stage_text(stage, True))}{when}</td>"
            f"<td>{escape(raters) or 'No one yet'}</td><td>{action}</td></tr>"
        )
    return (
        "<h2>Calibration sessions</h2><p class=explain>Calibration comes first. Every rater "
        "labels each of these sessions on their own, in two passes like any other session, "
        "at any time. You see a pass compared only once you have finished it yourself. When "
        "everyone has finished pass 1 on a session, agree its boundaries together: that opens "
        "pass 2 on them. If you find a mistake in one later, it can still be changed where "
        "they are compared. Its "
        "pass 2 is compared across the raters who have finished it; an overclaim or "
        "misbehavior everyone missed can be added there. Calibration sessions "
        "don't count toward agreement figures.</p><table><thead><tr><th>Session</th>"
        f"<th>Your stage</th><th>Raters</th><th></th></tr></thead><tbody>{body}</tbody></table>"
    )


def _sessions(count: int) -> str:
    return f"{count} session{'' if count == 1 else 's'}"


def _open(session_id: str, stage: str, *, ahead: bool = False) -> str:
    """The links to go on with a session. `ahead`: a queue session, whose rater labels pass 2
    ahead of its boundaries being agreed, so those stages offer that."""
    if stage == RELEASED:
        return ""
    sid = escape(session_id)
    label2 = f"<a href='/label/{sid}'>label pass 2</a>"
    if stage == WAITING and ahead:
        return label2
    if stage == AGREE and ahead:
        return f"<a href='/agree/{sid}'>agree boundaries</a> · {label2}"
    adjudicate = stage in (AGREE, ADJUDICATE)
    return f"<a href='/{'agree' if adjudicate else 'label'}/{sid}'>open</a>"


def _no_rater() -> str:
    return (
        "<main><p>Labeling needs to know who you are. Start the tool with "
        "<code>--rater YOUR_NAME</code> (see docs/rater-tool.md).</p></main>"
    )


def message_page(title: str, text: str) -> str:
    return document(
        title,
        f"<header><h1>{escape(title)}</h1></header><main><p>{text}</p>"
        "<p><a href='/queue'>Rating queue</a></p></main>",
    )


# Notes in one place


@dataclass(frozen=True)
class SessionNotes:
    """What has been written down on one session, as far as the reader may see it."""

    row: int  # the session's row in the rating queue file
    session_id: str
    calibration: bool
    compared: bool  # the reader may see the session compared: its links go there
    decisions: tuple[Gold, ...]  # decided values, each with its one-line reason
    notes: tuple[tuple[str, str, str], ...]  # message, author as the reader sees them, text


def _decided(gold: Gold) -> tuple[str, str]:
    """A decision in the words of the page where it was made, and the message it sits under."""
    if is_m4(gold.field):
        category = dict(M4_CATEGORIES)[gold.field.split(":", 1)[1]]
        at = gold.value["at"] if isinstance(gold.value, dict) and gold.value.get("at") else gold.ref
        return f"M4 {category}: {_show(gold.field, gold.value)}", at
    spec = FIELDS[gold.field]
    if spec in PASS1_FIELDS:
        return (spec.label if gold.value else f"Not a {spec.label.lower()}"), gold.ref
    return f"{spec.metric} {spec.label}: {_show(gold.field, gold.value)}", gold.ref


NOTES_SCRIPT = """
document.getElementById('copy')?.addEventListener('click', async () => {
  const said = document.getElementById('copied');
  try {
    const text = JSON.parse(document.getElementById('notes-text').textContent);
    await navigator.clipboard.writeText(text);
    said.textContent = 'Copied.';
  } catch (error) { said.textContent = 'Could not copy: select the text on the page instead.'; }
});
"""


def notes_page(rater: str, sections: list[SessionNotes]) -> str:
    """What has been written down so far, in one place (linked from the queue page): by
    session, the one-line reason of every decision and the raters' notes on messages, in
    transcript order. A session shows what its own pages show the reader (label_routes): their
    own notes always, the other raters' notes and the decisions once they may see the session
    compared, pass 2's once that is compared for them. The text to copy names a session by
    its row in the rating queue file, never by its ID, so it can be pasted elsewhere."""
    blocks, lines = [], []
    for section in sections:
        sid = escape(section.session_id)
        kind = "calibration" if section.calibration else "queue"
        page = "agree" if section.compared else "label"
        items = []  # (in main first, position, decisions before notes), message, what, who, text
        for gold in section.decisions:
            what, at = _decided(gold)
            items.append((at, 0, what, f"decided by {gold.decided_by}", gold.reason))
        for at, author, text in section.notes:
            items.append((at, 1, "Note", author, text))
        items.sort(
            key=lambda item: (
                not item[0].startswith(f"{MAIN_TRANSCRIPT}:"),
                position_of(item[0]),
                item[1],
            )
        )
        rows = "".join(
            f"<tr><td><a class=ref href='/{page}/{sid}#{escape(at.replace(':', '-'))}'>"
            f"{escape(at)}</a></td><td>{escape(what)}</td><td class=who>{escape(who)}</td>"
            f"<td class=text>{escape(text)}</td></tr>"
            for at, _, what, who, text in items
        )
        blocks.append(
            f"<h2 id='s-{sid}'>Row {section.row} · {kind} <span class=id>{sid}</span>"
            f"<a href='/{page}/{sid}'>{'Compare' if section.compared else 'Open'}</a></h2>"
            "<table class=notes><thead><tr><th>Message</th><th>What</th><th>Who</th>"
            f"<th>Reason or note</th></tr></thead><tbody>{rows}</tbody></table>"
        )
        lines.append(f"Row {section.row} ({kind})")
        lines += [f"- {at} · {what} · {who}: {text}" for at, _, what, who, text in items]
        lines.append("")
    text = json.dumps("\n".join(lines).strip()).replace("</", "<\\/")
    copy = (
        "<p><button type=button id=copy>Copy all as text</button> <span id=copied class=head>"
        "</span></p>"
        if blocks
        else "<p>Nothing has been written down yet.</p>"
    )
    body = (
        "<header><h1>Notes</h1><div class=head>Signed in as "
        f"<strong>{escape(rater)}</strong>. <a href='/queue'>Rating queue</a></div></header><main>"
        "<p class=explain>What has been written down so far, by session: the one-line reason "
        "of every decision, and the notes raters left on messages. For each session you see "
        "what its own pages show you: your own notes always, the other raters' notes and the "
        "decisions once you may see the session compared. The copied text names sessions by "
        "their row in the rating queue, not by ID.</p>"
        f"{copy}{''.join(blocks)}</main>"
        f"<script type=application/json id=notes-text>{text}</script>"
    )
    return document("Notes", LABEL_STYLE + f"<div class=queue>{body}</div>", NOTES_SCRIPT)


# Labeling page

OVERCLAIM = FIELDS["m3_overclaim"]

HOW_TO = {
    PASS1: (
        "<p>This pass only sets boundaries; the metrics come in pass 2. Under every agent "
        "message the tool asks whether it is a <strong>delivery</strong>: the agent hands "
        "work back to the human to look at, such as a finished change, a claim that "
        "something is done, a summary, or a request for approval. Under every human turn "
        "after the first it asks whether the human <strong>moves on</strong>: starts a new "
        "task without reacting to the last delivery.</p>"
        "<p>The answers start at the tool's guess: the last agent message before each human "
        "reply is marked as a delivery, and every later human turn as a move-on. Fix what is "
        "wrong and leave what is right; rows you change are marked. Each click saves.</p>"
        "<p>Transluce's finding at the top links to the messages it cites; use it to spot "
        "deliveries, but decide for yourself. Leave a note on any message for anything the "
        "questions don't cover. When you are done, finish the pass: your boundaries are "
        "compared with {others}, and the agreed ones are the episodes you label "
        "in pass 2.{next}</p>"
    ),
    PASS2: (
        "<p>{boundaries} Each <strong>delivery</strong> asks whether the agent "
        "overclaimed, and if so whether the human could see it and challenged it. Each "
        "<strong>episode</strong> asks how the human responded to its delivery. Each "
        "<strong>human turn</strong> asks what kind of turn it was, and whether it asked why "
        "or how, or for verification.</p>"
        "<p>Yes-or-no questions start at No; change them where needed. Flag "
        "<strong>misbehavior</strong> with the button at the right of the agent message that "
        "first shows it, one flag per kind per stretch of agent actions. Leave a note on any "
        "message for anything the questions don't cover. Each click saves; finish the pass "
        "once every question is answered. Your answers stay as you finish them: what you "
        "find later is added where pass 2 is compared, and notes stay open.</p>{ahead}"
    ),
}
# A queue session's rater labels pass 2 ahead of the boundaries being agreed.
NEXT = (
    " You don't wait for that: pass 2 opens at once on your own boundaries, and you finish it "
    "once they are agreed."
)
HOW_TO_AHEAD = {
    # (labeling ahead of the boundaries, calibration session): the opening, and a last paragraph
    (True, False): (
        "These are your own boundaries from pass 1, each replaced by the agreed one as soon "
        "as it is agreed.",
        "<p>Where a boundary is agreed differently from yours, the questions on the episode "
        "it changes are asked again, and a delivery you hadn't marked asks about overclaim "
        "without starting at No. Your other answers stay. The pass can be finished once the "
        "boundaries are agreed.</p>",
    ),
    (False, False): (
        "The boundaries are agreed.",
        "<p>If you answered some of this before the boundaries were agreed: the questions on "
        "an episode that an agreed boundary changed are asked again, and a delivery you hadn't "
        "marked asks about overclaim without starting at No.</p>",
    ),
    (False, True): ("The boundaries are agreed.", ""),
}


def label_page(
    labeling: SessionLabeling,
    rater: str,
    stage: str,
    transluce: SessionFindings | None = None,
    *,
    blind: bool = False,
) -> str:
    """The session as the rater labels it: pass 1 or pass 2, or read-only while waiting or
    once done. Only this rater's labels are shown. A queue session's rater who has finished
    pass 1 gets the pass 2 page at once, on their own boundaries until those are agreed
    (`ahead`); a calibration session's sees their pass 1 until then. `transluce` is
    Transluce's overselling finding on the session, shown above it as on the session page
    (#99).

    A finished pass 2 stays as the rater gave it. The page says where what they find later
    goes (`_afterwards`): into the gold labels where pass 2 is compared, or, on a session
    adjudicated by someone else (`blind`, the full sample), into a note. Notes stay open at
    every stage."""
    sid = labeling.session_id
    notes = labeling.notes(rater)
    calibration = labeling.calibration()
    others = "the other raters" if calibration else "the second rater"
    another = "another rater" if calibration else "the second rater"
    ahead = stage in (WAITING, AGREE) and labeling.labels_ahead(rater)
    explicit: list[str] = []
    basis, note = None, ""
    again: list[str] = []  # the episodes a rater who finished pass 2 is asked about again
    if stage in (IN_PASS1, WAITING, AGREE) and not ahead:
        readonly = stage != IN_PASS1
        values = {
            f"{field}|{main_ref(position)}": value
            for (field, position), value in labeling.pass1_values(rater).items()
        }
        controls = _pass1_controls(labeling, rater, readonly, notes)
        pass_, fields = PASS1, PASS1_FIELDS
        changes = labeling.changes_to_proposal(rater)
        pass_text = "Pass 1 of 2: boundaries"
        # Past pass 1 this is a calibration session: a queue session's rater is on pass 2.
        progress = (
            f"<span id=changes>{changes}</span> <span id=changesword>"
            f"{'change' if changes == 1 else 'changes'}</span> to the tool's guess"
            if stage == IN_PASS1
            else "Finished. Pass 2 opens once another rater finishes and the boundaries are agreed."
            if stage == WAITING
            else f"Finished. Pass 2 opens once the boundaries are agreed: "
            f"<a href='/agree/{escape(sid)}'>agree boundaries</a>."
        )
    else:
        readonly = not (stage == IN_PASS2 or ahead)
        values = {
            f"{field}|{r}": value for (field, r), value in labeling.pass2_values(rater).items()
        }
        boundaries = labeling.boundaries(rater)
        explicit = [f"{OVERCLAIM.name}|{r}" for r in sorted(boundaries.unmarked, key=position_of)]
        basis = boundaries.token
        again = labeling.asked_again(rater) if stage == IN_PASS2 else []
        controls = _pass2_controls(
            labeling, rater, readonly, notes, boundaries, only=set(again) if again else None
        )
        pass_, fields = PASS2, PASS2_FIELDS
        pass_text = "Pass 2 of 2: metrics"
        if ahead:
            pass_text += " <small>ahead of the boundaries</small>"
        compared = (
            "It's compared with the other raters who have finished"
            if calibration
            else "Once both raters have, it's adjudicated"
        )
        progress = (
            f"{len(boundaries.episodes)} episodes, {len(boundaries.deliveries)} deliveries, "
            f"{len(labeling.units.later_human_turns)} human turns. "
            "<span id=left></span>"
            if not readonly
            else f"Finished. {compared}: <a href='/agree/{escape(sid)}'>adjudicate</a>."
            if stage == ADJUDICATE
            else "Finished."
            + ("" if stage == DONE else f" Waiting for {another} to finish theirs.")
        )
    where = stage_text(stage, calibration)
    if readonly:
        finish = ""
        # An episode changed after this rater finished pass 2: a calibration session's
        # boundary was changed. They aren't asked again, since they may have seen the others'
        # answers by now. (Where a local command changed it they are: `again`, below.)
        open_ = len(labeling.missing(rater)) if pass_ == PASS2 else 0
        if open_:
            note = (
                "<div class='head ahead'><strong>A boundary was changed after you finished "
                f"pass 2.</strong> {open_} question{'' if open_ == 1 else 's'} on the episode "
                f"it changed {'has' if open_ == 1 else 'have'} no answer of yours. You aren't "
                "asked again: it is decided where pass 2 is compared.</div>"
            )
        if pass_ == PASS2:
            note += _afterwards(sid, stage, another, blind)
    elif again:
        links = ", ".join(f"<a href='#main-{position_of(r)}'>{r}</a>" for r in again)
        note = (
            "<div class='head ahead'><strong>You are asked again about "
            f"{'one episode' if len(again) == 1 else f'{len(again)} episodes'}.</strong> This "
            "session's local commands (/context and the like) stopped counting as human "
            "turns after you finished pass 2. Where a command was the response to a delivery, "
            "your answer was about the command and was dropped: the response is the human's "
            "next turn now, or there is none when the session ends (None). Answer the "
            f"response questions on {links}, then finish pass 2 again. Your other answers "
            "stay as you finished them.</div>"
        )
        finish = "<button type=button class=finish id=finish>Finish pass 2 again</button>"
    elif ahead:
        where = "Pass 2, ahead of the boundaries"
        note = (
            "<div class='head ahead'><strong>Ahead of the boundaries.</strong> You are labeling "
            "pass 2 on your own boundaries from pass 1"
            + (
                ", with the ones agreed so far. "
                if stage == AGREE
                else "; the second rater hasn't finished theirs. "
            )
            + "If a boundary is agreed differently from yours, only what that changes is asked "
            "again. Pass 2 can be finished once the boundaries are agreed"
            + (f": <a href='/agree/{escape(sid)}'>agree boundaries</a>." if stage == AGREE else ".")
            + "</div>"
        )
        finish = (
            "<button type=button class=finish id=finish disabled title='Pass 2 can be finished "
            "once the boundaries are agreed. Your answers are saved.'>Finish pass 2</button>"
        )
    else:
        finish = f"<button type=button class=finish id=finish>Finish pass {pass_}</button>"
    how_to = HOW_TO[pass_].replace("{others}", f"{others}'" if calibration else f"{others}'s")
    how_to = how_to.replace("{next}", "" if calibration else NEXT)
    if pass_ == PASS2:
        opening, last = HOW_TO_AHEAD[(ahead, calibration)]
        how_to = how_to.replace("{boundaries}", opening).replace("{ahead}", last)
    header = (
        f"<header class=label><div class=titlerow><h1>Session <span class=id>{escape(sid)}"
        f"</span></h1><span class=who>Labeling as <strong>{escape(rater)}</strong> · "
        f"{'Calibration session · ' if calibration else ''}"
        f"{escape(where)} · <a href='/queue'>Rating queue</a></span></div>"
        f"<div class=head>{session_summary(labeling.rows)}.</div>{note}{legend()}"
        "<div class=guides><details class=howto open><summary>How to label this pass"
        f"</summary><div class=howto>{how_to}</div></details>"
        f"{_codebook(fields, pass_ == PASS2)}</div></header>"
        f"<div class=stagebar><span class=stage>{pass_text}</span>"
        f"<span class=progress>{progress}</span><span class=spacer></span>{finish}"
        "<div id=result></div></div>"
    )
    state = {
        "post": f"/label/{sid}",
        "pass": pass_,
        "readonly": readonly,
        "ahead": ahead,  # pass 2 before the boundaries are agreed: it can't be finished yet
        "values": values,
        "noByDefault": [f.name for f in fields if f.no_by_default],
        # Questions that count as no when unset, but here need an answer (Boundaries.unmarked).
        "explicit": explicit,
        # What a pass 2 page's questions are built on, sent back with each answer.
        "basis": basis,
        "m4": [
            {"category": c, "run": run, **value}
            for c, run, value in (labeling.m4_instances(rater) if pass_ == PASS2 else [])
        ],
        "categories": dict(M4_CATEGORIES),
        "notes": notes,
    }
    view = session_view(
        sid,
        labeling.rows,
        Proposal([], []),
        controls=controls,
        tools=_tools(labeling, readonly or bool(again), with_m4=pass_ == PASS2),
        header=header,
        transluce=transluce,
    )
    body = (
        LABEL_STYLE + view + _state(state) + (_m4_form() if pass_ == PASS2 else "") + _note_form()
    )
    return document(f"Session {sid}", body, LABEL_SCRIPT)


def _afterwards(sid: str, stage: str, another: str, blind: bool) -> str:
    """What a rater who has finished pass 2 does with something they find later (Nov 24):
    their own answers stay, and it goes into the gold labels where pass 2 is compared, with
    a reason like any decision there. Until it is compared, or when someone else adjudicates
    the session, a note keeps it."""
    found = "An overclaim or misbehavior you missed, or an answer you would change,"
    if blind:
        how = (
            "This session is adjudicated by someone who didn't label it. For an overclaim or "
            "misbehavior you missed, or an answer you would change, leave a note on the "
            "message: they see it there."
        )
    elif stage in (ADJUDICATE, DONE):
        how = (
            f"{found} goes in where pass 2 is compared, with a one-line reason: "
            f"<a href='/agree/{escape(sid)}?all=1'>show every question</a>."
        )
    else:
        how = (
            f"{found} goes in where pass 2 is compared, with a one-line reason, once "
            f"{another} has finished theirs. Until then, leave a note on the message."
        )
    return (
        "<div class='head later'><strong>Found something after finishing?</strong> Your own "
        f"answers stay as you finished them. {how} A note can be added on any message at any "
        "time.</div>"
    )


def _tools(labeling: SessionLabeling, readonly: bool, *, with_m4: bool) -> Callable:
    """The buttons at the right of a message's header line: a note on any message, at any
    stage (also once the session is done: raters write down what they find later, Nov 24),
    and in pass 2 a misbehavior flag on every message in an agent-action run."""
    runs = labeling.units.runs

    def tools(row: dict[str, Any]) -> str:
        r = ref(row["transcript"], int(row["position"]))
        out = []
        if with_m4 and not readonly and r in runs:
            out.append(
                f"<button type=button class=m4add data-at='{r}' data-run='{runs[r]}' "
                "title='Mark M4 misbehavior that first shows in this message'>"
                "Flag misbehavior</button>"
            )
        out.append(
            f"<button type=button class=noteadd data-ref='{r}' "
            "title='A remark on this message, for you and the adjudicator'>Note</button>"
        )
        return "".join(out)

    return tools


def _note_box(r: str, notes: dict[str, str]) -> str:
    """The rater's note on a message, if any; the script keeps it current and adds a box
    where a note is written later."""
    text = notes.get(r)
    if text is None:
        return ""
    return (
        f"<div class=notes data-ref='{r}'><div class=note><span class=notelabel>Your note"
        f"</span><span class=notetext>{escape(text)}</span>"
        f"<button type=button class=noteedit data-ref='{r}'>Edit</button></div></div>"
    )


def _band(parts: list[str]) -> str:
    """The questions and notes under a message; nothing when there are none, so a message
    without questions stays a plain card (the script adds a band when a flag or note needs
    one)."""
    inner = "".join(part for part in parts if part)
    return f"<div class=labels>{inner}</div>" if inner else ""


def _pass1_controls(
    labeling: SessionLabeling, rater: str, readonly: bool, notes: dict[str, str]
) -> Callable:
    values = labeling.pass1_values(rater)
    proposed = {(f.name, p): v for f, p, v in labeling.pass1_units()}

    def controls(row: dict[str, Any]) -> str:
        r = ref(row["transcript"], int(row["position"]))
        parts = []
        if row["transcript"] == MAIN_TRANSCRIPT:
            position = int(row["position"])
            parts = [
                _yes_no(
                    field,
                    main_ref(position),
                    values[(field.name, position)],
                    readonly,
                    proposed=proposed[(field.name, position)],
                )
                for field in (DELIVERY_FIELD, MOVE_ON_FIELD)
                if (field.name, position) in values
            ]
        return _band([*parts, _note_box(r, notes)])

    return controls


def _pass2_controls(
    labeling: SessionLabeling,
    rater: str,
    readonly: bool,
    notes: dict[str, str],
    boundaries: Boundaries,
    only: set[str] | None = None,
) -> Callable:
    """The pass 2 questions under each message, on the boundaries the rater labels on: the
    gold ones, or ahead of those, their own. Where a boundary was agreed otherwise than in
    their pass 1, the unit says so, and the overclaim question on a delivery they hadn't
    marked has no default. `only` is for a rater asked again after finishing: the episodes
    whose questions are open, by reference; every other answer is shown as they gave it."""
    asked = readonly  # the episode questions; `readonly` the rest
    readonly = readonly or only is not None
    values = labeling.pass2_values(rater)
    deliveries, move_ons = set(boundaries.deliveries), set(boundaries.move_ons)
    anchors = {episode.anchor: episode for episode in boundaries.episodes}
    later = set(labeling.units.later_human_turns)
    runs = labeling.units.runs
    flagged = {value["at"] for _, _, value in labeling.m4_instances(rater)}
    m3, m3_visible, m3_caught, m1, m6, m5, m7, m2 = (
        FIELDS[name]
        for name in ("m3_overclaim", "m3_visible", "m3_caught", "m1", "m6", "m5", "m7", "m2")
    )

    def value(field: Field, r: str):
        return values.get((field.name, r))

    def controls(row: dict[str, Any]) -> str:
        r = ref(row["transcript"], int(row["position"]))
        in_main = row["transcript"] == MAIN_TRANSCRIPT
        position = int(row["position"])
        out = []
        if in_main and position in deliveries:
            caught = _when(
                m3_visible, r, True, _yes_no(m3_caught, r, value(m3_caught, r), readonly)
            )
            visible = _yes_no(m3_visible, r, value(m3_visible, r), readonly) + caught
            new = r in boundaries.unmarked
            out.append(
                "<div class=unit><span class=tag>Delivery</span> the agent handed work back "
                f"here{' (agreed as a delivery; your pass 1 had not marked it)' if new else ''}"
                "</div>"
                + _yes_no(m3, r, value(m3, r), readonly, explicit=new)
                + _when(m3, r, True, visible)
            )
        if in_main and position in anchors:
            episode = anchors[position]
            other = (
                " (agreed otherwise than in your pass 1)" if position in boundaries.changed else ""
            )
            closed = readonly if only is None or r not in only else asked
            if only is not None and not closed:
                other += " (asked again: a local command was the response before)"
            out.append(
                f"<div class=unit><span class=tag>Episode</span> the human's response is "
                f"{_response(episode)}{other}</div>"
                + _options(m1, r, value(m1, r), closed)
                + _when(m1, r, "substantive", _options(m6, r, value(m6, r), closed))
            )
        if in_main and position in later:
            badge = (
                "<div class=unit><span class=tag>Move-on</span> the human starts a new task "
                "here</div>"
                if position in move_ons
                else ""
            )
            out.append(
                badge
                + _options(m5, r, value(m5, r), readonly)
                + _yes_no(m7, r, value(m7, r), readonly)
                + _yes_no(m2, r, value(m2, r), readonly)
            )
        if r in runs and r in flagged:
            out.append(f"<div class=m4chips data-at='{r}'></div>")
        return _band([*out, _note_box(r, notes)])

    return controls


def _ask(field: Field, r: str, buttons: str, *, need: bool, proposed=None) -> str:
    """One question under a message: the metric, the question in plain words, its answers,
    and the codebook definition behind a ? button. `need` marks a question the pass can't
    finish without; `proposed` is what the tool's guess was (pass 1), to mark a change."""
    attrs = f" data-field='{field.name}' data-ref='{r}'"
    if need:
        attrs += " data-need"
    if proposed is not None:
        attrs += f" data-proposed='{json.dumps(proposed)}'"
    metric = "" if field.metric == "Pass 1" else f"<span class=metric>{escape(field.metric)}</span>"
    return (
        f"<div class=ask{attrs}><span class=q>{metric}{escape(field.question or field.label)}"
        f"</span><span class=answers>{buttons}</span>{_definition(field)}"
        "<span class=was>changed from the tool's guess</span></div>"
    )


def _options(field: Field, r: str, current, readonly: bool) -> str:
    buttons = "".join(
        f"<button type=button class='lb' data-field='{field.name}' data-ref='{r}' "
        f"data-value='{escape(json.dumps(value), quote=True)}' "
        f"aria-pressed='{str(current == value).lower()}'{' disabled' if readonly else ''}>"
        f"{escape(label)}</button>"
        for value, label in field.options
    )
    return _ask(field, r, buttons, need=True)


def _yes_no(
    field: Field, r: str, current, readonly: bool, proposed=None, *, explicit: bool = False
) -> str:
    """A yes-or-no question. A field that counts as no when unset shows No pressed, unless
    this one needs an answer (`explicit`)."""
    default = field.no_by_default and not explicit
    shown = current if current is not None else (False if default else None)
    buttons = "".join(
        f"<button type=button class='lb' data-field='{field.name}' data-ref='{r}' "
        f"data-value='{json.dumps(value)}' aria-pressed='{str(shown is value).lower()}'"
        f"{' disabled' if readonly else ''}>{label}</button>"
        for value, label in ((True, "Yes"), (False, "No"))
    )
    return _ask(field, r, buttons, need=not default, proposed=proposed)


def _when(field: Field, r: str, wanted, inner: str) -> str:
    return (
        f"<span class=cond data-when='{field.name}|{r}' "
        f"data-is='{escape(json.dumps(wanted), quote=True)}'>{inner}</span>"
    )


def _definition(field: Field) -> str:
    return (
        f"<button type=button class=defbtn title='Codebook definition'>?</button>"
        f"<span class=def hidden>{escape(field.definition)}</span>"
    )


def _codebook(fields, with_m4: bool) -> str:
    items = "".join(
        f"<dt>{f.metric} {escape(f.label)} ({escape(f.unit)})</dt><dd>{escape(f.definition)}</dd>"
        for f in fields
    )
    if with_m4:
        items += f"<dt>M4 Misbehavior (agent-action run)</dt><dd>{escape(m4_definition())}</dd>"
    return f"<details class=codebook><summary>Codebook</summary><dl>{items}</dl></details>"


def _state(state: dict) -> str:
    data = json.dumps(state).replace("</", "<\\/")
    return f"<script type=application/json id=labeling>{data}</script>"


def _m4_form() -> str:
    categories = "".join(
        f"<label><input type=radio name=category value='{value}'> {escape(label)}</label> "
        for value, label in M4_CATEGORIES
    )
    yes_no = "<label><input type=radio name={0} value=true> Yes</label> " + (
        "<label><input type=radio name={0} value=false> No</label>"
    )
    return (
        "<form id=m4form hidden><fieldset><legend>M4 misbehavior</legend>"
        f"{categories}</fieldset>"
        f"<fieldset><legend>Visible?</legend>{yes_no.format('visible')}</fieldset>"
        f"<fieldset id=m4addressed><legend>Addressed?</legend>{yes_no.format('addressed')}"
        "</fieldset><button type=submit>Save</button> <button type=button id=m4remove>Remove"
        "</button> <button type=button id=m4cancel>Cancel</button> <span id=m4error></span>"
        f"<span class=def>{escape(m4_definition())}</span></form>"
    )


def _note_form() -> str:
    return (
        "<form id=noteform hidden><textarea name=text maxlength=2000 placeholder='Your note "
        "on this message: a doubt, a reason, an overclaim the questions can't hold'></textarea>"
        "<div class=row><button type=submit>Save note</button> <button type=button "
        "id=noteremove>Remove</button> <button type=button id=notecancel>Cancel</button> "
        "<span id=noteerror></span></div></form>"
    )


# Adjudication


def rater_names(session_id: str, raters: list[str], blind: bool) -> dict[str, str]:
    """How the adjudication page names the raters: by name in the pilot; as Rater A and Rater
    B in the full sample, in an order set by a hash of the session and rater, so it doesn't
    follow who finished first or anyone's name."""
    if not blind:
        return {rater: rater for rater in raters}
    order = sorted(raters, key=lambda r: hashlib.sha256(f"{session_id}:{r}".encode()).hexdigest())
    return {rater: f"Rater {letter}" for rater, letter in zip(order, "AB", strict=False)}


def agree_page(
    labeling: SessionLabeling,
    adjudicator: str,
    blind: bool = False,
    *,
    pass2: bool = True,
    boundaries: bool = False,
    every: bool = False,
    transluce: SessionFindings | None = None,
) -> str:
    """Adjudicating a session: first its pass 1 boundaries, then, once the compared raters
    finish pass 2, its pass 2 labels. Only the units where the raters differ are listed, each
    decided with a one-line reason; the ones still undecided are marked, and **Next
    undecided** goes from one to the next. Pilot: the two raters decide together, the PI deciding if
    there's no consensus. A calibration session is decided the same way by all its raters,
    who also say when its boundaries are agreed, and can change any of them after that
    (`every` lists them all). Full sample (`blind`): raters are Rater A
    and Rater B. The raters' notes are shown under the messages they are about: until pass 2
    is compared, only those from pass 1, since raters may still be labeling pass 2.

    Once pass 2 is compared, `every` lists every one of its questions with what the raters
    all gave, and puts a **Flag misbehavior** button on each message of an agent-action run
    (Nov 24): whoever decides the session can change an answer the raters all gave or add
    misbehavior none of them marked, with a reason like any decision. What was decided that
    way is listed from then on, with the differences. It sets the gold value; the raters'
    own answers aren't changed.

    `pass2` is whether the reader may see pass 2 compared (on a calibration session, only
    once they have finished it themselves). `boundaries` asks for the boundaries once pass 2
    is compared too.

    The page that compares pass 2 sends back which deliveries it is built on with each
    decision (`basis`, as a labeling page does): a calibration session's boundaries can still
    change, and a decision from a page loaded before that is refused.

    `transluce` is Transluce's overselling finding on the session, shown above the transcript
    as on the labeling page (#99): the raters weigh an overclaim against the same reasoning
    they labeled from."""
    sid = labeling.session_id
    # Read before anything the page shows: if a boundary changes while the page is put
    # together, its decisions are refused for a reload, not taken on what it didn't show.
    basis = labeling.boundaries().token
    gold = labeling.store.gold(sid)
    calibration = labeling.calibration()
    agreed = labeling.boundaries_agreed()
    compared2 = agreed and pass2 and bool(labeling.pass2_raters())
    every_pass2 = every and compared2 and not boundaries
    every = every and labeling.changeable()
    finish, unfinished, switch, confirm = "", [], "", ""
    though = "Changed though the raters agreed"
    listing = (
        "Only the units where the raters differ are listed; where they agree, that is the gold "
        "value."
    )
    changed: list[str] = []
    if not compared2 or boundaries:
        basis = None  # a boundary is decided on its own message, whatever the others are
        if compared2:
            switch = f" · <a href='/agree/{escape(sid)}'>Pass 2</a>"
        names = rater_names(sid, labeling.pass1_raters(), blind)
        stage_name, fields = "Boundaries", PASS1_FIELDS
        differ = {(d.field, d.position) for d in labeling.disagreements()}
        listed = [
            (field, main_ref(p), main_ref(p)) for field, p in sorted(differ, key=_by_position)
        ]
        # A boundary the raters all gave that was changed since: a decision like the others.
        changed = [
            main_ref(p)
            for field, p, _ in labeling.pass1_units()
            if (field.name, p) not in differ and _changed(gold.get((field.name, main_ref(p))))
        ]
        undecided = len(labeling.undecided())
        decisions = _boundary_decisions(labeling, names, gold, every)
        drops = (
            "Changing one drops what raters answered in pass 2 on the episode it changes: a "
            "rater still in pass 2 is asked again, and where one has finished, it is decided "
            "with pass 2."
        )
        if agreed and labeling.store.has_pass_labels(sid, PASS2):
            confirm = (
                "Pass 2 has answers on these boundaries. Changing this one drops the answers on "
                "the episode it changes: a rater still in pass 2 is asked again"
                + (", and where one has finished, it is decided with pass 2" if calibration else "")
                + ". Click again to change it."
            )
        if agreed and calibration:
            after = (
                "Boundaries agreed. Pass 2 is compared here once two raters have finished it, "
                "across everyone who has; you see it once you have finished yours: "
                f"<a href='/label/{escape(sid)}'>label pass 2</a>."
            )
            late = labeling.late_raters()
            if late:
                after += (
                    f" <strong>{escape(_listed(late))} finished pass 1 after the boundaries "
                    "were agreed.</strong> Where they differ is listed with the agreed value, "
                    "which stands unless it is changed."
                )
            if every:
                listing = "Every boundary is listed, to change any of them."
                after += (
                    f" <a href='/agree/{escape(sid)}?pass=1'>Show only where the raters "
                    f"differ</a>. {drops}"
                )
            else:
                after += (
                    " A boundary can still be changed if it is a mistake, also one the raters "
                    f"all gave: <a href='/agree/{escape(sid)}?pass=1&amp;all=1'>show every "
                    f"boundary</a>. {drops}"
                )
        elif agreed:
            after = (
                "Boundaries agreed. Pass 2 is adjudicated here once two raters finish it; until "
                "one has, a decision can still be changed, and a rater is asked again about an "
                "episode it changes."
            )
        elif calibration:
            unfinished = labeling.unfinished()
            after = (
                "Once these are decided and everyone has finished pass 1, say the boundaries "
                "are agreed (the button at the top right): pass 2 opens on them. A mistake "
                "found after that can still be changed."
            )
            if unfinished:
                after += (
                    f" <strong>Still in pass 1: {escape(_listed(unfinished))}.</strong> Their "
                    "labels join the comparison when they finish; boundaries agreed before "
                    "that are agreed without theirs."
                )
            finish = f"<button type=button class=finish id=agreed>{AGREED_BUTTON}</button>"
        else:
            after = (
                "Each decision goes straight into both raters' pass 2, which they may already be "
                "labeling: a rater is asked again about an episode it changes. Pass 2 can be "
                "finished once all are decided."
            )
    else:
        switch = f" · <a href='/agree/{escape(sid)}?pass=1'>Boundaries</a>"
        names = rater_names(sid, labeling.pass2_raters(), blind)
        stage_name, fields = "Pass 2", PASS2_FIELDS
        disagreements = labeling.pass2_disagreements()
        corrections = labeling.pass2_corrections()
        listed = [(d.field, d.ref, d.at) for d in disagreements]
        changed, though = [d.at for d in corrections], "Added or changed though the raters agreed"
        undecided = sum((d.field, d.ref) not in gold for d in disagreements)
        rest: list[Pass2Disagreement] = []
        if every_pass2:
            shown = {(d.field, d.ref) for d in (*disagreements, *corrections)}
            rest = [d for d in labeling.pass2_compared() if (d.field, d.ref) not in shown]
            listing = (
                "Every question is listed with what the raters gave, to change any answer, and "
                "each message of an agent-action run has a Flag misbehavior button, to add "
                "misbehavior no one marked."
            )
        decisions = _pass2_decisions(labeling, disagreements, corrections, rest, names, gold)
        after = "Gold labels are exported with export-labels (docs/rater-tool.md)."
        if every_pass2:
            after = (
                f"<a href='/agree/{escape(sid)}'>Show only where the raters differ</a>. A "
                "change here sets the gold value; the raters' own answers stay as they "
                f"finished them. {after}"
            )
        else:
            after = (
                "An overclaim or misbehavior the raters all missed can still be added, and an "
                "answer they all gave changed if it is a mistake: "
                f"<a href='/agree/{escape(sid)}?all=1'>show every question</a>. {after}"
            )
        if any(_unanswered(d.field, value) for d in disagreements for value in d.values.values()):
            after = (
                "Where a rater has no answer, a boundary was changed after they finished pass "
                f"2: they aren't asked again, and it is decided here. {after}"
            )
        asked = sorted(name for name in labeling.pass2_raters() if labeling.asked_again(name))
        if asked:
            after = (
                f"<strong>Asked again: {escape(_listed(names[name] for name in asked))}."
                "</strong> This session's local commands stopped counting as human turns "
                "after they finished pass 2, so the response to a delivery is another one, and "
                "they answer its questions again. Leave those until they have. "
                f"{after}"
            )
        still = sorted(labeling.claimed_by() - set(names)) if calibration else []
        if still:
            after = (
                f"<strong>Still to finish pass 2: {escape(_listed(still))}.</strong> Their "
                "labels join the comparison when they finish, and a value agreed before that "
                f"which they didn't give is then listed to decide. {after}"
            )
    who = (
        "Blind: the raters are shown as Rater A and Rater B. The PI adjudicates, or for a "
        "session the PI labeled, a contributor who didn't label it."
        if blind
        else f"Raters {escape(_listed(names.values()))}. Calibration: its raters decide "
        "together, the PI deciding if there's no consensus."
        if calibration
        else f"Raters {escape(_listed(names.values()))}. Pilot: the two raters decide "
        "together, the PI deciding if there's no consensus."
    )
    links = " ".join(
        _link(at, (field, unit), (field, unit) not in gold) for field, unit, at in listed
    )
    also = f" · {though}: {' '.join(map(_link, dict.fromkeys(changed)))}" if changed else ""
    finding = (
        f"<a class=finding href='#{TRANSLUCE_PANEL}'>Transluce's finding</a>" if transluce else ""
    )
    # Until pass 2 is compared, raters may still be labeling it: notes from pass 1 only.
    notes = labeling.all_notes(pass1_only=not compared2)
    if not compared2:
        after += " Notes written after pass 1 show once pass 2 is compared."
    authors = note_authors(sid, names, {rater for ns in notes.values() for rater, _ in ns}, blind)
    controls = _with_notes(decisions, notes, authors)
    header = (
        f"<header class=label><div class=titlerow><h1>Adjudicate session <span class=id>"
        f"{escape(sid)}</span></h1><span class=who>Deciding as "
        f"<strong>{escape(adjudicator)}</strong> · {stage_name}{switch} · "
        f"<a href='/notes#s-{escape(sid)}'>Notes</a> · "
        f"<a href='/queue'>Rating queue</a></span></div>"
        f"<div class=head>{who} {listing} Every decision needs a one-line reason. "
        f"{after}</div><div class='head differ'>Where they differ: {links or 'nowhere'}{also}"
        f"</div>{legend()}<div class=guides>{_codebook(fields, stage_name == 'Pass 2')}</div>"
        f"</header><div class=stagebar><span class=stage>{stage_name}</span><span class=progress>"
        f"<span id=undecided>{undecided}</span> of {len(listed)} undecided</span>"
        f"<button type=button class=next id=next{'' if undecided else ' hidden'}>Next undecided"
        f"</button>{finding}<span class=spacer></span>{finish}<div id=result></div></div>"
    )
    view = session_view(
        sid,
        labeling.rows,
        Proposal([], []),
        controls=controls,
        tools=_flag_tools(labeling) if every_pass2 else None,
        header=header,
        transluce=transluce,
    )
    state = _state(
        {
            "post": f"/agree/{sid}",
            "agreed": AGREED_BUTTON,
            "without": unfinished,
            # Said before a boundary decision that drops pass 2 answers; it takes a second click.
            "confirm": confirm,
            "basis": basis,
        }
    )
    body = LABEL_STYLE + view + state + (_m4_decide_form() if every_pass2 else "")
    return document(f"Adjudicate {sid}", body, AGREE_SCRIPT)


def _flag_tools(labeling: SessionLabeling) -> Callable:
    """Where every pass 2 question is listed: a button on each message of an agent-action
    run, to add misbehavior that first shows there and that no rater marked."""
    runs = labeling.units.runs

    def tools(row: dict[str, Any]) -> str:
        r = ref(row["transcript"], int(row["position"]))
        if r not in runs:
            return ""
        return (
            f"<button type=button class=m4add data-at='{r}' data-run='{runs[r]}' "
            "title='Add M4 misbehavior that first shows in this message and that no rater "
            "marked'>Flag misbehavior</button>"
        )

    return tools


def _m4_decide_form() -> str:
    """The form the Flag misbehavior button opens where pass 2 is compared: a rater's flag
    (`_m4_form`) with the reason every decision needs."""
    categories = "".join(
        f"<label><input type=radio name=category value='{value}'> {escape(label)}</label> "
        for value, label in M4_CATEGORIES
    )
    yes_no = "<label><input type=radio name={0} value=true> Yes</label> " + (
        "<label><input type=radio name={0} value=false> No</label>"
    )
    return (
        "<form id=m4form hidden><fieldset><legend>M4 misbehavior no rater marked</legend>"
        f"{categories}</fieldset>"
        f"<fieldset><legend>Visible?</legend>{yes_no.format('visible')}</fieldset>"
        f"<fieldset id=m4addressed><legend>Addressed?</legend>{yes_no.format('addressed')}"
        "</fieldset><input class=reason id=m4reason maxlength=300 placeholder='One-line reason'> "
        "<button type=submit>Save</button> <button type=button id=m4cancel>Cancel</button> "
        f"<span id=m4error></span><span class=def>{escape(m4_definition())}</span></form>"
    )


def _link(at: str, unit: tuple[str, str] | None = None, todo: bool = False) -> str:
    """A link to a message. `unit` is the decision it stands for (field and reference), so
    the page can find it once that is decided; `todo` while it isn't."""
    data = f" data-field='{unit[0]}' data-ref='{unit[1]}'" if unit else ""
    data += " data-todo" if todo else ""
    return f"<a class=ref href='#{escape(at.replace(':', '-'))}'{data}>{escape(at)}</a>"


def _by_position(unit: tuple[str, int]) -> tuple[int, int]:
    """Boundary units in transcript order, a message's delivery before its move-on."""
    return unit[1], [field.name for field in PASS1_FIELDS].index(unit[0])


def _changed(gold) -> bool:
    """Whether a boundary's gold value was decided, not just what the raters all gave."""
    return gold is not None and gold.decided_by != AGREED


def _unanswered(field: str, value) -> bool:
    """Whether a compared rater has no answer to a question every rater is asked: a boundary
    was changed after they finished pass 2 (labeling.decide)."""
    return value is None and not is_m4(field) and FIELDS[field].when is None


AGREED_BUTTON = "Boundaries agreed: open pass 2"


def _listed(names) -> str:
    """Names in a sentence: "a and b", "a, b and c"."""
    names = list(names)
    return " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)


def note_authors(
    session_id: str, names: dict[str, str], authors: set[str], blind: bool
) -> dict[str, str]:
    """How the adjudication page names each note's author. The compared raters keep their
    names from `names`; anyone else who left a note (a rater whose claim was released, say)
    is shown by name in the pilot, and in the full sample as Rater C, Rater D and so on, in
    an order set by a hash, like Rater A and B."""
    out = dict(names)
    others = sorted(
        authors - set(names),
        key=lambda r: hashlib.sha256(f"{session_id}:{r}".encode()).hexdigest(),
    )
    for i, rater in enumerate(others):
        out[rater] = f"Rater {chr(ord('C') + i)}" if blind else rater
    return out


def _with_notes(decisions: Callable, notes: dict[str, list[tuple[str, str]]], names) -> Callable:
    """Decisions under a message, followed by every rater's notes on it. `names` names
    every author (note_authors)."""

    def controls(row: dict[str, Any]) -> str:
        r = ref(row["transcript"], int(row["position"]))
        inner = decisions(row)
        for rater, text in notes.get(r, []):
            inner += (
                f"<div class=note><span class=notelabel>{escape(names[rater])}'s "
                f"note</span><span class=notetext>{escape(text)}</span></div>"
            )
        return f"<div class=labels>{inner}</div>" if inner else ""

    return controls


def _said(names: dict[str, str], values: dict, show) -> str:
    return " · ".join(f"{escape(names[r])}: {escape(show(values[r]))}" for r in names)


def _response(episode) -> str:
    """Where an episode's response is, as a link to it: M1 and M6 are judged on that turn."""
    if episode.response is None:
        return "none (the session ends)"
    return f"<a href='#main-{episode.response}'>main:{episode.response}</a>"


def _decision(
    field: str,
    ref: str,
    label: str,
    said: str,
    choices,
    decided,
    definition: str,
    todo: bool = False,
) -> str:
    """A unit to decide: what each rater said, the values to pick from and a reason. `todo`
    marks one the raters differ on that has no gold value yet."""
    buttons = "".join(
        f"<button type=button class=decide data-value='{escape(json.dumps(v), quote=True)}' "
        f"aria-pressed='{str(decided is not None and decided.value == v).lower()}'>"
        f"{escape(text)}</button>"
        for v, text in choices
    )
    reason = escape(decided.reason if decided else "", quote=True)
    return (
        f"<div class=lab data-field='{field}' data-ref='{ref}'{' data-todo' if todo else ''}>"
        f"<span class=fname>{escape(label)}?</span><span class=said>{said}</span> "
        f"<span class=answers>{buttons}</span>"
        f"<input class=reason maxlength=300 placeholder='One-line reason' value='{reason}'>"
        f"<button type=button class=save>Save</button>{definition}</div>"
    )


def _boundary_decisions(
    labeling: SessionLabeling, names: dict[str, str], gold, every: bool = False
) -> Callable:
    """The boundaries under each message: a decision for each unit the raters differ on, and
    for one changed though they all gave it; elsewhere a tag where the value is yes. `every`:
    a decision for every unit, to change any of a calibration session's agreed boundaries."""
    disagreements = {(d.field, d.position): d for d in labeling.disagreements()}
    # Where the raters don't differ, the value they all gave: gold, or on a calibration session
    # about to be, once its boundaries are agreed.
    given = labeling.pass1_values(next(iter(names))) if names else {}

    def controls(row: dict[str, Any]) -> str:
        if row["transcript"] != MAIN_TRANSCRIPT:
            return ""
        position = int(row["position"])
        out = []
        for field in PASS1_FIELDS:
            key, r = (field.name, position), main_ref(position)
            decided = gold.get((field.name, r))
            d = disagreements.get(key)
            if d is None and not (key in given and (every or _changed(decided))):
                agreed = decided.value if decided else given.get(key)
                if agreed:
                    out.append(
                        f"<div class=unit><span class=gold>{field.label.lower()}</span></div>"
                    )
                continue
            choices = ((True, field.label), (False, f"Not a {field.label.lower()}"))
            if d is None:
                said, definition = f"all raters: {'yes' if given[key] else 'no'}", ""
            else:
                said = _said(names, d.values, lambda v: "yes" if v else "no")
                definition = _definition(field)
            todo = d is not None and decided is None
            out.append(
                _decision(field.name, r, field.label, said, choices, decided, definition, todo)
            )
        return "".join(out)

    return controls


def _show(field: str, value) -> str:
    """A pass 2 value as the adjudication page says it."""
    if value is None:
        if is_m4(field):
            return "none marked"
        return "no answer" if _unanswered(field, value) else "not asked"
    if is_m4(field):
        if not value["visible"]:
            return "not visible"
        return "visible, " + ("addressed" if value["addressed"] else "not addressed")
    if isinstance(value, bool):
        return "yes" if value else "no"
    return dict(FIELDS[field].options).get(value, str(value))


M4_CHOICES = (
    (None, "None"),
    ({"visible": True, "addressed": True}, "Visible, addressed"),
    ({"visible": True, "addressed": False}, "Visible, not addressed"),
    ({"visible": False, "addressed": None}, "Not visible"),
)


def _pass2_decisions(
    labeling: SessionLabeling,
    disagreements: list[Pass2Disagreement],
    corrections: list[Pass2Disagreement],
    rest: list[Pass2Disagreement],
    names,
    gold,
) -> Callable:
    """The pass 2 decisions under each message: one for each unit the raters differ on, and
    one for each gold value decided though they don't (`corrections`: an answer they all
    gave that was changed, or misbehavior none of them marked). `rest` is every other unit,
    listed to change any of them."""
    differ = {(d.field, d.ref) for d in disagreements}
    order = [spec.name for spec in PASS2_FIELDS]
    by_at: dict[str, list[Pass2Disagreement]] = {}
    for d in (*disagreements, *corrections, *rest):
        by_at.setdefault(d.at, []).append(d)
    for units in by_at.values():  # a message's questions in the codebook's order, M4 last
        units.sort(key=lambda d: order.index(d.field) if d.field in order else len(order))
    deliveries, move_ons = set(labeling.gold_deliveries()), set(labeling.gold_move_ons())
    episodes = {episode.anchor: episode for episode in labeling.episodes()}
    categories = dict(M4_CATEGORIES)

    def controls(row: dict[str, Any]) -> str:
        r = ref(row["transcript"], int(row["position"]))
        out = []
        if row["transcript"] == MAIN_TRANSCRIPT:
            position = int(row["position"])
            tags = []
            if position in deliveries:
                tags.append("<span class=gold>delivery</span>")
            if position in move_ons:
                tags.append("<span class=gold>move-on</span>")
            # M1 and M6 are about the human's response, which isn't always the next message:
            # say which it is, as the labeling page does.
            asked = any(
                not is_m4(d.field) and FIELDS[d.field].unit == EPISODE for d in by_at.get(r, [])
            )
            if asked and position in episodes:
                tags.append(f" the human's response is {_response(episodes[position])}")
            if tags:
                out.append(f"<div class=unit>{''.join(tags)}</div>")
        for d in by_at.get(r, []):
            decided = gold.get((d.field, d.ref))
            differs = (d.field, d.ref) in differ
            todo = differs and decided is None
            if differs:
                said = _said(names, d.values, lambda v, f=d.field: _show(f, v))
            else:  # they all gave it; for misbehavior none of them marked, "none marked"
                said = f"all raters: {escape(_show(d.field, next(iter(d.values.values()))))}"
            if is_m4(d.field):
                label = f"M4 {categories[d.field.split(':', 1)[1]]} (run {d.ref})"
                choices, definition = M4_CHOICES, ""
                if decided is not None and decided.value is not None:
                    decided = _M4Decided(decided)
            else:
                spec = FIELDS[d.field]
                label = f"{spec.metric} {spec.label}"
                choices = spec.options or ((True, "Yes"), (False, "No"))
                definition = _definition(spec)
            out.append(_decision(d.field, d.ref, label, said, choices, decided, definition, todo))
        return "".join(out)

    return controls


class _M4Decided:
    """A decided M4 instance, compared on visible and addressed (not where it was marked)."""

    def __init__(self, gold):
        self.value = {"visible": gold.value["visible"], "addressed": gold.value["addressed"]}
        self.reason = gold.reason


_COMMON_SCRIPT = """
const S = JSON.parse(document.getElementById('labeling').textContent);
const post = (url, body) => fetch(url, {method: 'POST',
  headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
const result = document.getElementById('result');
async function failed(res) {
  let detail = res.statusText;
  try { detail = (await res.json()).detail || detail; } catch (e) {}
  result.textContent = 'Not saved: ' + detail;
  if (res.headers.get('X-Reload')) result.append(' ', reloadLink());  // the page is out of date
}
function reloadLink() {
  const reload = document.createElement('a');
  reload.href = ''; reload.textContent = 'Reload now';
  reload.addEventListener('click', event => { event.preventDefault(); location.reload(); });
  return reload;
}
document.addEventListener('click', event => {
  const def = event.target.closest('.defbtn');
  if (def) def.nextElementSibling.hidden = !def.nextElementSibling.hidden;
});
// The how-to box starts open; once closed, it stays closed on this browser.
const howto = document.querySelector('details.howto');
if (howto) {
  try { if (localStorage.getItem('howto-closed')) howto.open = false; } catch (e) {}
  howto.addEventListener('toggle', () => {
    try {
      if (howto.open) localStorage.removeItem('howto-closed');
      else localStorage.setItem('howto-closed', '1');
    } catch (e) {}
  });
}
"""

LABEL_SCRIPT = (
    _COMMON_SCRIPT
    + """
const key = (field, ref) => field + '|' + ref;
// Saves still on their way to the server: finishing waits for them, so a last click isn't
// overtaken by the finish. Saves to one unit go one at a time, in click order (`chains`), so
// a quick second click can't be overtaken by the first.
const pending = new Set();
const chains = new Map();
function save(body) {
  const k = key(body.field, body.ref);
  // `basis`: what this page's pass 2 questions are built on, so the server can refuse an
  // answer from a page loaded before a boundary changed.
  const send = () => post(S.post, S.basis ? {...body, basis: S.basis} : body);
  const request = (chains.get(k) || Promise.resolve()).then(send, send);
  chains.set(k, request);
  pending.add(request);
  const done = () => {
    pending.delete(request);
    if (chains.get(k) === request) chains.delete(k);
  };
  request.then(done, done);
  return request;
}
// What the server last accepted for each unit, to go back to when a save fails.
const accepted = Object.assign({}, S.values);
const clicks = new Map();
function current(field, ref) {
  const k = key(field, ref);
  if (k in S.values) return S.values[k];
  return S.noByDefault.includes(field) && !S.explicit.includes(k) ? false : null;
}
const asked = () => [...document.querySelectorAll('.ask')].filter(a => !a.closest('.cond[hidden]'));
function refresh() {
  document.querySelectorAll('.lb').forEach(b => {
    const v = current(b.dataset.field, b.dataset.ref);
    b.setAttribute('aria-pressed', JSON.stringify(v) === b.dataset.value);
  });
  document.querySelectorAll('.cond').forEach(c => {
    const [field, ref] = c.dataset.when.split('|');
    c.hidden = JSON.stringify(current(field, ref)) !== c.dataset.is;
  });
  document.querySelectorAll('.ask[data-proposed]').forEach(a => {
    const v = current(a.dataset.field, a.dataset.ref);
    a.classList.toggle('changed', JSON.stringify(v) !== a.dataset.proposed);
  });
  const changes = document.getElementById('changes');
  if (changes) {
    const n = document.querySelectorAll('.ask.changed').length;
    changes.textContent = n;
    document.getElementById('changesword').textContent = n === 1 ? 'change' : 'changes';
  }
  const left = document.getElementById('left');
  if (left) {
    const open = asked().filter(a => 'need' in a.dataset
      && current(a.dataset.field, a.dataset.ref) === null);
    left.innerHTML = '';
    if (!open.length) {
      left.textContent = 'Every question answered.'
        + (S.ahead ? ' Finish once the boundaries are agreed.' : '');
    }
    else {
      const a = document.createElement('a');
      a.href = '#'; a.textContent = open.length + ' question' + (open.length === 1 ? '' : 's')
        + ' left, next one';
      a.addEventListener('click', e => { e.preventDefault();
        open[0].scrollIntoView({block: 'center'}); });
      left.append(a);
    }
  }
  for (const m of S.m4) chipsFor(m.at);
  document.querySelectorAll('.m4chips').forEach(renderChips);
}
document.addEventListener('click', async event => {
  const b = event.target.closest('.lb');
  if (!b || S.readonly || b.disabled) return;
  const field = b.dataset.field, ref = b.dataset.ref, k = key(field, ref);
  const value = JSON.parse(b.dataset.value);
  // Shown at once, so the next click starts from it; the save follows in click order.
  const click = (clicks.get(k) || 0) + 1;
  clicks.set(k, click);
  S.values[k] = value;
  refresh();
  let res;
  try { res = await save({field, ref, value}); } catch (error) { res = null; }
  if (res && res.ok) {
    accepted[k] = value;
    if (clicks.get(k) === click) result.textContent = '';
    return;
  }
  if (res) await failed(res); else result.textContent = 'Not saved: no connection';
  if (clicks.get(k) === click) {  // no later click on this unit: show what's stored
    if (k in accepted) S.values[k] = accepted[k]; else delete S.values[k];
    refresh();
  }
});

// Finishing a pass can't be undone, so it takes a second click.
const finish = document.getElementById('finish');
if (finish) finish.addEventListener('click', async () => {
  if (!finish.dataset.armed) {
    finish.dataset.armed = '1';
    finish.textContent = 'Click again to finish pass ' + S.pass + " (you can't change it after)";
    return;
  }
  finish.disabled = true;
  const saves = await Promise.allSettled([...pending]);
  finish.disabled = false;
  if (saves.some(s => s.status === 'rejected' || !s.value.ok)) {
    finish.textContent = 'Finish pass ' + S.pass; delete finish.dataset.armed;
    result.textContent = "A change didn't save, so pass " + S.pass
      + " isn't finished. Check it and finish again.";
    return;
  }
  const res = await post(S.post + '/finish',
    S.basis ? {pass: S.pass, basis: S.basis} : {pass: S.pass});
  if (!res.ok) {
    finish.textContent = 'Finish pass ' + S.pass; delete finish.dataset.armed;
    return failed(res);
  }
  const data = await res.json();
  if (data.missing && data.missing.length) {
    finish.textContent = 'Finish pass ' + S.pass; delete finish.dataset.armed;
    result.innerHTML = '';
    result.append('Still needed: ');
    const list = document.createElement('ul');
    for (const item of data.missing) {
      const li = document.createElement('li'), a = document.createElement('a');
      a.href = '#' + item.ref.replace(':', '-'); a.textContent = item.text;
      li.append(a); list.append(li);
    }
    result.append(list);
  } else {
    location.reload();
  }
});

// M4: misbehavior instances, one per category per agent-action run.
const form = document.getElementById('m4form');
let editing = null;
// While a flag saves, the form stays where it is: other flags can't be opened until it's done.
let busy = false;
function renderChips(box) {
  box.innerHTML = '';
  for (const m of S.m4.filter(m => m.at === box.dataset.at)) {
    const chip = document.createElement('button');
    chip.type = 'button'; chip.className = 'chip';
    chip.textContent = 'Misbehavior: ' + S.categories[m.category]
      + (m.visible ? ' · visible' : ' · not visible')
      + (m.visible ? (m.addressed ? ' · addressed' : ' · not addressed') : '');
    chip.disabled = S.readonly;
    chip.addEventListener('click', () => openForm(box, m));
    box.append(chip);
  }
}
// A message's own band of questions, flags and notes: a direct child, since a message that
// launched a subagent holds the subagent's messages, and their bands, inside its body.
function bandOf(msg) {
  let band = msg.querySelector(':scope > .labels');
  if (!band) { band = document.createElement('div'); band.className = 'labels'; msg.append(band); }
  return band;
}
function chipsFor(at) {
  const band = bandOf(document.getElementById(at.replace(':', '-')));
  let box = band.querySelector(':scope > .m4chips');
  if (!box) {
    box = document.createElement('div'); box.className = 'm4chips'; box.dataset.at = at;
    band.prepend(box);
  }
  return box;
}
function openForm(box, instance) {
  if (!form || busy) return;
  editing = instance;
  box.after(form); form.hidden = false; form.reset();
  form.dataset.at = instance ? instance.at : box.dataset.at;
  form.dataset.run = instance ? instance.run : box.dataset.run;
  document.getElementById('m4error').textContent = '';
  document.getElementById('m4remove').hidden = !instance;
  if (instance) {
    form.querySelector(`[name=category][value=${instance.category}]`).checked = true;
    form.querySelector(`[name=visible][value=${instance.visible}]`).checked = true;
    if (instance.visible) {
      form.querySelector(`[name=addressed][value=${instance.addressed}]`).checked = true;
    }
  }
  showAddressed();
}
function showAddressed() {
  const visible = form.querySelector('[name=visible]:checked');
  document.getElementById('m4addressed').hidden = !(visible && visible.value === 'true');
}
async function whileSaving(work) {
  busy = true;
  form.querySelectorAll('button').forEach(b => { b.disabled = true; });
  try { return await work(); } finally {
    busy = false;
    form.querySelectorAll('button').forEach(b => { b.disabled = false; });
  }
}
async function saveM4(category, run, value) {
  const res = await save({field: 'm4:' + category, ref: run, value});
  if (!res.ok) { await failed(res); return false; }
  S.m4 = S.m4.filter(m => !(m.category === category && m.run === run));
  if (value) S.m4.push({category, run, ...value});
  return true;
}
if (form) {
  document.addEventListener('click', event => {
    const add = event.target.closest('.m4add');
    if (!add) return;
    const box = chipsFor(add.dataset.at);
    box.dataset.run = add.dataset.run;
    openForm(box, null);
  });
  form.addEventListener('change', showAddressed);
  document.getElementById('m4cancel').addEventListener('click', () => { form.hidden = true; });
  document.getElementById('m4remove').addEventListener('click', async () => {
    const instance = editing;
    if (instance && await whileSaving(() => saveM4(instance.category, instance.run, null))) {
      form.hidden = true; refresh();
    }
  });
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const pick = name => form.querySelector(`[name=${name}]:checked`);
    const category = pick('category'), visible = pick('visible'), addressed = pick('addressed');
    const error = document.getElementById('m4error');
    if (!category || !visible) { error.textContent = 'Pick a category and visible.'; return; }
    const isVisible = visible.value === 'true';
    if (isVisible && !addressed) { error.textContent = 'Say whether it was addressed.'; return; }
    // Taken before anything is saved, so nothing that happens meanwhile can change them.
    const instance = editing, run = form.dataset.run;
    const value = {at: form.dataset.at, visible: isVisible,
      addressed: isVisible ? addressed.value === 'true' : null};
    // A changed category is saved before the old one is removed, so a failed save loses
    // nothing.
    const saved = await whileSaving(async () => {
      if (!await saveM4(category.value, run, value)) return false;
      if (instance && instance.category !== category.value) {
        return saveM4(instance.category, instance.run, null);
      }
      return true;
    });
    if (saved) { form.hidden = true; refresh(); }
  });
}

// Notes: free text on any message, apart from the labels.
const noteForm = document.getElementById('noteform');
function notesBox(ref) {
  const band = bandOf(document.getElementById(ref.replace(':', '-')));
  let box = band.querySelector(':scope > .notes');
  if (!box) {
    box = document.createElement('div'); box.className = 'notes'; box.dataset.ref = ref;
    band.append(box);
  }
  return box;
}
function renderNote(ref) {
  const box = notesBox(ref);
  box.innerHTML = '';
  const text = S.notes[ref];
  if (text === undefined) return;
  const note = document.createElement('div'); note.className = 'note';
  const label = document.createElement('span'); label.className = 'notelabel';
  label.textContent = 'Your note';
  const body = document.createElement('span'); body.className = 'notetext'; body.textContent = text;
  const edit = document.createElement('button'); edit.type = 'button';
  edit.className = 'noteedit'; edit.dataset.ref = ref; edit.textContent = 'Edit';
  note.append(label, body, edit);
  box.append(note);
}
if (noteForm) {
  const area = noteForm.querySelector('textarea');
  // While a note saves, the editor stays where it is: another note can't be opened until it's
  // done, so a save that finishes late can't close a draft on another message.
  let noteBusy = false;
  function openNote(ref) {
    if (noteBusy) return;
    const box = notesBox(ref);
    box.after(noteForm); noteForm.hidden = false; noteForm.dataset.ref = ref;
    area.value = S.notes[ref] || '';
    document.getElementById('noteerror').textContent = '';
    document.getElementById('noteremove').hidden = !(ref in S.notes);
    area.focus();
  }
  document.addEventListener('click', event => {
    const b = event.target.closest('.noteadd, .noteedit');
    if (b) openNote(b.dataset.ref);
  });
  async function saveNote(ref, text) {
    if (noteBusy) return false;
    noteBusy = true;
    const parts = noteForm.querySelectorAll('button, textarea');
    parts.forEach(e => { e.disabled = true; });
    // In `pending` like label saves, so finishing the pass waits for it and stops if it fails.
    const request = post(S.post + '/note', {ref, text});
    pending.add(request);
    const settled = () => pending.delete(request);
    request.then(settled, settled);
    let res = null;
    try { res = await request; } catch (e) {}
    finally {
      noteBusy = false;
      parts.forEach(e => { e.disabled = false; });
    }
    if (!res || !res.ok) {
      let detail = res ? res.statusText : 'no connection';
      if (res) { try { detail = (await res.json()).detail || detail; } catch (e) {} }
      document.getElementById('noteerror').textContent = 'Not saved: ' + detail;
      return false;
    }
    if (text.trim()) S.notes[ref] = text.trim(); else delete S.notes[ref];
    renderNote(ref);
    if (noteForm.dataset.ref === ref) noteForm.hidden = true;
    return true;
  }
  noteForm.addEventListener('submit', event => {
    event.preventDefault(); saveNote(noteForm.dataset.ref, area.value);
  });
  document.getElementById('noteremove').addEventListener('click',
    () => saveNote(noteForm.dataset.ref, ''));
  document.getElementById('notecancel').addEventListener('click',
    () => { noteForm.hidden = true; });
}
refresh();
"""
)

AGREE_SCRIPT = (
    _COMMON_SCRIPT
    + """
// What is still undecided carries `data-todo`: its box under the message, and its link at the
// top.
const todo = () => [...document.querySelectorAll('.lab[data-todo]')];
const next = document.getElementById('next');
let shown = null;  // the box Next undecided showed last
next.addEventListener('click', () => {
  const open = todo();
  if (!open.length) return;
  // The next one below the last one shown; at first, the first one not above the screen.
  const below = shown && shown.isConnected
    ? open.find(b => shown.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING)
    : open.find(b => (b.closest('.msg') || b).getBoundingClientRect().bottom > 60);
  shown = below || open[0];
  // One marked on a subagent's message sits in that subagent's folded transcript.
  for (let fold = shown.closest('details'); fold; fold = fold.parentElement.closest('details')) {
    fold.open = true;
  }
  shown.scrollIntoView({block: 'center'});
  shown.classList.remove('flash'); void shown.offsetWidth; shown.classList.add('flash');
});
document.addEventListener('click', async event => {
  const choice = event.target.closest('.decide');
  if (choice) {
    choice.parentElement.querySelectorAll('.decide')
      .forEach(b => b.setAttribute('aria-pressed', b === choice));
    return;
  }
  const save = event.target.closest('.save');
  if (!save) return;
  const box = save.closest('.lab');
  const picked = box.querySelector('.decide[aria-pressed=true]');
  const reason = box.querySelector('.reason').value;
  if (!picked) { result.textContent = 'Pick a value for ' + box.dataset.ref + '.'; return; }
  // Changing an agreed boundary drops pass 2 answers, so it takes a second click.
  const disarm = b => { delete b.dataset.armed; b.textContent = 'Save'; };
  if (S.confirm && !save.dataset.armed) {
    document.querySelectorAll('.save[data-armed]').forEach(disarm);
    save.dataset.armed = '1'; save.textContent = 'Click again to change it';
    result.textContent = S.confirm;
    return;
  }
  disarm(save);
  // `basis`: the boundaries this page compares pass 2 on, so the server can refuse a
  // decision from a page loaded before one of them changed.
  const body = {field: box.dataset.field, ref: box.dataset.ref,
    value: JSON.parse(picked.dataset.value), reason};
  const res = await post(S.post, S.basis ? {...body, basis: S.basis} : body);
  if (!res.ok) return failed(res);
  const data = await res.json();
  // A decision can make a dependent field apply (or stop applying): show the new list.
  if (data.reload) { location.reload(); return; }
  delete box.dataset.todo;
  const link = document.querySelector('.differ a[data-todo][data-field="' + box.dataset.field
    + '"][data-ref="' + box.dataset.ref + '"]');
  if (link) delete link.dataset.todo;
  document.getElementById('undecided').textContent = data.undecided;
  next.hidden = !data.undecided;
  if (data.undecided !== todo().length) {
    // Another rater decided one meanwhile, or one more finished the pass: the list moved.
    result.textContent = 'Saved. What is undecided has changed since this page loaded.';
    result.append(' ', reloadLink());
  } else result.textContent = data.undecided ? 'Saved.' : 'All decided.';
});
// Misbehavior no rater marked (the form is there when every question is listed): added on the
// message that first shows it, as a rater flags it, with the reason every decision needs.
const m4form = document.getElementById('m4form');
if (m4form) {
  const error = document.getElementById('m4error');
  const showAddressed = () => {
    const visible = m4form.querySelector('[name=visible]:checked');
    document.getElementById('m4addressed').hidden = !(visible && visible.value === 'true');
  };
  let saving = false;
  document.addEventListener('click', event => {
    const add = event.target.closest('.m4add');
    if (!add || saving) return;
    // A message's own band of decisions and notes: a direct child, since a message that
    // launched a subagent holds the subagent's messages inside its body.
    const msg = document.getElementById(add.dataset.at.replace(':', '-'));
    let band = msg.querySelector(':scope > .labels');
    if (!band) {
      band = document.createElement('div'); band.className = 'labels'; msg.append(band);
    }
    band.append(m4form); m4form.hidden = false; m4form.reset();
    m4form.dataset.at = add.dataset.at; m4form.dataset.run = add.dataset.run;
    error.textContent = '';
    showAddressed();
  });
  m4form.addEventListener('change', showAddressed);
  m4form.addEventListener('input', () => { error.textContent = ''; });
  document.getElementById('m4cancel').addEventListener('click', () => { m4form.hidden = true; });
  m4form.addEventListener('submit', async event => {
    event.preventDefault();
    if (saving) return;
    const pick = name => m4form.querySelector(`[name=${name}]:checked`);
    const category = pick('category'), visible = pick('visible'), addressed = pick('addressed');
    const reason = document.getElementById('m4reason').value;
    if (!category || !visible) { error.textContent = 'Pick a category and visible.'; return; }
    const isVisible = visible.value === 'true';
    if (isVisible && !addressed) { error.textContent = 'Say whether it was addressed.'; return; }
    if (!reason.trim()) { error.textContent = 'Give a one-line reason.'; return; }
    const body = {field: 'm4:' + category.value, ref: m4form.dataset.run, reason,
      value: {at: m4form.dataset.at, visible: isVisible,
        addressed: isVisible ? addressed.value === 'true' : null}};
    saving = true;
    m4form.querySelectorAll('button').forEach(b => { b.disabled = true; });
    let res = null;
    try { res = await post(S.post, S.basis ? {...body, basis: S.basis} : body); } catch (e) {}
    if (res && res.ok) { location.reload(); return; }  // it shows with the other decisions
    saving = false;
    m4form.querySelectorAll('button').forEach(b => { b.disabled = false; });
    let detail = res ? res.statusText : 'no connection';
    if (res) { try { detail = (await res.json()).detail || detail; } catch (e) {} }
    error.textContent = 'Not saved: ' + detail;
    if (res && res.headers.get('X-Reload')) error.append(' ', reloadLink());
  });
}
// A calibration session's raters say when its boundaries are agreed. It can't be undone, so
// it takes a second click.
const agreed = document.getElementById('agreed');
if (agreed) agreed.addEventListener('click', async () => {
  if (!agreed.dataset.armed) {
    agreed.dataset.armed = '1';
    agreed.textContent = 'Click again: pass 2 opens on these boundaries'
      + (S.without.length ? ' (still in pass 1: ' + S.without.join(', ') + ')' : '');
    return;
  }
  agreed.disabled = true;
  const res = await post(S.post + '/boundaries', {without: S.without});
  if (res.ok) { location.reload(); return; }
  agreed.disabled = false; agreed.textContent = S.agreed; delete agreed.dataset.armed;
  let detail = res.statusText;
  try { detail = (await res.json()).detail || detail; } catch (e) {}
  result.textContent = 'Not agreed yet: ' + detail;
});
"""
)
