"""The rater tool's web app (FastAPI). Run it with `uv run rater-tool`.

It reads the converter's intermediate files under `$CA_DATA_DIR/intermediate/`, the
calibration shortlist and Transluce's overselling export under `$CA_DATA_DIR/transluce/`, and
serves:

- `/`: the shortlist, with the calibration pick and its live coverage check. Opening a
  session shows it below the list (`/session/<session_id>/view`), so the list stays in view;
- `/session/<session_id>`: one session in the transcript viewer, on a page of its own;
- `/session/<session_id>/part`: a collapsed part too long to send with the page, when it's
  opened;
- `POST /coverage` and `POST /pick`: the coverage check, and saving the pick beside the
  shortlist;
- `/queue`, `/label/<session_id>` and `/agree/<session_id>`: labeling and adjudication
  (label_routes.py), with labels stored under `$CA_DATA_DIR/labels/`. `export-labels`
  (export.py) writes them out as tables for the statistics.

It listens on 127.0.0.1 only, for one rater named with `--rater`. `rater-tool-server`
(server.py) hosts it for every contributor, with Hugging Face sign-in (#74).
"""

from __future__ import annotations

import argparse
import os
import re
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel

from comprehension_analysis.claude_code import MAIN_TRANSCRIPT
from comprehension_analysis.config import load_settings
from comprehension_analysis.rater_tool.codebook import CodebookError, codebook
from comprehension_analysis.rater_tool.label_routes import add_labeling_routes
from comprehension_analysis.rater_tool.labels import LabelStore
from comprehension_analysis.rater_tool.pages import (
    document,
    message_part,
    session_page,
    session_view,
    shortlist_page,
)
from comprehension_analysis.rater_tool.pick import (
    PICK_FILE_NAME,
    SHORTLIST_FILE,
    load_shortlist,
    save_pick,
    unmet,
)
from comprehension_analysis.rater_tool.proposal import propose
from comprehension_analysis.rater_tool.rating_queue import QUEUE_FILE
from comprehension_analysis.transluce_findings import TransluceFindings

SESSION_ID = re.compile(r"^[A-Za-z0-9_-]+$")
RATER_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,40}$")
LABELS_FILE_NAME = "labels.sqlite"


class CoverageRequest(BaseModel):
    session_ids: list[str]


class Pick(BaseModel):
    session_id: str
    reason: str = ""


class PickRequest(BaseModel):
    picks: list[Pick]


