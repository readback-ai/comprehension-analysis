"""Redact a session's log before it is kept: names, emails and phone numbers, secrets, home
folders' user names, and pasted images.

SWE-chat's releases are redacted by their makers. A log we collect ourselves (`collect.py`)
has had only Entire's own secret detection, so it goes through this first, with the tools
SWE-chat's makers used (arXiv 2604.20779): Presidio for people, TruffleHog for secrets.

- **Names** are looked for in what the human and the agent wrote. In code and tool output a
  name finder mostly marks identifiers, so names there can remain.
- **Emails, phone numbers and home folders** are looked for in every string of the log.
- **Secrets** are looked for in the whole log. TruffleHog is always run without verification:
  verifying a secret would mean trying it.

A log is JSON, a record a line or one document. Strings are changed inside the records, so what
is written reads as the same kind of log.
"""

from __future__ import annotations

import functools
import json
import re
import shutil
import subprocess
import tempfile
from collections import Counter
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

# (text) -> the spans of people's names in it
NameFinder = Callable[[str], list[tuple[int, int]]]
# (raw log) -> each secret in it, with the kind of secret
SecretFinder = Callable[[bytes], list[tuple[str, str]]]

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
# Only numbers written as phone numbers are: a bare run of digits is far more often an ID.
PHONE = re.compile(
    r"(?<![\w.+-])(?:\+\d{1,3}[ .-]?(?:\(\d{1,4}\)|\d{1,4})(?:[ .-]\d{2,4}){2,4}"
    r"|\(\d{3}\) ?\d{3}[.-]\d{4})(?![\w-])"
)
HOME = re.compile(r"((?:/Users|/home)/|(?:[A-Za-z]:)?\\+Users\\+)(?!<)([^/\\\s\"'`:;,)>\]]+)")
# How Claude Code writes the same path as a folder's name: -Users-name-devel
HOME_SLUG = re.compile(r"(-(?:Users|home)-)(?!<)([^/\\\s\"'`:;,)>\]-]+)")
SHARED_HOMES = frozenset({"Shared", "runner", "user", "ubuntu", "root", "node", "vscode"})
# An address of these is a service's, not a person's: git@github.com is part of a URL.
SERVICE_EMAILS = re.compile(r"^(?:git|noreply|no-reply)@|@(?:example|test)\.(?:com|org)$", re.I)
IMAGE = "<IMAGE>"
# A picture written out inside a string: Codex's pasted images, a tool's icon.
INLINE_IMAGE = re.compile(r"data:image/[\w.+-]+;base64,[A-Za-z0-9+/=]+")
# Who a commit is by, as git prints it: the one place in tool output that is sure to be a name.
COMMIT_NAME = re.compile(
    r"((?:Author|Commit|Committer|Tagger|[A-Z][a-z]+(?:-[a-z]+)?-by|Co-Authored-By): +)"
    r"([^<>\n:]{2,60}?)(?= +<)"
)
# The log's own IDs. The scanner takes a UUID for an old npm token, and a log whose messages'
# IDs are all one marker has lost which message answers which.
LOG_ID = re.compile(rb'"\w*(?:[iI]d|ID|[uU]uid)"\s*:\s*"([^"\\]+)"')
# Fields that repeat a turn's words outside the turn: a queued prompt, a title made from one.
WORDS = frozenset({"lastPrompt", "aiTitle", "customTitle", "title", "summary", "prompt"})
TURNS = frozenset({"user_message", "agent_message", "queue-operation"})
# What the name finder takes for people in talk about code. Taking these out would hide what a
# session is about, and none is anyone's name here.
NOT_PEOPLE = frozenset(
    """
    ansible anthropic bash claude codex cursor datalad docker entire gemini git github
    gitlab grok haiku helm jupyter kaggle keras kimi kubeflow kubernetes linux llama
    markdown mistral mixtral modal neatlogs node numpy ollama openai opus pandas pearson
    phi pip postgres pydantic pytest python pytorch qwen ray redis ruff slurm sonnet
    spearman streamlit swagger tailwind terraform torch typescript vercel vite whisper
    """.split()  # noqa: SIM905
)
MOST_SCANS = 5
LEAST_SECRET = 6  # characters: a shorter find would take ordinary words out with it


class RedactionError(RuntimeError):
    """The log can't be redacted, so it isn't kept."""


