"""A judge reached through Claude Code, on this machine (docs/judge-runner.md).

The runner's first way to a model is hosted Docent. This is the second: each call is one run
of Claude Code's print mode under the login Claude Code already has here. A session goes to
Anthropic and nowhere else. Docent is sent nothing, which is what the PI's rule for people's
own sessions asks (#134), and a Claude plan isn't charged by the call.

    claude -p --model MODEL --effort EFFORT --tools "" --disallowedTools "mcp__*"
        --strict-mcp-config --setting-sources "" --no-session-persistence
        --output-format stream-json --verbose --json-schema SCHEMA
        --system-prompt-file SESSION

with the reading's instructions and its list of units on the command's input. What each
part is for:

- The session is the system prompt, and the instructions are the prompt. A session's ten
  readings then open with the same text, which Anthropic's prompt cache keeps between calls:
  every reading after a session's first reads it from the cache. The system prompt opens
  with Docent's own words for a reading that cites, so citations come back in the form the
  pages read.
- No tools, no MCP servers, no settings files and none of the person's own instruction
  files: the judge is given the request, and nothing of the machine it runs on. Signed in
  with a Claude plan, Claude Code also fetches the connectors of the person's claude.ai
  account, and those are turned off too (`ENABLE_CLAUDEAI_MCP_SERVERS`).
- No session is saved. A judge's call doesn't join the Claude Code sessions under
  ~/.claude/projects, which the pages find sessions in.
- Nothing is ever shortened to fit (`DISABLE_COMPACT`). Claude Code summarizes a long
  conversation to make room, and a judge has to be shown the session whole: one too long
  for the model fails with Claude Code's own "Prompt is too long".
- The command is given a short list of this process's environment and no more
  (`PASSED_ON`). In print mode Claude Code uses `ANTHROPIC_API_KEY` whenever it is set, and
  a gateway or a cloud provider set there takes the calls the same way: each would move the
  calls, and the bill, away from the login.
- What it prints is read as events, a line each, because two of them say what its one
  result doesn't. The first says what the model was given: a call that ran with a tool or
  an MCP server after all is failed. And the message that hands the answer in names the
  model that wrote it: Claude Code can pass a request it has flagged on to another model,
  and labels by another model aren't this candidate's.

Read against Claude Code 2.1.337 and its documentation on Dec 7, 2026. Its own notes say
`--bare` is to become print mode's default, and bare mode doesn't use a plan's login: if a
later version signs no one in here, that is where to look.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from comprehension_analysis.config import Settings
from comprehension_analysis.judge_runner import (
    CLAUDE_CODE,
    MAX_NEW_TOKENS,
    Call,
    Candidate,
    Reply,
    RunError,
    _brief,
    _context,
)

COMMAND = "claude"
PROVIDER = "Claude Code"  # who served a call, in the run's log
MINUTES = 30.0  # how long one call may take
WORKERS = 4  # how many calls go at once: one reading's, each for another session
ANSWER = "StructuredOutput"  # Claude Code's own tool, which an answer in a shape goes through
# What may follow a model's ID in a name for the same model: the date of a release of it,
# and a note of its window. A longer ID is another model's.
SUFFIX = re.compile(r"(-\d{8})?(\[\w+\])?")
# What the command gets of this process's environment: where it and its login are, the
# language, and the way through a proxy. Nothing that names another key, endpoint or
# provider is on the list.
PASSED_ON = (
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "SHELL",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TMPDIR",
    "TZ",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "no_proxy",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "NODE_EXTRA_CA_CERTS",
    "XDG_CONFIG_HOME",
    "XDG_RUNTIME_DIR",
    "CLAUDE_CONFIG_DIR",  # which of the person's Claude Code setups: theirs to choose
    "CLAUDE_CODE_OAUTH_TOKEN",  # a plan's login as a saved token (claude setup-token)
)
# What every call is given on top: see the notes at the top.
ALWAYS = {
    "DISABLE_COMPACT": "1",
    "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1",
    "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
    "ENABLE_CLAUDEAI_MCP_SERVERS": "false",  # none of the claude.ai account's connectors
    "DISABLE_AUTOUPDATER": "1",  # one version of Claude Code from a run's first call to its last
}
# How Claude Code names the way it is signed in (`claude auth status`), in the pages' words.
SIGNED_IN = {
    "claude.ai": "with a Claude plan",
    "oauth_token": "with a Claude plan, by a saved token",
    "api_key": "with an API key, so each call is billed to that key's account",
    "api_key_helper": "with an API key, so each call is billed to that key's account",
    "third_party": "through a cloud provider, which bills each call",
}
PLAN = ("claude.ai", "oauth_token")  # the ways that draw on a plan's usage
# The Claude desktop app has Claude Code in it and doesn't put the command in a terminal:
# someone who has only used it there has sessions on the machine and no `claude`.
NOT_HERE = (
    "The claude command wasn't found on this computer. The Claude desktop app doesn't include"
    " it. Install Claude Code for the terminal (code.claude.com/docs/en/setup), run claude in"
    " a new terminal window to sign in, then reload this page."
)
NOT_SIGNED_IN = (
    "Claude Code isn't signed in on this computer. Run claude in a terminal to sign in, then"
    " reload this page."
)


def environment(
    environ: Mapping[str, str] | None = None,
    max_new_tokens: int = MAX_NEW_TOKENS,
    more: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """What the command runs with: the listed part of `environ` (this process's own, unless
    given), what every call is given, and `more`, which only a test has a use for."""
    environ = os.environ if environ is None else environ
    kept = {name: environ[name] for name in PASSED_ON if environ.get(name)}
    return {
        **kept,
        **ALWAYS,
        "CLAUDE_CODE_MAX_OUTPUT_TOKENS": str(max_new_tokens),
        **(more or {}),
    }


@dataclass(frozen=True)
class Login:
    """Whether Claude Code can be asked here, and how it is signed in."""

    version: str = ""  # empty: the command isn't on this machine
    method: str = ""  # as `claude auth status` names it; none: not signed in
    problem: str = ""  # why it can't be asked, in a sentence; empty when it can

    @property
    def on_a_plan(self) -> bool:
        """Whether its calls draw on a Claude plan's usage, where a key is billed instead."""
        return self.method in PLAN

    @property
    def words(self) -> str:
        """The login in a sentence."""
        if self.problem:
            return self.problem
        how = SIGNED_IN.get(self.method) or f"({self.method})"
        return f"Claude Code {self.version} is signed in {how}."


