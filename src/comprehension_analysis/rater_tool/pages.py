"""The rater tool's pages: plain HTML with a little CSS, and a few lines of JavaScript on the
shortlist page, which opens a session in a pane below the list, both on screen at once. Every
value from a session is escaped.

Long sessions stay quick: a collapsed tool result, tool call or reasoning longer than
`LAZY_CHARS` isn't in the page; it loads from `/session/<id>/part` when it's opened. Messages
off screen aren't drawn until they're scrolled to (CSS content-visibility)."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from html import escape
from typing import Any
from urllib.parse import quote

import pandas as pd

from comprehension_analysis.claude_code import MAIN_TRANSCRIPT
from comprehension_analysis.rater_tool.pick import MIN_OVERSOLD, PICK_SIZE
from comprehension_analysis.rater_tool.proposal import Proposal
from comprehension_analysis.rater_tool.transluce_panel import SCRIPT as TRANSLUCE_SCRIPT
from comprehension_analysis.rater_tool.transluce_panel import STYLE as TRANSLUCE_STYLE
from comprehension_analysis.rater_tool.transluce_panel import (
    cite_anchor,
    cited_positions,
    transluce_panel,
)
from comprehension_analysis.transluce_findings import SessionFindings

GAP_SECONDS = 60  # gaps longer than this are shown
# The argument a tool call's one-line summary shows, by the first key the call has.
SUMMARY_KEYS = (
    "command",
    "file_path",
    "path",
    "pattern",
    "url",
    "description",
    "query",
    "prompt",
    "skill",
)
SUMMARY_LENGTH = 100
# Collapsed content longer than this loads when it's opened, instead of with the page.
LAZY_CHARS = 2000
# In a declined permission prompt's result, what comes before the feedback the human typed.
REJECTION_FEEDBACK = "To tell you how to proceed, the user said:"

STYLE = """
:root { --ink: #1d1d1f; --muted: #6b7280; --line: #e3e5e9; --paper: #fff; --shade: #f6f7f8;
  --human: #2f6fde; --human-tint: #f1f5ff; --agent: #2e8b57; --subagent: #7a5cc4;
  --subagent-tint: #f7f4fc; --tool: #a9b0ba; --system: #c9ced6; --alert: #9b1c1c;
  --mark: #c0760a; --mark-tint: #fff6e3; }
body { font: 14px/1.5 system-ui, sans-serif; margin: 0; color: var(--ink);
  background: var(--paper); }
header { padding: 10px 20px; border-bottom: 1px solid var(--line); background: var(--paper); }
header h1 { font-size: 15px; margin: 0; }
header h1 .id { font-family: ui-monospace, monospace; font-weight: 500; }
.layout { display: flex; }
nav.outline { width: 260px; flex: none; position: sticky; top: 0; align-self: flex-start;
  max-height: 100vh; overflow: auto; padding: 12px 16px; border-right: 1px solid var(--line);
  font-size: 13px; box-sizing: border-box; background: var(--shade); }
nav.outline ol { padding-left: 20px; margin: 6px 0; }
nav.outline li { margin-bottom: 6px; }
main { flex: 1; min-width: 0; padding: 14px 24px 80px; max-width: 1040px; }
.msg { border: 1px solid var(--line); border-left: 4px solid var(--tool); border-radius: 6px;
  margin: 10px 0; padding: 6px 12px 8px; background: var(--paper);
  content-visibility: auto; contain-intrinsic-size: auto 72px; }
pre.lazy:empty::before { content: "Loading…"; color: #888; }
.msg.human { border-left-color: var(--human); background: var(--human-tint); }
.msg.agent { border-left-color: var(--agent); }
.msg.tool, .msg.action, .msg.injected { margin: 6px 0 6px 22px; font-size: 13px;
  padding-top: 3px; padding-bottom: 4px; contain-intrinsic-size: auto 52px; }
.msg.tool .tools button, .msg.injected .tools button { color: #8a919c; border-color: #dfe3e8; }
.msg.tool { border-left-color: var(--tool); }
.msg.action { border-left-color: var(--human); background: var(--human-tint); }
.msg.injected { border-left-color: var(--system); color: #666; border-left-style: dotted; }
.subagent .msg.agent { border-left-color: var(--subagent); }
.head { font-size: 12px; color: var(--muted); }
.msg > .head { display: flex; flex-wrap: wrap; gap: 4px 8px; align-items: center; }
.head .tools { margin-left: auto; display: flex; gap: 6px; }
.role { font-weight: 600; font-size: 11px; padding: 0 7px; border-radius: 4px; line-height: 18px;
  letter-spacing: 0.01em; }
.role.human { background: var(--human); color: #fff; }
.role.agent { background: var(--agent); color: #fff; }
.role.subagent { background: var(--subagent); color: #fff; }
.role.tool { background: #e6e9ee; color: #4b5563; }
.role.system { background: transparent; color: #6b7280; border: 1px solid var(--system); }
.role.local { background: transparent; color: #6b7280; border: 1px dashed var(--system); }
.kind { color: var(--muted); }
.when { color: #9aa1ab; font-variant-numeric: tabular-nums; }
.ref { font-family: ui-monospace, monospace; color: var(--ink); font-weight: 600; }
.body { margin-top: 4px; }
.text { white-space: pre-wrap; overflow-wrap: anywhere; }
pre { white-space: pre-wrap; overflow-wrap: anywhere; background: var(--shade); padding: 6px 8px;
  margin: 4px 0; font-size: 12px; border-radius: 4px; }
details > summary { cursor: pointer; }
.badge { display: inline-block; font-size: 11px; padding: 0 6px; border-radius: 8px;
  background: #eef0f3; color: #333; line-height: 18px; }
.badge.rejected, .badge.error { background: #fde2e1; color: var(--alert); }
.badge.interrupt, .badge.interrupted { background: #fff1d6; color: #8a5300; }
.badge.delivery, .badge.move-on { background: var(--mark-tint); color: #7a4a00;
  border: 1px solid #ecd6a6; }
.badge.action { background: #e4ecff; color: #1f4fae; }
.badge.human { background: #e4ecff; color: #1f4fae; }
.badge.synthetic { background: #eee; color: #777; }
.call { font-family: ui-monospace, monospace; font-size: 12px; margin: 2px 0; }
details.subagent { margin: 10px 0 10px 22px; border: 1px dashed #c9bde6; border-left: 4px solid
  var(--subagent); border-radius: 6px; padding: 4px 10px 6px; background: var(--subagent-tint); }
details.subagent > summary { font-size: 13px; color: #4a3b7a; display: flex; flex-wrap: wrap;
  gap: 4px 8px; align-items: center; }
details.subagent > summary .prompt { color: #6b6480; }
details.subagent .msg { background: var(--paper); }
.gap { font-size: 12px; color: #8a5300; margin: 10px 0 0; text-align: center; }
.legend { display: flex; flex-wrap: wrap; gap: 6px 16px; font-size: 12px; color: #444;
  margin: 6px 0 2px; align-items: center; }
.legend > span { white-space: nowrap; }
.legend .role { margin-right: 3px; }
table { border-collapse: collapse; }
th, td { border-bottom: 1px solid #e5e5e5; padding: 6px 10px; text-align: left; font-size: 13px; }
th { color: #444; font-weight: 600; }
td.id { font-family: ui-monospace, monospace; font-size: 12px; }
td.num { text-align: right; }
td.stale { color: var(--alert); }
th[title] { text-decoration: underline dotted; cursor: help; }
input[type=text] { width: 320px; }
button { font: inherit; }
#coverage li.met { color: #2d6a3e; }
#coverage li.unmet { color: var(--alert); }
tr.open td { background: #dbe7ff; }
#viewer:empty { display: none; }
#viewer header button { float: right; }
/* A session open on the shortlist page: the list keeps the top of the screen and the session
   fills the rest; each scrolls on its own. */
body.split { height: 100vh; display: flex; flex-direction: column; overflow: hidden; }
body.split > header .head { display: none; }
body.split > #list { flex: none; max-height: 34vh; overflow: auto; padding-bottom: 6px; }
body.split > #list h2 { font-size: 14px; margin: 8px 0 2px; }
body.split > #viewer { flex: 1; min-height: 0; display: flex; flex-direction: column;
  border-top: 2px solid var(--human); }
#viewer > header { flex: none; }
body.split #viewer > .layout { flex: 1; min-height: 0; }
body.split #viewer nav.outline { position: static; align-self: stretch; max-height: none; }
body.split #viewer .layout > main { overflow: auto; }
@media (max-width: 800px) { .layout { display: block; } nav.outline { width: auto;
  position: static; max-height: none; border-right: 0; border-bottom: 1px solid var(--line); }
  main { padding: 12px 14px 60px; } }
"""

# Opening a collapsed part that isn't in the page fetches it. `toggle` doesn't bubble, so it's
# caught on the way down; this also covers sessions opened below the shortlist.
LAZY_SCRIPT = """
document.addEventListener('toggle', async event => {
  const part = event.target;
  if (!part.open || !part.dataset || !part.dataset.src || part.dataset.loaded) return;
  part.dataset.loaded = '1';
  const pre = part.querySelector('pre.lazy');
  try {
    const res = await fetch(part.dataset.src);
    pre.textContent = res.ok ? await res.text() : 'Could not load it (' + res.status + ').';
  } catch (error) {
    pre.textContent = 'Could not load it.';
    delete part.dataset.loaded;
  }
}, true);
"""


def document(title: str, body: str, script: str = "") -> str:
    return (
        "<!doctype html><html lang=en><head><meta charset=utf-8>"
        '<meta name=viewport content="width=device-width, initial-scale=1">'
        f"<title>{escape(title)}</title><style>{STYLE}{TRANSLUCE_STYLE}</style></head>"
        f"<body>{body}<script>{LAZY_SCRIPT}{TRANSLUCE_SCRIPT}{script}</script></body></html>"
    )


# Session page


def session_page(
    session_id: str,
    rows: pd.DataFrame,
    proposal: Proposal,
    transluce: SessionFindings | None = None,
) -> str:
    """One session on a page of its own."""
    view = session_view(session_id, rows, proposal, transluce=transluce)
    return document(f"Session {session_id}", view)


def session_view(
    session_id: str,
    rows: pd.DataFrame,
    proposal: Proposal,
    *,
    below_list: bool = False,
    controls: Callable[[dict[str, Any]], str] | None = None,
    tools: Callable[[dict[str, Any]], str] | None = None,
    header: str | None = None,
    transluce: SessionFindings | None = None,
) -> str:
    """One session: the main transcript, subagent transcripts folded under the calls that
    started them, a human-turn outline, and the delivery and move-on proposal (read-only).

    `below_list` is the view the shortlist page opens under its list, with a Close button
    instead of the link back to the shortlist. Labeling pages pass `controls`, which adds HTML
    under each message's text, `tools`, which adds buttons at the right of its header line,
    and their own `header`. `transluce` adds Transluce's overselling findings at the top, for
    raters (#99), and marks the messages they cite."""
    rows = rows.sort_values(["transcript", "position"])
    transcripts = {name: group for name, group in rows.groupby("transcript", sort=False)}
    main = transcripts.get(MAIN_TRANSCRIPT, rows[:0])
    launched: dict[str, list[str]] = {}
    for name, group in transcripts.items():
        if name != MAIN_TRANSCRIPT:
            launched.setdefault(_value(group.iloc[0]["parent_tool_use_id"]) or "", []).append(name)
    calls = {
        call.get("id")
        for value in rows["tool_calls"]
        if _value(value)
        for call in json.loads(value)
    }
    cited = cited_positions(transluce) if transluce else set()
    page = _Renderer(session_id, transcripts, launched, proposal, controls, cited, tools)
    body = (transluce_panel(transluce) if transluce else "") + page.transcript(MAIN_TRANSCRIPT)
    unlinked = [name for parent, names in launched.items() if parent not in calls for name in names]
    if unlinked:
        body += "<h2>Subagent runs with no launching call in the log</h2>"
        body += "".join(page.subagent(name) for name in unlinked)

    human = main[main["is_human_turn"]]
    outline = "".join(
        f'<li><a class=ref href="#{_anchor(MAIN_TRANSCRIPT, row["position"])}">'
        f"main:{row['position']}</a> {escape(_first_line(_turn_text(row), 70))}</li>"
        for row in human.to_dict("records")
    )
    back = (
        "<button type=button data-close>Close</button>"
        if below_list
        else "<a href='/'>Shortlist</a>"
    )
    header = header or (
        f"<header><h1>Session <span class=id>{escape(session_id)}</span></h1><div class=head>"
        f"{session_summary(rows)}. References are <span class=ref>transcript:position</span>. "
        '<span class="badge delivery">proposed delivery</span> '
        '<span class="badge move-on">proposed move-on</span> are the mechanical proposal '
        f"(read-only). {back}</div>{legend()}</header>"
    )
    nav = f"<nav class=outline><strong>Human turns ({len(human)})</strong><ol>{outline}</ol></nav>"
    return f"{header}<div class=layout>{nav}<main>{body}</main></div>"


ROLES = (
    ("human", "Human", "what the person typed, answered, approved or declined"),
    ("agent", "Agent", "Claude Code's own messages and tool calls"),
    ("subagent", "Subagent", "a helper agent the agent launched, folded under the call that "
     "started it"),
    ("tool", "Tool result", "what a tool returned to the agent"),
    ("system", "System", "text the app injected: skill text, notices, summaries"),
    ("local", "Local command", "a command that only manages the session (/context, /clear, "
     "/model …): not a human turn, nothing is asked on it"),
)  # fmt: skip


ROLE_NAMES = {css: name for css, name, _ in ROLES}


def legend() -> str:
    """What the role tags mean, for a page header."""
    return (
        "<div class=legend>"
        + "".join(
            f'<span><span class="role {css}">{name}</span> {escape(meaning)}</span>'
            for css, name, meaning in ROLES
        )
        + "</div>"
    )


def session_summary(rows: pd.DataFrame) -> str:
    """Counts and the start time, for a page header."""
    main = rows[rows["transcript"] == MAIN_TRANSCRIPT]
    subagents = rows.loc[rows["transcript"] != MAIN_TRANSCRIPT, "transcript"].nunique()
    started = _time(main["timestamp"].min()) if len(main) else ""
    parts = [
        f"{len(main)} messages in main",
        f"{int(main['is_human_turn'].sum())} human turns",
        f"{subagents} subagent run{'' if subagents == 1 else 's'}",
    ]
    return ", ".join(parts) + (f"; started {started}" if started else "")


# What the page calls each kind of message, in the words a rater uses.
KIND_WORDS = {
    "prompt": "typed",
    "slash_command": "ran a slash command",
    "local_command": "not a human turn",
    "bash_input": "ran a shell command",
    "queued_prompt": "typed while the agent worked",
    "plan_approval": "approved the plan",
    "edited_plan_approval": "edited and approved the plan",
    "question_answer": "answered the agent's questions",
    "rejection_feedback": "declined a tool call, with feedback",
    "rejection": "declined a tool call",
    "chat_about_this": "chose to chat instead of answering",
    "empty_answer": "sent an empty answer",
    "interrupt": "interrupted the agent",
    "response": "",
    "subagent_prompt": "instructions to the subagent",
    "tool_result": "",
    "skill_body": "skill text",
    "compact_summary": "context summary",
    "task_notification": "task notice",
    "system_instruction": "app instruction",
    "teammate_message": "teammate message",
    "command_output": "command output",
    "injected": "injected text",
}


def kind_words(kind: str) -> str:
    return KIND_WORDS.get(kind, kind.replace("_", " ")) if kind else ""


class _Renderer:
    def __init__(
        self,
        session_id: str,
        transcripts,
        launched,
        proposal: Proposal,
        controls=None,
        cited: frozenset[int] | set[int] = frozenset(),
        tools=None,
    ):
        self.part_url = f"/session/{quote(session_id, safe='')}/part"
        self.transcripts = transcripts
        self.launched = launched
        self.controls = controls
        self.tools = tools
        self.deliveries = set(proposal.deliveries)
        self.move_ons = set(proposal.move_ons)
        self.cited = cited  # main positions Transluce's reasoning cites

    def transcript(self, name: str) -> str:
        group = self.transcripts.get(name)
        if group is None:
            return ""
        out, previous = [], None
        for row in group.to_dict("records"):
            out.append(_gap(previous, row.get("timestamp")))
            out.append(self.message(row))
            previous = row.get("timestamp") if _value(row.get("timestamp")) else previous
        return "".join(out)

    def subagent(self, name: str) -> str:
        group = self.transcripts[name]
        prompt = _first_line(group.iloc[0]["text"], 80)
        count = f"{len(group)} message{'s' if len(group) != 1 else ''}"
        return (
            f'<details class=subagent id="{escape(name)}"><summary>'
            f'<span class="role subagent">Subagent</span><span class=ref>{escape(name)}</span> '
            f"<span>{count}, folded here under the call that started it</span>"
            f"<span class=prompt>{escape(prompt)}</span></summary>{self.transcript(name)}</details>"
        )

    def message(self, row: dict[str, Any]) -> str:
        transcript, position = row["transcript"], int(row["position"])
        in_main = transcript == MAIN_TRANSCRIPT
        badges, inner = [], ""
        text = _value(row.get("text")) or ""
        if row["role"] == "assistant":
            css = "agent"
            if _true(row.get("is_synthetic")):
                badges.append(("synthetic", "&lt;synthetic&gt;"))
            if in_main and position in self.deliveries:
                badges.append(("delivery", "proposed delivery"))
            if _value(row.get("reasoning")):
                inner += _expandable(
                    "reasoning", row["reasoning"], self.src(transcript, position, "reasoning")
                )
            if text:
                inner += f"<div class=text>{escape(text)}</div>"
            calls = json.loads(row["tool_calls"]) if _value(row.get("tool_calls")) else []
            for index, call in enumerate(calls):
                inner += self.call(call, self.src(transcript, position, f"call-{index}"))
        elif row["role"] == "tool":
            # A tool result can carry explicit feedback or approval (an answer, feedback with a
            # rejection, a plan approval), which shows as a human turn, or a human action without
            # words (a rejection with nothing typed), which is flagged but isn't a turn (#92).
            human = _true(row.get("is_human_turn"))
            action = _true(row.get("is_human_action"))
            css = "human" if human else "action" if action else "tool"
            if human:
                badges.append(("human", "human turn"))
            if human and in_main and position in self.move_ons:
                badges.append(("move-on", "proposed move-on"))
            if action:
                badges.append(("action", "human action"))
            if _true(row.get("is_permission_rejection")):
                badges.append(("rejected", "permission rejected"))
            if _true(row.get("is_error")) and not (human or action):
                badges.append(("error", "tool error"))
            if _true(row.get("tool_interrupted")):
                badges.append(("interrupted", "interrupted"))
            inner = (
                f"<div class=text>{escape(text)}</div>"
                if human
                else _collapsed(text, self.src(transcript, position, "text"))
            )
        elif _true(row.get("is_human_turn")):
            css = "human"
            if in_main and position in self.move_ons:
                badges.append(("move-on", "proposed move-on"))
            inner = f"<div class=text>{escape(text)}</div>"
        elif _true(row.get("is_interrupt")):
            css = "injected"
            badges.append(("interrupt", "interrupt"))
            inner = f"<div class=text>{escape(text)}</div>"
        elif row["kind"] == "subagent_prompt":
            css = "agent"
            inner = f"<div class=text>{escape(text)}</div>"
        elif row["kind"] == "local_command":
            # The human ran it, but it gave the agent no work, so it isn't a turn (#98). It
            # shows under a tag of its own, set back like the app's own text: under the Human
            # tag it read as a turn (the PI and raters, Nov 18).
            css = "injected"
            inner = f"<div class=text>{escape(text)}</div>"
        else:
            css = "injected"
            inner = _collapsed(text, self.src(transcript, position, "text"))
        if in_main and position in self.cited:
            badges.append(("transluce", "cited by Transluce"))
        role = {"human": "human", "action": "human", "tool": "tool", "injected": "system"}.get(
            css, "subagent" if not in_main else "agent"
        )
        if row["kind"] == "subagent_prompt":
            role = "agent"
        elif row["kind"] == "local_command":
            role = "local"
        label = kind_words(str(row["kind"] or ""))
        if row["role"] == "tool":
            tool = _value(row.get("tool_name")) or "tool"
            label = f"{tool}" + (f": {label}" if label else "")
        stamp = _time(row.get("timestamp"))
        clock = stamp[11:19] if stamp else ""
        head = (
            f'<div class=head><span class="role {role}">{ROLE_NAMES[role]}</span>'
            f"<span class=ref>{escape(transcript)}:{position}</span>"
            + (f"<span class=kind>{escape(label)}</span>" if label else "")
            + (f'<span class=when title="{stamp}">{clock}</span>' if clock else "")
            + "".join(self.badge(cls, text, position) for cls, text in badges)
            + (f"<span class=tools>{self.tools(row)}</span>" if self.tools else "")
            + "</div>"
        )
        anchor = _anchor(transcript, position)
        extra = self.controls(row) if self.controls else ""
        return (
            f'<div class="msg {css}" id="{anchor}">{head}<div class=body>{inner}</div>{extra}</div>'
        )

    @staticmethod
    def badge(cls: str, text: str, position: int) -> str:
        """A badge on a message's header line. Transluce's leads to where its reasoning
        cites the message."""
        if cls == "transluce":
            return (
                f'<a class="badge transluce" href="#{cite_anchor(position)}" title="Show where '
                f"Transluce's reasoning cites this message\">{text}</a>"
            )
        return f'<span class="badge {cls}">{text}</span>'

    def src(self, transcript: str, position: int, part: str) -> str:
        ref = quote(f"{transcript}:{position}", safe=":")
        return f"{self.part_url}?ref={ref}&part={part}"

    def call(self, call: dict[str, Any], src: str) -> str:
        name = str(call.get("name") or "tool")
        summary = _call_summary(call.get("input"))
        label = escape(name) + (" · " + escape(summary) if summary else "")
        out = _expandable(label, _call_args(call), src, css="call", escaped=True)
        for sub in self.launched.get(call.get("id") or "", []):
            out += self.subagent(sub)
        return out


def _call_args(call: dict[str, Any]) -> str:
    return json.dumps(call.get("input"), indent=2, ensure_ascii=False)


def _expandable(summary: str, text: str, src: str, *, css: str = "", escaped: bool = False) -> str:
    """A collapsed part: in the page when it's short, loaded from `src` when it's opened
    otherwise."""
    label = summary if escaped else escape(summary)
    cls = f" class={css}" if css else ""
    if len(text) > LAZY_CHARS:
        return (
            f"<details{cls} data-src='{escape(src, quote=True)}'><summary>{label}</summary>"
            "<pre class=lazy></pre></details>"
        )
    return f"<details{cls}><summary>{label}</summary><pre>{escape(text)}</pre></details>"


def message_part(rows: pd.DataFrame, ref: str, part: str) -> str | None:
    """The full text of a collapsed part, as the page shows it: a message's text, its
    reasoning, or a tool call's input (`call-<n>`). None if there's no such part."""
    transcript, _, position = ref.rpartition(":")
    if not position.isdigit():
        return None
    match = rows[(rows["transcript"] == transcript) & (rows["position"] == int(position))]
    if match.empty:
        return None
    row = match.iloc[0]
    if part in ("text", "reasoning"):
        return str(_value(row.get(part)) or "")
    if part.startswith("call-") and part[5:].isdigit():
        calls = json.loads(row["tool_calls"]) if _value(row.get("tool_calls")) else []
        index = int(part[5:])
        return _call_args(calls[index]) if index < len(calls) else None
    return None


def _call_summary(args: Any) -> str:
    if isinstance(args, dict):
        for key in SUMMARY_KEYS:
            value = args.get(key)
            if isinstance(value, str) and value.strip():
                return _first_line(value, SUMMARY_LENGTH)
        if args:
            return _first_line(json.dumps(args, ensure_ascii=False), SUMMARY_LENGTH)
    return ""


def _turn_text(row: dict[str, Any]) -> str:
    """A human turn's text for the outline: for input given through a tool result, the
    human's part of it."""
    text = str(_value(row.get("text")) or "")
    if row["role"] != "tool":
        return _without_tags(text)
    if row["kind"] == "rejection_feedback":
        return "Declined: " + text.split(REJECTION_FEEDBACK, 1)[-1].strip()
    if row["kind"] == "question_answer":
        answers = re.sub(r"^(User has answered your questions:|User responses:)\s*", "", text)
        answers = answers.split(". You can now continue with the user's answers", 1)[0]
        return "Answered: " + answers.strip()
    if row["kind"] == "edited_plan_approval":
        return "Edited the plan and approved it"
    if row["kind"] == "plan_approval":
        return "Approved the plan"
    return text


def _without_tags(text: Any) -> str:
    """Text for the outline: IDE context dropped and wrapper tags removed."""
    text = re.sub(r"<(ide_[a-z_]+)>.*?</\1>", " ", str(text or ""), flags=re.S)
    return re.sub(r"</?[A-Za-z_-]+>", " ", text)


def _collapsed(text: str, src: str) -> str:
    """Text collapsed to its first line, expandable to the rest."""
    first = _first_line(text, 200)
    if text.strip() == first.strip():
        return f"<div class=text>{escape(text)}</div>"
    return _expandable(first, text, src)


def _gap(previous, current) -> str:
    if not (_value(previous) and _value(current)):
        return ""
    seconds = (pd.Timestamp(current) - pd.Timestamp(previous)).total_seconds()
    if seconds <= GAP_SECONDS:
        return ""
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    span = f"{hours} h {minutes} min" if hours else f"{minutes} min {secs} s"
    return f"<div class=gap>{span} later</div>"


def _time(value) -> str:
    return pd.Timestamp(value).strftime("%Y-%m-%d %H:%M:%S UTC") if _value(value) else ""


def _first_line(text: Any, limit: int) -> str:
    line = next((part for part in str(text or "").splitlines() if part.strip()), "").strip()
    return line if len(line) <= limit else line[: limit - 1] + "…"


def _anchor(transcript: str, position: int) -> str:
    return escape(f"{transcript}-{position}", quote=True)


def _true(value: Any) -> bool:
    """A flag that is set: missing (None or NA) counts as not set."""
    return _value(value) is not None and bool(value)


def _value(value: Any) -> Any:
    """The value, or None when it is missing (None or a pandas NA)."""
    if value is None:
        return None
    try:
        return None if pd.isna(value) else value
    except (TypeError, ValueError):
        return value


# Shortlist page


def shortlist_page(
    shortlist: pd.DataFrame,
    converted: dict[str, tuple[int, int] | None],
    picked: dict[str, str],
) -> str:
    """The calibration shortlist, with the pick form and a live coverage check.

    `converted` holds each converted session's human turns and human actions, or None when its
    file predates human actions (#92)."""
    rows = []
    for row in shortlist.to_dict("records"):
        sid = row["session_id"]
        link = (
            f'<a href="/session/{escape(sid)}" data-open="{escape(sid)}">open</a>'
            if sid in converted
            else "<span title='Convert it first: see docs/rater-tool.md'>not converted</span>"
        )
        checked = " checked" if sid in picked else ""
        human = _human_input(sid, converted)
        reason = escape(picked.get(sid, ""), quote=True)
        rows.append(
            f'<tr data-id="{escape(sid)}"><td><input type=checkbox{checked}></td>'
            f"<td class=id>{escape(sid)}</td><td>{link}</td><td>{row['tercile']}</td>"
            f"<td class=num>{row['prompt_count']}</td>{human}{_yes(row['oversold'])}"
            f"{_yes(row['permission_rejection'])}{_yes(row['subagent'])}"
            f'<td><input type=text maxlength=200 value="{reason}" '
            'placeholder="One-line reason"></td></tr>'
        )
    body = (
        "<header><h1>Calibration pick</h1><div class=head>"
        f"Pick {PICK_SIZE} sessions from the shortlist, each with a one-line reason. Together "
        f"they need at least {MIN_OVERSOLD} overselling-flagged sessions, a permission "
        "rejection, a subagent and every length tercile. The overselling column is Transluce's "
        "yes/no flag only. SWE-chat prompts is the dataset's own count of typed prompts; human "
        "turns and human actions are our converter's (#92). Raters label from the "
        "<a href='/queue'>rating queue</a>.</div></header><main id=list>"
        "<table><thead><tr><th>Pick</th><th>Session</th><th></th><th>Tercile</th>"
        f'<th title="{escape(_PROMPTS_TIP)}">SWE-chat prompts</th>'
        f'<th title="{escape(_TURNS_TIP)}">Human turns</th>'
        f'<th title="{escape(_ACTIONS_TIP)}">Human actions</th>'
        "<th>Oversold</th><th>Rejection</th><th>Subagent</th>"
        f"<th>Reason</th></tr></thead><tbody>{''.join(rows)}</tbody></table>"
        "<h2>Coverage</h2><ul id=coverage></ul>"
        "<p><button id=save>Save the pick</button> <span id=result></span></p></main>"
        "<section id=viewer></section>"
    )
    return document("Calibration pick", body, _SHORTLIST_SCRIPT)


_PROMPTS_TIP = "SWE-chat's prompt count: typed prompts only. The length terciles use it."
_TURNS_TIP = (
    "Human turns in main: prompts, plus answers to the agent's questions, feedback typed when "
    "declining a tool call, and plan approvals (#92)"
)
_ACTIONS_TIP = (
    "Human actions in main, which are not turns: tool calls declined without a word, "
    "Chat about this, and empty answers (#92)"
)


def _human_input(session_id: str, converted: dict[str, tuple[int, int] | None]) -> str:
    """The human turns and human actions cells of a shortlist row."""
    if session_id not in converted:
        return "<td></td><td></td>"
    counts = converted[session_id]
    if counts is None:
        return (
            "<td colspan=2 class=stale title='Converted before human actions (#92): convert it "
            "again, see docs/rater-tool.md'>convert again</td>"
        )
    turns, actions = counts
    return f"<td class=num>{turns}</td><td class=num>{actions}</td>"


def _yes(flag: bool) -> str:
    return f"<td>{'yes' if flag else 'no'}</td>"


_SHORTLIST_SCRIPT = """
const rows = [...document.querySelectorAll('tr[data-id]')];
const picks = () => rows.filter(r => r.querySelector('input[type=checkbox]').checked)
  .map(r => ({session_id: r.dataset.id, reason: r.querySelector('input[type=text]').value}));
const post = (url, body) => fetch(url, {method: 'POST',
  headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
async function check() {
  const res = await post('/coverage', {session_ids: picks().map(p => p.session_id)});
  const {unmet} = await res.json();
  const list = document.getElementById('coverage');
  list.innerHTML = '';
  const items = unmet.length ? unmet.map(u => ['unmet', 'Still needed: ' + u])
    : [['met', 'All requirements met']];
  for (const [cls, text] of items) {
    const li = document.createElement('li'); li.className = cls; li.textContent = text;
    list.appendChild(li);
  }
}
document.addEventListener('change', check);

// Open a session in a pane below the list: the list stays on screen above it.
const viewer = document.getElementById('viewer');
async function openSession(id) {
  const res = await fetch('/session/' + encodeURIComponent(id) + '/view');
  if (!res.ok) { viewer.textContent = 'Could not open ' + id + '.'; return; }
  viewer.innerHTML = await res.text();
  document.body.classList.add('split');
  rows.forEach(r => r.classList.toggle('open', r.dataset.id === id));
  const row = rows.find(r => r.dataset.id === id);
  if (row) row.scrollIntoView({block: 'nearest'});
  history.replaceState(null, '', '?session=' + encodeURIComponent(id));
}
function closeSession() {
  viewer.innerHTML = '';
  document.body.classList.remove('split');
  rows.forEach(r => r.classList.remove('open'));
  history.replaceState(null, '', location.pathname);
}
document.addEventListener('click', event => {
  const open = event.target.closest('a[data-open]');
  if (open && !(event.metaKey || event.ctrlKey || event.shiftKey)) {
    event.preventDefault();
    openSession(open.dataset.open);
  } else if (event.target.closest('[data-close]')) {
    closeSession();
  }
});
const start = new URLSearchParams(location.search).get('session');
if (start) openSession(start);
document.getElementById('save').addEventListener('click', async () => {
  const res = await post('/pick', {picks: picks()});
  const data = await res.json();
  document.getElementById('result').textContent = res.ok
    ? 'Saved to ' + data.saved + '. Commit it in a PR.'
    : 'Not saved. Still needed: ' + data.missing.join('; ');
});
check();
"""