def create_app(
    intermediate_dir: Path,
    shortlist_path: Path,
    transluce_dir: Path | None = None,
    *,
    labels_path: Path | None = None,
    queue_path: Path | None = None,
    rater_of: Callable[[Request], str | None] | None = None,
    store: LabelStore | None = None,
) -> FastAPI:
    """The app. `transluce_dir` holds the `export-transluce` files; raters see Transluce's
        overselling findings on each session (#99). Labels go to `labels_path` (default:
        `labels/labels.sqlite` beside the intermediate files), or to `store` (the hosted tool's
    database); the rating queue is read from
        `queue_path` (default: `rating_queue.csv` beside the shortlist); `rater_of` says who is
        labeling (default: no one, so labeling is refused). Refuses to start without a definition
        for every field in the codebook (CodebookError)."""
    codebook()
    app = FastAPI(title="Rater tool", docs_url=None, redoc_url=None)
    transluce = TransluceFindings(transluce_dir)
    # A long session's page is a few MB of text; compressed it's about a quarter of that,
    # which is what makes it quick over Wi-Fi.
    app.add_middleware(GZipMiddleware, minimum_size=1000)
    messages_dir = intermediate_dir / "messages"
    pick_path = shortlist_path.parent / PICK_FILE_NAME

    def shortlist() -> pd.DataFrame:
        if not shortlist_path.exists():
            raise HTTPException(404, f"No shortlist at {shortlist_path}")
        return load_shortlist(shortlist_path)

    @app.get("/", response_class=HTMLResponse)
    def shortlist_view() -> str:
        if not shortlist_path.exists():
            return document(
                "Calibration pick",
                f"<main><p>No calibration shortlist at {shortlist_path}. Run the tool from "
                "the repository root, or pass <code>--shortlist</code>.</p></main>",
            )
        table = shortlist()
        converted = {
            sid: human_input(path)
            for sid in table["session_id"]
            if (path := messages_dir / f"{sid}.parquet").exists()
        }
        picked = {}
        if pick_path.exists():
            saved = pd.read_csv(pick_path, dtype=str, keep_default_na=False)
            picked = dict(zip(saved["session_id"], saved["reason"], strict=True))
        return shortlist_page(table, converted, picked)

    def session_rows(session_id: str) -> pd.DataFrame:
        path = messages_dir / f"{session_id}.parquet"
        if not SESSION_ID.match(session_id) or not path.exists():
            raise HTTPException(404, "Session not converted: see docs/rater-tool.md")
        return _read_rows(path, path.stat().st_mtime_ns)

    @app.get("/session/{session_id}", response_class=HTMLResponse)
    def session(session_id: str) -> str:
        rows = session_rows(session_id)
        findings = transluce.for_session(session_id, rows)
        return session_page(session_id, rows, propose(rows), findings)

    @app.get("/session/{session_id}/part", response_class=PlainTextResponse)
    def session_part(session_id: str, ref: str, part: str) -> str:
        """A collapsed part's full text, loaded when it's opened."""
        text = message_part(session_rows(session_id), ref, part)
        if text is None:
            raise HTTPException(404, f"No {part} at {ref}")
        return text

    @app.get("/session/{session_id}/view", response_class=HTMLResponse)
    def session_below_list(session_id: str) -> str:
        """The session as the shortlist page shows it, below its list."""
        rows = session_rows(session_id)
        findings = transluce.for_session(session_id, rows)
        return session_view(session_id, rows, propose(rows), below_list=True, transluce=findings)

    add_labeling_routes(
        app,
        store=store
        or LabelStore(labels_path or intermediate_dir.parent / "labels" / LABELS_FILE_NAME),
        queue_path=queue_path or shortlist_path.parent / QUEUE_FILE.name,
        session_rows=session_rows,
        available=lambda sid: (
            bool(SESSION_ID.match(sid)) and (messages_dir / f"{sid}.parquet").exists()
        ),
        rater_of=rater_of or (lambda request: None),
        findings=transluce.for_session,
    )

    @app.post("/coverage")
    def coverage(request: CoverageRequest) -> dict:
        table = shortlist()
        return {"unmet": unmet(table[table["session_id"].isin(request.session_ids)])}

    @app.post("/pick")
    def pick(request: PickRequest):
        reasons = {p.session_id: p.reason for p in request.picks}
        missing = save_pick(shortlist(), reasons, pick_path)
        if missing:
            return JSONResponse({"missing": missing}, status_code=422)
        return {"saved": str(pick_path)}

    return app


def human_input(path: Path) -> tuple[int, int] | None:
    """Human turns and human actions in a converted session's main transcript, as the
    session view counts them. None when the file predates human actions (#92): converted by an
    older converter, it needs converting again."""
    columns = ["transcript", "is_human_turn", "is_human_action"]
    if not set(columns) <= set(pq.read_schema(path).names):
        return None
    rows = pd.read_parquet(path, columns=columns)
    main = rows[rows["transcript"] == MAIN_TRANSCRIPT]
    return int(main["is_human_turn"].sum()), int(main["is_human_action"].sum())


@lru_cache(maxsize=16)
def _read_rows(path: Path, mtime_ns: int) -> pd.DataFrame:
    """A session's rows, kept while the file is unchanged (`mtime_ns` is part of the key), so
    opening its collapsed parts doesn't read the file again each time."""
    return pd.read_parquet(path)


def main() -> None:
    parser = argparse.ArgumentParser(description="Our rater tool: transcript viewer and pick")
    parser.add_argument(
        "--shortlist", type=Path, default=SHORTLIST_FILE, help="the calibration shortlist CSV"
    )
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument(
        "--rater",
        default=os.environ.get("CA_RATER"),
        help="your name as a rater (or set CA_RATER); needed to label",
    )
    parser.add_argument(
        "--queue", type=Path, default=QUEUE_FILE, help="the rating queue CSV (session order)"
    )
    parser.add_argument(
        "--labels", type=Path, help="the label database (default: $CA_DATA_DIR/labels/)"
    )
    args = parser.parse_args()
    if args.rater is not None and not RATER_NAME.match(args.rater):
        parser.error("--rater: letters, digits, '.', '_' and '-' only, at most 40")

    import uvicorn

    settings = load_settings()
    try:
        app = create_app(
            settings.intermediate_dir,
            args.shortlist,
            settings.transluce_dir,
            labels_path=args.labels or settings.data_dir / "labels" / LABELS_FILE_NAME,
            queue_path=args.queue,
            rater_of=lambda request: args.rater,
        )
    except CodebookError as error:
        parser.error(str(error))
    print(f"Rater tool: http://127.0.0.1:{args.port}/  (Ctrl-C to stop)")
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