def _run(command: Sequence[str], env: Mapping[str, str], seconds: float, **more):
    return subprocess.run(
        list(command),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=seconds,
        env=dict(env),
        check=False,
        **more,
    )


def login(
    command: str | None = None,
    environ: Mapping[str, str] | None = None,
    more: Mapping[str, str] | None = None,
) -> Login:
    """Ask Claude Code whether it is here and signed in, with the environment a call would
    have. No model is asked, and nothing of the account is kept but the way it is signed
    in."""
    command = command or COMMAND
    env = environment(environ, more=more)
    if shutil.which(command, path=env.get("PATH")) is None:
        return Login(problem=NOT_HERE)
    try:
        version = _run([command, "--version"], env, 20).stdout.strip().split(" ")[0]
        status = json.loads(_run([command, "auth", "status"], env, 20).stdout or "{}")
    except (OSError, subprocess.TimeoutExpired, ValueError) as error:
        why = _brief(getattr(error, "strerror", None) or type(error).__name__)
        return Login(problem=f"Couldn't check whether Claude Code is signed in ({why}).")
    method = str(status.get("authMethod") or "none") if isinstance(status, dict) else "none"
    if not isinstance(status, dict) or not status.get("loggedIn") or method == "none":
        return Login(version, "none", NOT_SIGNED_IN)
    return Login(version, method)


def plain(schema: object) -> object:
    """A reading's schema without Docent's own keyword. Claude Code checks a schema strictly
    and turns away one with a word it doesn't know."""
    if isinstance(schema, dict):
        return {key: plain(value) for key, value in schema.items() if key != "citations"}
    if isinstance(schema, list):
        return [plain(value) for value in schema]
    return schema


def system_prompt(session_id: str, rows: pd.DataFrame, revision: str) -> str:
    """What a session's every reading opens with: Docent's words for a reading that cites,
    then the session as Docent renders it, which is how a judge reached through Docent is
    shown it."""
    context = _context(session_id, rows, revision)
    return f"{context.get_system_message(interactive=False)}\n\n{context.to_str().rstrip()}\n"


def same_model(name: str, model: str) -> bool:
    """Whether a name Claude Code gives a model is `model`'s: its ID, with or without the
    date of a release after it. `claude-sonnet-5-5` isn't `claude-sonnet-5`."""
    return name.startswith(model) and SUFFIX.fullmatch(name[len(model) :]) is not None


