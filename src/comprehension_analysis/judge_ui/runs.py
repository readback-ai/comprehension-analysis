"""Judge runs as the pages show them: read back from their folders, and the one run this
process may have in progress.

A run is a folder `run-judge` or the page wrote (docs/judge-runner.md): `run.json`, the three
tables and `outputs.jsonl`. Nothing here names a session by its ID: a session goes by its row
in the rater tool, by its number on the list of new sessions or of sessions brought in, or by
its place in the run's list.
"""

from __future__ import annotations

import json
import re
import threading
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pandas as pd

from comprehension_analysis.config import Settings
from comprehension_analysis.judge_prompts import PromptError
from comprehension_analysis.judge_runner import REPO, Plan, RunError, _brief, send_run
from comprehension_analysis.judge_scoring import ScoringError, read_table
from comprehension_analysis.rater_tool.rating_queue import CALIBRATION, load_queue

# The rating queue, whose rows the rater tool names sessions by; and the pilot sample it is
# seeded from, for a checkout where the queue isn't seeded yet.
QUEUE = REPO / "sampling" / "rating_queue.csv"
PILOT_SAMPLE = REPO / "sampling" / "pilot_sample.csv"

RUN_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")  # a run's folder, and its address
RUNNING, FINISHED, CUT_SHORT, INTERRUPTED = "running", "finished", "cut short", "interrupted"
PART_READ = "part read"  # it reached its end, and some of its readings failed or weren't sent
STATE_WORDS = {
    RUNNING: "Running",
    FINISHED: "Finished",
    PART_READ: "Finished, not all read",
    CUT_SHORT: "Stopped early",
    INTERRUPTED: "Interrupted",
}


def tool_rows() -> dict[str, tuple[int, bool]]:
    """Each session the rater tool lists, with its row there and whether it is a calibration
    session, so that Row 2 on these pages is Row 2 on the tool's notes page. The rows are the
    rating queue's. Before the queue is seeded they are the pilot sample's calibration
    sessions, which the queue starts with, in the same order (rating_queue.seed_queue)."""
    if QUEUE.exists():
        samples = load_queue(QUEUE).samples
        return {
            session_id: (row, sample == CALIBRATION)
            for row, (session_id, sample) in enumerate(samples.items(), 1)
        }
    if PILOT_SAMPLE.exists():
        sample = pd.read_csv(PILOT_SAMPLE, dtype=str)
        marked = sample.loc[sample["role"] == "calibration", "session_id"]
        return {session_id: (row, True) for row, session_id in enumerate(marked, 1)}
    return {}


def calibration_rows() -> dict[int, str]:
    """The calibration sessions, each under its row in the rater tool."""
    return {row: session_id for session_id, (row, joint) in tool_rows().items() if joint}


def calibration_ids() -> list[str]:
    """The calibration sessions, in the rater tool's order."""
    return list(calibration_rows().values())


