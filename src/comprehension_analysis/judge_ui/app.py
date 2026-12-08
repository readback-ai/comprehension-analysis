"""The judge pages' web app (FastAPI). Run it with `uv run judge-ui`.

- `/`: what a run needs and whether it is here, and the runs so far;
- `/new` and `/cost`: the form for a run, then what it would send and cost. Nothing is sent
  by either;
- `POST /runs`: send it, in the background. `/runs/<name>` shows a run while it goes and
  after: what it cost, what the judge said for each session, and its score against the
  raters when the label export is here;
- `/check`: what Docent's catalog says about the judge's model;
- `POST /convert`: convert the calibration sessions with the current converter;
- `/sessions`: the new sessions a run can read beside the calibration ones (pool.py), with
  `POST /sessions/draw` and `POST /sessions/add` to put more on the list.

`uv run judge-ui` listens on 127.0.0.1 only and uses the Docent key in your `.env`.
`add_judge_routes` puts the same pages in another app, in a place of that app's own
(place.py): it says who is at a page, and the judge's labels on a session are shown only to
someone who may see them (docs/judge-ui.md).
"""

from __future__ import annotations

import argparse
import re
import secrets
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from urllib.parse import parse_qs, quote, urlencode

import pandas as pd
from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from comprehension_analysis.config import SWE_CHAT_REVISION, Settings, load_settings
from comprehension_analysis.judge_prompts import PromptError, version_hash
from comprehension_analysis.judge_readings import READINGS
from comprehension_analysis.judge_runner import (
    CANDIDATES,
    Candidate,
    DocentBackend,
    Plan,
    RunError,
    Sizes,
    _brief,
    plan_run,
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
from comprehension_analysis.judge_ui.place import DEFAULT_MAX_USD, Place, Viewer, prompt_versions
from comprehension_analysis.judge_ui.pool import (
    DRAWN,
    MOST_DRAWN,
    MOST_NAMED,
    NEW_RELEASE,
    Added,
    Entry,
    Pool,
    PoolError,
    run_converter,
)
from comprehension_analysis.judge_ui.runs import (
    CUT_SHORT,
    INTERRUPTED,
    RUN_NAME,
    STATE_WORDS,
    Job,
    Jobs,
    Run,
    _time,
    calibration_ids,
    calibration_rows,
    list_runs,
    session_names,
    tool_rows,
    typical_output,
)
from comprehension_analysis.rater_tool.codebook import FIELDS, M4_CATEGORIES
from comprehension_analysis.rater_tool.rating_queue import CALIBRATION

DOCENT_DASHBOARD = "https://docent.transluce.org/dashboard"
# The runner's line that says where a run's collection is, in a job's progress.
COLLECTION_LINE = re.compile(r"Docent collection (\S+):")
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
# What a run's page leaves out for someone who may not see every session's labels: which
# readings had something to ask says what the judge found.
DETAILS_HIDDEN = (
    "Not shown: which readings were sent says what the judge found, on a session whose"
    " labels are hidden from you here."
)
NOTHING_TICKED = "No session was ticked on the list. Tick the ones to read here."
OUT_OF_CREDIT = "insufficient credits"  # in a call's error, as Docent passes the provider's on
NEW_NOTE = (
    "New sessions are outside the study's release, so no rater is asked to label them. A run"
    " reads calibration sessions or new sessions, not both."
)
IN_THE_QUEUE = "in the rating queue now"


# What a form asks for


@dataclass(frozen=True)
class Asked:
    """A run as the form names it."""

    candidate: Candidate
    version: str
    rows: tuple[int, ...]  # calibration sessions, by their rows in the rater tool
    new: tuple[int, ...]  # or new sessions, by their numbers on the list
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
            *(("new", str(number)) for number in self.new),
            ("episodes", self.episodes),
            *(("reading", name) for name in self.readings),
            ("collection", self.collection),
        ]


