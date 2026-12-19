"""A judge reached through Claude Code (docs/judge-runner.md). No model is asked and Claude
Code isn't run: a stand-in for the `claude` command answers as a test tells it to, and keeps
what it was given."""

import json
import os
import stat
import sys
from pathlib import Path

import pytest
from test_judge_runner import FIXTURES

from comprehension_analysis import judge_claude_code, judge_runner
from comprehension_analysis.config import load_settings
from comprehension_analysis.converter import convert_transcript
from comprehension_analysis.judge_claude_code import (
    ALWAYS,
    NOT_HERE,
    NOT_SIGNED_IN,
    PASSED_ON,
    ClaudeCodeBackend,
    environment,
    login,
    plain,
    same_model,
    system_prompt,
)
from comprehension_analysis.judge_prompts import instructions
from comprehension_analysis.judge_readings import READINGS, Session, given, output_schema
from comprehension_analysis.judge_runner import (
    CALIBRATION,
    CANDIDATES,
    CLAUDE_CODE,
    DOCENT,
    TRIAL,
    Call,
    DocentBackend,
    RunError,
    plan_run,
    rendered,
    send_run,
)
from comprehension_analysis.judge_scoring import JudgeRun

HAIKU = CANDIDATES["claude-code-haiku-5.5"]
SONNET = CANDIDATES["claude-code-sonnet-5.5"]

# The stand-in: it does what `plan.json` beside it says, and writes what it was asked to
# `asked.jsonl`. An answer is picked by words its prompt holds; without one it answers a
# reading with empty lists, in the shape the reading asked for.
STAND_IN = """\
import json, os, sys, time
from pathlib import Path

here = Path(__file__).resolve().parent
plan = json.loads((here / "plan.json").read_text())
args = sys.argv[1:]
if args == ["--version"]:
    print(plan.get("version", "9.9.9") + " (Claude Code)")
    raise SystemExit(0)
if args == ["auth", "status"]:
    method = plan.get("signed_in", "claude.ai")
    status = {"loggedIn": method != "none", "authMethod": method, "email": "a@example.com"}
    print(json.dumps(status))
    raise SystemExit(0 if method != "none" else 1)

def value(flag):
    return args[args.index(flag) + 1]

prompt = sys.stdin.read()
system = Path(value("--system-prompt-file")).read_text()
asked = {"args": args, "prompt": prompt, "system": system, "cwd": os.getcwd()}
with (here / "asked.jsonl").open("a") as file:
    file.write(json.dumps({**asked, "env": dict(os.environ)}) + "\\n")
answer = next((a for a in plan.get("answers", []) if a["when"] in prompt), plan.get("else", {}))
time.sleep(answer.get("sleep", 0))
if "stderr" in answer:  # it stops before it asks
    print(answer["stderr"], file=sys.stderr)
    raise SystemExit(1)
if "raw" in answer:
    print(answer["raw"])
    raise SystemExit(0)
model = value("--model")
used = answer.get("models") or [model]
start = {
    "type": "system",
    "subtype": "init",
    "model": model,
    "tools": answer.get("tools", ["StructuredOutput"]),
    "mcp_servers": answer.get("servers", []),
}
events = [start]
result = {
    "type": "result",
    "subtype": answer.get("subtype", "success"),
    "is_error": bool(answer.get("is_error")),
    "result": answer.get("result", ""),
    "total_cost_usd": 0.0123,
    "usage": {
        "input_tokens": 12,
        "cache_creation_input_tokens": answer.get("written", 0),
        "cache_read_input_tokens": answer.get("read", 5000),
        "output_tokens": 40,
        "output_tokens_details": {"thinking_tokens": 25},
    },
    "modelUsage": {name: {"canonicalModel": name} for name in used},
}
if not result["is_error"] and not answer.get("no_answer"):
    schema = json.loads(value("--json-schema"))
    result["structured_output"] = answer.get("output", {key: [] for key in schema["properties"]})
    # The message that handed the answer in names the model that wrote it.
    handed = {"type": "tool_use", "name": "StructuredOutput", "input": {}}
    wrote = {"model": answer.get("writer", model), "content": [handed]}
    events.append({"type": "assistant", "message": wrote})
if answer.get("quiet"):  # a version that prints its result and no more
    events = []
print("a line that isn't an event")
for event in [*events, result]:
    print(json.dumps(event))
raise SystemExit(1 if result["is_error"] else 0)
"""


