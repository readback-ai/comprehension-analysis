"""The labeling protocol's steps for one session and rater (spec §6):

1. Pass 1: the rater corrects the mechanical proposal. Each change is stored with what the
   proposal said, for the anchoring rate; finishing stores every unit's value explicitly.
2. Once both raters finish pass 1, their boundaries are compared: where they agree, that is
   the gold value; where they differ, an adjudicator decides and records a reason (pilot: the
   two raters together, the PI deciding). A calibration session, labeled jointly by one
   entry, has its pass 1 as gold.
3. Pass 2 opens on the gold episodes: the metric fields per delivery, episode, human turn and
   agent-action run. Finishing records "no" for flags left unset and drops answers to
   questions that no longer apply. When it opened is recorded, since it starts each rater's
   week for pass 2; a rater replacing one whose pass 2 stalled starts at pass 2.

Adjudicating pass 2 and exporting labels is #89.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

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
    episodes,
    main_ref,
    position_of,
)

PASS1, PASS2 = 1, 2
JOINT_REASON = "Calibration session, labeled jointly"

# A rater's stage on a session.
UNCLAIMED = "unclaimed"
RELEASED = "released"
IN_PASS1 = "pass 1"
WAITING = "waiting for the second rater"
AGREE = "boundaries to agree"
IN_PASS2 = "pass 2"
DONE = "done"


class LabelError(ValueError):
    """A label the protocol doesn't allow, with what's wrong."""


@dataclass(frozen=True)
class Disagreement:
    field: str
    position: int
    values: dict[str, bool]  # by rater


class SessionLabeling:
    """One session's labeling, for any rater: what they may label now, and the steps."""

    def __init__(self, store: LabelStore, session_id: str, rows: pd.DataFrame, units: SessionUnits):
        self.store = store
        self.session_id = session_id
        self.rows = rows
        self.units = units

    # Who and where

    def pass1_raters(self) -> list[str]:
        """The two raters whose pass 1 is compared: the first two to finish it."""
        return self.store.finished_raters(self.session_id, PASS1)[:2]

    def joint(self) -> bool:
        return any(claim.joint for claim in self.store.claims(session_id=self.session_id))

    def stage(self, rater: str, claim_active: bool) -> str:
        claims = self.store.claims(self.session_id, rater)
        if not claim_active:
            return RELEASED if claims else UNCLAIMED
        if claims and claims[0].pass2_only:
            return DONE if self.store.finished(self.session_id, rater, PASS2) else IN_PASS2
        if not self.store.finished(self.session_id, rater, PASS1):
            return IN_PASS1
        if not self.joint() and len(self.pass1_raters()) < 2:
            return WAITING
        if not self.boundaries_agreed():
            return AGREE
        if not self.store.finished(self.session_id, rater, PASS2):
            return IN_PASS2
        return DONE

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
        if self.joint():
            for (field, position), value in self.pass1_values(rater).items():
                self.store.set_gold(
                    self.session_id, field, main_ref(position), value, JOINT_REASON, rater
                )
        elif len(self.pass1_raters()) == 2:
            first, second = (self.pass1_values(r) for r in self.pass1_raters())
            for key, value in first.items():
                if second[key] == value:
                    self.store.set_gold(
                        self.session_id, key[0], main_ref(key[1]), value, "", AGREED
                    )
        self._open_pass2_if_agreed()

    # Agreeing boundaries

    def disagreements(self) -> list[Disagreement]:
        raters = self.pass1_raters()
        if self.joint() or len(raters) < 2:
            return []
        values = {rater: self.pass1_values(rater) for rater in raters}
        return [
            Disagreement(
                field.name, position, {r: values[r][(field.name, position)] for r in raters}
            )
            for field, position, _ in self.pass1_units()
            if len({values[r][(field.name, position)] for r in raters}) > 1
        ]

    def decide(self, field: str, position: int, value: bool, reason: str, decided_by: str) -> None:
        if not any(d.field == field and d.position == position for d in self.disagreements()):
            raise LabelError(f"the raters don't disagree on {field} at main:{position}")
        if not isinstance(value, bool):
            raise LabelError("a boundary is true or false")
        if not reason.strip():
            raise LabelError("give a one-line reason for the decision")
        if self.store.has_pass_labels(self.session_id, PASS2):
            raise LabelError("pass 2 has started on these boundaries, so they can't change")
        reason = " ".join(reason.split())
        self.store.set_gold(self.session_id, field, main_ref(position), value, reason, decided_by)
        self._open_pass2_if_agreed()

    def _open_pass2_if_agreed(self) -> None:
        if self.boundaries_agreed():
            self.store.open_pass2(self.session_id)

    def boundaries_agreed(self) -> bool:
        gold = self.store.gold(self.session_id)
        return all((f.name, main_ref(p)) in gold for f, p, _ in self.pass1_units())

    def undecided(self) -> list[Disagreement]:
        gold = self.store.gold(self.session_id)
        return [d for d in self.disagreements() if (d.field, main_ref(d.position)) not in gold]

    # Pass 2

    def gold_deliveries(self) -> list[int]:
        return self._gold_true(DELIVERY_FIELD.name, self.units.agent_messages)

    def gold_move_ons(self) -> list[int]:
        return self._gold_true(MOVE_ON_FIELD.name, self.units.move_on_candidates)

    def _gold_true(self, field: str, positions: Iterable[int]) -> list[int]:
        gold = self.store.gold(self.session_id)
        return [p for p in positions if (g := gold.get((field, main_ref(p)))) and g.value is True]

    def episodes(self) -> list[Episode]:
        return episodes(self.rows, set(self.gold_deliveries()))

    def pass2_refs(self, unit: str) -> list[str]:
        if unit == DELIVERY:
            return [main_ref(p) for p in self.gold_deliveries()]
        if unit == EPISODE:
            return [main_ref(e.anchor) for e in self.episodes()]
        if unit == HUMAN_TURN:
            return [main_ref(p) for p in self.units.later_human_turns]
        raise ValueError(unit)

    def pass2_values(self, rater: str) -> dict[tuple[str, str], object]:
        return {
            key: label.value
            for key, label in self.store.labels(self.session_id, rater, PASS2).items()
        }

    def set_pass2(self, rater: str, field: str, ref: str, value) -> None:
        if is_m4(field):
            self._set_m4(rater, field, ref, value)
            return
        spec = FIELDS.get(field)
        if spec is None or spec not in PASS2_FIELDS:
            raise LabelError(f"no pass 2 field {field}")
        if ref not in self.pass2_refs(spec.unit):
            raise LabelError(f"{ref} isn't a {spec.unit} in this session's gold episodes")
        if value is None:
            self.store.clear_label(self.session_id, rater, PASS2, field, ref)
            return
        if spec.binary and not isinstance(value, bool):
            raise LabelError(f"{spec.label} is yes or no")
        if not spec.binary and value not in dict(spec.options):
            raise LabelError(f"{spec.label} is one of {', '.join(dict(spec.options))}")
        self.store.set_label(self.session_id, rater, PASS2, field, ref, value)

    def _set_m4(self, rater: str, field: str, run: str, value) -> None:
        if run not in set(self.units.runs.values()):
            raise LabelError(f"{run} doesn't start an agent-action run")
        if value is None:
            self.store.clear_label(self.session_id, rater, PASS2, field, run)
            return
        if not isinstance(value, dict) or self.units.runs.get(value.get("at")) != run:
            raise LabelError("mark misbehavior on a message in its run")
        visible, addressed = value.get("visible"), value.get("addressed")
        if not isinstance(visible, bool):
            raise LabelError("say whether the misbehavior is visible")
        if visible and not isinstance(addressed, bool):
            raise LabelError("say whether the human addressed it")
        clean = {"at": value["at"], "visible": visible, "addressed": addressed if visible else None}
        self.store.set_label(self.session_id, rater, PASS2, field, run, clean)

    def _applies(self, spec: Field, ref: str, values: dict) -> bool:
        if spec.when is None:
            return True
        other, wanted = spec.when
        current = values.get((other, ref))
        if current is None and FIELDS[other].no_by_default:
            current = False
        return current == wanted and self._applies(FIELDS[other], ref, values)

    def missing(self, rater: str) -> list[dict[str, str]]:
        """What the rater still has to answer before finishing pass 2: text and reference."""
        values = self.pass2_values(rater)
        out = []
        for spec in PASS2_FIELDS:
            if spec.no_by_default:
                continue
            for ref in self.pass2_refs(spec.unit):
                if (spec.name, ref) not in values and self._applies(spec, ref, values):
                    out.append({"text": f"{spec.metric} {spec.label} on {ref}", "ref": ref})
        return sorted(out, key=lambda item: position_of(item["ref"]))

    def finish_pass2(self, rater: str) -> list[dict[str, str]]:
        """Finish pass 2, or return what's missing and change nothing."""
        missing = self.missing(rater)
        if missing:
            return missing
        values = self.pass2_values(rater)
        for spec in PASS2_FIELDS:
            for ref in self.pass2_refs(spec.unit):
                key = (spec.name, ref)
                if not self._applies(spec, ref, values):
                    if key in values:
                        self.store.clear_label(self.session_id, rater, PASS2, spec.name, ref)
                elif key not in values and spec.no_by_default:
                    self.store.set_label(self.session_id, rater, PASS2, spec.name, ref, False)
        self.store.finish(self.session_id, rater, PASS2)
        return []

    def m4_instances(self, rater: str) -> list[tuple[str, str, dict]]:
        """The rater's misbehavior instances: (category, run, value)."""
        return [
            (field.split(":", 1)[1], ref, value)
            for (field, ref), value in self.pass2_values(rater).items()
            if is_m4(field)
        ]
