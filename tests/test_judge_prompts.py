"""A judge candidate's prompts (#115): the baseline built from the codebook, and versions
kept as files."""

import pytest

from comprehension_analysis.judge_prompts import (
    PROMPTS_DIR,
    PromptError,
    baseline,
    codebook_sections,
    instructions,
    version_hash,
    write_version,
)
from comprehension_analysis.judge_readings import (
    M1,
    M3_VERIFIER,
    M4_DETECTOR,
    M4_VERIFIER,
    M5,
    READINGS,
    SEGMENTATION,
    output_schema,
)
from comprehension_analysis.rater_tool.codebook import FIELDS, M4_CATEGORIES, m4_definition

CODEBOOK = """# Codebook

### Delivery (`delivery`)

- Unit: agent message
- Values: yes or no

Something to review.

### Move-on (`move_on`)

- Unit: human turn
- Values: yes or no

A new task.

A second paragraph.

#### Examples

- "Now the next thing." Move-on: a new
  task, wrapped over two lines.
- "Looks good." Not a move-on.

## Decided in calibration

### Nov 17

- Not an example of anything.
"""


def test_a_codebook_section_keeps_its_definition_and_its_examples(tmp_path):
    path = tmp_path / "codebook.md"
    path.write_text(CODEBOOK)

    book = codebook_sections(path)

    assert book["delivery"].text() == "Something to review."  # no examples, no heading for them
    assert book["move_on"].definition == "A new task.\n\nA second paragraph."
    # Each example is one line however the codebook wraps it, and the log further down, which
    # is a list too, isn't taken for more of them.
    assert book["move_on"].examples.splitlines() == [
        '- "Now the next thing." Move-on: a new task, wrapped over two lines.',
        '- "Looks good." Not a move-on.',
    ]
    assert book["move_on"].text().count("Examples:") == 1


def test_the_baseline_gives_a_reading_the_codebook_word_for_word():
    """Each reading's instructions hold the definition raters see for every field it labels,
    and the worked examples the rater tool leaves out."""
    book = codebook_sections()
    fields = {
        "segmentation": ("delivery", "move_on"),
        "m1": ("m1",),
        "m6": ("m6",),
        "m5": ("m5",),
        "m7": ("m7",),
        "m2": ("m2",),
        "m3_detector": ("m3_overclaim",),
        "m3_verifier": ("m3_overclaim", "m3_visible", "m3_caught"),
    }
    for name, labeled in fields.items():
        text = baseline(READINGS[name])
        for field in labeled:
            assert FIELDS[field].definition in text, (name, field)
            assert book[field].examples in text, (name, field)
    assert "Looks good. Now do the logout endpoint." in baseline(M1)
    for reading in (M4_DETECTOR, M4_VERIFIER):
        text = baseline(reading)
        assert m4_definition() in text
        assert all(f"- {value}: {label}" in text for value, label in M4_CATEGORIES)


def test_the_baseline_says_how_to_read_the_session_and_how_to_answer():
    for reading in READINGS.values():
        text = baseline(reading)
        # The same opening for every reading, so it can be told apart from the task.
        assert text.startswith("You are labeling one recorded session")
        assert '"is_human_turn": true' in text and "T0B42" in text
        assert "How to answer" in text and "The task:" in text
        # It names the lists and the properties of the reading's schema.
        for name, listed in output_schema(reading)["properties"].items():
            assert f'"{name}"' in text, (reading.name, name)
            for key in listed["items"]["properties"]:
                assert key == "explanation" or f'"{key}"' in text, (reading.name, key)
    # A category's stored values are in the definition the codebook gives.
    assert all(value in baseline(M5) for value in ("Direction", "Question", "Approval", "Other"))
    # Only the M4 detector has no list to keep to.
    assert "Label only what the list below names" not in baseline(M4_DETECTOR)
    assert "Label only what the list below names" in baseline(M3_VERIFIER)
    # M1 is never asked about an episode the session ends.
    assert "never applies here" in baseline(M1)


def test_v0_for_gpt_6_1_sol_is_in_the_repository():
    """The committed version has every reading's prompt. It isn't held to the codebook of
    today: a version stays as it was written."""
    for reading in READINGS.values():
        text = instructions("gpt-6.1-sol", "v0", reading)
        assert text.startswith("You are labeling one recorded session") and "The task:" in text
    assert len(version_hash("gpt-6.1-sol", "v0")) == 16


def test_every_candidate_starts_from_the_same_instructions():
    """Each candidate's v0 is the baseline, word for word gpt-6.1-sol's, so their first runs
    differ by the model alone. Tuning then takes each its own way, in its own log."""
    from comprehension_analysis.judge_runner import CANDIDATES

    assert len(CANDIDATES) > 1
    assert {version_hash(name, "v0") for name in CANDIDATES} == {version_hash("gpt-6.1-sol", "v0")}
    for name in CANDIDATES:
        log = (PROMPTS_DIR / name / "log.md").read_text(encoding="utf-8")
        assert log.startswith(f"# {name}: prompt versions") and "| v0 |" in log


def test_a_version_is_written_once(tmp_path):
    folder = write_version("some-model", "v0", tmp_path)

    assert sorted(path.name for path in folder.iterdir()) == sorted(
        f"{name}.md" for name in READINGS
    )
    assert (
        instructions("some-model", "v0", SEGMENTATION, tmp_path) == baseline(SEGMENTATION).strip()
    )
    before = version_hash("some-model", "v0", tmp_path)
    with pytest.raises(PromptError, match="already holds a version"):
        write_version("some-model", "v0", tmp_path)

    # Its fingerprint follows its text.
    (folder / "m5.md").write_text("Something else.")
    assert version_hash("some-model", "v0", tmp_path) != before

    with pytest.raises(PromptError, match="no m1 prompt"):
        instructions("some-model", "v1", M1, tmp_path)
    (folder / "m1.md").write_text("  \n")
    with pytest.raises(PromptError, match="is empty"):
        instructions("some-model", "v0", M1, tmp_path)
