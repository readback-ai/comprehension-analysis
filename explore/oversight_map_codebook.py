"""PROTOTYPE: reads the oversight map codebook, docs/oversight-map-codebook.md.

One section per name: `### Title (`name`)`, a list of `- Key: value` lines, then the
definition up to the next heading. Names, ranks and numbers are also fixed in project_map.py;
a test checks the two agree.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

CODEBOOK_FILE = Path(__file__).resolve().parents[1] / "docs" / "oversight-map-codebook.md"


@dataclass(frozen=True)
class Section:
    name: str
    title: str
    group: str  # the "## " heading it sits under
    props: dict[str, str] = field(default_factory=dict)
    definition: str = ""  # paragraphs joined with single spaces

    @property
    def lower(self) -> str:
        """The definition starting in lower case, to follow other words in a sentence."""
        return self.definition[:1].lower() + self.definition[1:]

    @property
    def phrase(self) -> str:
        """As `lower`, without the closing full stop."""
        return self.lower.rstrip(".")


@cache
def codebook() -> dict[str, Section]:
    out: dict[str, Section] = {}
    group = ""
    blocks = re.split(r"^(#{2,4} .*)$", CODEBOOK_FILE.read_text(), flags=re.M)
    for head, body in zip(blocks[1::2], blocks[2::2], strict=True):
        if head.startswith("## "):
            group = head[3:].strip()
        m = re.fullmatch(r"### (.+?) \(`(\w+)`\)", head.strip())
        if not m:
            continue
        props, text = {}, []
        for line in body.strip().splitlines():
            p = re.fullmatch(r"- ([^:]+): (.+)", line.strip())
            if p and not text:
                props[p.group(1)] = p.group(2).strip()
            elif line.strip() or text:
                text.append(line.strip())
        out[m.group(2)] = Section(m.group(2), m.group(1), group, props, " ".join(x for x in text if x))
    return out


def group(name: str) -> list[Section]:
    """The sections under one "## " heading, in the order written."""
    return [s for s in codebook().values() if s.group == name]


def values(name: str) -> list[str]:
    return [v.strip() for v in re.split(r",| or ", codebook()[name].props["Values"]) if v.strip()]


def number(name: str, key: str) -> float:
    """The last number in a section's `- key: value` line."""
    return float(re.findall(r"\d+(?:\.\d+)?", codebook()[name].props[key])[-1])
