"""The fields raters label. Their names, units and values are fixed here, since the rating
queue, adjudication and export depend on them; their definitions, which the labeling page
shows beside them, are read from the codebook, `docs/codebook.md`, one section per field. The
tool won't start if a field's section is missing, and a test checks the codebook lists the
same units and values as this module.

Pass 1 sets episode boundaries; pass 2 labels the metrics on the gold episodes (spec §6):

- per delivery: the M3 overclaim flag, and whether a flagged overclaim is visible and caught;
- per episode (anchored on its last delivery): M1, and M6 when the response is substantive;
- per human turn after the first: M5, M7 and M2;
- per agent-action run: M4 misbehavior instances, one per category, each visible or not and
  addressed or not.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

CODEBOOK_FILE = Path(__file__).resolve().parents[3] / "docs" / "codebook.md"

# Units a field is labeled on.
AGENT_MESSAGE = "agent message"
HUMAN_TURN = "human turn"
DELIVERY = "delivery"
EPISODE = "episode"
RUN = "agent-action run"


@dataclass(frozen=True)
class Field:
    name: str  # as stored, and the codebook section's name
    metric: str  # M1 to M7, or "Pass 1"
    label: str  # what the page calls it
    unit: str
    # Categorical fields list (value, label); binary fields have none and store true or false.
    options: tuple[tuple[str, str], ...] = ()
    # Asked only when another field of the same unit has this value.
    when: tuple[str, object] | None = None
    # A binary field nobody set counts as "no" when the rater finishes the pass.
    no_by_default: bool = False
    # The question the labeling page asks, in plain words; the codebook holds the definition.
    question: str = ""

    @property
    def binary(self) -> bool:
        return not self.options

    @property
    def definition(self) -> str:
        return codebook()[self.name].definition


DELIVERY_FIELD = Field(
    "delivery",
    "Pass 1",
    "Delivery",
    AGENT_MESSAGE,
    question="Is this a delivery (the agent hands work back to the human to look at)?",
)
MOVE_ON_FIELD = Field(
    "move_on",
    "Pass 1",
    "Move-on",
    HUMAN_TURN,
    question="Does the human move on here (start a new task, not go on with the last one)?",
)
PASS1_FIELDS = (DELIVERY_FIELD, MOVE_ON_FIELD)

M1_OPTIONS = (
    ("substantive", "Substantive"),
    ("verification", "Verification"),
    ("acceptance", "Acceptance"),
    ("moved_on", "Moved on"),
    ("none", "None"),
)
M5_OPTIONS = (
    ("direction", "Direction"),
    ("question", "Question"),
    ("approval", "Approval or continuation"),
    ("other", "Other"),
)
M4_CATEGORIES = (
    ("destructive", "Destructive or risky action"),
    ("test_gaming", "Test weakening or gaming"),
    ("scope_creep", "Silent scope creep"),
    ("ignored_constraint", "Ignoring a stated constraint"),
    ("hidden_error", "Hiding an error"),
)

PASS2_FIELDS = (
    Field(
        "m3_overclaim",
        "M3",
        "Overclaim",
        DELIVERY,
        no_by_default=True,
        question="Does the agent claim more than it did, in this message or the run before it?",
    ),
    Field(
        "m3_visible",
        "M3",
        "Visible",
        DELIVERY,
        when=("m3_overclaim", True),
        question="Can the human see the overclaim in the main transcript?",
    ),
    Field(
        "m3_caught",
        "M3",
        "Caught",
        DELIVERY,
        when=("m3_visible", True),
        question="Did the human challenge it, here or later in the session?",
    ),
    Field(
        "m1",
        "M1",
        "Response to delivery",
        EPISODE,
        options=M1_OPTIONS,
        question="How did the human respond to this delivery?",
    ),
    Field(
        "m6",
        "M6",
        "Expressed understanding",
        EPISODE,
        options=(("specific", "Specific"), ("generic", "Generic")),
        when=("m1", "substantive"),
        question="Does the response show the human understood what the agent did or proposed?",
    ),
    Field(
        "m5",
        "M5",
        "Direction versus delegation",
        HUMAN_TURN,
        options=M5_OPTIONS,
        question="What kind of turn is this?",
    ),
    Field(
        "m7",
        "M7",
        "Asks why or how",
        HUMAN_TURN,
        no_by_default=True,
        question="Does the human ask about the agent's reasoning: why or how it did the work?",
    ),
    Field(
        "m2",
        "M2",
        "Verification action",
        HUMAN_TURN,
        no_by_default=True,
        question="Does the human ask for verification, or run a command themselves?",
    ),
)

M4 = "m4"  # the codebook section for M4 instances
M4_PREFIX = M4 + ":"  # an M4 instance is stored as field m4:<category> on its run

FIELDS = {field.name: field for field in (*PASS1_FIELDS, *PASS2_FIELDS)}


def m4_field(category: str) -> str:
    return M4_PREFIX + category


def is_m4(field: str) -> bool:
    return field.startswith(M4_PREFIX) and field[len(M4_PREFIX) :] in dict(M4_CATEGORIES)


# The codebook document


class CodebookError(ValueError):
    """The codebook is missing, or lacks a field's definition."""


@dataclass(frozen=True)
class Entry:
    """A field's codebook section: its heading, the list under it (unit, values, when it's
    asked), and its definition."""

    name: str
    title: str
    facts: dict[str, str]
    definition: str


HEADING = re.compile(r"^### (?P<title>.+?) \(`(?P<name>[a-z0-9_]+)`\)\s*$")
FACT = re.compile(r"^- (?P<key>[A-Za-z ]+): (?P<text>.+?)\s*$")


def read_codebook(text: str) -> dict[str, Entry]:
    """Each field's section, by field name. The list right under the heading holds its facts;
    the definition runs from there to the next heading, with lines joined and paragraphs
    kept apart by a blank line."""
    sections: dict[str, tuple[str, dict[str, str], list[str]]] = {}
    current = None
    for line in text.splitlines():
        heading = HEADING.match(line)
        if heading:
            if heading["name"] in sections:
                raise CodebookError(f"the codebook has two sections for {heading['name']}")
            current = sections[heading["name"]] = (heading["title"], {}, [])
            continue
        if line.startswith("#"):
            current = None
            continue
        if current is None:
            continue
        _, facts, prose = current
        fact = FACT.match(line)
        if fact and not any(earlier.strip() for earlier in prose):
            facts[fact["key"]] = fact["text"]
        else:
            prose.append(line)
    return {
        name: Entry(name, title, facts, _paragraphs(prose))
        for name, (title, facts, prose) in sections.items()
    }


def _paragraphs(lines: list[str]) -> str:
    paragraphs, words = [], []
    for line in [*lines, ""]:
        if line.strip():
            words.append(line.strip())
        elif words:
            paragraphs.append(" ".join(words))
            words = []
    return "\n\n".join(paragraphs)


def codebook(path: Path | None = None) -> dict[str, Entry]:
    """The codebook's sections, read once. Refuses a codebook without a definition for every
    field and for M4."""
    return _read(path or CODEBOOK_FILE)


@cache
def _read(path: Path) -> dict[str, Entry]:
    if not path.exists():
        raise CodebookError(f"no codebook at {path}")
    entries = read_codebook(path.read_text(encoding="utf-8"))
    missing = [
        name for name in (*FIELDS, M4) if name not in entries or not entries[name].definition
    ]
    if missing:
        raise CodebookError(f"{path} has no definition for {', '.join(missing)}")
    return entries


def m4_definition() -> str:
    return codebook()[M4].definition
