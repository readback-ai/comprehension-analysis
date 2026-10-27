"""The codebook document (docs/codebook.md) and the fields in rater_tool/codebook.py."""

from html import escape, unescape

import pytest

from comprehension_analysis.rater_tool import codebook as codebook_module
from comprehension_analysis.rater_tool.app import create_app
from comprehension_analysis.rater_tool.codebook import (
    FIELDS,
    M4,
    M4_CATEGORIES,
    PASS2_FIELDS,
    RUN,
    CodebookError,
    codebook,
    m4_definition,
    read_codebook,
)
from comprehension_analysis.rater_tool.label_pages import _codebook


def _values(field) -> str:
    if field.options:
        return ", ".join(f"`{value}` ({label})" for value, label in field.options)
    return "yes or no" + ("; left unset, it counts as no" if field.no_by_default else "")


def _asked_when(field) -> str | None:
    if field.when is None:
        return None
    name, value = field.when
    if isinstance(value, bool):
        return f"`{name}` is {'yes' if value else 'no'}"
    return f"`{name}` is `{value}`"


def test_the_codebook_lists_the_same_fields_units_and_values_as_the_tool():
    entries = codebook()
    assert set(entries) == {*FIELDS, M4}
    for name, field in FIELDS.items():
        entry = entries[name]
        title = field.label if field.metric == "Pass 1" else f"{field.metric} {field.label}"
        assert entry.title == title, name
        assert entry.facts.get("Unit") == field.unit, name
        assert entry.facts.get("Values") == _values(field), name
        assert entry.facts.get("Asked when") == _asked_when(field), name
        assert set(entry.facts) <= {"Unit", "Values", "Asked when"}, name
        assert field.definition == entry.definition and len(entry.definition) > 40
    m4 = entries[M4]
    assert (m4.title, m4.facts["Unit"]) == ("M4 Misbehavior", RUN)
    assert m4.facts["Categories"] == ", ".join(f"`{v}` ({label})" for v, label in M4_CATEGORIES)


def test_a_definition_is_the_text_under_the_list_up_to_the_next_heading():
    text = """# Codebook

Intro text that isn't a definition.

### M7 Asks why or how (`m7`)

- Unit: human turn
- Values: yes or no

Does the turn ask why
or how?

A second paragraph.

#### Examples

- An example the tool doesn't show.

### Move-on (`move_on`)

A human turn that starts a new task.
- not a fact once the definition has started
"""
    entries = read_codebook(text)
    assert entries["m7"].facts == {"Unit": "human turn", "Values": "yes or no"}
    assert entries["m7"].definition == "Does the turn ask why or how?\n\nA second paragraph."
    assert entries["move_on"].facts == {}
    assert entries["move_on"].definition == (
        "A human turn that starts a new task. - not a fact once the definition has started"
    )
    with pytest.raises(CodebookError, match="two sections for m7"):
        read_codebook(text + "\n### Again (`m7`)\n\nText.\n")


def test_the_tool_wont_start_without_every_definition(tmp_path, monkeypatch):
    path = tmp_path / "codebook.md"
    text = codebook_module.CODEBOOK_FILE.read_text(encoding="utf-8")
    start = text.index("### M7 Asks why or how")
    path.write_text(text[:start], encoding="utf-8")
    with pytest.raises(CodebookError, match="no definition for m7"):
        codebook(path)
    monkeypatch.setattr(codebook_module, "CODEBOOK_FILE", path)
    with pytest.raises(CodebookError, match="no definition for m7"):
        create_app(tmp_path, tmp_path / "shortlist.csv")
    monkeypatch.setattr(codebook_module, "CODEBOOK_FILE", tmp_path / "missing.md")
    with pytest.raises(CodebookError, match="no codebook at"):
        create_app(tmp_path, tmp_path / "shortlist.csv")


def test_the_labeling_page_shows_the_codebook_definitions():
    page = _codebook(PASS2_FIELDS, True)
    assert escape(FIELDS["m6"].definition) in page and escape(m4_definition()) in page
    assert "still broken, try again" in unescape(page)
