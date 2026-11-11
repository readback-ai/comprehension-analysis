"""The labeling routes: the rating queue, labeling a session in pass 1 and pass 2, and
adjudicating it (boundaries, then pass 2).

Who the rater is comes from `rater_of(request)`: the `--rater` name when the tool runs on your
own machine, and the signed-in contributor once it's hosted (#74). Without a rater the routes
refuse, and the viewer and calibration pick work as before.

Each request that writes does its reading and writing in one transaction (`store.atomic`):
when the tool is hosted, copies of it run side by side, and a request that loses a race to
another one's write on the same session runs again and sees that write (labels.py). Finishing
pass 2 is the exception: the "no"s it fills in go first, in transactions of their own, so the
one that finishes and settles the pass stays under DSQL's 3,000 changed rows.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pandas as pd
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field

from comprehension_analysis.rater_tool.codebook import PASS1_FIELDS
from comprehension_analysis.rater_tool.label_pages import (
    STAGE_TEXT,
    agree_page,
    label_page,
    message_page,
    queue_page,
)
from comprehension_analysis.rater_tool.labeling import (
    DONE,
    IN_PASS1,
    IN_PASS2,
    PASS1,
    PASS2,
    RELEASED,
    UNCLAIMED,
    LabelError,
    SessionLabeling,
)
from comprehension_analysis.rater_tool.labels import LabelStore
from comprehension_analysis.rater_tool.rating_queue import (
    RatingQueue,
    active_raters,
    claim_active,
    claim_calibration,
    deadline,
    load_queue,
    next_session,
)
from comprehension_analysis.rater_tool.units import session_units
from comprehension_analysis.transluce_findings import SessionFindings

PASS1_NAMES = {field.name for field in PASS1_FIELDS}
TIDY_PER_TRANSACTION = 400  # pass-2 answers filled in or dropped per transaction, 2 rows each


class LabelRequest(BaseModel):
    field: str
    ref: str
    value: bool | str | dict | None = None


class FinishRequest(BaseModel):
    pass_: int = Field(alias="pass")


class NoteRequest(BaseModel):
    ref: str
    text: str = ""


class DecideRequest(BaseModel):
    field: str
    ref: str
    value: bool | str | dict | None = None
    reason: str = ""


def add_labeling_routes(
    app: FastAPI,
    *,
    store: LabelStore,
    queue_path: Path,
    session_rows: Callable[[str], pd.DataFrame],
    available: Callable[[str], bool],
    rater_of: Callable[[Request], str | None],
    findings: Callable[[str, pd.DataFrame], SessionFindings] | None = None,
) -> None:
    """The labeling routes. `findings` gives Transluce's overselling finding on a session,
    shown on its labeling page (#99)."""

    def queue() -> RatingQueue:
        return load_queue(queue_path) if queue_path.exists() else RatingQueue((), ())

    def rater(request: Request) -> str:
        name = rater_of(request)
        if not name:
            raise HTTPException(403, "Start the tool with --rater YOUR_NAME to label.")
        return name

    def labeling(session_id: str) -> SessionLabeling:
        rows = session_rows(session_id)
        session = SessionLabeling(store, session_id, rows, session_units(rows))
        store.atomic(session.settle)
        return session

    def has_active_claim(session_id: str, name: str) -> bool:
        claims = store.claims(session_id, name)
        return bool(claims) and claim_active(store, claims[0], store.now())

    def stage(session: SessionLabeling, name: str) -> str:
        return session.stage(name, has_active_claim(session.session_id, name))

    @app.get("/queue", response_class=HTMLResponse)
    def queue_view(request: Request, none: int = 0) -> str:
        name = rater_of(request)
        if not name:
            return queue_page(None, [], [], {})
        order = queue()
        now = store.now()
        mine = []
        for claim in store.claims(rater=name):
            if claim.joint:
                continue
            if not available(claim.session_id):
                mine.append((claim.session_id, "not converted", ""))
                continue
            session_stage = stage(labeling(claim.session_id), name)
            released = deadline(store, claim)
            note = ""
            if session_stage in (IN_PASS1, IN_PASS2) and released:
                pass_ = 1 if session_stage == IN_PASS1 else 2
                note = f"released {released:%Y-%m-%d} if pass {pass_} isn't finished"
            elif session_stage == RELEASED and released:
                note = f"not finished within a week; released {released:%Y-%m-%d}"
            mine.append((claim.session_id, session_stage, note))
        calibration = []
        for session_id in order.calibration:
            claims = store.claims(session_id=session_id)
            if not claims:
                calibration.append((session_id, "not started", ""))
            elif not available(session_id):
                calibration.append((session_id, "not converted", claims[0].rater))
            else:
                entered_by = claims[0].rater
                calibration.append(
                    (session_id, stage(labeling(session_id), entered_by), entered_by)
                )
        counts = {
            "queued": len(order.order),
            "full": sum(len(active_raters(store, sid, now)) >= 2 for sid in order.order),
            "unconverted": sum(not available(sid) for sid in order.order),
        }
        message = ""
        if not queue_path.exists():
            message = f"No rating queue at {queue_path} yet."
        elif none:
            message = "No session needs you right now."
        return queue_page(name, mine, calibration, counts, message)

    @app.post("/queue/next")
    def take_next(request: Request):
        name = rater(request)
        session_id = next_session(queue(), store, name, available)
        if session_id is None:
            return RedirectResponse("/queue?none=1", status_code=303)
        return RedirectResponse(f"/label/{session_id}", status_code=303)

    @app.post("/calibration/{session_id}")
    def label_together(session_id: str, request: Request):
        name = rater(request)
        if not available(session_id):
            raise HTTPException(404, "Session not converted: see docs/rater-tool.md")
        try:
            claim_calibration(queue(), store, session_id, name)
        except ValueError as error:
            raise HTTPException(404, str(error)) from error
        return RedirectResponse(f"/label/{session_id}", status_code=303)

    @app.get("/label/{session_id}", response_class=HTMLResponse)
    def label_view(session_id: str, request: Request) -> str:
        name = rater(request)
        session = labeling(session_id)
        session_stage = stage(session, name)
        if session_stage == UNCLAIMED:
            return message_page(
                "Not your session",
                "Take sessions from the rating queue, or label a "
                "calibration session together from the queue page.",
            )
        if session_stage == RELEASED:
            if store.finished(session_id, name, PASS1):
                text = (
                    "Pass 2 wasn't finished within a week of the boundaries being agreed, so "
                    "another rater will do it. Your pass 1 still counts for the boundaries."
                )
            else:
                text = (
                    "Pass 1 wasn't finished within a week of taking this session, so it went "
                    "back to the queue for another rater."
                )
            return message_page("Claim released", text)
        transluce = findings(session_id, session.rows) if findings else None
        return label_page(session, name, session_stage, transluce)

    @app.post("/label/{session_id}")
    def save_label(session_id: str, body: LabelRequest, request: Request) -> dict:
        name = rater(request)

        def save() -> dict:
            session = labeling(session_id)
            session_stage = stage(session, name)
            wanted = IN_PASS1 if body.field in PASS1_NAMES else IN_PASS2
            if session_stage != wanted:
                raise HTTPException(
                    409, f"This session is at: {STAGE_TEXT.get(session_stage, session_stage)}"
                )
            try:
                if wanted == IN_PASS1:
                    transcript, _, position = body.ref.partition(":")
                    if transcript != "main" or not position.isdigit():
                        raise LabelError(f"{body.ref} isn't a main-transcript message")
                    session.set_pass1(name, body.field, int(position), body.value)
                    return {"changes": session.changes_to_proposal(name)}
                session.set_pass2(name, body.field, body.ref, body.value)
            except LabelError as error:
                raise HTTPException(422, str(error)) from error
            return {}

        return store.atomic(save)

    @app.post("/label/{session_id}/note")
    def note(session_id: str, body: NoteRequest, request: Request) -> dict:
        """A rater's note on a message: free text beside the labels, kept until the session
        is done. Empty text removes it."""
        name = rater(request)

        def save() -> dict:
            session = labeling(session_id)
            session_stage = stage(session, name)
            if session_stage in (UNCLAIMED, RELEASED, DONE):
                raise HTTPException(
                    409, f"This session is at: {STAGE_TEXT.get(session_stage, session_stage)}"
                )
            try:
                session.set_note(name, body.ref, body.text)
            except LabelError as error:
                raise HTTPException(422, str(error)) from error
            return {}

        return store.atomic(save)

    @app.post("/label/{session_id}/finish")
    def finish(session_id: str, body: FinishRequest, request: Request) -> dict:
        name = rater(request)

        def tidy() -> int:
            session = labeling(session_id)
            if stage(session, name) != IN_PASS2:
                return 0
            return session.tidy_pass2(name, TIDY_PER_TRANSACTION)

        if body.pass_ == PASS2:
            while store.atomic(tidy):
                pass

        def finish_pass() -> dict:
            session = labeling(session_id)
            session_stage = stage(session, name)
            wanted = {PASS1: IN_PASS1, PASS2: IN_PASS2}.get(body.pass_)
            if session_stage != wanted:
                raise HTTPException(
                    409, f"This session is at: {STAGE_TEXT.get(session_stage, session_stage)}"
                )
            if body.pass_ == PASS1:
                session.finish_pass1(name)
                return {"missing": []}
            return {"missing": session.finish_pass2(name)}

        return store.atomic(finish_pass)

    def adjudicator(session: SessionLabeling, name: str) -> RatingQueue:
        """The rating queue, once `name` may adjudicate the session. Whether a session is
        adjudicated blind comes from the queue file, so a session it doesn't list (or no
        queue file at all) is refused rather than taken for a pilot session. Full-sample
        sessions are adjudicated blind, so not by anyone who took them."""
        order = queue()
        if session.session_id not in order.samples:
            raise HTTPException(
                409,
                f"This session isn't in the rating queue file ({queue_path}), so the tool "
                "can't tell whether it's adjudicated blind. Start the tool with the queue that "
                "lists it (--queue PATH).",
            )
        if order.blind(session.session_id) and name in session.claimed_by():
            raise HTTPException(
                403,
                "You labeled this full-sample session, so it's adjudicated blind by the PI or "
                "another contributor who didn't label it.",
            )
        return order

    @app.get("/agree/{session_id}", response_class=HTMLResponse)
    def agree_view(session_id: str, request: Request) -> str:
        name = rater(request)
        session = labeling(session_id)
        if session.joint() or len(session.pass1_raters()) < 2:
            return message_page(
                "Nothing to adjudicate yet",
                "A session is adjudicated once two raters have finished pass 1 on it.",
            )
        order = adjudicator(session, name)
        return agree_page(session, name, blind=order.blind(session_id))

    @app.post("/agree/{session_id}")
    def decide(session_id: str, body: DecideRequest, request: Request) -> dict:
        name = rater(request)

        def decide_unit() -> dict:
            session = labeling(session_id)
            adjudicator(session, name)
            try:
                if body.field in PASS1_NAMES:
                    transcript, _, position = body.ref.partition(":")
                    if transcript != "main" or not position.isdigit():
                        raise LabelError(f"{body.ref} isn't a main-transcript message")
                    session.decide(body.field, int(position), body.value, body.reason, name)
                    return {"undecided": len(session.undecided()), "reload": False}
                if not session.boundaries_agreed():
                    raise LabelError("the boundaries are adjudicated first")
                before = {(d.field, d.ref) for d in session.pass2_disagreements()}
                session.decide_pass2(body.field, body.ref, body.value, body.reason, name)
                after = {(d.field, d.ref) for d in session.pass2_disagreements()}
            except LabelError as error:
                raise HTTPException(422, str(error)) from error
            return {"undecided": len(session.pass2_undecided()), "reload": before != after}

        return store.atomic(decide_unit)
