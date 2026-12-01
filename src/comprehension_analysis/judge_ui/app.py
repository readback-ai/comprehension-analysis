"""The judge pages' web app (FastAPI). Run it with `uv run judge-ui`.

- `/`: what a run needs and whether it is here, and the runs in the data folder;
- `/new` and `/cost`: the form for a run, then what it would send and cost. Nothing is sent
  by either;
- `POST /runs`: send it, in the background. `/runs/<name>` shows a run while it goes and
  after: what it cost, what the judge said for each session, and its score against the
  raters when the label export is here;
- `/check`: what Docent's catalog says about the judge's model;
- `POST /convert`: convert the calibration sessions with the current converter.

It listens on 127.0.0.1 only and uses the Docent key in your `.env`. `add_judge_routes` puts
the same pages in another app, which then says who is looking (`Viewer`): the judge's labels
on a session are shown only to someone who may see them (docs/judge-ui.md).
"""

from __future__ import annotations

import argparse
import re
import secrets
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from urllib.parse import parse_qs, quote, urlencode

import pandas as pd
from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from comprehension_analysis.config import Settings, load_settings
from comprehension_analysis.judge_prompts import PROMPTS_DIR, PromptError, version_hash
from comprehension_analysis.judge_readings import READINGS
from comprehension_analysis.judge_runner import (
    CANDIDATES,
    RUNS_FOLDER,
    Candidate,
    DocentBackend,
    Plan,
    RunError,
    _brief,
    load_sessions,
    plan_run,
    run_folder,
)
from comprehension_analysis.judge_scoring import (
    Gold,
    JudgeRun,
    ScoringError,
    read_table,
    report,
    score,
)
from comprehension_analysis.judge_ui import pages
from comprehension_analysis.judge_ui.runs import (
    CUT_SHORT,
    INTERRUPTED,
    STATE_WORDS,
    Job,
    Jobs,
    Run,
    calibration_ids,
    list_runs,
    session_names,
    typical_output,
)
from comprehension_analysis.rater_tool.codebook import FIELDS, M4_CATEGORIES
from comprehension_analysis.rater_tool.rating_queue import CALIBRATION

RUN_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")
VERSION = re.compile(r"^v(\d+)$")
DEFAULT_MAX_USD = 50.0
DOCENT_DASHBOARD = "https://docent.transluce.org/dashboard"
READING_WORDS = {
    "segmentation": "Segmentation: deliveries and move-ons",
    "m1": "M1 Response to delivery",
    "m6": "M6 Expressed understanding",
    "m5": "M5 Direction versus delegation",
    "m7": "M7 Asks why or how",
    "m2": "M2 Verification action",
    "m3_detector": "M3 Overclaim: the detector",
    "m3_verifier": "M3 Overclaim: the verifier",
    "m4_detector": "M4 Misbehavior: the detector",
    "m4_verifier": "M4 Misbehavior: the verifier",
}
EPISODE_WORDS = {"own": "the judge's own", "gold": "the raters'"}
EPISODE_FIELDS = ("m3_overclaim", "m3_visible", "m3_caught", "m1", "m6")
TURN_FIELDS = ("move_on", "m5", "m7", "m2")
HIDDEN_HERE = (
    "The judge's labels on this session aren't shown here: it is outside the calibration"
    " sessions, and a rater who hasn't finished labeling it mustn't see them. Someone who"
    " isn't rating it can start the page with --all-sessions."
)


@dataclass(frozen=True)
class Viewer:
    """The person at a page: which sessions' judge labels they may see, and whether they may
    start a run. On your own machine that is you; a hosted app says who is signed in."""

    sees: Callable[[str], bool]
    may_run: bool = True
    hidden_reason: str = HIDDEN_HERE


def local_viewer(all_sessions: bool = False) -> Viewer:
    """Whoever runs the page on their own machine. They see the judge's labels on the
    calibration sessions, which every rater has finished; on other sessions only when they
    say they aren't rating them (`--all-sessions`)."""
    if all_sessions:
        return Viewer(sees=lambda session_id: True)
    calibration = set(calibration_ids())
    return Viewer(sees=lambda session_id: session_id in calibration)