def _extras(events: Sequence[Mapping]) -> list[str]:
    """What a call ran with beyond the request, by Claude Code's own account as it started:
    a tool other than the one an answer goes through, or an MCP server."""
    for event in events:
        if (event.get("type"), event.get("subtype")) != ("system", "init"):
            continue
        tools = event.get("tools") if isinstance(event.get("tools"), list) else []
        servers = event.get("mcp_servers") if isinstance(event.get("mcp_servers"), list) else []
        names = [server.get("name") if isinstance(server, dict) else server for server in servers]
        return [
            *(f"the tool {tool}" for tool in sorted(map(str, tools)) if tool != ANSWER),
            *(f"the MCP server {name}" for name in sorted(map(str, names))),
        ]
    return []


def _writer(events: Sequence[Mapping]) -> str | None:
    """The model that wrote a call's answer: the one whose message last handed in an answer
    in the shape asked for. None when no event says."""
    for event in reversed(events):
        message = event.get("message") if event.get("type") == "assistant" else None
        blocks = message.get("content") if isinstance(message, dict) else None
        for block in blocks if isinstance(blocks, list) else []:
            handed = isinstance(block, dict) and block.get("type") == "tool_use"
            if handed and block.get("name") == ANSWER:
                return str(message.get("model") or "") or None
    return None


def asked(call: Call) -> str:
    """What follows the session: the instructions, then the list of units, a blank line
    between them as Docent lays a request out."""
    return call.instructions if not call.units.strip() else f"{call.instructions}\n\n{call.units}"


