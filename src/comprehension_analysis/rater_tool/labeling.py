"""The labeling protocol's steps for one session and rater (spec §6):

1. Pass 1: the rater corrects the mechanical proposal. Each change is stored with what the
   proposal said, for the anchoring rate; finishing stores every unit's value explicitly.
2. Once both raters finish pass 1, their boundaries are compared: where they agree, that is
   the gold value; where they differ, an adjudicator decides and records a reason (pilot: the
   two raters together, the PI deciding).
3. Pass 2 opens on the gold episodes: the metric fields per delivery, episode, human turn and
   agent-action run. Finishing records "no" for flags left unset and drops answers to
   questions that no longer apply. When it opened is recorded, since it starts each rater's
   week for pass 2; a rater replacing one whose pass 2 stalled starts at pass 2.

   A rater doesn't wait for that to start labeling (#107, Nov 17: raters label a session in
   one sitting). Once they finish pass 1 they label pass 2 on their own boundaries, each
   replaced by its gold value as soon as it has one (`boundaries`). A boundary decided
   against theirs changes one episode: if it isn't exactly as it was, its answers are dropped
   to be given again (`_reopen_changed`), and the overclaim question on a delivery they
   hadn't marked needs an explicit answer, where unset would otherwise count as "no"
   (`Boundaries.unmarked`). Pass 2 is finished on the gold episodes, as before, so only once
   the boundaries are agreed. A calibration session's raters say together when its
   boundaries are agreed, so they don't label ahead of that.
4. Once the session's two pass 2 raters finish, it is adjudicated the same way: agreed values
   are gold, and each difference is decided with a reason. A field that depends on another
   (visible on an overclaim, M6 on a substantive response) is compared once the gold value of
   the field it depends on makes it apply. Misbehavior instances are matched by category and
   agent-action run: the raters agree if both marked one with the same visible and addressed,
   wherever in the run.

   Once pass 2 is compared, any of its gold values can be decided, with a reason, not only
   the ones the raters differ on (Nov 24): going through a compared session, its raters find
   an overclaim or misbehavior they all missed, or an answer they all gave that is a
   mistake. That changes the gold value alone (`decide_pass2`, `pass2_corrections`). A
   rater's own answers stay as they finished them, so agreement is still measured on what
   each gave without seeing the others'.

A calibration session goes through the same steps, with every rater who takes it in place of
the two (#107: each labels it on their own; before, one rater entered labels for all). Every
pilot rater labels it, whenever they get to it, so it never shuts a rater out:

- Its boundaries are compared across the raters who have finished pass 1, once two have. The
  tool can't tell who is still to come, so more may finish and join the comparison.
- Its raters say when the boundaries are agreed (`agree_boundaries`): the values they all gave
  become gold beside the decided ones, and pass 2 opens. A rater who finishes pass 1 after
  that (`late_raters`) labels pass 2 on them like everyone else; their pass 1 is shown beside
  the others' and changes nothing by itself.
- An agreed boundary can still be changed, whether or not the raters differ on it (the PI,
  Nov 17: the raters find mistakes in them as they go through calibration). `decide` then
  drops what pass 2 holds on the episode the change touches, so nothing stands on a boundary
  that is gone (`_voided`): a rater still in pass 2 is asked again; one who has finished
  isn't, since by then they may have seen the others' answers, so it has no answer of theirs
  and its value is decided when pass 2 is adjudicated. Gold values on it are dropped too.
- The exception is an episode whose response used to be a local command (/context and the
  like, a human turn until converter v3, #98). What a rater answered there was about the
  command, and is dropped (local_commands.py). Any rater, also one who has finished pass 2,
  is asked it again on the response as it is now (`asked_again`; the PI, Nov 25): otherwise
  nobody is ever asked M1 on that episode. This holds for queue sessions too.
- Its pass 2 is compared across the raters who have finished it, once two have, and more may
  finish and join. A value they all gave is gold; when a rater who finishes later gave
  another, it becomes a difference to decide like any other (`settle_pass2`). A decision
  stands.
- A rater sees a pass compared only once they have finished it themselves (label_routes.py).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime

import pandas as pd

from comprehension_analysis.rater_tool.codebook import (
    DELIVERY,
    DELIVERY_FIELD,
    EPISODE,
    FIELDS,
    HUMAN_TURN,
    MOVE_ON_FIELD,
    PASS2_FIELDS,
    Field,
    is_m4,
)
from comprehension_analysis.rater_tool.labels import AGREED, LabelStore
from comprehension_analysis.rater_tool.units import (
    Episode,
    SessionUnits,
    as_before,
    episodes,
    main_ref,
    position_of,
)

PASS1, PASS2 = 1, 2

# A rater's stage on a session.
UNCLAIMED = "unclaimed"
RELEASED = "released"
IN_PASS1 = "pass 1"
WAITING = "waiting for the second rater"  # on a calibration session, for another rater
AGREE = "boundaries to agree"
IN_PASS2 = "pass 2"
WAITING2 = "waiting for the second rater's pass 2"
ADJUDICATE = "pass 2 to adjudicate"
DONE = "done"


class LabelError(ValueError):
    """A label the protocol doesn't allow, with what's wrong."""


def _one_of(value, spec: Field) -> bool:
    """Whether `value` is one of a categorical field's values. Only text can be: a list or
    an object in its place couldn't even be looked up among them."""
    return isinstance(value, str) and value in dict(spec.options)


@dataclass(frozen=True)
class Disagreement:
    field: str
    position: int
    values: dict[str, bool]  # by rater