def _asked(
    params: Mapping[str, Sequence[str]], collections: Sequence[str], listed: Collection[int] = ()
) -> Asked:
    """Read a form. `listed` are the new sessions that can be picked, by number. An error
    says what to change, in the page's words."""

    def one(name: str) -> str:
        values = params.get(name) or [""]
        return str(values[0]).strip()

    candidate_name, _, version = one("judge").partition("/")
    if candidate_name not in CANDIDATES or version not in prompt_versions(candidate_name):
        raise RunError("pick a judge and a prompt version from the list")
    try:
        rows = tuple(sorted({int(row) for row in params.get("row") or []}))
        new = tuple(sorted({int(number) for number in params.get("new") or []}))
    except ValueError:
        rows = new = ()
    if not set(rows) <= set(calibration_rows()) or not set(new) <= set(listed):
        rows = new = ()
    if not rows and not new:
        raise RunError("pick at least one session")
    if rows and new:
        raise RunError(
            "pick calibration sessions or new sessions, not both: a run reads one release"
        )
    episodes = one("episodes")
    if episodes not in EPISODE_WORDS:
        raise RunError("say where the episodes come from: the judge's own, or the raters'")
    if new and episodes != "own":
        raise RunError("no rater has labeled new sessions: read them on the judge's own episodes")
    readings = tuple(name for name in READINGS if name in set(params.get("reading") or []))
    if len(readings) == len(READINGS):
        readings = ()
    collection = one("collection")
    if collection and collection not in collections:
        raise RunError("pick a new collection, or one of an earlier run's")
    return Asked(CANDIDATES[candidate_name], version, rows, new, episodes, readings, collection)


def _sessions_words(session_ids: Sequence[str], new: Mapping[str, int] | None = None) -> str:
    """A run's sessions in a few words: by calibration row, and by number on the list of new
    sessions (`new`)."""
    queue = tool_rows()
    rows = {session_id: row for session_id, (row, joint) in queue.items() if joint}
    new = {} if new is None else new
    inside = sorted(rows[session_id] for session_id in session_ids if session_id in rows)
    added = sorted(new[s] for s in session_ids if s in new and s not in queue)
    outside = len(session_ids) - len(inside) - len(added)
    if not outside and not added and inside and len(inside) == len(rows):
        return f"the {len(rows)} calibration sessions"
    parts = []
    if inside:
        listed = ", ".join(str(row) for row in inside)
        parts.append(f"calibration row{'s' if len(inside) > 1 else ''} {listed}")
    if added:
        listed = ", ".join(str(number) for number in added)
        parts.append(f"new session{'s' if len(added) > 1 else ''} {listed}")
    if outside:
        parts.append(f"{outside} session{'s' if outside > 1 else ''} outside calibration")
    return " and ".join(parts) or "no sessions"


def _named(candidate: object) -> str:
    """A candidate's name as a page writes it: with what it is here for, when it isn't one
    of the spec's candidates for the judge."""
    known = CANDIDATES.get(str(candidate))
    return f"{candidate} ({known.note})" if known and known.note else str(candidate)


def _new_words(entry: Entry) -> str:
    """A new session as the form lists it: by number, with its size."""
    size = f"{entry.messages:,} messages"
    if entry.tokens:
        size += f", {entry.tokens:,} tokens"
    return f"New session {entry.number}: {size}"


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


def score_report(run: Run, place: Place) -> tuple[str, str]:
    """The run's score against the label export, as `score-judge` reports it, or why there is
    none: one of the two is empty."""

    def rows_of(session_id: str) -> pd.DataFrame | None:
        path = place.messages / f"{session_id}.parquet"
        return pd.read_parquet(path) if path.exists() else None

    if read_table(place.gold_dir, "gold_labels") is None:
        return "", (
            "There is no label export on this machine, so the run can't be scored here. The PI"
            " makes the export (uv run export-labels): it holds every rater's labels."
        )
    try:
        gold = Gold.read(place.gold_dir)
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


