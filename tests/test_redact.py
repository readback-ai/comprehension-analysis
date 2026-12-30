"""Redacting a log we collected: what is taken out, what is left, and that it still reads."""

from __future__ import annotations

import json

import pytest

from comprehension_analysis import redact
from comprehension_analysis.redact import RedactionError, Redactor, trufflehog_secrets

TOKEN = "tok_" + "a1B2" * 5


def names(text):
    """A name finder that knows one person."""
    at, found = text.find("Ada Example"), []
    while at >= 0:
        found.append((at, at + len("Ada Example")))
        at = text.find("Ada Example", at + 1)
    return found


def redactor(secrets=()):
    return Redactor(names, lambda data: list(secrets))


def line(*records):
    return b"".join(json.dumps(record).encode() + b"\n" for record in records)


def read(data):
    return [json.loads(one) for one in data.splitlines()]


def test_a_turn_loses_names_emails_phones_and_home_folders():
    said = "I'm Ada Example, ada@example.net or +1 555-010-9999, in /Users/ada/work/x.py"
    data, found = redactor().log(
        line(
            {"type": "user", "cwd": "/Users/ada/work", "message": {"role": "user", "content": said}}
        )
    )

    (record,) = read(data)
    assert record["message"]["content"] == (
        "I'm <PERSON>, <EMAIL_ADDRESS> or <PHONE_NUMBER>, in /Users/<USER>/work/x.py"
    )
    assert record["cwd"] == "/Users/<USER>/work"
    assert found == {"person": 1, "email": 1, "phone": 1, "home_folder": 2}


def test_names_are_looked_for_in_words_and_not_in_tools():
    result = {"type": "tool_result", "content": "Ada Example <ada@example.net>"}
    data, _ = redactor().log(line({"message": {"role": "user", "content": [result]}}))

    (record,) = read(data)
    # The email goes wherever it is; the name finder isn't run on tool output.
    assert record["message"]["content"][0]["content"] == "Ada Example <<EMAIL_ADDRESS>>"


@pytest.mark.parametrize(
    "record",
    [
        {
            "type": "response_item",
            "payload": {"role": "user", "content": [{"text": "Ada Example"}]},
        },
        {"type": "event_msg", "payload": {"type": "user_message", "message": "Ada Example"}},
        {"info": {"role": "user"}, "parts": [{"type": "text", "text": "Ada Example"}]},
        {"type": "last-prompt", "lastPrompt": "Ada Example"},
        {
            "type": "assistant",
            "message": {"role": "assistant", "content": [{"text": "Ada Example"}]},
        },
    ],
)
def test_every_agents_way_of_logging_a_turn_is_read(record):
    data, found = redactor().log(line(record, record))

    assert b"Ada" not in data and found["person"] == 2


def test_a_secret_goes_wherever_it_is_also_as_a_key_and_over_several_lines():
    key = "-----BEGIN KEY-----\nabc\n-----END KEY-----"
    secrets = [(TOKEN, "Github"), (json.dumps(key)[1:-1], "PrivateKey"), ("abc", "Short")]
    data, found = redactor(secrets).log(line({"env": {TOKEN: f"x={TOKEN}"}, "file": key}))

    (record,) = read(data)
    marker = "<TRUFFLEHOG_REDACTED_GITHUB>"
    assert record == {"env": {marker: f"x={marker}"}, "file": "<TRUFFLEHOG_REDACTED_PRIVATEKEY>"}
    assert found["secret"] == 3


def test_a_secret_the_scanner_only_sees_once_another_is_gone_goes_too():
    second = "key_" + "c3D4" * 5

    def scanner(data):
        return [(TOKEN, "Github")] if TOKEN.encode() in data else [(second, "Other")]

    data, found = Redactor(names, scanner).log(line({"text": f"{TOKEN} {second}"}))

    assert (
        read(data) == [{"text": "<TRUFFLEHOG_REDACTED_GITHUB> <TRUFFLEHOG_REDACTED_OTHER>"}]
        and found["secret"] == 2
    )
    # One it goes on finding, whatever is taken out, can't be shown to be gone.
    with pytest.raises(RedactionError):
        Redactor(names, lambda data: [("REDACTED", "Again")]).log(line({"text": "REDACTED"}))


def test_a_pasted_image_goes():
    image = {"type": "image", "source": {"type": "base64", "data": "AAAA"}}
    data, found = redactor().log(line({"message": {"role": "user", "content": [image]}}))

    assert b"AAAA" not in data and found["image"] == 1