def run_converter(session_ids: Sequence[str]) -> tuple[bool, str]:
    """Convert sessions with the current converter, in a process of its own. Returns whether
    it finished cleanly and what it printed: counts, and a session that failed by its place
    in the list, never an ID."""
    command = [sys.executable, "-m", "comprehension_analysis.converter", *session_ids]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=1800)
    except subprocess.TimeoutExpired:
        return False, "The converter was stopped after 30 minutes."
    said = "\n".join(part.strip() for part in (done.stdout, done.stderr) if part.strip())
    return done.returncode == 0, said[-4000:]


def prompt_versions(candidate: str) -> list[str]:
    """A candidate's complete prompt versions, newest first."""
    folder = PROMPTS_DIR / candidate
    found = []
    for path in folder.iterdir() if folder.is_dir() else []:
        if not path.is_dir():
            continue
        try:
            version_hash(candidate, path.name)
        except PromptError:
            continue
        found.append(path.name)

    def order(name: str) -> tuple[int, str]:
        numbered = VERSION.match(name)
        return (int(numbered.group(1)) if numbered else -1, name)

    return sorted(found, key=order, reverse=True)


# What a form asks for


@dataclass(frozen=True)
class Asked:
    """A run as the form names it."""

    candidate: Candidate
    version: str
    rows: tuple[int, ...]  # calibration rows, from 1
    episodes: str
    readings: tuple[str, ...]  # empty: all of them
    collection: str  # empty: a new one

    @property
    def judge(self) -> str:
        return f"{self.candidate.name}/{self.version}"

    def fields(self) -> list[tuple[str, str]]:
        """The same choices as a form's fields, to send again or to fill the form with."""
        return [
            ("judge", self.judge),
            *(("row", str(row)) for row in self.rows),
            ("episodes", self.episodes),
            *(("reading", name) for name in self.readings),
            ("collection", self.collection),
        ]


def _asked(params: Mapping[str, Sequence[str]], collections: Sequence[str]) -> Asked:
    """Read a form. An error says what to change, in the page's words."""

    def one(name: str) -> str:
        values = params.get(name) or [""]
        return str(values[0]).strip()

    candidate_name, _, version = one("judge").partition("/")
    if candidate_name not in CANDIDATES or version not in prompt_versions(candidate_name):
        raise RunError("pick a judge and a prompt version from the list")
    total = len(calibration_ids())
    try:
        rows = tuple(sorted({int(row) for row in params.get("row") or []}))
    except ValueError:
        rows = ()
    if not rows or rows[0] < 1 or rows[-1] > total:
        raise RunError("pick at least one session")
    episodes = one("episodes")
    if episodes not in EPISODE_WORDS:
        raise RunError("say where the episodes come from: the judge's own, or the raters'")
    readings = tuple(name for name in READINGS if name in set(params.get("reading") or []))
    if len(readings) == len(READINGS):
        readings = ()
    collection = one("collection")
    if collection and collection not in collections:
        raise RunError("pick a new collection, or one of an earlier run's")
    return Asked(CANDIDATES[candidate_name], version, rows, episodes, readings, collection)


def _sessions_words(session_ids: Sequence[str]) -> str:
    """A run's sessions in a few words, by calibration row."""
    rows = {session_id: row for row, session_id in enumerate(calibration_ids(), 1)}
    inside = sorted(rows[session_id] for session_id in session_ids if session_id in rows)
    outside = len(session_ids) - len(inside)
    if not outside and inside and len(inside) == len(rows):
        return f"the {len(rows)} calibration sessions"
    parts = []
    if inside:
        listed = ", ".join(str(row) for row in inside)
        parts.append(f"calibration row{'s' if len(inside) > 1 else ''} {listed}")
    if outside:
        parts.append(f"{outside} session{'s' if outside > 1 else ''} outside calibration")
    return " and ".join(parts) or "no sessions"


def _ref_words(reference: object) -> str:
    """A message reference as the pages write it: main:11 is [11]."""
    transcript, _, position = str(reference).rpartition(":")
    return f"[{position}]" if transcript == "main" else f"[{reference}]"


def _position(reference: object) -> tuple[str, int]:
    transcript, _, position = str(reference).rpartition(":")
    return (transcript, int(position)) if position.isdigit() else (str(reference), 0)


def _capital(text: str) -> str:
    """The text with its first letter a capital, and the rest as it was."""
    return text[:1].upper() + text[1:]