class Redactor:
    """Redacts logs and counts what it took out, by kind."""

    def __init__(self, names: NameFinder, secrets: SecretFinder) -> None:
        self._names, self._secrets = names, secrets

    def log(self, data: bytes) -> tuple[bytes, Counter]:
        """The log redacted, and how many of each kind were taken out. A line that isn't JSON
        is left out: it can't be read for strings, so it can't be shown to be clean.

        What comes out is scanned again: the scanner can miss a secret beside another one."""
        found: Counter = Counter()
        secrets = self._secrets_in(data)
        for _ in range(MOST_SCANS):
            data = self._redacted(data, secrets, found)
            # A find counts as left if the log has it as JSON writes it or as a string it holds:
            # the scanner gives either, and a line end or a backslash differs between them.
            text = "\n".join([data.decode("utf-8"), *_strings(data)])
            secrets = [one for one in self._secrets_in(data) if one[0] in text]
            if not secrets:
                return data, found
        raise RedactionError(f"secrets were still found after {MOST_SCANS} passes")

    def _secrets_in(self, data: bytes) -> list[tuple[str, str]]:
        """The secrets to take out of the log, the longest first, with the kind of each."""
        ids = {one.decode("utf-8", errors="replace") for one in LOG_ID.findall(data)}
        return sorted(
            {
                (form, kind)
                for raw, kind in self._secrets(data)
                for form in _forms(raw)
                if len(form) >= LEAST_SECRET and not (form in ids and _is_uuid(form))
            },
            key=lambda one: (-len(one[0]), one),
        )

    def _redacted(self, data: bytes, secrets: list, found: Counter) -> bytes:
        text = data.decode("utf-8", errors="replace")
        try:
            document = json.loads(text)
        except ValueError:
            pass
        else:
            return _dump(self._value(document, secrets, found))
        lines = []
        for line in text.splitlines():
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except ValueError:
                found["unreadable_line"] += 1
                continue
            lines.append(_dump(self._value(record, secrets, found)))
        if not lines:
            raise RedactionError("no line of the log could be read")
        return b"\n".join(lines) + b"\n"

    def _value(self, value: Any, secrets: list, found: Counter, spoken: bool = False) -> Any:
        """`value` with its strings redacted. `spoken`: whether it is something the human or
        the agent wrote, where names are looked for too."""
        if isinstance(value, str):
            return self._text(value, secrets, found, spoken)
        if isinstance(value, list):
            return [self._value(one, secrets, found, spoken) for one in value]
        if not isinstance(value, dict):
            return value
        if _is_image(value):
            found["image"] += 1
            return {"type": "text", "text": IMAGE}
        # A turn, in any of the agents' logs, says whose it is; a tool's result and its
        # arguments are inside one but nobody wrote them as words.
        kind = str(value.get("type", ""))  # a tool's schema can have a field called "type"
        speaks = (
            value.get("role") in ("user", "assistant")
            or kind in TURNS
            or (
                isinstance(info := value.get("info"), dict)
                and info.get("role") in ("user", "assistant")
            )
        )
        tool = "tool" in kind or "function" in kind
        out = {}
        for key, one in value.items():
            words = key in ("content", "text", "parts", "thinking", "message")
            safe_key = self._text(key, secrets, found, False)
            says = ((spoken or speaks) and words and not tool) or key in WORDS
            out[safe_key] = self._value(one, secrets, found, says)
        return out

    def _text(self, text: str, secrets: list, found: Counter, spoken: bool) -> str:
        for raw, kind in secrets:
            if raw in text:
                found["secret"] += text.count(raw)
                text = text.replace(raw, f"<TRUFFLEHOG_REDACTED_{kind.upper()}>")

        def email(match: re.Match) -> str:
            if SERVICE_EMAILS.search(match[0]):
                return match[0]
            found["email"] += 1
            return "<EMAIL_ADDRESS>"

        def home(match: re.Match) -> str:
            if match[2] in SHARED_HOMES:
                return match[0]
            found["home_folder"] += 1
            return f"{match[1]}<USER>"

        def commit(match: re.Match) -> str:
            if match[2].split(" ")[0].lower() in NOT_PEOPLE:
                return match[0]
            found["person"] += 1
            return f"{match[1]}<PERSON>"

        if "data:image/" in text:
            text, images = INLINE_IMAGE.subn(IMAGE, text)
            found["image"] += images
        text = COMMIT_NAME.sub(commit, text)
        text = EMAIL.sub(email, text)
        text, phones = PHONE.subn("<PHONE_NUMBER>", text)
        found["phone"] += phones
        text = HOME_SLUG.sub(home, HOME.sub(home, text))
        if spoken and text:
            spans = sorted(self._names(text), reverse=True)
            before = len(text)
            for start, end in spans:
                if end > before:  # inside a span already taken out
                    continue
                text = f"{text[:start]}<PERSON>{text[end:]}"
                before = start
                found["person"] += 1
        return text


