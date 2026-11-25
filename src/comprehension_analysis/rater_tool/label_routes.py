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

A rater labels pass 2 on boundaries that can still change until they are agreed
(labeling.py), so a pass 2 page says which episodes its questions are built on (`basis`,
labeling's `Boundaries.token`) with each answer and when it finishes. If they have changed
since it loaded, the request is refused and the page asks for a reload. The page that
compares pass 2 says it with each decision too: a calibration session's agreed boundaries can
still be changed, and a decision is about an episode as the page showed it. A session
converted again with other human turns changes episodes too, so a page from before that
reloads the same way (#107 review).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pandas as pd
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field

from comprehension_analysis.rater_tool.codebook import PASS1_FIELDS
from comprehension_analysis.rater_tool.label_pages import (
    NOT_CONVERTED,
    NOT_STARTED,
    SessionNotes,
    agree_page,
    label_page,
    message_page,
    note_authors,
    notes_page,
    queue_page,
    rater_names,
    stage_text,
)
from comprehension_analysis.rater_tool.labeling import (
    IN_PASS1,
    IN_PASS2,
    PASS1,
    PASS2,
    RELEASED,
    UNCLAIMED,
    LabelError,
    SessionLabeling,
)
from comprehension_analysis.rater_tool.labels import AGREED, Claim, LabelStore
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
RELOAD_HEADER = "X-Reload"  # on a refusal the page answers by offering to reload
TIDY_PER_TRANSACTION = 400  # pass-2 answers filled in or dropped per transaction, 2 rows each
SETTLE_PER_TRANSACTION = 1000  # gold values settled per transaction, a row each


class LabelRequest(BaseModel):
    field: str
    ref: str
    value: bool | str | dict | None = None
    basis: str | None = None  # pass 2: the episodes the page's questions are built on


class FinishRequest(BaseModel):
    pass_: int = Field(alias="pass")
    basis: str | None = None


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
    basis: str | None = None  # pass 2: the episodes the page compares the raters on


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

    def sees_pass2(session: SessionLabeling, name: str) -> bool:
        """Whether `name` may see the session's pass 2 compared. Not while they are asked
        questions again (labeling.asked_again), on any session: another rater who has
        finished again has an answer there that they haven't given yet. Every rater labels
        a calibration session, at any time, so there only once they have finished its
        pass 2."""
        if session.asked_again(name):
            return False
        return not session.calibration() or store.finished(session.session_id, name, PASS2)

    def refuse_stage(session: SessionLabeling, session_stage: str) -> HTTPException:
        text = stage_text(session_stage, session.calibration())
        return HTTPException(409, f"This session is at: {text}")

    def check_basis(session: SessionLabeling, name: str | None, basis: str | None) -> None:
        """Refuse a pass 2 request from a page loaded before an episode changed (a boundary
        was changed, or the session was converted again): a rater's answer (`name`), since
        its questions may not be the ones they are asked now, or a decision where pass 2 is
        compared (no `name`: the gold boundaries), since the episode it is about may not be
        the one the page showed."""
        if basis is None or basis == session.boundaries(name).token:
            return
        detail = (
            "its questions may have changed. Reload the page; your saved answers are kept."
            if name
            else "what it compares may have changed. Reload the page before deciding."
        )
        raise HTTPException(
            409,
            f"This session's episodes changed since this page loaded, so {detail}",
            headers={RELOAD_HEADER: "1"},
        )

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
        out = []
        for claim in store.claims(session_id=session_id):
            if (claim.rater, PASS2) in finished:
                where = "finished pass 2"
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
                calibration.append((session_id, NOT_STARTED, raters_on(session_id), ""))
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
        """Take a calibration session to label on your own, or go on with it. Every rater
        labels it, so it can be taken at any time, also once its boundaries are agreed."""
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
                "Take sessions from the rating queue, or start a "
                "calibration session from the queue page.",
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
        blind = queue().blind(session_id)
        return label_page(session, name, session_stage, transluce, blind=blind)

    @app.post("/label/{session_id}")
    def save_label(session_id: str, body: LabelRequest, request: Request) -> dict:
        name = rater(request)

        def save() -> dict:
            session = stored(session_id)
            session_stage = stage(session, name)
            pass1 = body.field in PASS1_NAMES
            allowed = (
                session_stage == IN_PASS1 if pass1 else session.labels_pass2(name, session_stage)
            )
            if not allowed:
                raise refuse_stage(session, session_stage)
            try:
                if pass1:
                    transcript, _, position = body.ref.partition(":")
                    if transcript != "main" or not position.isdigit():
                        raise LabelError(f"{body.ref} isn't a main-transcript message")
                    session.set_pass1(name, body.field, int(position), body.value)
                    return {"changes": session.changes_to_proposal(name)}
                check_basis(session, name, body.basis)
                session.set_pass2(name, body.field, body.ref, body.value)
            except LabelError as error:
                raise HTTPException(422, str(error)) from error
            return {}

        return store.atomic(save)

    @app.post("/label/{session_id}/note")
    def note(session_id: str, body: NoteRequest, request: Request) -> dict:
        """A rater's note on a message: free text beside the labels. It can be written or
        changed at any stage, also once the session is done (Nov 24: raters write down what
        they find later). Empty text removes it."""
        name = rater(request)

        def save() -> dict:
            session = stored(session_id)
            session_stage = stage(session, name)
            if session_stage in (UNCLAIMED, RELEASED):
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
            if body.basis not in (None, session.boundaries(name).token):
                return 0  # the page is out of date: the finish below says so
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
            check_basis(session, name, body.basis)
            return {"missing": session.finish_pass2(name, SETTLE_PER_TRANSACTION)}

        result = store.atomic(finish_pass)
        if body.pass_ == PASS2 and not result["missing"]:
            labeling(session_id)  # the rest of the gold it settles, in transactions of its own
        return result

    def adjudicator(session: SessionLabeling, name: str) -> RatingQueue:
        """The rating queue, once `name` may adjudicate the session. Whether a session is
        adjudicated blind comes from the queue file, so a session it doesn't list (or no
        queue file at all) is refused rather than taken for a pilot session. Full-sample
        sessions are adjudicated blind, so not by anyone who took them. Every rater labels a
        calibration session, at any time, so only raters who have finished pass 1 on it see
        its boundaries compared (and pass 2 only once they have finished that: `sees_pass2`)."""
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
        if session.calibration() and not store.finished(session.session_id, name, PASS1):
            raise HTTPException(
                403,
                "Every rater labels this calibration session, so only raters who have finished "
                "pass 1 on it see its boundaries compared. Label it from the queue page first.",
            )
        return order

    def sees_compared(session: SessionLabeling, name: str) -> bool:
        """Whether `name` may see the session compared: `adjudicator`'s rules, as yes or no."""
        if not session.boundaries_compared():
            return False
        try:
            adjudicator(session, name)
        except HTTPException:
            return False
        return True

    def session_notes(session_id: str, name: str, order: RatingQueue, row: int) -> SessionNotes:
        """What `name` may see of what has been written down on a session: no more than its
        own pages show them. Their own notes always. Once they may see it compared, the notes
        the comparison shows (pass 1's until pass 2 is compared for them, under the names it
        uses) and the decisions it lists: the boundaries', and pass 2's once that is compared
        for them. Reads only: unlike the comparison, it settles nothing first."""
        written = store.notes(session_id)
        own = tuple((note.ref, name, note.text) for note in written if note.rater == name)
        decided = [gold for gold in store.gold(session_id).values() if gold.decided_by != AGREED]
        session = stored(session_id) if written or decided else None
        if session is None or not sees_compared(session, name):
            return SessionNotes(row, session_id, False, False, (), own)
        blind = order.blind(session_id)
        pass2 = session.boundaries_agreed() and sees_pass2(session, name)
        pass2 = pass2 and bool(session.pass2_raters())
        shown = session.all_notes(pass1_only=not pass2)
        compared = session.pass2_raters() if pass2 else session.pass1_raters()
        authors = note_authors(
            session_id,
            rater_names(session_id, compared, blind),
            {rater for notes in shown.values() for rater, _ in notes},
            blind,
        )
        notes = [
            (ref, authors[rater], text) for ref, notes in shown.items() for rater, text in notes
        ]
        # Their own later notes too, which the comparison holds back until pass 2 is compared.
        theirs = {ref for ref, notes in shown.items() for rater, _ in notes if rater == name}
        notes += [(ref, authors.get(name, name), text) for ref, _, text in own if ref not in theirs]
        return SessionNotes(
            row,
            session_id,
            session.calibration(),
            True,
            tuple(gold for gold in decided if pass2 or gold.field in PASS1_NAMES),
            tuple(notes),
        )

    @app.get("/notes", response_class=HTMLResponse)
    def notes_view(request: Request) -> str:
        """Everything written down so far, in one place: each session's decision reasons and
        notes, in the order of the rating queue file."""
        name = rater(request)
        order = queue()
        row_of = {session_id: row for row, session_id in enumerate(order.samples, start=1)}
        sections = []
        for session_id in sorted(set(store.sessions()) & set(row_of), key=row_of.__getitem__):
            if not available(session_id):
                continue
            section = session_notes(session_id, name, order, row_of[session_id])
            if section.decisions or section.notes:
                sections.append(section)
        return notes_page(name, sections)

    @app.get("/agree/{session_id}", response_class=HTMLResponse)
    def agree_view(
        session_id: str,
        request: Request,
        pass_: int = Query(0, alias="pass"),
        every: int = Query(0, alias="all"),
    ) -> str:
        """The session compared: its pass 2 once that is compared, else its boundaries;
        `?pass=1` shows the boundaries again after that, and `&all=1` every boundary of a
        calibration session whose boundaries are agreed, to change any of them. On pass 2,
        `?all=1` lists every question, to change an answer the raters all gave or add
        misbehavior none of them marked."""
        name = rater(request)
        session = labeling(session_id)
        if not session.boundaries_compared():
            return message_page(
                "Nothing to adjudicate yet",
                "A session is adjudicated once two raters have finished pass 1 on it.",
            )
        order = adjudicator(session, name)
        return agree_page(
            session,
            name,
            blind=order.blind(session_id),
            pass2=sees_pass2(session, name),
            boundaries=pass_ == PASS1,
            every=bool(every),
            transluce=findings(session_id, session.rows) if findings else None,
        )

    def listed(session: SessionLabeling) -> set[tuple[str, str]]:
        """The pass 2 decisions the comparing page lists whatever its view: where the raters
        differ, and what was decided though they don't."""
        units = [*session.pass2_disagreements(), *session.pass2_corrections()]
        return {(unit.field, unit.ref) for unit in units}

    @app.post("/agree/{session_id}")
    def decide(session_id: str, body: DecideRequest, request: Request) -> dict:
        """Decide a boundary or a pass 2 unit, with a reason. Pass 2: any unit once it is
        compared, also one the raters don't differ on, and misbehavior none of them marked
        (labeling.decide_pass2)."""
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
                    # A change to agreed boundaries moves what the page shows as gold.
                    agreed = session.boundaries_agreed()
                    session.decide(body.field, int(position), body.value, body.reason, name)
                    return {"undecided": len(session.undecided()), "reload": agreed}
                if not session.boundaries_agreed():
                    raise LabelError("the boundaries are adjudicated first")
                if not sees_pass2(session, name):
                    raise HTTPException(
                        403, "Finish pass 2 on this calibration session before deciding it."
                    )
                check_basis(session, None, body.basis)
                before = listed(session)
                session.decide_pass2(body.field, body.ref, body.value, body.reason, name)
                after = listed(session)
            except LabelError as error:
                raise HTTPException(422, str(error)) from error
            return {"undecided": len(session.pass2_undecided()), "reload": before != after}

        return store.atomic(decide_unit)

    @app.post("/agree/{session_id}/boundaries")
    def boundaries_agreed(session_id: str, body: AgreedRequest, request: Request) -> dict:
        """A calibration session's raters say its boundaries are agreed: pass 2 opens on
        them, also for raters who finish pass 1 later."""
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