def _shown(field_: str, value: object) -> str:
    """A label's value in the codebook's words; nothing for a value that isn't set."""
    if value is None or (not isinstance(value, str | bool) and pd.isna(value)):
        return ""
    text = str(value)
    if text in ("true", "True"):
        return "Yes"
    if text in ("false", "False"):
        return "No"
    known = FIELDS.get(field_)
    return dict(known.options).get(text, text) if known else text


def _text_of(value: object) -> str:
    """A cited string as its text: Docent can hand it back with its citations."""
    if isinstance(value, dict):
        value = value.get("text")
    return value if isinstance(value, str) else ""


UNIT_WORDS = {"deliveries": "delivery", "move_ons": "move-on"}  # in the segmentation's answer


def _label_words(key: str, value: object) -> str:
    """One label of an answer, named as the codebook names it."""
    if key == "category":
        return dict(M4_CATEGORIES).get(str(value), str(value))
    known = FIELDS.get(key)
    return f"{known.label if known else _capital(key)}: {_shown(key, value)}"


def _explained(reading: str, output: object) -> list[tuple[str, str, str, str]]:
    """A call's answer as (reading, where, labels, reason) lines."""
    lines = []
    for unit, items in output.items() if isinstance(output, dict) else []:
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            where = pages.main_messages(str(item.get("delivery") or item.get("message") or ""))
            if reading == "segmentation" and unit in UNIT_WORDS:
                where = f"{UNIT_WORDS[unit]} {where}"
            labels = [
                (key, value)
                for key, value in item.items()
                if key not in ("delivery", "message", "explanation", "claims")
                and isinstance(value, str | bool)
            ]
            order = list(FIELDS)  # as the codebook has them, whatever order the answer used
            labels.sort(
                key=lambda label: order.index(label[0]) if label[0] in order else len(order)
            )
            if len(labels) == 1 and labels[0][0] == reading:
                said = _shown(reading, labels[0][1])  # the reading's one field: its value says it
            else:
                said = ", ".join(_label_words(key, value) for key, value in labels)
            reason = _text_of(item.get("explanation")) or _text_of(item.get("claims"))
            words = READING_WORDS.get(reading, reading)
            lines.append((words, where, said, pages.main_messages(reason)))
    return lines


def _head(fields: Sequence[str], first: str) -> list[tuple[str, str]]:
    """A labels table's columns: the unit, then each field by its metric and name, with the
    question raters are asked as its tooltip."""
    head = [(first, "")]
    for name in fields:
        known = FIELDS[name]
        text = known.label if known.metric.startswith("Pass") else f"{known.metric} {known.label}"
        head.append((text, known.question))
    return head


def _session_view(session_id: str, name: str, anchor: str, tables: Mapping, viewer: Viewer) -> dict:
    """One session of a run as its section of the page shows it."""
    if not viewer.sees(session_id):
        return {
            "name": name,
            "anchor": anchor,
            "visible": False,
            "hidden_reason": viewer.hidden_reason,
        }
    labels: dict[tuple[str, str], str] = {}
    table = tables["judge_labels"]
    for row in table[table["session_id"] == session_id].to_dict("records") if len(table) else []:
        labels[(str(row["field"]), str(row["ref"]))] = str(row["value"])
    log = tables["judge_runs"]
    mine = log[log["session_id"] == session_id] if len(log) else log
    read = {
        field_ for fields in (mine["fields"] if len(mine) else []) for field_ in str(fields).split()
    }

    def cell(field_: str, reference: str) -> str:
        value = labels.get((field_, reference))
        if value is None and field_ in read and FIELDS[field_].no_by_default:
            return "No"  # a yes-or-no field the judge didn't set counts as no
        return _shown(field_, value)

    def yes(field_: str) -> list[str]:
        found = [
            ref for (name_, ref), value in labels.items() if name_ == field_ and value == "true"
        ]
        return sorted(found, key=_position)

    deliveries, move_ons = yes("delivery"), yes("move_on")
    episode_refs = sorted(
        {ref for (field_, ref) in labels if field_ in EPISODE_FIELDS} | set(deliveries),
        key=_position,
    )
    turn_refs = sorted({ref for (field_, ref) in labels if field_ in TURN_FIELDS}, key=_position)
    summary = ""
    if "delivery" in read:
        found = ", ".join(_ref_words(ref) for ref in deliveries)
        moved = ", ".join(_ref_words(ref) for ref in move_ons)
        summary = (f"Deliveries at {found}." if found else "No deliveries.") + (
            f" Move-ons at {moved}." if moved else " No move-ons."
        )
    instances = []
    table = tables["judge_misbehavior"]
    for row in table[table["session_id"] == session_id].to_dict("records") if len(table) else []:
        instances.append(
            [
                dict(M4_CATEGORIES).get(str(row["category"]), str(row["category"])),
                _ref_words(row["at"]),
                _shown("", row.get("visible")),
                _shown("", row.get("addressed")),
            ]
        )
    explained = [
        line
        for output in tables["outputs"]
        if output.get("session_id") == session_id
        for line in _explained(str(output.get("reading")), output.get("output"))
    ]
    return {
        "name": name,
        "anchor": anchor,
        "visible": True,
        "summary": summary,
        "episode_head": _head(EPISODE_FIELDS, "Delivery"),
        "episode_rows": [
            [_ref_words(ref), *(cell(field_, ref) for field_ in EPISODE_FIELDS)]
            for ref in episode_refs
        ],
        "turn_head": _head(TURN_FIELDS, "Human turn"),
        "turn_rows": [
            [_ref_words(ref), *(cell(field_, ref) for field_ in TURN_FIELDS)] for ref in turn_refs
        ],
        "instances": instances,
        "m4_read": "m4" in read,
        "read": bool(read),
        "explained": explained,
    }