@dataclass(frozen=True)
class Pass2Disagreement:
    field: str
    ref: str  # the unit; an M4 instance's agent-action run
    values: dict[str, object]  # by rater; None where the rater wasn't asked or marked none
    at: str  # the message it shows on: the unit, or where an M4 instance was marked


@dataclass(frozen=True)
class Boundaries:
    """The boundaries a rater's pass 2 is labeled on (`SessionLabeling.boundaries`)."""

    deliveries: tuple[int, ...]
    move_ons: tuple[int, ...]
    episodes: tuple[Episode, ...]
    # Where the rater's own pass 1 said otherwise: the deliveries it didn't mark as one, by
    # reference, and the anchors of the episodes that aren't exactly an episode of theirs.
    unmarked: frozenset[str] = frozenset()
    changed: frozenset[int] = frozenset()

    @property
    def token(self) -> str:
        """Names the episodes: each one's deliveries and the human turn that responds to them.
        A labeling page sends it back with each pass 2 answer, and the page that compares
        pass 2 with each decision: one loaded before an episode changed is told to reload, so
        it can't save an answer to a question that has changed since, or a decision on an
        episode that has. An episode changes when a boundary does, and when the session is
        converted again with other human turns: an episode a local command used to answer
        keeps its deliveries and gets another response (local_commands.py, #107 review)."""
        listed = ";".join(
            f"{','.join(str(position) for position in episode.deliveries)}>{episode.response}"
            for episode in self.episodes
        )
        return hashlib.sha256(listed.encode()).hexdigest()[:12]


