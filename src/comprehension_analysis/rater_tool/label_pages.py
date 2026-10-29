"""The labeling pages: a rater's queue, the session in pass 1 or pass 2, and adjudication.
Every label is a click on the message it belongs to and saves at once, so no one types a
message reference. A rater sees only their own labels until adjudication, and full-sample
adjudication doesn't say which rater gave which label."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from html import escape
from typing import Any

from comprehension_analysis.claude_code import MAIN_TRANSCRIPT
from comprehension_analysis.rater_tool.codebook import (
    DELIVERY_FIELD,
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
    Pass2Disagreement,
    SessionLabeling,
)
from comprehension_analysis.rater_tool.pages import document, session_view
from comprehension_analysis.rater_tool.proposal import Proposal
from comprehension_analysis.rater_tool.units import main_ref, ref
from comprehension_analysis.transluce_findings import SessionFindings

LABEL_STYLE = """
<style>
.lab { margin: 4px 0; font-size: 12px; display: flex; flex-wrap: wrap; gap: 4px 6px;
  align-items: center; }
.lab .fname { color: #555; margin-left: 4px; }
.lb, .chip, .m4add, .decide { font: inherit; font-size: 12px; border: 1px solid #b7c3d6;
  background: #fff; border-radius: 10px; padding: 1px 8px; cursor: pointer; color: #1d1d1f; }
.lb[aria-pressed=true], .decide[aria-pressed=true] { background: #2f6fde; border-color: #2f6fde;
  color: #fff; }
.lb.changed { outline: 2px dashed #e08a00; outline-offset: 1px; }
.lb:disabled, .decide:disabled { cursor: default; }
.defbtn { font-size: 11px; border: 0; background: none; color: #1f4fae; cursor: pointer;
  padding: 0 2px; }
.def { display: block; flex-basis: 100%; color: #444; background: #fafafa; padding: 4px 6px;
  border-left: 2px solid #ddd; }
.def[hidden] { display: none; }
.gold { background: #1f4fae; color: #fff; border-radius: 8px; padding: 0 6px; font-size: 11px; }
.chip { background: #fde2e1; border-color: #e5a5a3; color: #9b1c1c; }
/* Misbehavior can be marked on any agent message: a quiet flag at the right of its header line,
   clearer when the pointer is on the message. */
.lab.m4 { float: right; margin: -21px 0 0 8px; }
.m4add { color: #9b1c1c; border-style: dashed; opacity: 0.3; }
.msg:hover > .lab.m4 .m4add, .m4add:focus { opacity: 1; }
#m4form { clear: both; border: 1px solid #e5a5a3; background: #fff8f8; padding: 6px 8px;
  margin: 4px 0; font-size: 12px; }
#m4form fieldset { border: 0; padding: 0; margin: 2px 0; }
#m4form legend { font-weight: 600; padding: 0; }
.bar { margin-top: 6px; font-size: 13px; }
.bar button.finish { font-size: 13px; }
#result { color: #9b1c1c; }
#result ul { margin: 4px 0; }
details.codebook { font-size: 12px; margin-top: 6px; }
details.codebook dt { font-weight: 600; margin-top: 4px; }
details.codebook dd { margin: 0 0 0 12px; color: #444; }
.lab input.reason { width: 360px; font-size: 12px; }
.lab .said { color: #444; }
</style>
"""

STAGE_TEXT = {
    IN_PASS1: "Pass 1",
    WAITING: "Pass 1 finished; waiting for the second rater to finish theirs",
    AGREE: "Both raters finished pass 1; the boundaries need agreeing",
    IN_PASS2: "Pass 2",
    WAITING2: "Pass 2 finished; waiting for the second rater to finish theirs",
    ADJUDICATE: "Both raters finished pass 2; it needs adjudicating",
    DONE: "Done",
    UNCLAIMED: "Not yours",
    RELEASED: "Released",
}


def queue_page(
    rater: str | None,
    mine: list[tuple[str, str, str]],
    calibration: list[tuple[str, str, str]],
    counts: dict[str, int],
    message: str = "",
) -> str:
    """`mine` and `calibration` are (session_id, stage, note) rows."""
    if rater is None:
        return document("Rating queue", _no_rater())
    rows = (
        "".join(
            f"<tr><td class=id>{escape(sid)}</td><td>{escape(STAGE_TEXT.get(stage, stage))}</td>"
            f"<td>{escape(note)}</td><td>{_open(sid, stage)}</td></tr>"
            for sid, stage, note in mine
        )
        or "<tr><td colspan=4>None yet.</td></tr>"
    )
    joint = (
        "".join(
            f"<tr><td class=id>{escape(sid)}</td><td>{escape(STAGE_TEXT.get(stage, stage))}</td>"
            f"<td>{escape(note)}</td><td>"
            f'<form method=post action="/calibration/{escape(sid)}"><button>Label together</button>'
            "</form></td></tr>"
            for sid, stage, note in calibration
        )
        or "<tr><td colspan=4>None in the queue file.</td></tr>"
    )
    body = (
        "<header><h1>Rating queue</h1><div class=head>Labeling as "
        f"<strong>{escape(rater)}</strong>. <a href='/'>Shortlist</a></div></header><main>"
        "<form method=post action='/queue/next'><button>Next session</button> "
        f"<span class=head>{escape(message)}</span></form>"
        f"<p class=head>{_sessions(counts['queued'])} in the queue, {counts['full']} with two "
        f"raters, {counts['unconverted']} not converted yet. You have a week for each pass: "
        "pass 1 from taking a session, pass 2 from when its boundaries are agreed. A claim "
        "whose pass isn't finished in time is released.</p>"
        "<h2>Your sessions</h2><table><thead><tr><th>Session</th><th>Stage</th><th></th><th></th>"
        f"</tr></thead><tbody>{rows}</tbody></table>"
        "<h2>Calibration sessions</h2><p class=head>All raters label these together, outside "
        "the queue; one person enters the labels. Their pass 1 is the gold boundaries.</p>"
        "<table><thead><tr><th>Session</th><th>Stage</th><th>Entered by</th><th></th></tr>"
        f"</thead><tbody>{joint}</tbody></table></main>"
    )
    return document("Rating queue", body)


def _sessions(count: int) -> str:
    return f"{count} session{'' if count == 1 else 's'}"


def _open(session_id: str, stage: str) -> str:
    if stage == RELEASED:
        return ""
    adjudicate = stage in (AGREE, ADJUDICATE)
    target = f"/{'agree' if adjudicate else 'label'}/{escape(session_id)}"
    return f"<a href='{target}'>open</a>"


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


# Labeling page


def label_page(
    labeling: SessionLabeling,
    rater: str,
    stage: str,
    transluce: SessionFindings | None = None,
) -> str:
    """The session as the rater labels it: pass 1 or pass 2, or read-only while waiting or
    once done. Only this rater's labels are shown. `transluce` is Transluce's overselling
    finding on the session, shown above it as on the session page (#99)."""
    sid = labeling.session_id
    if stage in (IN_PASS1, WAITING, AGREE):
        readonly = stage != IN_PASS1
        values = {
            f"{field}|{main_ref(position)}": value
            for (field, position), value in labeling.pass1_values(rater).items()
        }
        controls = _pass1_controls(labeling, rater, readonly)
        pass_, fields = PASS1, PASS1_FIELDS
        changes = labeling.changes_to_proposal(rater)
        if stage == IN_PASS1:
            note = (
                "Correct the proposal: proposed deliveries and move-ons start marked. Click to "
                "unmark one, or to mark a delivery the proposal missed. Each click saves. "
                f"<span id=changes>{changes}</span> changes to the proposal so far (outlined)."
            )
        elif stage == WAITING:
            note = (
                f"You finished pass 1 ({changes} changes to the proposal). Pass 2 opens once the "
                "second rater finishes theirs and the boundaries are agreed."
            )
        else:
            note = (
                "Both raters finished pass 1. Pass 2 opens once the boundaries are agreed: "
                f"<a href='/agree/{escape(sid)}'>agree boundaries</a>."
            )
    else:
        readonly = stage != IN_PASS2
        values = {
            f"{field}|{r}": value for (field, r), value in labeling.pass2_values(rater).items()
        }
        controls = _pass2_controls(labeling, rater, readonly)
        pass_, fields = PASS2, PASS2_FIELDS
        episodes = labeling.episodes()
        note = (
            f"On the gold episodes: {len(episodes)} episodes, "
            f"{len(labeling.gold_deliveries())} deliveries, "
            f"{len(labeling.units.later_human_turns)} human turns after the first. Flags you "
            "leave unset count as no when you finish. Mark misbehavior on the message that "
            "first shows it."
            if stage == IN_PASS2
            else "You finished pass 2. Once both raters have, it's adjudicated: "
            f"<a href='/agree/{escape(sid)}'>adjudicate</a>."
            if stage == ADJUDICATE
            else "You finished pass 2."
            + ("" if stage == DONE else " Waiting for the second rater to finish theirs.")
        )
    finish = (
        f"<button type=button class=finish id=finish>Finish pass {pass_}</button> "
        if not readonly
        else ""
    )
    header = (
        f"<header><h1>Session {escape(sid)}</h1><div class=head>Labeling as "
        f"<strong>{escape(rater)}</strong> · {escape(STAGE_TEXT[stage])} · "
        "<a href='/queue'>Rating queue</a></div>"
        f"<div class=bar>{note} {finish}<span id=result></span></div>"
        f"{_codebook(fields, pass_ == PASS2)}</header>"
    )
    state = {
        "post": f"/label/{sid}",
        "pass": pass_,
        "readonly": readonly,
        "values": values,
        "noByDefault": [f.name for f in fields if f.no_by_default],
        "m4": [
            {"category": c, "run": run, **value}
            for c, run, value in (labeling.m4_instances(rater) if pass_ == PASS2 else [])
        ],
        "categories": dict(M4_CATEGORIES),
    }
    view = session_view(
        sid,
        labeling.rows,
        Proposal([], []),
        controls=controls,
        header=header,
        transluce=transluce,
    )
    body = LABEL_STYLE + view + _state(state) + (_m4_form() if pass_ == PASS2 else "")
    return document(f"Session {sid}", body, LABEL_SCRIPT)


def _pass1_controls(labeling: SessionLabeling, rater: str, readonly: bool) -> Callable:
    values = labeling.pass1_values(rater)
    proposed = {(f.name, p): v for f, p, v in labeling.pass1_units()}

    def controls(row: dict[str, Any]) -> str:
        if row["transcript"] != MAIN_TRANSCRIPT:
            return ""
        position = int(row["position"])
        parts = [
            _toggle(
                field,
                main_ref(position),
                values[(field.name, position)],
                readonly,
                proposed=proposed[(field.name, position)],
            )
            + _definition(field)
            for field in (DELIVERY_FIELD, MOVE_ON_FIELD)
            if (field.name, position) in values
        ]
        return f"<div class=lab>{''.join(parts)}</div>" if parts else ""

    return controls


def _pass2_controls(labeling: SessionLabeling, rater: str, readonly: bool) -> Callable:
    values = labeling.pass2_values(rater)
    deliveries = set(labeling.gold_deliveries())
    move_ons = set(labeling.gold_move_ons())
    anchors = {episode.anchor: episode for episode in labeling.episodes()}
    later = set(labeling.units.later_human_turns)
    runs = labeling.units.runs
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
            out.append(
                "<div class=lab><span class=gold>delivery</span>"
                + _toggle(m3, r, value(m3, r) is True, readonly)
                + _definition(m3)
                + _when(m3, r, True, visible)
                + "</div>"
            )
        if in_main and position in anchors:
            episode = anchors[position]
            response = (
                f"<a href='#main-{episode.response}'>main:{episode.response}</a>"
                if episode.response is not None
                else "the session end"
            )
            out.append(
                f"<div class=lab><span class=gold>episode</span> response: {response}"
                + _options(m1, r, value(m1, r), readonly)
                + _when(m1, r, "substantive", _options(m6, r, value(m6, r), readonly))
                + "</div>"
            )
        if in_main and position in later:
            badge = "<span class=gold>move-on</span>" if position in move_ons else ""
            out.append(
                f"<div class=lab>{badge}"
                + _options(m5, r, value(m5, r), readonly)
                + _toggle(m7, r, value(m7, r) is True, readonly)
                + _definition(m7)
                + _toggle(m2, r, value(m2, r) is True, readonly)
                + _definition(m2)
                + "</div>"
            )
        if r in runs:
            add = (
                ""
                if readonly
                else f"<button type=button class=m4add data-at='{r}' data-run='{runs[r]}' "
                "title='Mark M4 misbehavior that first shows here'>Flag misbehavior</button>"
            )
            out.append(f"<div class='lab m4' data-at='{r}'><span class=chips></span>{add}</div>")
        return "".join(out)

    return controls


def _toggle(field: Field, r: str, pressed: bool, readonly: bool, proposed=None) -> str:
    extra = f" data-proposed='{json.dumps(proposed)}'" if proposed is not None else ""
    return (
        f"<button type=button class='lb' data-toggle data-field='{field.name}' data-ref='{r}'"
        f"{extra} aria-pressed='{str(pressed).lower()}'{' disabled' if readonly else ''}>"
        f"{escape(field.label)}</button>"
    )


def _options(field: Field, r: str, current, readonly: bool) -> str:
    buttons = "".join(
        f"<button type=button class='lb' data-field='{field.name}' data-ref='{r}' "
        f"data-value='{escape(json.dumps(value), quote=True)}' "
        f"aria-pressed='{str(current == value).lower()}'{' disabled' if readonly else ''}>"
        f"{escape(label)}</button>"
        for value, label in field.options
    )
    return f"<span class=fname>{field.metric} {escape(field.label)}:</span>{buttons}" + _definition(
        field
    )


def _yes_no(field: Field, r: str, current, readonly: bool) -> str:
    buttons = "".join(
        f"<button type=button class='lb' data-field='{field.name}' data-ref='{r}' "
        f"data-value='{json.dumps(value)}' aria-pressed='{str(current is value).lower()}'"
        f"{' disabled' if readonly else ''}>{label}</button>"
        for value, label in ((True, "Yes"), (False, "No"))
    )
    return f"<span class=fname>{escape(field.label)}?</span>{buttons}" + _definition(field)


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


# Adjudication


def rater_names(session_id: str, raters: list[str], blind: bool) -> dict[str, str]:
    """How the adjudication page names the raters: by name in the pilot; as Rater A and Rater
    B in the full sample, in an order set by a hash of the session and rater, so it doesn't
    follow who finished first or anyone's name."""
    if not blind:
        return {rater: rater for rater in raters}
    order = sorted(raters, key=lambda r: hashlib.sha256(f"{session_id}:{r}".encode()).hexdigest())
    return {rater: f"Rater {letter}" for rater, letter in zip(order, "AB", strict=False)}


def agree_page(labeling: SessionLabeling, adjudicator: str, blind: bool = False) -> str:
    """Adjudicating a session: first its pass 1 boundaries, then, once both raters finish pass
    2, its pass 2 labels. Only the units where the two raters differ are listed, each decided
    with a one-line reason. Pilot: the two raters decide together, the PI deciding if there's
    no consensus. Full sample (`blind`): raters are Rater A and Rater B."""
    sid = labeling.session_id
    gold = labeling.store.gold(sid)
    if not labeling.boundaries_agreed() or not labeling.pass2_raters():
        names = rater_names(sid, labeling.pass1_raters(), blind)
        stage_name, fields = "Boundaries", PASS1_FIELDS
        listed = [
            (d.field, main_ref(d.position), main_ref(d.position)) for d in labeling.disagreements()
        ]
        undecided = len(labeling.undecided())
        controls = _boundary_decisions(labeling, names, gold)
        after = (
            "Pass 2 opens for both raters once these are decided."
            if not labeling.boundaries_agreed()
            else "Boundaries agreed. Pass 2 is adjudicated here once two raters finish it."
        )
    else:
        names = rater_names(sid, labeling.pass2_raters(), blind)
        stage_name, fields = "Pass 2", PASS2_FIELDS
        disagreements = labeling.pass2_disagreements()
        listed = [(d.field, d.ref, d.at) for d in disagreements]
        undecided = len(labeling.pass2_undecided())
        controls = _pass2_decisions(labeling, disagreements, names, gold)
        after = "Gold labels are exported with export-labels (docs/rater-tool.md)."
    who = (
        "Blind: the raters are shown as Rater A and Rater B. The PI adjudicates, or for a "
        "session the PI labeled, a contributor who didn't label it."
        if blind
        else f"Raters {escape(' and '.join(names.values()))}. Pilot: the two raters decide "
        "together, the PI deciding if there's no consensus."
    )
    links = " ".join(
        f"<a class=ref href='#{escape(at.replace(':', '-'))}'>{escape(at)}</a>"
        for _, _, at in listed
    )
    header = (
        f"<header><h1>Adjudicate session {escape(sid)}</h1><div class=head>Deciding as "
        f"<strong>{escape(adjudicator)}</strong> · {stage_name} · "
        f"<a href='/queue'>Rating queue</a></div><div class=bar>{who} Only the units where the "
        "raters differ are listed; where they agree, that is the gold value. Every decision "
        f"needs a one-line reason. <span id=undecided>{undecided}</span> of {len(listed)} "
        f"undecided. {after} <span id=result></span></div>"
        f"<div class=head>{links}</div>{_codebook(fields, stage_name == 'Pass 2')}</header>"
    )
    view = session_view(sid, labeling.rows, Proposal([], []), controls=controls, header=header)
    state = _state({"post": f"/agree/{sid}"})
    return document(f"Adjudicate {sid}", LABEL_STYLE + view + state, AGREE_SCRIPT)


def _said(names: dict[str, str], values: dict, show) -> str:
    return " · ".join(f"{escape(names[r])}: {escape(show(values[r]))}" for r in names)


def _decision(
    field: str, ref: str, label: str, said: str, choices, decided, definition: str
) -> str:
    buttons = "".join(
        f"<button type=button class=decide data-value='{escape(json.dumps(v), quote=True)}' "
        f"aria-pressed='{str(decided is not None and decided.value == v).lower()}'>"
        f"{escape(text)}</button>"
        for v, text in choices
    )
    reason = escape(decided.reason if decided else "", quote=True)
    return (
        f"<div class=lab data-field='{field}' data-ref='{ref}'>"
        f"<span class=fname>{escape(label)}?</span><span class=said>{said}</span> {buttons}"
        f"<input class=reason maxlength=300 placeholder='One-line reason' value='{reason}'>"
        f"<button type=button class=save>Save</button>{definition}</div>"
    )


def _boundary_decisions(labeling: SessionLabeling, names: dict[str, str], gold) -> Callable:
    disagreements = {(d.field, d.position): d for d in labeling.disagreements()}

    def controls(row: dict[str, Any]) -> str:
        if row["transcript"] != MAIN_TRANSCRIPT:
            return ""
        position = int(row["position"])
        out = []
        for field in PASS1_FIELDS:
            r = main_ref(position)
            decided = gold.get((field.name, r))
            d = disagreements.get((field.name, position))
            if d is None:
                if decided is not None and decided.value:
                    out.append(f"<span class=gold>{field.label.lower()}</span>")
                continue
            choices = ((True, field.label), (False, f"Not a {field.label.lower()}"))
            said = _said(names, d.values, lambda v: "yes" if v else "no")
            out.append(
                _decision(field.name, r, field.label, said, choices, decided, _definition(field))
            )
        return "".join(out)

    return controls


def _show(field: str, value) -> str:
    """A pass 2 value as the adjudication page says it."""
    if value is None:
        return "none marked" if is_m4(field) else "not asked"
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
    labeling: SessionLabeling, disagreements: list[Pass2Disagreement], names, gold
) -> Callable:
    by_at: dict[str, list[Pass2Disagreement]] = {}
    for d in disagreements:
        by_at.setdefault(d.at, []).append(d)
    deliveries, move_ons = set(labeling.gold_deliveries()), set(labeling.gold_move_ons())
    categories = dict(M4_CATEGORIES)

    def controls(row: dict[str, Any]) -> str:
        r = ref(row["transcript"], int(row["position"]))
        out = []
        if row["transcript"] == MAIN_TRANSCRIPT:
            position = int(row["position"])
            if position in deliveries:
                out.append("<span class=gold>delivery</span>")
            if position in move_ons:
                out.append("<span class=gold>move-on</span>")
        for d in by_at.get(r, []):
            decided = gold.get((d.field, d.ref))
            said = _said(names, d.values, lambda v, f=d.field: _show(f, v))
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
            out.append(_decision(d.field, d.ref, label, said, choices, decided, definition))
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
}
document.addEventListener('click', event => {
  const def = event.target.closest('.defbtn');
  if (def) def.nextElementSibling.hidden = !def.nextElementSibling.hidden;
});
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
  const send = () => post(S.post, body);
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
  return S.noByDefault.includes(field) ? false : null;
}
function refresh() {
  document.querySelectorAll('.lb').forEach(b => {
    const v = current(b.dataset.field, b.dataset.ref);
    const pressed = 'toggle' in b.dataset ? v === true : JSON.stringify(v) === b.dataset.value;
    b.setAttribute('aria-pressed', pressed);
    if (b.dataset.proposed !== undefined) {
      b.classList.toggle('changed', JSON.stringify(v) !== b.dataset.proposed);
    }
  });
  document.querySelectorAll('.cond').forEach(c => {
    const [field, ref] = c.dataset.when.split('|');
    c.hidden = JSON.stringify(current(field, ref)) !== c.dataset.is;
  });
  const changes = document.getElementById('changes');
  if (changes) changes.textContent = document.querySelectorAll('.lb.changed').length;
  document.querySelectorAll('.lab.m4').forEach(renderChips);
}
document.addEventListener('click', async event => {
  const b = event.target.closest('.lb');
  if (!b || S.readonly || b.disabled) return;
  const field = b.dataset.field, ref = b.dataset.ref, k = key(field, ref);
  const value = 'toggle' in b.dataset ? current(field, ref) !== true : JSON.parse(b.dataset.value);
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
  const res = await post(S.post + '/finish', {pass: S.pass});
  if (!res.ok) return failed(res);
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
  const chips = box.querySelector('.chips');
  chips.innerHTML = '';
  for (const m of S.m4.filter(m => m.at === box.dataset.at)) {
    const chip = document.createElement('button');
    chip.type = 'button'; chip.className = 'chip';
    chip.textContent = S.categories[m.category] + (m.visible ? ' · visible' : ' · not visible')
      + (m.visible ? (m.addressed ? ' · addressed' : ' · not addressed') : '');
    chip.disabled = S.readonly;
    chip.addEventListener('click', () => openForm(box, m));
    chips.append(chip);
  }
}
function openForm(box, instance) {
  if (!form || busy) return;
  editing = instance;
  box.after(form); form.hidden = false; form.reset();
  form.dataset.at = instance ? instance.at : box.dataset.at;
  form.dataset.run = instance ? instance.run : box.querySelector('.m4add').dataset.run;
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
    if (add) openForm(add.closest('.lab.m4'), null);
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
refresh();
"""
)

AGREE_SCRIPT = (
    _COMMON_SCRIPT
    + """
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
  const res = await post(S.post, {field: box.dataset.field, ref: box.dataset.ref,
    value: JSON.parse(picked.dataset.value), reason});
  if (!res.ok) return failed(res);
  const data = await res.json();
  // A decision can make a dependent field apply (or stop applying): show the new list.
  if (data.reload) { location.reload(); return; }
  result.textContent = data.undecided ? 'Saved.' : 'All decided.';
  document.getElementById('undecided').textContent = data.undecided;
});
"""
)