def score_report(run: Run, settings: Settings) -> tuple[str, str]:
    """The run's score against the label export, as `score-judge` reports it, or why there is
    none: one of the two is empty."""
    messages = settings.intermediate_dir / "messages"

    def rows_of(session_id: str) -> pd.DataFrame | None:
        path = messages / f"{session_id}.parquet"
        return pd.read_parquet(path) if path.exists() else None

    export = settings.data_dir / "labels" / "export"
    if read_table(export, "gold_labels") is None:
        return "", (
            "There is no label export on this machine, so the run can't be scored here. The PI"
            " makes the export (uv run export-labels): it holds every rater's labels."
        )
    try:
        gold = Gold.read(export)
        calibration = set(calibration_ids())
        result = score(
            gold,
            JudgeRun.read_from(run.folder),
            rows_of,
            samples={CALIBRATION} if set(run.session_ids) <= calibration else None,
            own_episodes=run.about.get("episodes") == "own",
        )
    except ScoringError as error:
        return "", str(error)
    except Exception as error:  # a run cut short can hold tables the scorer can't read
        return "", f"this run couldn't be scored: {_brief(error) or type(error).__name__}"
    return report(result), ""


# The routes


def add_judge_routes(
    app: FastAPI,
    settings: Settings,
    *,
    prefix: str = "",
    viewer_of: Callable[[Request], Viewer] | None = None,
    token: str | None = None,
    jobs: Jobs | None = None,
    max_usd: float = DEFAULT_MAX_USD,
    convert: Callable[[Sequence[str]], tuple[bool, str]] = run_converter,
) -> None:
    """Add the judge pages to `app` under `prefix`. `viewer_of` says who is at a page
    (default: `local_viewer()`, for an app on your own machine). Every form carries `token`,
    so another site open in the same browser can't start a run."""
    viewer_of = viewer_of or (lambda request: local_viewer())
    token = token or secrets.token_urlsafe(16)
    jobs = jobs or Jobs()
    runs_dir = settings.data_dir / RUNS_FOLDER
    messages = settings.intermediate_dir / "messages"
    gold_dir = settings.data_dir / "labels" / "export"
    router = APIRouter(prefix=prefix)

    def ready_rows() -> dict[int, str]:
        """Each calibration row, with why it can't be read yet (empty when it can)."""
        found = {}
        for row, session_id in enumerate(calibration_ids(), 1):
            try:
                load_sessions(messages, [session_id])
                found[row] = ""
            except RunError as error:
                old = "convert it again" in str(error)
                found[row] = "converted by an older converter" if old else "not converted yet"
        return found

    def has_gold() -> bool:
        return read_table(gold_dir, "gold_labels") is not None

    def collections(runs: Sequence[Run]) -> dict[str, str]:
        """Earlier runs' Docent collections, each with words for the newest run in it."""
        found: dict[str, str] = {}
        for run in runs:
            collection = str(run.about.get("collection_id") or "")
            if collection and collection not in found:
                found[collection] = (
                    f"The collection of the {pages.when(run.started)} run"
                    f" ({run.about.get('candidate')} {run.about.get('prompt_version')},"
                    f" {_sessions_words(run.session_ids)})"
                )
        return found

    def setup() -> dict:
        checks = []
        if settings.docent_api_key:
            checks.append(("ok", "A Docent key is in your .env.", ""))
        else:
            where = settings.env_file or "the .env file in the folder that holds your worktrees"
            checks.append(
                (
                    "missing",
                    "No Docent key.",
                    f"Add a line DOCENT_API_KEY=... to {where}, then start this page again."
                    " Docent makes a key under Settings, API Keys.",
                )
            )
        rows = ready_rows()
        ready = sum(1 for why in rows.values() if not why)
        if rows and ready == len(rows):
            checks.append(
                ("ok", f"The {len(rows)} calibration sessions are converted and current.", "")
            )
        else:
            checks.append(
                (
                    "missing",
                    f"{ready} of {len(rows)} calibration sessions are converted by the current"
                    " converter.",
                    "The button below converts them. It downloads what it needs with the"
                    " Hugging Face token in your .env.",
                )
            )
        versions = {name: prompt_versions(name) for name in CANDIDATES}
        listed = "; ".join(
            f"{name}: {', '.join(found)}" for name, found in versions.items() if found
        )
        if listed:
            checks.append(("ok", f"Prompt versions here: {listed}.", ""))
        else:
            checks.append(
                ("missing", "No prompt version is written.", "uv run write-judge-prompts")
            )
        if has_gold():
            checks.append(
                ("ok", "The label export is here: a run can be scored against the raters.", "")
            )
        else:
            checks.append(
                (
                    "optional",
                    "No label export on this machine.",
                    "A run can still be made on the judge's own episodes. Scoring it, and"
                    " reading on the raters' episodes, need the export, which holds every"
                    " rater's labels: the PI makes it (uv run export-labels).",
                )
            )
        return {"checks": checks, "can_convert": bool(rows) and ready < len(rows)}

    def running_job() -> Job | None:
        return jobs.current

    def row_of(run: Run) -> dict:
        job = jobs.of(run.name)
        state = run.state(running=bool(job and job.running))
        totals = run.totals()
        return {
            "name": run.name,
            "started": pages.when(run.started),
            "judge": f"{run.about.get('candidate')}, prompts {run.about.get('prompt_version')}",
            "sessions": _capital(_sessions_words(run.session_ids)),
            "episodes": EPISODE_WORDS.get(str(run.about.get("episodes")), ""),
            "calls": int(totals["calls"]),
            "cost_usd": totals["cost_usd"],
            "state": state,
            "state_words": STATE_WORDS[state],
        }

    def need_runner(viewer: Viewer) -> None:
        if not viewer.may_run:
            raise HTTPException(403, "Starting a run isn't open to you here.")

    def choices(params: Mapping[str, Sequence[str]], runs: Sequence[Run]) -> dict:
        """What the form offers, and what is picked: `params` when it names anything, the
        usual run otherwise."""
        judges = [
            (f"{name}/{version}", f"{name}, prompts {version}")
            for name in CANDIDATES
            for version in prompt_versions(name)
        ]
        rows = ready_rows()
        gold = has_gold()
        known = collections(runs)
        picked_rows = {int(row) for row in params.get("row") or [] if str(row).isdigit()}
        picked_readings = set(params.get("reading") or []) & set(READINGS)
        episodes = (params.get("episodes") or ["own"])[0]
        return {
            "judges": judges,
            "rows": [(row, f"Row {row} (calibration)", why) for row, why in rows.items()],
            "episodes": [
                ("own", "The judge's own", ""),
                ("gold", "The raters' agreed ones", "" if gold else "needs the label export"),
            ],
            "readings": [(name, READING_WORDS.get(name, name)) for name in READINGS],
            "collections": [("", "A new collection"), *known.items()],
            "locked": (
                "Only the calibration sessions can be picked here: every rater has finished"
                " them. Other sessions come with the hosted version, which knows who has"
                " finished what."
            ),
            "picked": {
                "judge": (params.get("judge") or [judges[0][0] if judges else ""])[0],
                "rows": picked_rows or {row for row, why in rows.items() if not why},
                "episodes": episodes if episodes == "own" or gold else "own",
                "readings": picked_readings or set(READINGS),
                "collection": (params.get("collection") or [""])[0],
            },
        }

    def planned(asked: Asked) -> Plan:
        ids = calibration_ids()
        return plan_run(
            settings,
            asked.candidate,
            asked.version,
            [ids[row - 1] for row in asked.rows],
            asked.episodes,
            readings=asked.readings or None,
        )

    def over_limit(input_usd: float) -> str:
        if input_usd <= max_usd:
            return ""
        return (
            f"This run's input alone is {pages.usd(input_usd)} at list price, over this page's"
            f" limit of {pages.usd(max_usd)}. Pick fewer sessions, or start the page with a"
            " higher --max-usd."
        )

    @router.get("/", response_class=HTMLResponse)
    def home() -> str:
        job = running_job()
        return pages.home_page(
            prefix,
            setup(),
            [row_of(run) for run in list_runs(runs_dir)],
            token,
            running={"name": job.name} if job else None,
        )

    @router.get("/new", response_class=HTMLResponse)
    def new(request: Request) -> str:
        need_runner(viewer_of(request))
        params = {key: request.query_params.getlist(key) for key in request.query_params}
        return pages.new_page(prefix, choices(params, list_runs(runs_dir)))

    @router.get("/cost", response_class=HTMLResponse)
    def cost(request: Request) -> str:
        need_runner(viewer_of(request))
        params = {key: request.query_params.getlist(key) for key in request.query_params}
        runs = list_runs(runs_dir)
        try:
            asked = _asked(params, list(collections(runs)))
            plan = planned(asked)
            sizes = plan.sizes(settings.swe_chat_revision)
        except (RunError, PromptError, ScoringError) as error:
            problem = settings.redact(str(error))
            return pages.new_page(prefix, choices(params, runs), _capital(problem))
        candidate = asked.candidate
        figures = sizes.cost(candidate, plan.max_new_tokens)
        names = session_names(plan.session_ids)
        long = candidate.long_prompt
        typical = typical_output(runs, candidate.name)
        readings = "all ten readings" if not asked.readings else ", ".join(asked.readings)
        where = "an earlier run's collection" if asked.collection else "a new Docent collection"
        return pages.cost_page(
            prefix,
            {
                "what": (
                    f"{candidate.name} with prompts {asked.version}"
                    f" ({version_hash(candidate.name, asked.version)}), reading"
                    f" {_sessions_words(plan.session_ids)} on {EPISODE_WORDS[asked.episodes]}"
                    f" episodes: {readings}, in {where}."
                ),
                "calls": len(sizes.calls),
                "input_tokens": sum(session + rest for _, _, session, rest in sizes.calls),
                "input_usd": figures["input"],
                "input_cached_usd": figures["input_cached"],
                "output_at_most_usd": figures["output_at_most"],
                "max_new_tokens": plan.max_new_tokens,
                "nothing_to_ask": sizes.nothing_to_ask,
                "exact": sizes.exact,
                "typical_tokens": round(typical) if typical else 0,
                "likely_output": (
                    len(sizes.calls) * typical * candidate.output_usd / 1_000_000
                    if typical
                    else None
                ),
                "sessions": [
                    (
                        names[session_id],
                        tokens,
                        f"over {long:,}: billed at the long-prompt rates"
                        if long is not None and tokens > long
                        else "",
                    )
                    for session_id, tokens in zip(plan.session_ids, sizes.sessions, strict=True)
                ],
                "fields": asked.fields(),
                "query": urlencode(asked.fields()),
                "over_limit": over_limit(figures["input"]),
                "busy": running_job() is not None,
            },
            token,
        )

    async def form(request: Request) -> dict[str, list[str]]:
        """A posted form's fields. The token is checked before anything is read."""
        body = (await request.body()).decode("utf-8", errors="replace")
        fields = parse_qs(body, keep_blank_values=True)
        sent = (fields.get("token") or [""])[0]
        if not secrets.compare_digest(sent, token):
            raise HTTPException(403, "This form is out of date: open the page again.")
        return fields

    def start(fields: Mapping[str, Sequence[str]]) -> str:
        """Plan the run the form asks for and send it in the background. Returns its name."""
        runs = list_runs(runs_dir)
        asked = _asked(fields, list(collections(runs)))
        plan = planned(asked)
        figures = plan.sizes(settings.swe_chat_revision).cost(asked.candidate, plan.max_new_tokens)
        if over_limit(figures["input"]):
            raise RunError(over_limit(figures["input"]))
        folder = run_folder(settings, asked.candidate, asked.version)
        job = jobs.start(plan, settings, folder, asked.collection or None)
        return job.name

    @router.post("/runs")
    async def send(request: Request):
        need_runner(viewer_of(request))
        fields = await form(request)
        try:
            name = await run_in_threadpool(start, fields)
        except (RunError, PromptError, ScoringError) as error:
            problem = settings.redact(str(error))
            page = pages.new_page(
                prefix,
                choices(fields, list_runs(runs_dir)),
                "Nothing was sent: " + problem,
            )
            return HTMLResponse(page, status_code=409)
        return RedirectResponse(f"{prefix}/runs/{name}", status_code=303)

    def found(name: str) -> tuple[Run | None, Job | None]:
        if not RUN_NAME.match(name):
            raise HTTPException(404, "No such run")
        run, job = Run.read(runs_dir / name), jobs.of(name)
        if run is None and job is None:
            raise HTTPException(404, "No such run")
        return run, job

    @router.get("/runs/{name}/status")
    def status(name: str) -> JSONResponse:
        _, job = found(name)
        return JSONResponse(
            {"running": bool(job and job.running), "lines": list(job.lines) if job else []}
        )

    @router.get("/runs/{name}", response_class=HTMLResponse)
    def run_view(request: Request, name: str) -> str:
        viewer = viewer_of(request)
        run, job = found(name)
        running = bool(job and job.running)
        view: dict = {
            "title": "A run that is starting",
            "what": "Connecting to Docent.",
            "state": "running" if running else CUT_SHORT,
            "running": running,
            "lines": list(job.lines) if job else [],
            "status_url": f"{prefix}/runs/{name}/status",
            "notices": [],
            "calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "cost_usd": 0.0,
            "readings": [],
            "troubles": [],
            "sessions": [],
            "folder": str(runs_dir / name),
        }
        if job and job.error:
            view["notices"].append((f"The run stopped: {job.error}", "bad"))
        if run is None:
            view["state_words"] = STATE_WORDS[view["state"]]
            if not running:
                view["title"], view["what"] = "A run that didn't start", "Nothing was sent."
            return pages.run_page(prefix, view, token)

        state = run.state(running=running)
        names = session_names(run.session_ids)
        about = run.about
        if about.get("error") and not (job and job.error):
            view["notices"].append((f"The run was cut short: {about['error']}", "bad"))
        if state == INTERRUPTED:
            view["notices"].append(
                (
                    "This run didn't reach its end: the program running it stopped. What it"
                    " had read is below. Running it again in the same collection goes on from"
                    " there: Docent returns what it already answered without a new call.",
                    "warn",
                )
            )
        tables = {
            "judge_labels": run.table("judge_labels"),
            "judge_misbehavior": run.table("judge_misbehavior"),
            "judge_runs": run.table("judge_runs"),
            "outputs": run.outputs(),
        }
        troubles = []
        numbered = dict(enumerate(run.session_ids, 1))
        for failure in about.get("failed") or []:
            session = names.get(numbered.get(failure.get("session"), ""), "a session")
            troubles.append(
                f"Failed: {failure.get('reading')} on {session}: {failure.get('error')}"
            )
        for reason, count in (about.get("not_sent") or {}).items():
            troubles.append(f"Not sent, {count} sessions: {reason}")
        for what, count in sorted(run.problems().items()):
            troubles.append(f"Dropped or missing: {count} {what}")
        rows = {session_id: row for row, session_id in enumerate(calibration_ids(), 1)}
        again = ""
        version = str(about.get("prompt_version"))
        if (
            run.session_ids
            and all(session_id in rows for session_id in run.session_ids)
            and about.get("candidate") in CANDIDATES
            and version in prompt_versions(str(about.get("candidate")))
            and about.get("collection_id")
        ):
            listed = set(about.get("readings") or [])
            again = urlencode(
                [
                    ("judge", f"{about['candidate']}/{version}"),
                    *(("row", str(rows[session_id])) for session_id in run.session_ids),
                    ("episodes", str(about.get("episodes"))),
                    *(("reading", name_) for name_ in READINGS if name_ in listed),
                    ("collection", str(about["collection_id"])),
                ]
            )
        report_text, no_score = "", ""
        sees_all = all(viewer.sees(session_id) for session_id in run.session_ids)
        if not running and len(tables["judge_runs"]):
            if sees_all:
                report_text, no_score = score_report(run, settings)
            else:
                no_score = "The score isn't shown: it covers sessions whose labels are hidden here."
        # The collection holds every session's answers, so its link goes with the labels.
        collection = ""
        if sees_all and about.get("collection_id"):
            collection = str(about.get("collection_url") or "")
            if not collection.startswith("https://"):
                collection = f"{DOCENT_DASHBOARD}/{quote(str(about['collection_id']), safe='')}"
        ended = f", ended {pages.when(run.finished)}" if run.finished else ""
        view.update(
            {
                "title": f"The {pages.when(run.started)} run",
                "what": (
                    f"{about.get('candidate')} with prompts {version}"
                    f" ({about.get('prompts')}), on {_sessions_words(run.session_ids)},"
                    f" {EPISODE_WORDS.get(str(about.get('episodes')), '')} episodes."
                    f" Started {pages.when(run.started)}{ended}."
                ),
                "state": state,
                "state_words": STATE_WORDS[state],
                **run.totals(),
                "readings": run.by_reading(),
                "troubles": troubles,
                "sessions": [
                    _session_view(session_id, names[session_id], f"session-{place}", tables, viewer)
                    for place, session_id in enumerate(run.session_ids, 1)
                ],
                "score": report_text,
                "no_score": _capital(no_score),
                "collection_url": collection,
                "again_query": again if viewer.may_run else "",
                "folder": str(run.folder),
            }
        )
        return pages.run_page(prefix, view, token)

    @router.get("/check", response_class=HTMLResponse)
    def check(request: Request, judge: str = "") -> str:
        need_runner(viewer_of(request))
        name = judge.partition("/")[0]
        candidate = CANDIDATES.get(name) or next(iter(CANDIDATES.values()))
        try:
            backend = DocentBackend.connect(settings, candidate, "", collection_id="")
            entries = backend.catalog()
        except RunError as error:
            return pages.check_page(prefix, candidate.model, [], _capital(str(error)))
        except Exception as error:
            problem = settings.redact(_brief(error) or type(error).__name__)
            return pages.check_page(
                prefix, candidate.model, [], f"Docent couldn't be reached with your key: {problem}"
            )
        return pages.check_page(prefix, candidate.model, entries)

    @router.post("/convert", response_class=HTMLResponse)
    async def convert_sessions(request: Request) -> str:
        need_runner(viewer_of(request))
        await form(request)
        ok, said = await run_in_threadpool(convert, calibration_ids())
        return pages.convert_page(prefix, ok, settings.redact(said))

    app.include_router(router)