def _is_uuid(text: str) -> bool:
    return bool(re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", text))


def _forms(raw: str) -> set[str]:
    """A secret as the scanner read it in the log's JSON, and as the string it stands for: a
    key of several lines has its line ends escaped in the one and not in the other."""
    try:
        return {raw, json.loads(f'"{raw}"')}
    except ValueError:
        return {raw}


def _strings(data: bytes) -> Iterable[str]:
    """Every string of a log this module wrote, keys too, as what it stands for."""
    try:
        left = [json.loads(data)]
    except ValueError:
        left = [json.loads(line) for line in data.decode("utf-8").split("\n") if line]
    while left:
        value = left.pop()
        if isinstance(value, str):
            yield value
        elif isinstance(value, dict):
            yield from value
            left += value.values()
        elif isinstance(value, list):
            left += value


def _dump(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8", errors="replace"
    )


def _is_image(value: dict) -> bool:
    """A pasted image as an agent's log holds one: a block with the picture in it."""
    kind = str(value.get("type", ""))
    if kind in ("image", "input_image"):
        return True
    return kind == "file" and str(value.get("mime", "")).startswith("image/")


def presidio_names(score: float = 0.8) -> NameFinder:
    """People's names, by Presidio over spaCy's large English model: the `collect` dependency
    group has both."""
    try:
        import spacy  # noqa: F401
        from presidio_analyzer import AnalyzerEngine
        from presidio_analyzer.nlp_engine import NlpEngineProvider
    except ImportError as error:
        raise RedactionError(
            "redaction needs Presidio: run with `uv run --group collect ...`"
        ) from error
    engine = AnalyzerEngine(
        nlp_engine=NlpEngineProvider(
            nlp_configuration={
                "nlp_engine_name": "spacy",
                "models": [{"lang_code": "en", "model_name": "en_core_web_lg"}],
            }
        ).create_engine(),
        supported_languages=["en"],
    )

    @functools.lru_cache(maxsize=10_000)  # a log repeats its turns, some of them many times
    def names(text: str) -> list[tuple[int, int]]:
        spans = []
        for start, part in _parts(text):
            for one in engine.analyze(part, "en", entities=["PERSON"], score_threshold=score):
                if _name_like(part[one.start : one.end]):
                    spans.append((start + one.start, start + one.end))
        return spans

    return names


def _parts(text: str, most: int = 50_000) -> Iterable[tuple[int, str]]:
    """The text in pieces spaCy takes, cut at line ends, each with where it starts."""
    start = 0
    while start < len(text):
        end = min(start + most, len(text))
        if end < len(text) and (cut := text.rfind("\n", start, end)) > start:
            end = cut + 1
        yield start, text[start:end]
        start = end


def _name_like(found: str) -> bool:
    """Whether a find reads as a person's name and not as code, a product or a marker: one to
    four words of letters on one line, each capitalized as names are if it is at all."""
    if not re.fullmatch(
        r"[^\W\d_]+(?:['’.-][^\W\d_]*)*(?: [^\W\d_]+(?:['’.-][^\W\d_]*)*){0,3}", found
    ):
        return False
    words = found.split(" ")
    if all(word.lower() in NOT_PEOPLE for word in words):  # but Ray Doe is someone
        return False
    # PyTorch and AgentLoop.run aren't names; McCarthy, O'Neil and Jean-Luc are.
    if any(re.search(r"(?<!^Mc)(?<!^Mac)(?<=[a-z])[A-Z]|\.[a-z]", word) for word in words):
        return False
    return any(word[0].isupper() and not (word.isupper() and len(word) > 2) for word in words)


def trufflehog_secrets(command: str = "trufflehog") -> SecretFinder:
    """Secrets, by TruffleHog on this machine. It is told not to verify: no find leaves it.
    If it isn't installed this says so now, not after the first log has been fetched."""
    missing = "redaction needs TruffleHog on this machine: `brew install trufflehog`"
    if shutil.which(command) is None:
        raise RedactionError(missing)

    def secrets(data: bytes) -> list[tuple[str, str]]:
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "log.jsonl").write_bytes(data)
            try:
                done = subprocess.run(
                    [command, "filesystem", folder, "--json", "--no-verification",
                     "--no-update", "--results=verified,unknown,unverified"],
                    capture_output=True, timeout=600,
                )  # fmt: skip
            except FileNotFoundError as error:
                raise RedactionError(missing) from error
        if done.returncode != 0:  # never keep a log whose secrets weren't looked for
            raise RedactionError("TruffleHog couldn't read the log")
        out = []
        for line in done.stdout.decode("utf-8", errors="replace").splitlines():
            find = json.loads(line)
            kind = re.sub(r"\W", "", str(find.get("DetectorName") or "SECRET"))
            for raw in {find.get("Raw"), find.get("RawV2")} - {None, ""}:
                out.append((raw, kind))
        return out

    return secrets