def likely_output(sizes: Sizes, candidate: Candidate, typical: float | None) -> float | None:
    """What a run's answers would cost if each were as long as on the candidate's earlier
    runs (`typical` tokens a call), or None when there are none to go by."""
    if not typical:
        return None
    return len(sizes.calls) * typical * candidate.output_usd / 1_000_000


# The routes


def add_judge_routes(app: FastAPI, place: Place, *, prefix: str = "") -> None:
    """Add the judge pages to `app` under `prefix`, in `place`: where they read runs and
    sessions, who is at a page, and how a run is started (place.py)."""
    settings = place.settings
    site = pages.Site(prefix, tuple(place.links), new_sessions=place.pool is not None)
    router = APIRouter(prefix=prefix)

    def runs() -> list[Run]:
        place.refresh()
        return list_runs(place.runs_dir)

    def numbers() -> dict[str, int]:
        """Each new session's number on the list."""
        return place.pool.numbers() if place.pool is not None else {}

    def at(request: Request) -> Viewer:
        """Who is at the page. The judge's labels on a new session are open to anyone at the
        pages, since no rater is asked to label it: unless the rating queue has come to list
        it, when it is a queue session like any other."""
        viewer = place.viewer(request)
        if place.pool is None:
            return viewer

        def sees(session_id: str) -> bool:
            if viewer.sees(session_id):
                return True
            return session_id in numbers() and session_id not in tool_rows()

        return replace(viewer, sees=sees)

    def whole(collection: str, viewer: Viewer, runs: Sequence[Run]) -> bool:
        """Whether the viewer may see the judge's labels on every session known to be in a
        Docent collection: those of every run made in it. Docent shows every answer a
        collection holds, so the way to one goes with the labels on all of them."""
        return all(
            viewer.sees(session_id)
            for run in runs
            if str(run.about.get("collection_id") or "") == collection
            for session_id in run.session_ids
        )

    def collections(runs: Sequence[Run], viewer: Viewer) -> dict[str, str]:
        """Earlier runs' Docent collections that the viewer may see whole, each with words
        for the newest run in it."""
        found: dict[str, str] = {}
        for run in runs:
            collection = str(run.about.get("collection_id") or "")
            if collection and collection not in found and whole(collection, viewer, runs):
                found[collection] = (
                    f"The collection of the {place.when(run.started)} run"
                    f" ({run.about.get('candidate')} {run.about.get('prompt_version')},"
                    f" {_sessions_words(run.session_ids, numbers())})"
                )
        return found

    def row_of(run: Run) -> dict:
        job = place.job(run.name)
        state = run.state(running=bool(job and job.running))
        totals = run.totals()
        return {
            "name": run.name,
            "started": place.when(run.started),
            "judge": f"{run.about.get('candidate')}, prompts {run.about.get('prompt_version')}",
            "sessions": _capital(_sessions_words(run.session_ids, numbers())),
            "episodes": EPISODE_WORDS.get(str(run.about.get("episodes")), ""),
            "calls": int(totals["calls"]),
            "cost_usd": totals["cost_usd"],
            "state": state,
            "state_words": STATE_WORDS[state],
        }

    def need_runner(viewer: Viewer) -> None:
        if not viewer.may_run:
            raise HTTPException(403, "Starting a run isn't open to you here.")

    def choices(params: Mapping[str, Sequence[str]], runs: Sequence[Run], viewer: Viewer) -> dict:
        """What the form offers, and what is picked: `params` when it names anything, the
        usual run otherwise."""
        judges = [
            (f"{name}/{version}", f"{_named(name)}, prompts {version}")
            for name in CANDIDATES
            for version in prompt_versions(name)
        ]
        rows = place.ready_rows()
        gold = place.has_gold()
        known = collections(runs, viewer)
        usual = next(iter(known), "") if place.reuses_collection else ""
        new = None
        if place.pool is not None:
            ready, queued = place.pool.ready(), tool_rows()
            new = [
                (
                    entry.number,
                    _new_words(entry),
                    ready.get(entry.number) or (IN_THE_QUEUE if entry.session_id in queued else ""),
                )
                for entry in place.pool.entries()
            ]
        # Nothing is ticked until the person ticks it: a run costs money, and which sessions it
        # reads is theirs to say.
        picked_new = {int(number) for number in params.get("new") or [] if str(number).isdigit()}
        picked_rows = {int(row) for row in params.get("row") or [] if str(row).isdigit()}
        picked_readings = set(params.get("reading") or []) & set(READINGS)
        episodes = (params.get("episodes") or ["own"])[0]
        return {
            "judges": judges,
            "rows": [(row, f"Row {row} (calibration)", why) for row, why in rows.items()],
            "new": new,
            "new_note": NEW_NOTE,
            "episodes": [
                ("own", "The judge's own", ""),
                ("gold", "The raters' agreed ones", "" if gold else place.no_gold),
            ],
            "readings": [(name, READING_WORDS.get(name, name)) for name in READINGS],
            "collections": [("", "A new collection"), *known.items()],
            "collection_note": place.collection_note,
            "locked": place.locked,
            "picked": {
                "judge": (params.get("judge") or [judges[0][0] if judges else ""])[0],
                "rows": picked_rows,
                "new": picked_new,
                "episodes": episodes if episodes == "own" or gold else "own",
                "readings": picked_readings or set(READINGS),
                "collection": (params.get("collection") or [usual])[0],
            },
        }

    def listed() -> dict[int, str]:
        """The new sessions that can be picked, by number."""
        if place.pool is None:
            return {}
        return {entry.number: entry.session_id for entry in place.pool.entries()}

    def planned(asked: Asked) -> tuple[Plan, Settings]:
        """The run a form asks for, loaded, and the settings of the release its sessions are
        from: the study's, or the new sessions'."""
        if asked.episodes == "gold" and not place.offers_gold:
            raise RunError(f"the raters' episodes can't be read on here: it {place.no_gold}")
        if asked.new and place.pool is not None:
            new = listed()
            session_ids = [new[number] for number in asked.new if number in new]
            if set(session_ids) & set(tool_rows()):
                raise RunError(f"a new session picked is {IN_THE_QUEUE}: it can't be read here")
            used, messages = place.pool.settings, place.pool.messages
        else:
            rows = calibration_rows()
            session_ids = [rows[row] for row in asked.rows]
            used, messages = settings, place.messages
        plan = plan_run(
            used,
            asked.candidate,
            asked.version,
            session_ids,
            asked.episodes,
            readings=asked.readings or None,
            messages=messages,
            gold_dir=place.gold_dir,
        )
        return plan, used

    def priced(plan: Plan, runs: Sequence[Run], used: Settings) -> dict:
        """What the plan would send and cost, and why it can't be sent now, if it can't."""
        candidate = plan.candidate
        sizes = plan.sizes(used.swe_chat_revision)
        figures = sizes.cost(candidate, plan.max_new_tokens)
        typical = typical_output(runs, candidate.name)
        likely = likely_output(sizes, candidate, typical)
        return {
            "sizes": sizes,
            "figures": figures,
            "typical": typical,
            "likely": likely,
            "refusal": place.refusal(
                figures["input"], figures["input"] + (likely or 0.0), sizes.exact
            ),
        }

    @router.get("/", response_class=HTMLResponse)
    def home(request: Request) -> str:
        found = runs()
        job = place.current()
        setup = {
            **place.setup(),
            "can_check": place.can_check,
            "no_runs": place.no_runs,
            "charged": place.charged,
        }
        return pages.home_page(
            site,
            setup,
            [row_of(run) for run in found],
            place.token(request),
            running={"name": job.name} if job else None,
        )

    @router.get("/new", response_class=HTMLResponse)
    def new(request: Request) -> str:
        viewer = at(request)
        need_runner(viewer)
        params = {key: request.query_params.getlist(key) for key in request.query_params}
        # From the list of new sessions with none ticked: say so, where they can be ticked.
        unticked = params.get("from") == ["list"] and not params.get("new")
        offered = choices(params, runs(), viewer)
        return pages.new_page(site, offered, NOTHING_TICKED if unticked else "")

    @router.get("/cost", response_class=HTMLResponse)
    def cost(request: Request) -> str:
        viewer = at(request)
        need_runner(viewer)
        params = {key: request.query_params.getlist(key) for key in request.query_params}
        found = runs()
        try:
            asked = _asked(params, list(collections(found, viewer)), listed())
            plan, used = planned(asked)
            price = priced(plan, found, used)
        except (RunError, PromptError, ScoringError) as error:
            problem = settings.redact(str(error))
            return pages.new_page(site, choices(params, found, viewer), _capital(problem))
        candidate, sizes, figures = asked.candidate, price["sizes"], price["figures"]
        names = session_names(plan.session_ids, numbers())
        long = candidate.long_prompt
        readings = "all ten readings" if not asked.readings else ", ".join(asked.readings)
        where = "an earlier run's collection" if asked.collection else "a new Docent collection"
        return pages.cost_page(
            site,
            {
                "what": (
                    f"{_named(candidate.name)} with prompts {asked.version}"
                    f" ({version_hash(candidate.name, asked.version)}), reading"
                    f" {_sessions_words(plan.session_ids, numbers())} on"
                    f" {EPISODE_WORDS[asked.episodes]}"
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
                "typical_tokens": round(price["typical"]) if price["typical"] else 0,
                "likely_output": price["likely"],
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
                "over_limit": price["refusal"],
                "busy": place.current() is not None,
                "sending": place.sending,
                "stops": place.stops,
                "reuses": bool(asked.collection),
            },
            place.token(request),
        )

    async def form(request: Request) -> dict[str, list[str]]:
        """A posted form's fields. The token is checked before anything is read."""
        body = (await request.body()).decode("utf-8", errors="replace")
        fields = parse_qs(body, keep_blank_values=True)
        sent = (fields.get("token") or [""])[0]
        if not secrets.compare_digest(sent, place.token(request)):
            raise HTTPException(403, "This form is out of date: open the page again.")
        return fields

    def start(fields: Mapping[str, Sequence[str]], viewer: Viewer) -> str:
        """Plan the run the form asks for and have it sent. Returns its name."""
        found = runs()
        asked = _asked(fields, list(collections(found, viewer)), listed())
        plan, used = planned(asked)
        refusal = priced(plan, found, used)["refusal"]
        if refusal:
            raise RunError(refusal)
        return place.start(plan, asked.collection, viewer, settings=used)

    @router.post("/runs")
    async def send(request: Request):
        viewer = at(request)
        need_runner(viewer)
        fields = await form(request)
        try:
            name = await run_in_threadpool(start, fields, viewer)
        except (RunError, PromptError, ScoringError) as error:
            problem = settings.redact(str(error))
            offered = choices(fields, runs(), viewer)
            page = pages.new_page(site, offered, "Nothing was sent: " + problem)
            return HTMLResponse(page, status_code=409)
        return RedirectResponse(f"{prefix}/runs/{name}", status_code=303)

    def found_run(name: str) -> tuple[Run | None, object]:
        if not RUN_NAME.match(name):
            raise HTTPException(404, "No such run")
        place.refresh(name)
        run, job = Run.read(place.runs_dir / name), place.job(name)
        if run is None and job is None:
            raise HTTPException(404, "No such run")
        return run, job

    def sees_all(run: Run | None, viewer: Viewer) -> bool:
        """Whether the viewer may see the judge's labels on every session of the run."""
        return run is None or all(viewer.sees(session_id) for session_id in run.session_ids)

    def progress(job: Job | None, open_: bool, viewer: Viewer) -> list[str]:
        """A job's progress lines as the viewer may read them: none where a session's
        labels are hidden from them, and not the way to a collection they may not see whole."""
        if job is None or not open_:
            return []
        lines: list[str] = []
        known: list[Run] | None = None
        for line in job.lines:
            said = COLLECTION_LINE.match(line)
            if said:
                known = list_runs(place.runs_dir) if known is None else known
                if not whole(said.group(1), viewer, known):
                    continue
            lines.append(line)
        return lines

    @router.get("/runs/{name}/status")
    def status(request: Request, name: str) -> JSONResponse:
        run, job = found_run(name)
        viewer = at(request)
        lines = progress(job, sees_all(run, viewer), viewer)
        return JSONResponse(
            {"running": bool(job and job.running), "lines": lines, "steps": len(lines)}
        )

    @router.get("/runs/{name}", response_class=HTMLResponse)
    def run_view(request: Request, name: str) -> str:
        viewer = at(request)
        run, job = found_run(name)
        running = bool(job and job.running)
        open_ = sees_all(run, viewer)
        view: dict = {
            "title": "A run that is starting",
            "what": "Connecting to Docent.",
            "state": "running" if running else CUT_SHORT,
            "running": running,
            "lines": progress(job, open_, viewer),
            "progress_hidden": DETAILS_HIDDEN if job and job.lines and not open_ else "",
            "status_url": f"{prefix}/runs/{name}/status",
            "notices": [],
            "calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "cost_usd": 0.0,
            "readings": [],
            "troubles": [],
            "sessions": [],
            "files": place.files(name),
        }
        if job and job.error:
            view["notices"].append((f"The run stopped: {job.error}", "bad"))
        if run is None:
            view["state_words"] = STATE_WORDS[view["state"]]
            if not running:
                view["title"], view["what"] = "A run that didn't start", "Nothing was sent."
            return pages.run_page(site, view, place.token(request))

        state = run.state(running=running)
        new = numbers()
        names = session_names(run.session_ids, new)
        about = run.about
        if about.get("error") and not (job and job.error):
            view["notices"].append((f"The run was cut short: {about['error']}", "bad"))
        if state == INTERRUPTED:
            view["notices"].append((place.interrupted, "warn"))
        if any(OUT_OF_CREDIT in str(failure.get("error")) for failure in about.get("failed") or []):
            view["notices"].append((place.out_of_credit, "warn"))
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
        if troubles and not open_:
            troubles = [DETAILS_HIDDEN]
        rows = {session_id: row for row, session_id in calibration_rows().items()}
        on_rows = all(session_id in rows for session_id in run.session_ids)
        queued = tool_rows()
        on_new = bool(run.session_ids) and all(
            session_id in new and session_id not in queued for session_id in run.session_ids
        )
        again = ""
        version = str(about.get("prompt_version"))
        # A collection holds the answers of every run made in it. Its link, and a run in
        # it, are for someone who may see the labels on all of those runs' sessions.
        whole_collection = bool(about.get("collection_id")) and whole(
            str(about["collection_id"]), viewer, list_runs(place.runs_dir)
        )
        if (
            run.session_ids
            and (on_rows or on_new)
            and about.get("candidate") in CANDIDATES
            and version in prompt_versions(str(about.get("candidate")))
            and whole_collection
        ):
            listed = set(about.get("readings") or [])
            again = urlencode(
                [
                    ("judge", f"{about['candidate']}/{version}"),
                    *(
                        ("new", str(new[session_id])) if on_new else ("row", str(rows[session_id]))
                        for session_id in run.session_ids
                    ),
                    ("episodes", str(about.get("episodes"))),
                    *(("reading", name_) for name_ in READINGS if name_ in listed),
                    ("collection", str(about["collection_id"])),
                ]
            )
        report_text, no_score = "", ""
        if not running and len(tables["judge_runs"]):
            if not open_:
                no_score = "The score isn't shown: it covers sessions whose labels are hidden here."
            elif on_new:
                no_score = "No rater has labeled new sessions, so there is no score."
            elif place.offers_gold:
                report_text, no_score = score_report(run, place)
            else:
                no_score = f"Runs aren't scored here: the score {place.no_gold}."
        # The collection holds every session's answers, so its link goes with the labels.
        collection = ""
        if place.shows_collection and open_ and whole_collection:
            collection = str(about.get("collection_url") or "")
            if not collection.startswith("https://"):
                collection = f"{DOCENT_DASHBOARD}/{quote(str(about['collection_id']), safe='')}"
        ended = f", ended {place.when(run.finished)}" if run.finished else ""
        by = place.started_by(name)
        view.update(
            {
                "title": f"The {place.when(run.started)} run",
                "what": (
                    f"{_named(about.get('candidate'))} with prompts {version}"
                    f" ({about.get('prompts')}), on {_sessions_words(run.session_ids, new)},"
                    f" {EPISODE_WORDS.get(str(about.get('episodes')), '')} episodes."
                    f" Started {place.when(run.started)}{f' by {by}' if by else ''}{ended}."
                ),
                "state": state,
                "state_words": STATE_WORDS[state],
                **run.totals(),
                "readings": run.by_reading() if open_ else [],
                "troubles": troubles,
                "sessions": [
                    _session_view(
                        session_id, names[session_id], f"session-{number}", tables, viewer
                    )
                    for number, session_id in enumerate(run.session_ids, 1)
                ],
                "score": report_text,
                "no_score": _capital(no_score),
                "collection_url": collection,
                "again_query": again if viewer.may_run else "",
            }
        )
        return pages.run_page(site, view, place.token(request))

    @router.get("/check", response_class=HTMLResponse)
    def check(request: Request, judge: str = "") -> str:
        need_runner(at(request))
        if not place.can_check:
            raise HTTPException(404, "Not offered here")
        name = judge.partition("/")[0]
        candidate = CANDIDATES.get(name) or next(iter(CANDIDATES.values()))
        try:
            backend = DocentBackend.connect(settings, candidate, "", collection_id="")
            entries = backend.catalog()
        except RunError as error:
            return pages.check_page(site, candidate.model, [], _capital(str(error)))
        except Exception as error:
            problem = settings.redact(_brief(error) or type(error).__name__)
            return pages.check_page(
                site, candidate.model, [], f"Docent couldn't be reached with your key: {problem}"
            )
        return pages.check_page(site, candidate.model, entries)

    @router.post("/convert", response_class=HTMLResponse)
    async def convert_sessions(request: Request) -> str:
        need_runner(at(request))
        await form(request)
        if place.convert is None:
            raise HTTPException(404, "Not offered here")
        ok, said = await run_in_threadpool(place.convert, calibration_ids())
        return pages.convert_page(site, ok, settings.redact(said))

    # New sessions

    def pool_here(adding: bool = False) -> Pool:
        if place.pool is None or (adding and not place.pool.can_add):
            raise HTTPException(404, "Not offered here")
        return place.pool

    def pool_view(pool: Pool, result: Added | None = None, problem: str = "") -> dict:
        """The list of new sessions as its page shows it, with what an addition just did."""
        candidate = next(iter(CANDIDATES.values()))
        ready, queued = pool.ready(), tool_rows()
        entries = [
            {
                "number": entry.number,
                "month": entry.month,
                "messages": entry.messages,
                "human_turns": entry.human_turns,
                "tokens": entry.tokens,
                # Every reading reads the whole session: the input, at list price.
                "cost_usd": len(READINGS) * candidate.cost(entry.tokens, 0)
                if entry.tokens
                else None,
                "how": "Drawn" if entry.how == DRAWN else "By ID",
                "added": place.when(_time(entry.added)),
                "why": ready.get(entry.number)
                or (IN_THE_QUEUE if entry.session_id in queued else ""),
            }
            for entry in pool.entries()
        ]
        done = None
        if result is not None:
            count = len(result.entries)
            added = f"{count} session{'' if count == 1 else 's'} added to the list."
            done = {"added": added, "notes": result.notes, "said": result.said}
        return {
            "release": pool.revision[:8],
            "entries": entries,
            "judge": candidate.name,
            "can_add": pool.can_add,
            "adding": pool.adding,
            "where": pool.where,
            "most_drawn": MOST_DRAWN,
            "most_named": MOST_NAMED,
            "result": done,
            "problem": problem,
        }

    @router.get("/sessions", response_class=HTMLResponse)
    def new_sessions(request: Request) -> str:
        need_runner(at(request))
        return pages.pool_page(site, pool_view(pool_here()), place.token(request))

    async def add_sessions(
        request: Request, add: Callable[[Pool, Mapping[str, Sequence[str]]], Added]
    ) -> HTMLResponse:
        """Put sessions on the list as `add` does, from a posted form, and show the list."""
        need_runner(at(request))
        fields = await form(request)
        pool = pool_here(adding=True)
        try:
            view = pool_view(pool, await run_in_threadpool(add, pool, fields))
        except PoolError as error:
            problem = "Nothing was added: " + settings.redact(str(error)) + "."
            page = pages.pool_page(site, pool_view(pool, problem=problem), place.token(request))
            return HTMLResponse(page, status_code=409)
        return HTMLResponse(pages.pool_page(site, view, place.token(request)))

    @router.post("/sessions/draw")
    async def draw_sessions(request: Request) -> HTMLResponse:
        def add(pool: Pool, fields: Mapping[str, Sequence[str]]) -> Added:
            count = str((fields.get("count") or [""])[0]).strip()
            if not count.isdigit():
                raise PoolError("say how many sessions to draw")
            return pool.draw(int(count))

        return await add_sessions(request, add)

    @router.post("/sessions/add")
    async def name_sessions(request: Request) -> HTMLResponse:
        return await add_sessions(
            request, lambda pool, fields: pool.name(str((fields.get("ids") or [""])[0]))
        )

    @router.post("/sessions/convert", response_class=HTMLResponse)
    async def convert_new_sessions(request: Request) -> str:
        need_runner(at(request))
        await form(request)
        pool = pool_here(adding=True)
        try:
            ok, said = await run_in_threadpool(pool.convert_again)
        except PoolError as error:
            ok, said = False, _capital(str(error)) + "."
        return pages.convert_page(
            site, ok, settings.redact(said), what="The new sessions", back="/sessions"
        )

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
    new_release: str | None = NEW_RELEASE,
    pool: Pool | None = None,
) -> FastAPI:
    """The app for your own machine: the judge pages at the root, for whoever runs it.
    `new_release` is the SWE-chat release new sessions come from, by its commit; None, or the
    study's own release, leaves new sessions out."""
    app = FastAPI(title="Judge runs", docs_url=None, redoc_url=None)
    # Only this machine's own address is answered, so a page on another site can't reach the
    # app by pointing a name of its own at 127.0.0.1.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(hosts))
    if pool is None and new_release and new_release != SWE_CHAT_REVISION:
        pool = Pool(settings, new_release)
    place = Place(
        settings,
        all_sessions=all_sessions,
        max_usd=max_usd,
        token=token,
        jobs=jobs,
        convert=convert,
        pool=pool,
    )
    add_judge_routes(app, place)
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
    parser.add_argument(
        "--new-release",
        default=NEW_RELEASE,
        metavar="COMMIT",
        help="the SWE-chat release new sessions are taken from, by its commit on Hugging Face"
        " (default: v2, of October 2026); an empty value leaves new sessions out",
    )
    args = parser.parse_args()

    import uvicorn

    try:
        app = create_app(
            load_settings(),
            all_sessions=args.all_sessions,
            max_usd=args.max_usd,
            new_release=args.new_release or None,
        )
    except PoolError as error:
        parser.error(str(error))
    print(f"Judge runs: http://127.0.0.1:{args.port}/  (Ctrl-C to stop)")
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