def create_app(
    settings: Settings,
    *,
    all_sessions: bool = False,
    max_usd: float = DEFAULT_MAX_USD,
    hosts: Sequence[str] = ("127.0.0.1", "localhost"),
    token: str | None = None,
    jobs: Jobs | None = None,
    convert: Callable[[Sequence[str]], tuple[bool, str]] = run_converter,
) -> FastAPI:
    """The app for your own machine: the judge pages at the root, for whoever runs it."""
    app = FastAPI(title="Judge runs", docs_url=None, redoc_url=None)
    # Only this machine's own address is answered, so a page on another site can't reach the
    # app by pointing a name of its own at 127.0.0.1.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(hosts))
    viewer = local_viewer(all_sessions)
    add_judge_routes(
        app,
        settings,
        viewer_of=lambda request: viewer,
        token=token,
        jobs=jobs,
        max_usd=max_usd,
        convert=convert,
    )
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Judge runs in a browser: start one, read them")
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument(
        "--all-sessions",
        action="store_true",
        help="show the judge's labels on sessions outside the calibration set too: only for"
        " someone who isn't rating those sessions",
    )
    parser.add_argument(
        "--max-usd",
        type=float,
        default=DEFAULT_MAX_USD,
        help="refuse to send a run whose input costs more than this at list price",
    )
    args = parser.parse_args()

    import uvicorn

    app = create_app(load_settings(), all_sessions=args.all_sessions, max_usd=args.max_usd)
    print(f"Judge runs: http://127.0.0.1:{args.port}/  (Ctrl-C to stop)")
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