class ClaudeCodeBackend:
    """Sends a reading's calls to Claude Code on this machine, a run of its print mode for
    each session."""

    collection_id = None  # no Docent collection holds this run
    url = ""

    def __init__(
        self,
        candidate: Candidate,
        version: str,
        folder: Path,
        *,
        max_new_tokens: int = MAX_NEW_TOKENS,
        command: str | None = None,
        environ: Mapping[str, str] | None = None,
        more: Mapping[str, str] | None = None,
        workers: int = WORKERS,
        minutes: float = MINUTES,
    ) -> None:
        if candidate.via != CLAUDE_CODE:
            raise RunError(f"{candidate.name} isn't reached through Claude Code")
        # The command runs in the folder, so the folder is named from the root.
        self.candidate, self.version, self.folder = candidate, version, Path(folder).resolve()
        self.model = candidate.model.split("/", 1)[1]  # as Claude Code names it
        self.command = command or COMMAND
        self.env = environment(environ, max_new_tokens, more)
        self.workers, self.minutes = max(1, workers), minutes
        self.login = Login()
        self.prompts: dict[str, Path] = {}

    @classmethod
    def connect(
        cls,
        settings: Settings,
        candidate: Candidate,
        version: str,
        *,
        folder: Path,
        max_new_tokens: int = MAX_NEW_TOKENS,
    ) -> ClaudeCodeBackend:
        """The backend for a run, once Claude Code has said it is here and signed in.
        `folder` is where the sessions are written for it: a folder of the run's own, in
        the data folder, outside every repository."""
        backend = cls(candidate, version, folder, max_new_tokens=max_new_tokens)
        backend.login = login(backend.command)
        if backend.login.problem:
            raise RunError(backend.login.problem)
        return backend

    def about(self) -> dict:
        """What a run's record keeps of how it was asked."""
        return {"version": self.login.version, "signed_in": self.login.method}

    def upload(self, sessions: Mapping[str, pd.DataFrame], revision: str) -> int:
        """Write each session where Claude Code reads its system prompt from. Nothing leaves
        the machine here. Returns how many were written."""
        self.folder.mkdir(parents=True, exist_ok=True)
        self.folder.chmod(0o700)
        for number, (session_id, rows) in enumerate(sessions.items(), 1):
            path = self.folder / f"session-{number}.txt"
            path.write_text(system_prompt(session_id, rows, revision), encoding="utf-8")
            self.prompts[session_id] = path
        return len(sessions)

    def close(self) -> None:
        """Take away the sessions written for Claude Code."""
        self.prompts.clear()
        shutil.rmtree(self.folder, ignore_errors=True)

    def read(self, calls: Sequence[Call]) -> list[Reply]:
        with ThreadPoolExecutor(max_workers=min(self.workers, max(1, len(calls)))) as pool:
            return list(pool.map(self._ask, calls))

    def _ask(self, call: Call) -> Reply:
        prompt = self.prompts.get(call.session_id)
        if prompt is None:
            return Reply(None, "the session wasn't written for Claude Code to read")
        command = [
            self.command,
            "-p",
            "--model",
            self.model,
            "--effort",
            call.effort,
            "--tools",
            "",
            "--disallowedTools",
            "mcp__*",
            "--strict-mcp-config",
            "--setting-sources",
            "",
            "--no-session-persistence",
            "--output-format",
            "stream-json",
            "--verbose",
            "--json-schema",
            json.dumps(plain(call.schema)),
            "--system-prompt-file",
            str(prompt),
        ]
        try:
            done = _run(command, self.env, self.minutes * 60, input=asked(call), cwd=self.folder)
        except subprocess.TimeoutExpired:
            return Reply(
                None,
                f"Claude Code gave no answer within {self.minutes:g} minutes",
                {"provider": PROVIDER},
            )
        except OSError as error:
            return Reply(None, f"Claude Code couldn't be started: {_brief(error.strerror)}")
        return self._reply(done)

    def _reply(self, done: subprocess.CompletedProcess) -> Reply:
        """What a run of the command printed, as a reply. Once it has got as far as asking
        it prints events, a line each, and the last is its result; before that, a line on
        its other output says why not."""
        events = []
        for line in done.stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue  # a line that isn't an event
            if isinstance(event, dict):
                events.append(event)
        said = next((event for event in reversed(events) if event.get("type") == "result"), None)
        if said is None:
            lines = [line.strip() for line in done.stderr.splitlines() if line.strip()]
            why = _brief(lines[-1]) if lines else f"it ended with code {done.returncode}"
            return Reply(None, f"Claude Code didn't ask the model: {why}", {"provider": PROVIDER})
        writer = _writer(events)
        record = self._record(said, writer)
        if said.get("is_error"):
            why = said.get("result") or said.get("terminal_reason") or said.get("subtype")
            return Reply(None, f"Claude Code said: {_brief(why) or 'the call failed'}", record)
        output = said.get("structured_output")
        if not isinstance(output, dict):
            kind = said.get("subtype")
            more = f" ({kind})" if kind and kind != "success" else ""
            return Reply(None, f"Claude Code gave no answer in the shape asked for{more}", record)
        extras = _extras(events)
        if extras:  # the judge is given the request, and nothing else
            why = f"Claude Code ran with more than the request: {', '.join(extras)}"
            return Reply(None, why, record)
        # Claude Code can pass a call on to another model. Labels another model wrote, or
        # may have written, aren't this candidate's.
        others = self._others(said)
        if writer is not None and not same_model(writer, self.model):
            why = f"another model than {self.model} wrote the answer: {writer}"
            return Reply(None, why, record)
        if writer is None and others:
            return Reply(
                None,
                f"Claude Code used another model than {self.model}: {', '.join(others)}",
                record,
            )
        return Reply(output, None, record)

    def _others(self, said: Mapping) -> list[str]:
        """The models a call used that aren't this candidate's, as Claude Code names them.
        A model goes by its ID, with or without a date after it."""
        used = said.get("modelUsage")
        others = []
        for name, entry in (used if isinstance(used, dict) else {}).items():
            canonical = entry.get("canonicalModel") if isinstance(entry, dict) else None
            if not any(same_model(str(found), self.model) for found in (name, canonical) if found):
                others.append(str(name))
        return sorted(others)

    def _record(self, said: Mapping, writer: str | None = None) -> dict:
        """What Claude Code reports of a call, in the run log's columns. The input is every
        token of the prompt, with the part read from the cache counted apart, and the cost
        is Claude Code's own figure at list price. `writer` is the model that wrote the
        answer, where an event said."""
        usage = said.get("usage") if isinstance(said.get("usage"), dict) else {}

        def count(name: str) -> int:
            return int(usage.get(name) or 0)

        read = count("cache_read_input_tokens")
        record: dict = {
            "provider": PROVIDER,
            "input_tokens": count("input_tokens") + count("cache_creation_input_tokens") + read,
            "cached_tokens": read,
            "output_tokens": count("output_tokens"),
        }
        details = usage.get("output_tokens_details")
        if isinstance(details, dict) and details.get("thinking_tokens") is not None:
            record["reasoning_tokens"] = int(details["thinking_tokens"])
        if isinstance(said.get("total_cost_usd"), int | float):
            record["cost_usd"] = float(said["total_cost_usd"])
        if self._others(said) or (writer and not same_model(writer, self.model)):
            # Another model took part: the log names every model the call used.
            used = said.get("modelUsage") if isinstance(said.get("modelUsage"), dict) else {}
            names = {str(name) for name in used} | ({writer} if writer else set())
            record["model"] = f"{CLAUDE_CODE}/{'+'.join(sorted(names))}"
        return record