class StandIn:
    """The stand-in command in a folder of its own."""

    def __init__(self, folder: Path, **plan) -> None:
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        self.path = folder / "claude"
        self.path.write_text(f"#!{sys.executable}\n{STAND_IN}", encoding="utf-8")
        self.path.chmod(self.path.stat().st_mode | stat.S_IXUSR)
        self.plan(**plan)

    def plan(self, **plan) -> None:
        (self.folder / "plan.json").write_text(json.dumps(plan), encoding="utf-8")

    @property
    def asked(self) -> list[dict]:
        path = self.folder / "asked.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


@pytest.fixture
def claude(tmp_path) -> StandIn:
    return StandIn(tmp_path / "bin")


def _rows():
    rows, _ = convert_transcript(FIXTURES / "claude_code_subagents.jsonl")
    return rows


def _call(candidate, name: str, rows) -> Call:
    reading = READINGS[name]
    listed = given(reading, Session.of("s3", rows))
    return Call(
        "s3",
        reading,
        instructions(candidate.name, "v0", reading),
        listed.text,
        output_schema(reading),
        candidate.effort_for(reading),
    )


def _backend(claude: StandIn, folder: Path, candidate=HAIKU, **more) -> ClaudeCodeBackend:
    return ClaudeCodeBackend(candidate, "v0", folder, command=str(claude.path), **more)


def test_the_candidates_reached_through_claude_code():
    assert (HAIKU.via, HAIKU.model, HAIKU.role) == (
        CLAUDE_CODE,
        "claude-code/claude-haiku-5-5",
        TRIAL,
    )
    assert (SONNET.via, SONNET.model, SONNET.role) == (
        CLAUDE_CODE,
        "claude-code/claude-sonnet-5-5",
        CALIBRATION,
    )
    # Wherever one is picked, the page says how it is reached and what it is here for.
    assert HAIKU.note == "through Claude Code; a trial: not one of the spec's candidates"
    assert SONNET.note == "through Claude Code; calibration only: not eligible as the judge"
    # Every other candidate goes through Docent, as before, and says nothing of the way.
    others = [c for c in CANDIDATES.values() if c not in (HAIKU, SONNET)]
    assert {candidate.via for candidate in others} == {DOCENT}
    assert CANDIDATES["gpt-6.1-sol"].note == ""
    # Each has a first prompt version of its own, word for word the baseline.
    new = ("claude-code-haiku-5.5", "claude-code-sonnet-5.5", "claude-haiku-5.5", "gpt-6-luna")
    for name in new:
        for reading in READINGS.values():
            assert instructions(name, "v0", reading) == instructions("gpt-6.1-sol", "v0", reading)


def test_haiku_is_priced_by_the_length_of_the_prompt():
    cheap = CANDIDATES["claude-haiku-5.5"]
    assert (cheap.model, cheap.role) == ("openrouter/anthropic/claude-haiku-5.5", TRIAL)
    # Up to 100,000 tokens of prompt: $0.10 a million in, $0.50 out, $0.01 read from the cache.
    assert cheap.cost(100_000, 1_000) == pytest.approx(0.01 + 0.0005)
    assert cheap.cost(100_000, 0, cached_tokens=90_000) == pytest.approx(0.001 + 0.0009)
    # Over it, five times each, the cached part too.
    assert cheap.cost(200_000, 1_000) == pytest.approx(0.1 + 0.0025)
    assert cheap.cost(200_000, 0, cached_tokens=100_000) == pytest.approx(0.05 + 0.005)
    assert HAIKU.cost(200_000, 1_000) == cheap.cost(200_000, 1_000)