def session_names(
    session_ids: Sequence[str],
    new: Mapping[str, int] | None = None,
    own: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """What the pages call each of a run's sessions: its row in the rater tool, as the tool's
    own pages name it; its number on the list of new sessions (`new`); its name on the list
    of sessions brought in (`own`); or its place in the run's list. Never its ID."""
    rows = tool_rows()
    names = {}
    for place, session_id in enumerate(session_ids, 1):
        if session_id in rows:
            row, joint = rows[session_id]
            names[session_id] = f"Row {row} ({'calibration' if joint else 'queue'})"
        elif new and session_id in new:
            names[session_id] = f"New session {new[session_id]}"
        elif own and session_id in own:
            names[session_id] = own[session_id]
        else:
            names[session_id] = f"Session {place} of this run"
    return names


def _time(value: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def _numbers(table: pd.DataFrame, column: str) -> pd.Series:
    return pd.to_numeric(table[column], errors="coerce").fillna(0)


@dataclass(frozen=True)
class Run:
    """One run's folder, read as the pages need it."""

    folder: Path
    about: dict

    @classmethod
    def read(cls, folder: Path) -> Run | None:
        """The run in `folder`, or None when it holds no readable `run.json`."""
        try:
            about = json.loads((folder / "run.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return cls(folder, about) if isinstance(about, dict) else None

    @property
    def name(self) -> str:
        return self.folder.name

    @property
    def started(self) -> datetime | None:
        return _time(self.about.get("started"))

    @property
    def finished(self) -> datetime | None:
        return _time(self.about.get("finished"))

    @property
    def session_ids(self) -> list[str]:
        return [str(session_id) for session_id in self.about.get("sessions") or []]

    @property
    def planned(self) -> int:
        """How many readings the run was to make: each of its readings, on each session."""
        return len(self.about.get("readings") or []) * len(self.session_ids)

    def unread(self) -> tuple[int, int]:
        """How many of those failed, and how many weren't sent: what they build on (the
        deliveries, a detector's findings) wasn't there. A reading of one session counts as
        one."""
        failed = self.about.get("failed")
        counts = self.about.get("not_sent")
        not_sent = 0
        for count in counts.values() if isinstance(counts, dict) else []:
            try:
                not_sent += int(count)
            except (TypeError, ValueError):
                continue
        return (len(failed) if isinstance(failed, list) else 0), not_sent

    def state(self, running: bool = False) -> str:
        """Where the run stands. A run with no end written and no one running it was
        interrupted: its process stopped before it could say so. One that reached its end
        without all of its readings is part read, not finished: a label it lacks wasn't
        read, which isn't a no."""
        if running:
            return RUNNING
        if self.finished is None:
            return INTERRUPTED
        if self.about.get("error"):
            return CUT_SHORT
        return PART_READ if any(self.unread()) else FINISHED

    def table(self, name: str) -> pd.DataFrame:
        """One of the run's tables; empty when it isn't written yet, or can't be read."""
        try:
            found = read_table(self.folder, name)
        except (OSError, ValueError):
            found = None
        return pd.DataFrame() if found is None else found

    def outputs(self) -> list[dict]:
        """Each call's output as it came back. It quotes sessions."""
        path = self.folder / "outputs.jsonl"
        if not path.exists():
            return []
        rows = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue  # a line cut off while the run was writing
        return rows

    def totals(self) -> dict[str, float]:
        """Readings the log has a row for (read: by a call, or with nothing to ask), calls
        answered, tokens in and out, and their cost at list price."""
        log = self.table("judge_runs")
        if log.empty:
            return {"read": 0, "calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}
        answered = log[_numbers(log, "input_tokens") > 0]
        return {
            "read": len(log),
            "calls": len(answered),
            "input_tokens": int(_numbers(log, "input_tokens").sum()),
            "output_tokens": int(_numbers(log, "output_tokens").sum()),
            "cost_usd": float(_numbers(log, "cost_usd").sum()),
        }

    def by_reading(self) -> list[dict]:
        """A row per reading: how many sessions it has a log row for, how many of those
        were answered by the model, tokens and cost; the longest answer, since one that
        reaches the cap is cut off; and who served the calls, which for a model reached
        through a router is whoever the router picked."""
        log = self.table("judge_runs")
        rows = []
        if log.empty:
            return rows
        for reading, group in log.groupby("reading", sort=False):
            efforts = sorted({str(e) for e in group["reasoning_effort"] if _said(e)})
            answered = group[_numbers(group, "input_tokens") > 0]
            served = sorted({str(p) for p in answered.get("provider", []) if _said(p)})
            rows.append(
                {
                    "reading": str(reading),
                    "sessions": len(group),
                    "calls": len(answered),
                    "effort": ", ".join(efforts),
                    "input_tokens": int(_numbers(group, "input_tokens").sum()),
                    "output_tokens": int(_numbers(group, "output_tokens").sum()),
                    "longest": int(_numbers(group, "output_tokens").max()),
                    "served": served,
                    "cost_usd": float(_numbers(group, "cost_usd").sum()),
                }
            )
        return rows

    def problems(self) -> Counter:
        """What was dropped from the answers or missing in them, counted over the run."""
        found: Counter = Counter()
        log = self.table("judge_runs")
        for value in log.get("problems", []):
            try:
                found.update(json.loads(value))
            except (TypeError, ValueError):
                continue
        return found


def _said(value: object) -> bool:
    return value is not None and not (isinstance(value, float) and pd.isna(value)) and value != ""


def list_runs(folder: Path) -> list[Run]:
    """The runs under `folder`, newest first."""
    if not folder.is_dir():
        return []
    runs = [run for path in folder.iterdir() if path.is_dir() and (run := Run.read(path))]
    return sorted(runs, key=lambda run: (run.about.get("started") or "", run.name), reverse=True)


def typical_output(runs: Sequence[Run], candidate: str) -> float | None:
    """Output tokens per answered call on this candidate's earlier runs here, or None when
    there are none. The cost page uses it: the cap on output is far above what calls use."""
    calls = tokens = 0
    for run in runs:
        if run.about.get("candidate") != candidate:
            continue
        totals = run.totals()
        calls += int(totals["calls"])
        tokens += int(totals["output_tokens"])
    return tokens / calls if calls else None


# The run in progress


@dataclass
class Job:
    """A run this process started: what it has said so far, and how it ended."""

    name: str
    folder: Path
    lines: list[str] = field(default_factory=list)
    error: str | None = None
    done: bool = False
    thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return not self.done


class Jobs:
    """Starts runs in the background, one at a time: a run's readings go to Docent one after
    another, and a second run would only wait on the same limits."""

    def __init__(self, send: Callable = send_run) -> None:
        self._send = send
        self._lock = threading.Lock()
        self._job: Job | None = None

    @property
    def current(self) -> Job | None:
        """The run in progress, if there is one."""
        job = self._job
        return job if job is not None and job.running else None

    def of(self, name: str) -> Job | None:
        """This process's job for the run called `name`: the one in progress, or the last
        one it ran."""
        job = self._job
        return job if job is not None and job.name == name else None

    def start(
        self, plan: Plan, settings: Settings, folder: Path, collection_id: str | None = None
    ) -> Job:
        """Send `plan` in the background and write it to `folder`. Refused while another
        run is in progress."""
        with self._lock:
            if self.current is not None:
                raise RunError("a run is in progress: wait for it to finish")
            job = Job(folder.name, folder)
            self._job = job

        def work() -> None:
            try:
                self._send(
                    plan,
                    settings,
                    collection_id=collection_id,
                    folder=folder,
                    say=job.lines.append,
                )
            except (RunError, PromptError, ScoringError) as error:
                job.error = settings.redact(str(error))
            except Exception as error:  # the page says why; the server stays up
                job.error = settings.redact(_brief(error) or type(error).__name__)
            finally:
                job.done = True

        job.thread = threading.Thread(target=work, name=f"judge-run-{folder.name}", daemon=True)
        job.thread.start()
        return job