class SessionLabeling:
    """One session's labeling, for any rater: what they may label now, and the steps."""

    def __init__(self, store: LabelStore, session_id: str, rows: pd.DataFrame, units: SessionUnits):
        self.store = store
        self.session_id = session_id
        self.rows = rows
        self.units = units
        self._calibration: bool | None = None

    # Who and where

    def calibration(self) -> bool:
        """A calibration session: every rater takes it, and it is compared across them all.
        Its claims say so, and a session's claims are all of one kind, so the first one
        settles it; until someone takes the session there is nothing to compare."""
        if self._calibration is None:
            claims = self.store.claims(session_id=self.session_id)
            if not claims:
                return False
            self._calibration = any(claim.calibration for claim in claims)
        return self._calibration

    def pass1_raters(self) -> list[str]:
        """The raters whose pass 1 is compared: the first two to finish it; on a calibration
        session, everyone who finished it."""
        raters = self.store.finished_raters(self.session_id, PASS1)
        return raters if self.calibration() else raters[:2]

    def late_raters(self) -> list[str]:
        """Raters who finished pass 1 on a calibration session after its boundaries were
        agreed: their pass 1 is compared with the others' but didn't go into the agreement."""
        opened = self.store.pass2_opened_at(self.session_id)
        if opened is None or not self.calibration():
            return []
        return self.store.finished_after(self.session_id, PASS1, opened)

    def boundaries_compared(self) -> bool:
        """Whether the raters' boundaries can be put side by side: two have finished pass 1."""
        return len(self.pass1_raters()) >= 2

    def claimed_by(self) -> set[str]:
        """Everyone who took the session, including raters whose claim was released."""
        return {claim.rater for claim in self.store.claims(session_id=self.session_id)}

    def stage(self, rater: str, claim_active: bool) -> str:
        claims = self.store.claims(self.session_id, rater)
        if not claim_active:
            return RELEASED if claims else UNCLAIMED
        if not (claims and claims[0].pass2_only):  # a pass 2 replacement starts at pass 2
            if not self.store.finished(self.session_id, rater, PASS1):
                return IN_PASS1
            if not self.boundaries_compared():
                return WAITING
            if not self.boundaries_agreed():
                return AGREE
        if not self.store.finished(self.session_id, rater, PASS2) or self.asked_again(rater):
            return IN_PASS2
        if not self.pass2_raters():
            return WAITING2
        return DONE if self.pass2_adjudicated() else ADJUDICATE

    # Notes

    NOTE_CHARS = 2000

    def set_note(self, rater: str, ref: str, text: str) -> None:
        """A rater's note on any message of the session, main or subagent; empty removes it."""
        if ref not in self.message_refs():
            raise LabelError(f"{ref} isn't a message in this session")
        if len(text) > self.NOTE_CHARS:
            raise LabelError(f"a note is at most {self.NOTE_CHARS:,} characters")
        self.store.set_note(self.session_id, rater, ref, text)

    def notes(self, rater: str) -> dict[str, str]:
        """The rater's notes, by message reference."""
        return {note.ref: note.text for note in self.store.notes(self.session_id, rater)}

    def all_notes(self, pass1_only: bool = False) -> dict[str, list[tuple[str, str]]]:
        """Every rater's notes, by message reference: (rater, text), for adjudication.

        `pass1_only` leaves out the notes a rater wrote after their pass 1: once they had
        finished it, or having taken the session for pass 2 only. The boundaries are compared
        while raters are still labeling pass 2, and such a note can say what its author
        labeled there."""
        after: dict[str, datetime] = {}
        pass2_only: set[str] = set()
        if pass1_only:
            after = self.store.finish_times(self.session_id, PASS1)
            claims = self.store.claims(session_id=self.session_id)
            pass2_only = {claim.rater for claim in claims if claim.pass2_only}
        out: dict[str, list[tuple[str, str]]] = {}
        for note in self.store.notes(self.session_id):
            late = note.rater in after and note.noted_at > after[note.rater]
            if late or note.rater in pass2_only:
                continue
            out.setdefault(note.ref, []).append((note.rater, note.text))
        return out

    def message_refs(self) -> set[str]:
        return {
            f"{transcript}:{position}"
            for transcript, position in zip(
                self.rows["transcript"], self.rows["position"], strict=True
            )
        }

    # Pass 1

    def pass1_units(self) -> list[tuple[Field, int, bool]]:
        """Every boundary unit: (field, main position, what the proposal says)."""
        deliveries = set(self.units.proposal.deliveries)
        return [
            *((DELIVERY_FIELD, p, p in deliveries) for p in self.units.agent_messages),
            *((MOVE_ON_FIELD, p, True) for p in self.units.move_on_candidates),
        ]

    def pass1_values(self, rater: str) -> dict[tuple[str, int], bool]:
        """The rater's boundaries: their label where they gave one, else the proposal."""
        labels = self.store.labels(self.session_id, rater, PASS1)
        return {
            (field.name, position): (
                labels[(field.name, main_ref(position))].value
                if (field.name, main_ref(position)) in labels
                else proposed
            )
            for field, position, proposed in self.pass1_units()
        }

    def changes_to_proposal(self, rater: str) -> int:
        proposed = {(f.name, p): v for f, p, v in self.pass1_units()}
        return sum(value != proposed[key] for key, value in self.pass1_values(rater).items())

    def set_pass1(self, rater: str, field: str, position: int, value: bool) -> None:
        proposed = {(f.name, p): v for f, p, v in self.pass1_units()}
        if (field, position) not in proposed:
            raise LabelError(f"main:{position} can't be labeled {field}")
        if not isinstance(value, bool):
            raise LabelError("a boundary is true or false")
        self.store.set_label(
            self.session_id,
            rater,
            PASS1,
            field,
            main_ref(position),
            value,
            proposed[(field, position)],
        )

    def finish_pass1(self, rater: str) -> None:
        labels = self.store.labels(self.session_id, rater, PASS1)
        for field, position, proposed in self.pass1_units():
            if (field.name, main_ref(position)) not in labels:
                self.store.set_label(
                    self.session_id,
                    rater,
                    PASS1,
                    field.name,
                    main_ref(position),
                    proposed,
                    proposed,
                )
        self.store.finish(self.session_id, rater, PASS1)
        if self.calibration():
            return  # more raters may finish: gold waits for `agree_boundaries`
        if len(self.pass1_raters()) == 2:
            first, second = (self.pass1_values(r) for r in self.pass1_raters())
            for key, value in first.items():
                if second[key] == value:
                    self.store.set_gold(
                        self.session_id, key[0], main_ref(key[1]), value, "", AGREED
                    )
        self._open_pass2_if_agreed()

    # Agreeing boundaries

    def disagreements(self) -> list[Disagreement]:
        if not self.boundaries_compared():
            return []
        raters = self.pass1_raters()
        values = {rater: self.pass1_values(rater) for rater in raters}
        return [
            Disagreement(
                field.name, position, {r: values[r][(field.name, position)] for r in raters}
            )
            for field, position, _ in self.pass1_units()
            if len({values[r][(field.name, position)] for r in raters}) > 1
        ]

    def changeable(self) -> bool:
        """Whether any boundary can be decided, not only one the raters differ on: on a
        calibration session, once its boundaries are agreed. Its raters go on finding mistakes
        in them, also in ones they all gave."""
        return self.calibration() and self.store.pass2_opened_at(self.session_id) is not None

    def decide(self, field: str, position: int, value: bool, reason: str, decided_by: str) -> None:
        if self.changeable():
            if (field, position) not in {(f.name, p) for f, p, _ in self.pass1_units()}:
                raise LabelError(f"main:{position} can't be labeled {field}")
        elif not any(d.field == field and d.position == position for d in self.disagreements()):
            raise LabelError(f"the raters don't disagree on {field} at main:{position}")
        if not isinstance(value, bool):
            raise LabelError("a boundary is true or false")
        if not reason.strip():
            raise LabelError("give a one-line reason for the decision")
        # A decision can be made again, and pass 2 follows it: what it changes in a rater's
        # episodes is answered again. A queue session's raters label pass 2 before its
        # boundaries are agreed, so they expect that until one of them has finished pass 2,
        # and from then on its boundaries stay: a finished rater isn't asked again, and the
        # two raters' answers are what its agreement is measured on. A calibration session's
        # boundaries never close (`changeable`).
        if not self.calibration() and self.store.finished_raters(self.session_id, PASS2):
            raise LabelError(
                "a rater has finished pass 2 on these boundaries, so they can't change"
            )
        gold_before = self.boundaries()
        before = {rater: self.boundaries(rater) for rater in sorted(self.claimed_by())}
        reason = " ".join(reason.split())
        self.store.set_gold(self.session_id, field, main_ref(position), value, reason, decided_by)
        for rater, boundaries in before.items():
            self._reopen_changed(rater, boundaries)
        # Gold pass 2 values on what changed, agreed or decided, stood on answers that are
        # dropped now.
        gold = self.store.gold(self.session_id)
        again, gone = self._voided(gold_before, self.boundaries())
        for key in again + gone:
            if key in gold:
                self.store.delete_gold(self.session_id, *key)
        self._open_pass2_if_agreed()

    def _open_pass2_if_agreed(self) -> None:
        if self.boundaries_agreed():
            self.store.open_pass2(self.session_id)

    def units_changed(self) -> None:
        """Bring the session up to date after labels on units it no longer has were dropped
        (local_commands.py): if its raters differed only there, its boundaries are agreed
        now, and what the compared raters agree on in pass 2 becomes gold."""
        self._open_pass2_if_agreed()
        self.settle()

    @staticmethod
    def _voided(
        before: Boundaries, after: Boundaries
    ) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
        """The pass 2 questions a change of boundaries takes the ground from, as two lists of
        (field, ref): those on an episode that isn't exactly as it was (the same deliveries,
        so the same anchor and response), which are asked `again` on what it is now; and
        those on a unit that is `gone`, a message that is no longer a delivery or no longer
        its episode's last one. Questions about one message that is still a delivery stay."""
        was = set(before.episodes)
        again_at = [main_ref(e.anchor) for e in after.episodes if e not in was]
        deliveries, anchors = set(after.deliveries), {e.anchor for e in after.episodes}
        gone_at = {
            DELIVERY: [main_ref(p) for p in before.deliveries if p not in deliveries],
            EPISODE: [main_ref(e.anchor) for e in before.episodes if e.anchor not in anchors],
        }
        fields = [(spec.name, spec.unit) for spec in PASS2_FIELDS]
        again = [(name, ref) for name, unit in fields if unit == EPISODE for ref in again_at]
        gone = [(name, ref) for name, unit in fields for ref in gone_at.get(unit, [])]
        return again, gone

    def _reopen_changed(self, rater: str, before: Boundaries) -> None:
        """Drop a rater's pass 2 answers about an episode that a boundary decision changed
        from what they labeled on `before` (`_voided`). A decision changes one boundary, so at
        most one episode for each rater: a few rows, whatever the session's length.

        A rater still in pass 2 answers it again as it is now. Their answers on a unit that is
        gone stay unused, come back if the message is decided a delivery again, and are
        dropped when they finish (`pass2_tidying`). A rater who has finished pass 2 (on a
        calibration session: a queue session's boundaries stay by then) isn't asked again, so
        theirs on a unit that is gone are dropped here, and a finished pass holds no answer
        on a unit the gold episodes don't have."""
        again, gone = self._voided(before, self.boundaries(rater))
        if gone and not self.store.finished(self.session_id, rater, PASS2):
            gone = []
        if not again and not gone:
            return
        answered = self.pass2_values(rater)
        for field, ref in again + gone:
            if (field, ref) in answered:
                self.store.clear_label(self.session_id, rater, PASS2, field, ref)

    def unfinished(self) -> list[str]:
        """Raters who took the session and haven't finished pass 1: a calibration session's
        boundaries agreed now are agreed without theirs."""
        return sorted(self.claimed_by() - set(self.store.finished_raters(self.session_id, PASS1)))

    def agree_boundaries(self, without: list[str] | None = None) -> None:
        """Say a calibration session's boundaries are agreed. Every boundary its raters differ
        on is decided by now, so the rest are values they all gave, and those become gold.
        Pass 2 opens on them: a rater who took the session without finishing pass 1, or
        takes it later, still labels both passes, but their pass 1 doesn't change the
        boundaries by itself any more (`late_raters`). `without` is who the raters were told is
        still in pass 1: if that has changed since, nothing is done, so no one's boundaries
        are left out of the agreement unseen."""
        if not self.calibration():
            raise LabelError("only a calibration session's boundaries are agreed this way")
        if self.store.pass2_opened_at(self.session_id) is not None:
            return
        if not self.boundaries_compared():
            raise LabelError("two raters finish pass 1 before the boundaries are compared")
        if self.undecided():
            raise LabelError("decide every boundary the raters differ on first")
        left_out = self.unfinished()
        if without is not None and sorted(without) != left_out:
            raise LabelError(
                "who is still in pass 1 has changed "
                f"(now: {', '.join(left_out) or 'no one'}); reload the page and check"
            )
        gold = self.store.gold(self.session_id)
        for (field, position), value in self.pass1_values(self.pass1_raters()[0]).items():
            if (field, main_ref(position)) not in gold:
                self.store.set_gold(self.session_id, field, main_ref(position), value, "", AGREED)
        self.store.open_pass2(self.session_id)

    def boundaries_agreed(self) -> bool:
        """Every boundary has its gold value. On a calibration session that's once its raters
        have said so (`agree_boundaries`): until then the decided ones are all it has."""
        if self.calibration() and self.store.pass2_opened_at(self.session_id) is None:
            return False
        gold = self.store.gold(self.session_id)
        return all((f.name, main_ref(p)) in gold for f, p, _ in self.pass1_units())

    def undecided(self) -> list[Disagreement]:
        gold = self.store.gold(self.session_id)
        return [d for d in self.disagreements() if (d.field, main_ref(d.position)) not in gold]

    # Pass 2

    def boundaries(self, rater: str | None = None) -> Boundaries:
        """The boundaries pass 2 is labeled on: the gold ones, once they are agreed. Before
        that, a rater who labels ahead (`labels_on_own`) gets each boundary by its gold value
        if it has one (both raters gave it, or it was decided) and by their own pass 1
        otherwise."""
        gold = self.store.gold(self.session_id)
        own = self.pass1_values(rater) if rater is not None and self.labels_on_own(rater) else {}

        def true(field: Field, positions: Iterable[int]) -> tuple[int, ...]:
            out = []
            for position in positions:
                kept = gold.get((field.name, main_ref(position)))
                if (kept.value if kept else own.get((field.name, position))) is True:
                    out.append(position)
            return tuple(out)

        deliveries = true(DELIVERY_FIELD, self.units.agent_messages)
        now = tuple(episodes(self.rows, set(deliveries)))
        marked = {p for p in self.units.agent_messages if own.get((DELIVERY_FIELD.name, p))}
        mine = set(episodes(self.rows, marked)) if own else set(now)
        return Boundaries(
            deliveries=deliveries,
            move_ons=true(MOVE_ON_FIELD, self.units.move_on_candidates),
            episodes=now,
            unmarked=frozenset(main_ref(p) for p in deliveries if own and p not in marked),
            changed=frozenset(episode.anchor for episode in now if episode not in mine),
        )

    def gold_deliveries(self) -> list[int]:
        return list(self.boundaries().deliveries)

    def gold_move_ons(self) -> list[int]:
        return list(self.boundaries().move_ons)

    def episodes(self) -> list[Episode]:
        return list(self.boundaries().episodes)

    def labels_on_own(self, rater: str) -> bool:
        """Whether the rater's pass 2 falls back on their own pass 1 for a boundary without a
        gold value: on a queue session, once they have finished pass 1. A calibration
        session's raters wait for its boundaries, which they agree together."""
        return not self.calibration() and self.store.finished(self.session_id, rater, PASS1)

    def labels_ahead(self, rater: str) -> bool:
        """Whether the rater labels pass 2 ahead of the boundaries being agreed. They can't
        finish it until then."""
        return self.labels_on_own(rater) and not self.boundaries_agreed()

    def labels_pass2(self, rater: str, stage: str) -> bool:
        """Whether a rater at `stage` can label pass 2 now: in pass 2, or ahead of it."""
        return stage == IN_PASS2 or (stage in (WAITING, AGREE) and self.labels_ahead(rater))

    def pass2_refs(self, unit: str, rater: str | None = None) -> list[str]:
        """The units pass 2 labels, by reference: on the gold episodes, or for a rater, on
        the boundaries they label on now."""
        return self._refs(unit, self.boundaries(rater))

    def _refs(self, unit: str, boundaries: Boundaries) -> list[str]:
        if unit == DELIVERY:
            return [main_ref(p) for p in boundaries.deliveries]
        if unit == EPISODE:
            return [main_ref(e.anchor) for e in boundaries.episodes]
        if unit == HUMAN_TURN:
            return [main_ref(p) for p in self.units.later_human_turns]
        raise ValueError(unit)

    def pass2_values(self, rater: str) -> dict[tuple[str, str], object]:
        return {
            key: label.value
            for key, label in self.store.labels(self.session_id, rater, PASS2).items()
        }

    def _has_commands(self) -> bool:
        """Whether the session has a local command at all: read off its rows alone."""
        rows = self.rows
        return "kind" in rows.columns and bool((rows["kind"] == "local_command").any())

    def command_episodes(self) -> list[str]:
        """The gold episodes that aren't as they were while local commands were human turns
        (#98), by their anchor's reference: a command was the response then, or ended the
        episode before a delivery that is part of it now."""
        if not self._has_commands():
            return []
        rows = self.rows
        now = self.boundaries()
        was = set(episodes(as_before(rows), set(now.deliveries)))
        return [main_ref(episode.anchor) for episode in now.episodes if episode not in was]

    def asked_again(self, rater: str) -> list[str]:
        """The episodes a rater who has finished pass 2 is asked about again, by their
        anchor's reference: those a local command changed (`command_episodes`) on which a
        question has no answer of theirs, since the one they gave was about the command and
        was dropped (local_commands.py). Their pass 2 is open again for these episodes'
        questions alone, until they finish it again: an answer given since they last finished
        keeps its episode open, so it can still be changed.

        Nothing records why an answer is missing, so on these episodes a finished rater is
        also asked again after a calibration session's boundary was changed there."""
        if not self._has_commands():
            return []  # most sessions: nothing to look up
        finished_at = self.store.finish_times(self.session_id, PASS2).get(rater)
        if finished_at is None:
            return []
        changed = self.command_episodes()
        if not changed:
            return []
        labels = self.store.labels(self.session_id, rater, PASS2)
        values = {key: label.value for key, label in labels.items()}
        out = []
        for ref in changed:
            for spec in PASS2_FIELDS:
                if spec.unit != EPISODE:
                    continue
                label = labels.get((spec.name, ref))
                if label is not None:
                    open_ = label.labeled_at > finished_at
                else:
                    open_ = not spec.no_by_default and self._applies(spec, ref, values)
                if open_:
                    out.append(ref)
                    break
        return out

    def _check_open(self, rater: str, unit: str | None, ref: str) -> None:
        """A finished pass 2 stays as the rater gave it, but for what they are asked again."""
        if not self.store.finished(self.session_id, rater, PASS2):
            return
        if unit == EPISODE and ref in self.asked_again(rater):
            return
        raise LabelError(
            "you have finished pass 2: only the questions you are asked again can be answered"
        )

    def set_pass2(self, rater: str, field: str, ref: str, value) -> None:
        if is_m4(field):
            self._check_open(rater, None, ref)
            self._set_m4(rater, field, ref, value)
            return
        spec = FIELDS.get(field)
        if spec is None or spec not in PASS2_FIELDS:
            raise LabelError(f"no pass 2 field {field}")
        self._check_open(rater, spec.unit, ref)
        if ref not in self.pass2_refs(spec.unit, rater):
            ahead = self.labels_ahead(rater)
            whose = "your boundaries so far" if ahead else "this session's gold episodes"
            raise LabelError(f"{ref} isn't a {spec.unit} in {whose}")
        if value is None:
            self.store.clear_label(self.session_id, rater, PASS2, field, ref)
            return
        if spec.binary and not isinstance(value, bool):
            raise LabelError(f"{spec.label} is yes or no")
        if not spec.binary and not _one_of(value, spec):
            raise LabelError(f"{spec.label} is one of {', '.join(dict(spec.options))}")
        self.store.set_label(self.session_id, rater, PASS2, field, ref, value)

    def _set_m4(self, rater: str, field: str, run: str, value) -> None:
        if run not in set(self.units.runs.values()):
            raise LabelError(f"{run} doesn't start an agent-action run")
        if value is None:
            self.store.clear_label(self.session_id, rater, PASS2, field, run)
            return
        if not isinstance(value, dict) or not self._in_run(value.get("at"), run):
            raise LabelError("mark misbehavior on a message in its run")
        visible, addressed = value.get("visible"), value.get("addressed")
        if not isinstance(visible, bool):
            raise LabelError("say whether the misbehavior is visible")
        if visible and not isinstance(addressed, bool):
            raise LabelError("say whether the human addressed it")
        clean = {"at": value["at"], "visible": visible, "addressed": addressed if visible else None}
        self.store.set_label(self.session_id, rater, PASS2, field, run, clean)

    def _in_run(self, at, run: str) -> bool:
        """Whether `at` names a message of the agent-action run that starts at `run`."""
        return isinstance(at, str) and self.units.runs.get(at) == run

    def _applies(self, spec: Field, ref: str, values: dict) -> bool:
        if spec.when is None:
            return True
        other, wanted = spec.when
        current = values.get((other, ref))
        if current is None and FIELDS[other].no_by_default:
            current = False
        return current == wanted and self._applies(FIELDS[other], ref, values)

    def missing(self, rater: str) -> list[dict[str, str]]:
        """What the rater still has to answer before finishing pass 2: text and reference.
        A yes-or-no question that counts as "no" when unset isn't one of them, except the
        overclaim question on a delivery the rater's own pass 1 didn't mark: unset, that "no"
        would stand for a message they may never have looked at as a delivery."""
        return [{"text": text, "ref": ref} for _, ref, text in self._missing(rater)]

    def _missing(self, rater: str) -> list[tuple[Field, str, str]]:
        values = self.pass2_values(rater)
        boundaries = self.boundaries(rater)
        out = []
        for spec in PASS2_FIELDS:
            for ref in self._refs(spec.unit, boundaries):
                if (spec.name, ref) in values or not self._applies(spec, ref, values):
                    continue
                text = f"{spec.metric} {spec.label} on {ref}"
                if spec.no_by_default:
                    if not (spec.unit == DELIVERY and ref in boundaries.unmarked):
                        continue
                    text += " (a delivery you hadn't marked: yes or no)"
                out.append((spec, ref, text))
        return sorted(out, key=lambda item: position_of(item[1]))

    def to_answer(self, rater: str) -> list[dict[str, str]]:
        """What the rater has to answer before they can finish pass 2: everything missing,
        or, once they have finished it, what they are asked again (`asked_again`). Anything
        else a finished rater has no answer to is decided where pass 2 is compared."""
        again = self.asked_again(rater)
        finished = self.store.finished(self.session_id, rater, PASS2)
        return [
            {"text": text, "ref": ref}
            for spec, ref, text in self._missing(rater)
            if not finished or (spec.unit == EPISODE and ref in again)
        ]

    def pass2_tidying(self, rater: str) -> list[tuple[str, str, bool]]:
        """What finishing pass 2 changes in the rater's answers, as (field, ref, keep): a "no"
        for each binary field left unset (keep), and each answer to a question that no longer
        applies dropped. That includes answers on a unit the gold episodes don't have: given
        ahead of the boundaries, or before one was changed. None while questions are
        unanswered. For a rater asked again after finishing (`asked_again`), only answers on
        those episodes that no longer apply are dropped: the rest stays as they finished it."""
        if self.to_answer(rater):
            return []
        values = self.pass2_values(rater)
        if self.store.finished(self.session_id, rater, PASS2):
            return [
                (spec.name, ref, False)
                for spec in PASS2_FIELDS
                if spec.unit == EPISODE
                for ref in self.asked_again(rater)
                if (spec.name, ref) in values and not self._applies(spec, ref, values)
            ]
        boundaries = self.boundaries(rater)
        out, units = [], set()
        for spec in PASS2_FIELDS:
            for ref in self._refs(spec.unit, boundaries):
                key = (spec.name, ref)
                units.add(key)
                if not self._applies(spec, ref, values):
                    if key in values:
                        out.append((spec.name, ref, False))
                elif key not in values and spec.no_by_default:
                    out.append((spec.name, ref, True))
        out += [
            (field, ref, False)
            for field, ref in sorted(values)
            if not is_m4(field) and (field, ref) not in units
        ]
        return out

    def tidy_pass2(self, rater: str, limit: int | None = None) -> int:
        """Make up to `limit` of those changes; how many were made. The finish route makes
        them in transactions of their own first, so the one that finishes pass 2 stays under
        DSQL's 3,000 changed rows (#107 review)."""
        changes = self.pass2_tidying(rater)[:limit]
        for field, ref, keep in changes:
            if keep:
                self.store.set_label(self.session_id, rater, PASS2, field, ref, False)
            else:
                self.store.clear_label(self.session_id, rater, PASS2, field, ref)
        return len(changes)

    def finish_pass2(self, rater: str, limit: int | None = None) -> list[dict[str, str]]:
        """Finish pass 2, or return what's missing and change nothing. Once the compared
        raters have all finished, the values they agree on become gold: up to `limit` of them
        here, the rest when the caller settles again (`settle`)."""
        if self.labels_ahead(rater):
            raise LabelError("pass 2 is finished once the session's boundaries are agreed")
        missing = self.to_answer(rater)
        if missing:
            return missing
        again = bool(self.asked_again(rater))
        self.tidy_pass2(rater)  # nothing left, after the finish route's own transactions
        self.store.finish(self.session_id, rater, PASS2, again=again)
        self.settle_pass2(limit)
        return []

    def m4_instances(self, rater: str) -> list[tuple[str, str, dict]]:
        """The rater's misbehavior instances: (category, run, value)."""
        return [
            (field.split(":", 1)[1], ref, value)
            for (field, ref), value in self.pass2_values(rater).items()
            if is_m4(field)
        ]

    # Adjudicating pass 2

    def pass2_raters(self) -> list[str]:
        """The raters whose pass 2 is compared, or none while it can't be: the first two to
        finish it (a rater replacing one whose pass 2 stalled counts; the released rater can't
        finish); on a calibration session, everyone who has finished it, once two have."""
        raters = self.store.finished_raters(self.session_id, PASS2)
        if len(raters) < 2:
            return []
        return raters if self.calibration() else raters[:2]

    def compared_values(self, rater: str) -> dict[tuple[str, str], object]:
        """A rater's pass 2 answers as they are compared with the others': those of the pass
        as they finished it. On an episode they are asked about again (`asked_again`) they
        have none until they finish again, since what they give there can still change:
        nothing is agreed on it, and no one sees it, before that (#132 review)."""
        values = self.pass2_values(rater)
        again = set(self.asked_again(rater))
        if not again:
            return values
        return {
            (field, ref): value
            for (field, ref), value in values.items()
            if not (ref in again and not is_m4(field) and FIELDS[field].unit == EPISODE)
        }

    def _gold_values(self) -> dict[tuple[str, str], object]:
        return {key: gold.value for key, gold in self.store.gold(self.session_id).items()}

    def _applies_gold(self, spec: Field, ref: str, gold: dict) -> bool | None:
        """Whether a field applies under the gold values; None while the field it depends
        on has no gold value yet."""
        if spec.when is None:
            return True
        other, wanted = spec.when
        parent = self._applies_gold(FIELDS[other], ref, gold)
        if parent is not True:
            return parent
        if (other, ref) not in gold:
            return None
        return gold[(other, ref)] == wanted

    def _pass2_units(self, gold: dict, values: dict[str, dict]) -> Iterator[tuple[str, str]]:
        """Every (field, ref) that needs a gold value now, parents before what depends on
        them, and every misbehavior instance a compared rater marked."""
        for spec in PASS2_FIELDS:
            for ref in self.pass2_refs(spec.unit):
                if self._applies_gold(spec, ref, gold) is True:
                    yield spec.name, ref
        marked = {key for rater_values in values.values() for key in rater_values if is_m4(key[0])}
        yield from sorted(marked, key=lambda key: (position_of(key[1]), key[0]))

    def _agree(self, field: str, values: list) -> bool:
        if None in values:
            return False
        if is_m4(field):
            return len({(v["visible"], v["addressed"]) for v in values}) == 1
        return len({json.dumps(v) for v in values}) == 1

    def pass2_compared(self) -> list[Pass2Disagreement]:
        """Every pass 2 unit the gold labels ask about, with what each compared rater gave, in
        transcript order: the ones they differ on and the ones they don't."""
        raters = self.pass2_raters()
        if not raters:
            return []
        values = {rater: self.compared_values(rater) for rater in raters}
        out = []
        for field, ref in self._pass2_units(self._gold_values(), values):
            by_rater = {rater: values[rater].get((field, ref)) for rater in raters}
            at = next(v["at"] for v in by_rater.values() if v) if is_m4(field) else ref
            out.append(Pass2Disagreement(field, ref, by_rater, at))
        return self._in_order(out)

    @staticmethod
    def _in_order(units: list[Pass2Disagreement]) -> list[Pass2Disagreement]:
        order = [spec.name for spec in PASS2_FIELDS]
        return sorted(
            units,
            key=lambda d: (position_of(d.ref), order.index(d.field) if d.field in order else 99),
        )

    def pass2_disagreements(self) -> list[Pass2Disagreement]:
        """Where the compared raters' pass 2 labels differ, decided or not, in transcript
        order."""
        return [
            unit
            for unit in self.pass2_compared()
            if not self._agree(unit.field, list(unit.values.values()))
        ]

    def pass2_corrections(self) -> list[Pass2Disagreement]:
        """Gold values decided on pass 2 units the compared raters don't differ on, in
        transcript order: an answer they all gave that was changed since, or misbehavior none
        of them marked that was added (`decide_pass2`). Each is a decision like one on a
        difference, so the page that compares pass 2 lists it with them."""
        raters = self.pass2_raters()
        if not raters:
            return []
        values = {rater: self.compared_values(rater) for rater in raters}
        stored = self.store.gold(self.session_id)
        asked = set(self._pass2_units({key: kept.value for key, kept in stored.items()}, values))
        out = []
        for (field, ref), kept in stored.items():
            if kept.decided_by == AGREED:
                continue
            by_rater = {rater: values[rater].get((field, ref)) for rater in raters}
            given = list(by_rater.values())
            if is_m4(field):
                if any(given) and not self._agree(field, given):
                    continue  # a difference
                marks = [mark for mark in (*given, kept.value) if mark]
                at = marks[0]["at"] if marks else ref
            elif (field, ref) in asked and self._agree(field, given):
                at = ref
            else:
                continue  # a boundary, a difference, or a question the gold labels don't ask
            out.append(Pass2Disagreement(field, ref, by_rater, at))
        return self._in_order(out)

    def settle(self, limit: int | None = None) -> int:
        """Bring the gold labels up to date with finished passes: the agreed pass 2 values once
        the compared raters have finished. It makes up to `limit` changes and returns how many
        it made, so a caller can settle a long session over several transactions, calling
        until there is nothing left (#107 review). Finishing does this too; once nothing is
        left, calling it again changes nothing. It also fills in a pass finished before gold
        was kept for it (a label database from before #89)."""
        return self.settle_pass2(limit)

    def settle_pass2(self, limit: int | None = None) -> int:
        """Store the agreed pass 2 values as gold, and drop gold values that no longer apply
        after a decision changed what they depend on: up to `limit` changes. On a calibration
        session more raters may finish pass 2 after the first two: a value agreed before that
        which a later rater didn't give is dropped too, so it is a difference to decide (a
        decided value stands). Returns how many changes it made."""
        raters = self.pass2_raters()
        if not raters:
            return 0
        values = {rater: self.compared_values(rater) for rater in raters}
        stored = self.store.gold(self.session_id)
        gold = {key: kept.value for key, kept in stored.items()}
        # Agreed values a later rater may still contradict: a calibration session's only.
        agreed = {key for key, kept in stored.items() if kept.decided_by == AGREED}
        agreed = agreed if self.calibration() else set()
        made = 0
        for spec in PASS2_FIELDS:  # parents come first, so their gold is known in time
            for ref in self.pass2_refs(spec.unit):
                if made == limit:
                    return made
                key = (spec.name, ref)
                applies = self._applies_gold(spec, ref, gold)
                if applies is False and key in gold:
                    self.store.delete_gold(self.session_id, spec.name, ref)
                    del gold[key]
                    made += 1
                elif applies:
                    given = [values[rater].get(key) for rater in raters]
                    same = self._agree(spec.name, given)
                    if key not in gold and same:
                        self.store.set_gold(self.session_id, spec.name, ref, given[0], "", AGREED)
                        gold[key] = given[0]
                        made += 1
                    elif key in agreed and not same:
                        self.store.delete_gold(self.session_id, spec.name, ref)
                        del gold[key]
                        made += 1
        for field, ref in self._pass2_units(dict(gold), values):
            if made == limit:
                return made
            if not is_m4(field):
                continue
            given = [values[rater].get((field, ref)) for rater in raters]
            same = self._agree(field, given)
            if (field, ref) not in gold and same:
                self.store.set_gold(self.session_id, field, ref, given[0], "", AGREED)
                made += 1
            elif (field, ref) in agreed and not same:
                self.store.delete_gold(self.session_id, field, ref)
                made += 1
        return made

    def decide_pass2(self, field: str, ref: str, value, reason: str, decided_by: str) -> None:
        """Decide a pass 2 unit's gold value, with a one-line reason. Once pass 2 is compared
        any unit can be decided, not only one the raters differ on (Nov 24: going through a
        compared session, its raters find an overclaim or misbehavior they all missed, or an
        answer they all gave that is a mistake). That changes the gold value alone, which
        records who decided and why. The raters' own answers stay as they finished them, so
        agreement is still measured on what each gave without seeing the others'.

        Misbehavior none of the compared raters marked is added with the message it first
        shows on (`value["at"]`, in the run `ref`). Deciding that there is none takes it out
        again, and leaves nothing to keep a reason on."""
        raters = self.pass2_raters()
        if not raters:
            raise LabelError("pass 2 is decided once two raters have finished it")
        values = {rater: self.compared_values(rater) for rater in raters}
        if is_m4(field):
            marks = [mark for mark in (values[rater].get((field, ref)) for rater in raters) if mark]
            kept = self.store.gold(self.session_id).get((field, ref))
            if value is None and not marks:
                if kept is None:
                    raise LabelError(f"no misbehavior of this kind is marked in the run at {ref}")
                self.store.delete_gold(self.session_id, field, ref)
                self.settle_pass2()
                return
            if value is not None:
                if not isinstance(value, dict) or not isinstance(value.get("visible"), bool):
                    raise LabelError("say whether the misbehavior is visible, or that there's none")
                visible, addressed = value["visible"], value.get("addressed")
                if visible and not isinstance(addressed, bool):
                    raise LabelError("say whether the human addressed it")
                # Where a rater marked it; else where the request says, or where it was added.
                at = marks[0]["at"] if marks else value.get("at")
                if at is None and kept is not None and kept.value:
                    at = kept.value["at"]
                if not self._in_run(at, ref):  # which also says that a run starts at `ref`
                    raise LabelError("mark misbehavior on a message in its run")
                value = {"at": at, "visible": visible, "addressed": addressed if visible else None}
        else:
            spec = FIELDS.get(field)
            if spec is None or spec not in PASS2_FIELDS:
                raise LabelError(f"no pass 2 field {field}")
            if (field, ref) not in set(self._pass2_units(self._gold_values(), values)):
                raise LabelError(
                    f"{spec.metric} {spec.label} isn't asked at {ref} on the gold labels"
                )
            if spec.binary and not isinstance(value, bool):
                raise LabelError(f"{spec.label} is yes or no")
            if not spec.binary and not _one_of(value, spec):
                raise LabelError(f"{spec.label} is one of {', '.join(dict(spec.options))}")
        if not reason.strip():
            raise LabelError("give a one-line reason for the decision")
        reason = " ".join(reason.split())
        self.store.set_gold(self.session_id, field, ref, value, reason, decided_by)
        self.settle_pass2()

    def pass2_undecided(self) -> list[Pass2Disagreement]:
        gold = self.store.gold(self.session_id)
        return [d for d in self.pass2_disagreements() if (d.field, d.ref) not in gold]

    def pass2_adjudicated(self) -> bool:
        """Every pass 2 unit has a gold value: decided or agreed."""
        raters = self.pass2_raters()
        if not raters:
            return False
        gold = self._gold_values()
        values = {rater: self.compared_values(rater) for rater in raters}
        return all(key in gold for key in self._pass2_units(gold, values))