def test_a_call_is_one_run_of_claude_codes_print_mode(claude, tmp_path):
    rows = _rows()
    answer = {"turns": [{"message": "T0B4", "m5": "approval", "explanation": "Thanks [T0B4]."}]}
    claude.plan(answers=[{"when": "Human turns to label", "output": answer}])
    # What the pages' own process may hold: keys, a gateway, a provider. None is passed on.
    environ = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path / "home"),
        "LANG": "en_US.UTF-8",
        "HTTPS_PROXY": "http://proxy.example:8080",
        "CLAUDE_CONFIG_DIR": str(tmp_path / "setup"),
        "ANTHROPIC_API_KEY": "a-key",
        "ANTHROPIC_AUTH_TOKEN": "a-token",
        "ANTHROPIC_BASE_URL": "https://gateway.example",
        "CLAUDE_CODE_USE_BEDROCK": "1",
        "CLAUDE_CODE_EFFORT_LEVEL": "max",
        "CLAUDE_CODE_SIMPLE": "1",
        "DOCENT_API_KEY": "another-key",
        "HF_TOKEN": "a-third",
    }
    folder = (tmp_path / "run" / ".claude-code").resolve()
    backend = _backend(claude, folder, environ=environ, max_new_tokens=20_000)

    assert backend.upload({"s3": rows}, "revision") == 1
    call = _call(HAIKU, "m5", rows)
    (reply,) = backend.read([call])

    (asked,) = claude.asked
    written = folder / "session-1.txt"
    assert asked["args"] == [
        "-p",
        "--model",
        "claude-haiku-5-5",
        "--effort",
        "medium",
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
        str(written),
    ]
    # The session is the system prompt: Docent's words for a reading that cites, then the
    # session as Docent renders it. Every reading of the session opens with the same text.
    session = rendered("s3", rows, "revision")
    assert asked["system"] == system_prompt("s3", rows, "revision") == written.read_text()
    assert asked["system"].startswith(
        "You are tasked with analyzing transcripts of AI agent behavior."
    )
    assert "[T0B1:<RANGE>I understand the task</RANGE>]" in asked["system"]
    assert asked["system"].endswith(f"{session.rstrip()}\n") and "<|T0B0; role: user|>" in session
    # The instructions and the list are the prompt, laid out as Docent lays a request out.
    assert asked["prompt"] == f"{call.instructions}\n\n{call.units}"
    assert asked["prompt"].endswith("Human turns to label, in order: T0B4.")
    # Docent's own keyword is out of the schema: Claude Code turns away a word it doesn't know.
    schema = asked["args"][asked["args"].index("--json-schema") + 1]
    assert "citations" in json.dumps(call.schema) and "citations" not in schema
    assert json.loads(schema)["required"] == ["turns"]
    # It runs in the folder the sessions are written to, which only this user can open.
    assert asked["cwd"] == str(folder) and stat.S_IMODE(folder.stat().st_mode) == 0o700
    # Of the environment, the listed names and what every call is given, and no more.
    assert set(asked["env"]) - {"__CF_USER_TEXT_ENCODING", "LC_CTYPE"} == {
        "PATH",
        "HOME",
        "LANG",
        "HTTPS_PROXY",
        "CLAUDE_CONFIG_DIR",
        *ALWAYS,
        "CLAUDE_CODE_MAX_OUTPUT_TOKENS",
    }
    assert asked["env"]["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] == "20000"
    assert asked["env"]["DISABLE_COMPACT"] == "1"
    assert asked["env"]["ENABLE_CLAUDEAI_MCP_SERVERS"] == "false"
    assert not any(name.startswith(("ANTHROPIC_", "CLAUDE_CODE_USE_")) for name in PASSED_ON)

    assert reply.output == answer and reply.error is None
    # The log's input is the whole prompt, with the part read from the cache counted apart.
    assert reply.record == {
        "provider": "Claude Code",
        "input_tokens": 5012,
        "cached_tokens": 5000,
        "output_tokens": 40,
        "reasoning_tokens": 25,
        "cost_usd": 0.0123,
    }

    # A reading at high effort says so, and one with no list sends the instructions alone.
    detector = _call(HAIKU, "m4_detector", rows)
    backend.read([detector])
    assert claude.asked[1]["args"][3:5] == ["--effort", "high"]
    assert claude.asked[1]["prompt"] == detector.instructions

    # When the run ends, the sessions written for Claude Code go.
    backend.close()
    assert not folder.exists() and (tmp_path / "run").exists()


def test_what_claude_code_says_when_it_gives_no_answer(claude, tmp_path):
    rows = _rows()
    backend = _backend(claude, tmp_path / "written", minutes=0.02)
    backend.upload({"s3": rows}, "revision")
    call = _call(HAIKU, "m5", rows)

    def said(**answer) -> tuple[str | None, dict]:
        claude.plan(**{"else": answer})
        (reply,) = backend.read([call])
        assert reply.output is None
        return reply.error, dict(reply.record)

    # Its own error, as it gives it: a usage limit, a session too long, no login.
    limit = "API Error: Request rejected (429) · You've hit your session limit · resets 3pm"
    error, record = said(is_error=True, result=limit)
    assert error == f"Claude Code said: {limit}"
    assert record["provider"] == "Claude Code" and record["cost_usd"] == 0.0123
    assert said(is_error=True, result="Prompt is too long")[0] == (
        "Claude Code said: Prompt is too long"
    )
    # An answer that never took the shape asked for.
    assert said(no_answer=True)[0] == "Claude Code gave no answer in the shape asked for"
    assert said(no_answer=True, subtype="error_max_structured_output_retries")[0] == (
        "Claude Code gave no answer in the shape asked for (error_max_structured_output_retries)"
    )
    # It stopped before asking, and said why where it says such things.
    schema = 'Error: --json-schema is not a valid JSON Schema: unknown keyword: "citations"'
    error, record = said(stderr=f"a warning\n{schema}\n")
    assert error == f"Claude Code didn't ask the model: {schema}"
    assert record == {"provider": "Claude Code"}
    assert said(raw="not what it prints")[0] == (
        "Claude Code didn't ask the model: it ended with code 0"
    )
    assert said(raw='{"type": "system", "subtype": "init"}')[0] == (
        "Claude Code didn't ask the model: it ended with code 0"
    )
    # It ran with more than the request: a tool, or a server, that a judge isn't to have.
    server = {"name": "a-server", "status": "connected"}
    error, record = said(tools=["StructuredOutput", "Read"], servers=[server])
    assert error == (
        "Claude Code ran with more than the request: the tool Read, the MCP server a-server"
    )
    assert record["cost_usd"] == 0.0123
    # Another model wrote the answer: Claude Code passed the call on. Its labels aren't this
    # judge's, and the log names every model the call used.
    # (Claude Code's count of the call's usage is under the model it asked for.)
    error, record = said(writer="claude-haiku-4-5")
    assert error == "another model than claude-haiku-5-5 wrote the answer: claude-haiku-4-5"
    assert record["model"] == "claude-code/claude-haiku-4-5+claude-haiku-5-5"
    # Where nothing says who wrote it, any other model in the call's usage is enough.
    error, record = said(quiet=True, models=["claude-haiku-5-5", "claude-sonnet-5"])
    assert error == "Claude Code used another model than claude-haiku-5-5: claude-sonnet-5"
    assert record["model"] == "claude-code/claude-haiku-5-5+claude-sonnet-5"
    # It took too long.
    assert said(sleep=5)[0] == "Claude Code gave no answer within 0.02 minutes"

    # The same model under a dated name is the same model. A longer ID is another's.
    dated = "claude-haiku-5-5-20261015"
    claude.plan(**{"else": {"models": [dated], "writer": dated}})
    (reply,) = backend.read([call])
    assert reply.output == {"turns": []} and "model" not in reply.record
    assert same_model("claude-sonnet-5-20260609", "claude-sonnet-5")
    assert same_model("claude-sonnet-5[1m]", "claude-sonnet-5")
    assert not same_model("claude-sonnet-5-5", "claude-sonnet-5")
    assert not same_model("claude-sonnet-5-5-20261015", "claude-sonnet-5")
    assert not same_model("claude-sonnet-5", "claude-sonnet-5-5")
    # This judge's own answer stands where the call's usage shows another model beside it,
    # one Claude Code used for something of its own. The log still names both.
    claude.plan(**{"else": {"models": ["claude-haiku-5-5", "claude-helper-1"]}})
    (reply,) = backend.read([call])
    assert reply.output == {"turns": []} and reply.error is None
    assert reply.record["model"] == "claude-code/claude-haiku-5-5+claude-helper-1"
    # A version that prints its result and no more is read as before.
    claude.plan(**{"else": {"quiet": True}})
    (reply,) = backend.read([call])
    assert reply.output == {"turns": []} and reply.error is None

    # A session that wasn't written, or a command that has gone, fails that call alone.
    other = Call("s9", call.reading, call.instructions, call.units, call.schema, call.effort)
    replies = backend.read([call, other])
    assert [reply.error for reply in replies] == [
        None,
        "the session wasn't written for Claude Code to read",
    ]
    claude.path.unlink()
    (reply,) = backend.read([call])
    assert reply.output is None and reply.error.startswith("Claude Code couldn't be started")


def test_claude_code_has_to_be_here_and_signed_in(claude, tmp_path, monkeypatch):
    environ = {"PATH": os.environ["PATH"], "ANTHROPIC_API_KEY": "a-key"}
    found = login(str(claude.path), environ)
    assert (found.version, found.method, found.problem) == ("9.9.9", "claude.ai", "")
    assert found.on_a_plan and found.words == "Claude Code 9.9.9 is signed in with a Claude plan."
    # It is asked with the environment a call would have: the key isn't there to sign it in.
    assert "ANTHROPIC_API_KEY" not in environment(environ)

    claude.plan(signed_in="api_key")
    billed = login(str(claude.path), environ)
    assert not billed.on_a_plan and billed.words == (
        "Claude Code 9.9.9 is signed in with an API key, so each call is billed to that key's"
        " account."
    )
    claude.plan(signed_in="none")
    out = login(str(claude.path), environ)
    assert out.problem == NOT_SIGNED_IN and out.words == NOT_SIGNED_IN and not out.on_a_plan
    assert login(str(tmp_path / "nowhere" / "claude"), environ).problem == NOT_HERE
    assert login("claude", {"PATH": str(tmp_path)}).problem == NOT_HERE

    # A run doesn't start without it, and a candidate that goes through Docent isn't its to ask.
    settings = load_settings(env_file=tmp_path / "none.env", environ={"CA_DATA_DIR": str(tmp_path)})
    monkeypatch.setattr(judge_claude_code, "COMMAND", str(claude.path))
    with pytest.raises(RunError, match="isn't signed in on this computer"):
        ClaudeCodeBackend.connect(settings, HAIKU, "v0", folder=tmp_path / "written")
    assert not (tmp_path / "written").exists()
    with pytest.raises(RunError, match="gpt-6.1-sol isn't reached through Claude Code"):
        ClaudeCodeBackend(CANDIDATES["gpt-6.1-sol"], "v0", tmp_path / "written")


def _plan(tmp_path, monkeypatch, candidate=HAIKU):
    (tmp_path / "messages").mkdir(exist_ok=True)
    _rows().to_parquet(tmp_path / "messages" / "s3.parquet", index=False)
    environ = {"CA_DATA_DIR": str(tmp_path / "data")}  # no Docent key: none is needed
    settings = load_settings(env_file=tmp_path / "none.env", environ=environ)

    def never(*args, **more):
        raise AssertionError("a judge reached through Claude Code went to Docent")

    monkeypatch.setattr(DocentBackend, "connect", never)
    plan = plan_run(settings, candidate, "v0", ["s3"], "own", messages=tmp_path / "messages")
    return plan, settings


def test_a_run_goes_through_claude_code_and_docent_is_sent_nothing(claude, tmp_path, monkeypatch):
    answer = {"turns": [{"message": "T0B4", "m5": "approval", "explanation": "Thanks [T0B4]."}]}
    m5 = instructions(HAIKU.name, "v0", READINGS["m5"])
    claude.plan(answers=[{"when": m5, "output": answer}])
    monkeypatch.setattr(judge_claude_code, "COMMAND", str(claude.path))
    plan, settings = _plan(tmp_path, monkeypatch)
    heard = []

    outcome, folder = send_run(plan, settings, folder=tmp_path / "out", say=heard.append)

    assert heard[:2] == [
        "Claude Code 9.9.9 is signed in with a Claude plan. Nothing is uploaded to Docent.",
        "1 sessions written for Claude Code to read.",
    ]
    assert not outcome.failed and outcome.calls == len(claude.asked)
    run = JudgeRun.read_from(folder)
    assert run.labels["s3"][("m5", "main:4")] == "approval"
    about = json.loads((folder / "run.json").read_text())
    assert (about["candidate"], about["model"], about["via"]) == (
        "claude-code-haiku-5.5",
        "claude-code/claude-haiku-5-5",
        "claude-code",
    )
    assert about["collection_id"] is None and about["collection_url"] == ""
    assert about["claude_code"] == {"version": "9.9.9", "signed_in": "claude.ai"}
    assert about["finished"] and about["failed"] == [] and "error" not in about
    # Every call was asked with the one session's text in front, by the model's own ID.
    assert {asked["system"] for asked in claude.asked} == {
        system_prompt("s3", plan.sessions["s3"], settings.swe_chat_revision)
    }
    assert {asked["args"][2] for asked in claude.asked} == {"claude-haiku-5-5"}
    # The log has who served each call and what Claude Code said it cost. A reading with
    # nothing to ask is in the log too, and was served by no one.
    log = run.log[run.log["provider"].notna()]
    assert len(log) == len(claude.asked) < len(run.log)
    assert set(log["provider"]) == {"Claude Code"} and set(log["cost_usd"]) == {0.0123}
    assert set(log["model"]) == {"claude-code/claude-haiku-5-5"}
    assert set(log["input_tokens"]) == {5012} and set(log["cached_tokens"]) == {5000}
    # The sessions written for it are gone, and the run's own files are in their place.
    assert not (folder / ".claude-code").exists() and (folder / "outputs.jsonl").exists()


def test_a_run_that_claude_code_cant_start_says_so_and_writes_nothing(
    claude, tmp_path, monkeypatch
):
    claude.plan(signed_in="none")
    monkeypatch.setattr(judge_claude_code, "COMMAND", str(claude.path))
    plan, settings = _plan(tmp_path, monkeypatch)

    with pytest.raises(RunError, match="isn't signed in on this computer"):
        send_run(plan, settings, folder=tmp_path / "out")
    assert not (tmp_path / "out").exists() and not claude.asked
    # It has no Docent collection to be sent in.
    claude.plan()
    with pytest.raises(RunError, match="is reached through Claude Code, not through Docent"):
        send_run(plan, settings, collection_id="a-collection", folder=tmp_path / "out")


def test_a_usage_limit_fails_the_calls_it_meets_and_the_run_still_ends(
    claude, tmp_path, monkeypatch
):
    limit = "You've hit your session limit · resets 3pm"
    claude.plan(**{"else": {"is_error": True, "result": limit}})
    monkeypatch.setattr(judge_claude_code, "COMMAND", str(claude.path))
    plan, settings = _plan(tmp_path, monkeypatch, SONNET)

    outcome, folder = send_run(plan, settings, folder=tmp_path / "out", say=lambda line: None)

    about = json.loads((folder / "run.json").read_text())
    assert {failure["error"] for failure in about["failed"]} == {f"Claude Code said: {limit}"}
    assert about["finished"] and not (folder / ".claude-code").exists()
    assert {asked["args"][2] for asked in claude.asked} == {"claude-sonnet-5-5"}
    assert len(outcome.failed) == len(claude.asked) > 0


def test_the_command_checks_claude_code_and_runs_through_it(claude, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(judge_claude_code, "COMMAND", str(claude.path))
    (tmp_path / "messages").mkdir()
    _rows().to_parquet(tmp_path / "messages" / "s3.parquet", index=False)
    monkeypatch.setenv("CA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("DOCENT_API_KEY", raising=False)
    argv = ["run-judge", "s3", "--candidate", "claude-code-haiku-5.5", "--prompts", "v0"]
    argv += ["--messages", str(tmp_path / "messages")]

    monkeypatch.setattr(sys, "argv", [*argv, "--check"])
    judge_runner.main()
    assert capsys.readouterr().out.strip() == "Claude Code 9.9.9 is signed in with a Claude plan."
    assert not claude.asked

    out_dir = tmp_path / "out"
    monkeypatch.setattr(sys, "argv", [*argv, "--episodes", "own", "--yes", "--out", str(out_dir)])
    judge_runner.main()
    out = capsys.readouterr().out
    assert "a Claude plan isn't charged by the call" in out
    assert "1 sessions written for Claude Code to read." in out
    assert json.loads((out_dir / "run.json").read_text())["via"] == "claude-code"
