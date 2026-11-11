"""The labeling routes: the rating queue and the calibration sessions, labeling a session in
pass 1 and pass 2, and adjudicating it (boundaries, then pass 2).

Who the rater is comes from `rater_of(request)`: the `--rater` name when the tool runs on your
own machine, and the signed-in contributor once it's hosted (#74). Without a rater the routes
refuse, and the viewer and calibration pick work as before.

Each request that writes does its reading and writing in one transaction (`store.atomic`):
when the tool is hosted, copies of it run side by side, and a request that loses a race to
another one's write on the same session runs again and sees that write (labels.py). What can
grow with the session is the exception, since DSQL allows a transaction 3,000 changed rows:
the "no"s finishing pass 2 fills in go first, in transactions of their own, and the gold
values a finished pass settles go in theirs, a bounded number each.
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
    CLOSED,
    NOT_CONVERTED,
    NOT_STARTED,
    agree_page,
    label_page,
    message_page,
    queue_page,
    stage_text,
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
from comprehension_analysis.rater_tool.labels import Claim, LabelStore, claim_is_active
from comprehension_analysis.rater_tool.rating_queue import (
    CLAIM_WINDOW,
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
SETTLE_PER_TRANSACTION = 1000  # gold values settled per transaction, a row each


class LabelRequest(BaseModel):
    field: str
    ref: str
    value: bool | str | dict | None = None


class FinishRequest(BaseModel):
    pass_: int = Field(alias="pass")


class NoteRequest(BaseModel):
    ref: str
    text: str = ""


class AgreedRequest(BaseModel):
    without: list[str] | None = None  # the raters still in pass 1, as the page showed them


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

    def stored(session_id: str) -> SessionLabeling:
        """The session as it is stored: what a request's transaction works on."""
        rows = session_rows(session_id)
        return SessionLabeling(store, session_id, rows, session_units(rows))

    def labeling(session_id: str) -> SessionLabeling:
        """The session with its gold brought up to date first (labeling.settle), a bounded
        number of values per transaction. Not for inside a request's transaction, which the
        settling would all join."""
        session = stored(session_id)
        while store.atomic(lambda: session.settle(SETTLE_PER_TRANSACTION)):
            pass
        return session

    def has_active_claim(session_id: str, name: str) -> bool:
        claims = store.claims(session_id, name)
        return bool(claims) and claim_active(store, claims[0], store.now())

    def stage(session: SessionLabeling, name: str) -> str:
        return session.stage(name, has_active_claim(session.session_id, name))

    def closed_page() -> str:
        return message_page(
            "Calibration session closed",
            "Its boundaries are agreed, so it went on with the raters who had finished pass 1 "
            "and takes no one new.",
        )

    def refuse_stage(session: SessionLabeling, session_stage: str) -> HTTPException:
        text = stage_text(session_stage, session.calibration())
        return HTTPException(409, f"This session is at: {text}")

    def claimed(claim: Claim) -> tuple[str, str]:
        """The rater's stage on a session they took, and when their claim is released."""
        if not available(claim.session_id):
            return NOT_CONVERTED, ""
        session_stage = stage(labeling(claim.session_id), claim.rater)
        released = deadline(store, claim)
        note = ""
        if session_stage in (IN_PASS1, IN_PASS2) and released:
            pass_ = 1 if session_stage == IN_PASS1 else 2
            note = f"released {released:%Y-%m-%d} if pass {pass_} isn't finished"
        elif session_stage == RELEASED and released:
            note = f"not finished within a week; released {released:%Y-%m-%d}"
        return session_stage, note

    def raters_on(session_id: str) -> str:
        """Who took a calibration session and how far each is: passes, never labels."""
        finished = store.finished_passes(session_id)
        opened = store.pass2_opened_at(session_id)
        now = store.now()
        out = []
        for claim in store.claims(session_id=session_id):
            if (claim.rater, PASS2) in finished:
                where = "finished pass 2"
            elif not claim_is_active(claim, finished, opened, now, CLAIM_WINDOW):
                where = "released"
            elif (claim.rater, PASS1) not in finished:
                where = "in pass 1"
            else:
                where = "in pass 2" if opened else "finished pass 1"
            out.append(f"{claim.rater}: {where}")
        return " · ".join(out)

    @app.get("/queue", response_class=HTMLResponse)
    def queue_view(request: Request, none: int = 0) -> str:
        name = rater_of(request)
        if not name:
            return queue_page(None, [], [], {})
        order = queue()
        now = store.now()
        claims = {claim.session_id: claim for claim in store.claims(rater=name)}
        mine = [
            (claim.session_id, *claimed(claim))
            for claim in claims.values()
            if not claim.calibration
        ]
        calibration = []
        for session_id in order.calibration:
            if not available(session_id):
                calibration.append((session_id, NOT_CONVERTED, "", ""))
            elif session_id in claims:
                session_stage, note = claimed(claims[session_id])
                calibration.append((session_id, session_stage, raters_on(session_id), note))
            else:
                open_ = store.pass2_opened_at(session_id) is None
                calibration.append(
                    (session_id, NOT_STARTED if open_ else CLOSED, raters_on(session_id), "")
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
    def take_calibration(session_id: str, request: Request):
        """Take a calibration session to label on your own, or go on with it."""
        name = rater(request)
        if not available(session_id):
            raise HTTPException(404, "Session not converted: see docs/rater-tool.md")
        try:
            taken = claim_calibration(queue(), store, session_id, name)
        except ValueError as error:
            raise HTTPException(404, str(error)) from error
        if not taken:
            return HTMLResponse(closed_page(), status_code=409)
        return RedirectResponse(f"/label/{session_id}", status_code=303)

    @app.get("/label/{session_id}", response_class=HTMLResponse)
    def label_view(session_id: str, request: Request) -> str:
        name = rater(request)
        session = labeling(session_id)
        session_stage = stage(session, name)
        if session_stage == UNCLAIMED:
            if session.calibration() and session.boundaries_agreed():
                return closed_page()  # a rater it went on without, or one who never took it
            return message_page(
                "Not your session",
                "Take sessions from the rating queue, or start a "
                "calibration session from the queue page.",
            )
        if session_stage == RELEASED:
            if store.finished(session_id, name, PASS1):
                text = (
                    "Pass 2 wasn't finished within a week of the boundaries being agreed, so "
                    + (
                        "it's adjudicated without yours."
                        if session.calibration()
                        else "another rater will do it."
                    )
                    + " Your pass 1 still counts for the boundaries."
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
            session = stored(session_id)
            session_stage = stage(session, name)
            wanted = IN_PASS1 if body.field in PASS1_NAMES else IN_PASS2
            if session_stage != wanted:
                raise refuse_stage(session, session_stage)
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
            session = stored(session_id)
            session_stage = stage(session, name)
            if session_stage in (UNCLAIMED, RELEASED, DONE):
                raise refuse_stage(session, session_stage)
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
            session = stored(session_id)
            if stage(session, name) != IN_PASS2:
                return 0
            return session.tidy_pass2(name, TIDY_PER_TRANSACTION)

        if body.pass_ == PASS2:
            while store.atomic(tidy):
                pass

        def finish_pass() -> dict:
            session = stored(session_id)
            session_stage = stage(session, name)
            wanted = {PASS1: IN_PASS1, PASS2: IN_PASS2}.get(body.pass_)
            if session_stage != wanted:
                raise refuse_stage(session, session_stage)
            if body.pass_ == PASS1:
                session.finish_pass1(name)
                return {"missing": []}
            return {"missing": session.finish_pass2(name, SETTLE_PER_TRANSACTION)}

        result = store.atomic(finish_pass)
        if body.pass_ == PASS2 and not result["missing"]:
            labeling(session_id)  # the rest of the gold it settles, in transactions of its own
        return result

    def adjudicator(session: SessionLabeling, name: str) -> RatingQueue:
        """The rating queue, once `name` may adjudicate the session. Whether a session is
        adjudicated blind comes from the queue file, so a session it doesn't list (or no
        queue file at all) is refused rather than taken for a pilot session. Full-sample
        sessions are adjudicated blind, so not by anyone who took them. A calibration session
        takes new raters until its boundaries are agreed, so until then only raters who
        finished pass 1 on it see them compared."""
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
        if (
            session.calibration()
            and not session.boundaries_agreed()
            and not store.finished(session.session_id, name, PASS1)
        ):
            raise HTTPException(
                403,
                "This calibration session takes new raters until its boundaries are agreed, so "
                "until then only raters who finished pass 1 on it see them compared. Label it "
                "from the queue page first.",
            )
        return order

    @app.get("/agree/{session_id}", response_class=HTMLResponse)
    def agree_view(session_id: str, request: Request) -> str:
        name = rater(request)
        session = labeling(session_id)
        if not session.boundaries_compared():
            return message_page(
                "Nothing to adjudicate yet",
                "A session is adjudicated once two raters have finished pass 1 on it.",
            )
        order = adjudicator(session, name)
        return agree_page(session, name, blind=order.blind(session_id))

    @app.post("/agree/{session_id}")
    def decide(session_id: str, body: DecideRequest, request: Request) -> dict:
        name = rater(request)
        labeling(session_id)  # settled before the decision's transaction, not inside it

        def decide_unit() -> dict:
            session = stored(session_id)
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

    @app.post("/agree/{session_id}/boundaries")
    def boundaries_agreed(session_id: str, body: AgreedRequest, request: Request) -> dict:
        """A calibration session's raters say its boundaries are agreed: pass 2 opens for
        those who finished pass 1, and it takes no one else."""
        name = rater(request)

        def agree() -> dict:
            session = stored(session_id)
            adjudicator(session, name)
            try:
                session.agree_boundaries(body.without)
            except LabelError as error:
                raise HTTPException(422, str(error)) from error
            return {}

        return store.atomic(agree)
