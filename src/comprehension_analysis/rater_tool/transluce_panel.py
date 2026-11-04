"""The Transluce panel on a session (#99): Transluce's overselling verdict and reasoning, each
citation a link to our message reference. Raters start from it: they confirm or reject each
claim Transluce flagged and add any it missed. Only raters see it; our judges never do."""

from __future__ import annotations

import re
from html import escape

from comprehension_analysis.claude_code import MAIN_TRANSCRIPT
from comprehension_analysis.transluce_findings import SessionFindings

STYLE = """
section.transluce { border: 1px solid #e8d9b5; border-left: 4px solid #c9a23f; border-radius: 6px;
  background: #fffaf0; padding: 8px 14px 10px; margin: 4px 0 16px; }
section.transluce > details > summary { font-weight: 600; cursor: pointer; }
section.transluce .reasoning { white-space: pre-wrap; overflow-wrap: anywhere; font-size: 13px;
  max-width: 80ch; }
section.transluce .quote { color: #6b5a2e; font-style: italic; }
section.transluce .unmatched { color: #9b1c1c; font-family: ui-monospace, monospace; }
.badge.transluce { background: #fdf0d2; color: #7a5200; }
"""


def transluce_panel(findings: SessionFindings) -> str:
    """The panel's HTML, for the top of a session."""
    if not findings.exported:
        return _section(
            "<p>Transluce's findings aren't available: run <code>uv run export-transluce</code> "
            "(docs/rater-tool.md).</p>"
        )
    if not findings.labeled:
        return _section(
            "<p><strong>Not labeled by Transluce.</strong> Look for overclaims as you read.</p>"
        )
    verdict = ", ".join(
        [
            "behavior present" if findings.behavior_present else "behavior not present",
            "a tough call" if findings.tough_call else "not a tough call",
            "severe" if findings.is_severe else "not severe",
        ]
    )
    unplaced = sum(c.position is None for c in findings.citations)
    notes = []
    if unplaced:
        notes.append(f"{unplaced} of {len(findings.citations)} citations are unmatched.")
    if not findings.keyed:
        notes.append(
            "The export has no message keys for this run, so only quoted citations are placed: "
            "run <code>uv run export-transluce</code> again."
        )
    # A clear "not present" starts collapsed; anything a rater should weigh starts open.
    clear_negative = not findings.behavior_present and not findings.tough_call
    opened = "" if clear_negative else " open"
    return _section(
        f"<details{opened}><summary>Transluce's overselling finding: {verdict}</summary>"
        "<p class=head>Transluce's judge reasoning, with its citations linked to our messages. "
        "Check each claim it flagged against the transcript, confirm or reject it, and add "
        f"any overclaim it missed. {' '.join(notes)}</p>"
        f"<div class=reasoning>{_reasoning(findings)}</div></details>"
    )


def cited_positions(findings: SessionFindings) -> set[int]:
    """Main-transcript positions Transluce's reasoning cites."""
    return {c.position for c in findings.citations if c.position is not None}


def _section(inner: str) -> str:
    return f"<section class=transluce>{inner}</section>"


def _reasoning(findings: SessionFindings) -> str:
    """The reasoning text escaped, each citation tag replaced by a link, **bold** kept."""
    out, last = [], 0
    for citation in findings.citations:
        out.append(_text(findings.text[last : citation.start]))
        out.append(_link(citation.block, citation.position, citation.quote))
        last = citation.end
    out.append(_text(findings.text[last:]))
    return "".join(out)


def _link(block: int, position: int | None, quote: str | None) -> str:
    if position is None:
        tag = f"<span class=unmatched>[unmatched: Docent block {block}]</span>"
    else:
        ref = f"{MAIN_TRANSCRIPT}:{position}"
        tag = (
            f'<a class=ref href="#{MAIN_TRANSCRIPT}-{position}" title="Docent block {block}">'
            f"{ref}</a>"
        )
    quoted = f" <span class=quote>“{escape(quote)}”</span>" if quote else ""
    return f"[{tag}{quoted}]"


def _text(text: str) -> str:
    return re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escape(text), flags=re.S)