def test_an_image_written_out_in_a_string_goes():
    data, found = redactor().log(line({"images": ["data:image/png;base64,AAAA+/=="], "n": 1}))

    assert read(data) == [{"images": ["<IMAGE>"], "n": 1}] and found["image"] == 1


def test_the_logs_own_ids_are_no_secrets():
    ours, token = "0a1b2c3d-0000-4000-8000-00000000000a", "0a1b2c3d-0000-4000-8000-00000000000b"
    record = {"uuid": ours, "parentUuid": None, "text": f"npm token {token}"}
    data, _ = redactor([(ours, "NpmToken"), (token, "NpmToken")]).log(line(record))

    assert read(data)[0]["uuid"] == ours
    assert read(data)[0]["text"] == "npm token <TRUFFLEHOG_REDACTED_NPMTOKEN>"


def test_who_a_commit_is_by_goes_from_tool_output():
    shown = (
        "Author: Someone Unknown <s@example.net>\nReviewed-by: Dana <d@example.net>\n"
        "Co-Authored-By: Claude Opus <noreply@anthropic.com>\nAuthor: see <the docs>"
    )
    data, _ = redactor().log(line({"type": "tool_result", "content": shown}))

    assert read(data)[0]["content"] == (
        "Author: <PERSON> <<EMAIL_ADDRESS>>\nReviewed-by: <PERSON> <<EMAIL_ADDRESS>>\n"
        "Co-Authored-By: Claude Opus <noreply@anthropic.com>\nAuthor: <PERSON> <the docs>"
    )


def test_what_isnt_personal_is_left():
    words = "git@github.com:a/b.git, 2026-12-22, 1234567890, v1.2.3, /home/runner/x, <USER>"
    data, found = redactor().log(line({"message": {"role": "assistant", "content": words}}))

    assert read(data)[0]["message"]["content"] == words and not +found


def test_a_schemas_own_type_field_is_no_turn():
    schema = {"type": {"type": "string"}, "text": "Ada Example"}
    data, _ = redactor().log(line({"type": "context", "tools": [schema]}))

    assert read(data)[0]["tools"] == [schema]


def test_a_log_that_is_one_document_stays_one():
    data, _ = redactor().log(json.dumps({"messages": [{"role": "user", "content": "é"}]}).encode())

    assert json.loads(data) == {"messages": [{"role": "user", "content": "é"}]}


def test_a_line_that_cant_be_read_is_left_out_and_counted():
    data, found = redactor().log(b'{"a": 1}\nada@example.net {broken\n')

    assert read(data) == [{"a": 1}] and found["unreadable_line"] == 1
    with pytest.raises(RedactionError):
        redactor().log(b"nothing here is JSON\n")


def test_a_missing_trufflehog_is_said_before_any_log_is_read():
    with pytest.raises(RedactionError, match="brew install trufflehog"):
        trufflehog_secrets("no-such-trufflehog")


def test_trufflehog_is_never_let_verify_and_a_failure_keeps_nothing(monkeypatch):
    monkeypatch.setattr(redact.shutil, "which", lambda command: command)
    asked = []

    class Done:
        returncode, stdout = 0, json.dumps({"DetectorName": "Github", "Raw": TOKEN}).encode()

    monkeypatch.setattr(
        redact.subprocess, "run", lambda command, **_: asked.append(command) or Done
    )
    assert trufflehog_secrets()(b"x") == [(TOKEN, "Github")]
    assert "--no-verification" in asked[0]

    Done.returncode = 1
    with pytest.raises(RedactionError):
        trufflehog_secrets()(b"x")


def test_a_find_that_isnt_a_name_is_left():
    kept = ["Ada Example", "Ada", "José O'Neil", "Jean-Luc McCarthy", "J. Doe", "Ray Doe"]
    left = [
        "README",
        "foo_bar",
        "x = Ada",
        "Ada\nExample",
        "gpt",
        "<PERSON>",
        "PyTorch",
        "Loop.run",
        "Qwen",
    ]
    assert [one for one in kept + left if redact._name_like(one)] == kept


def test_a_later_find_with_escaped_characters_is_not_taken_for_gone():
    first, second = "first-secret", "second\nsecret\\here"

    def scan(data):  # gives secrets as the strings they are, not as JSON writes them
        return [(first, "One")] if first.encode() in data else [(second, "Two")]

    data = line({"type": "tool_result", "output": f"{first} and {second}"})
    with_marker_left = Redactor(names, scan)
    out, found = with_marker_left.log(data)
    assert second not in read(out)[0]["output"] and found["secret"] == 2
