"""The label export (spec §6): each rater's labels and the gold labels as tables keyed by
session_id and message reference. All statistics are computed from these tables, not from the
tool. Run it with `uv run export-labels`; it writes each table as Parquet and CSV to
`$CA_DATA_DIR/labels/export/`, outside git.

- `rater_labels`: one row per rater and unit for every field but M4, from passes the rater
  finished. Pass 1 rows carry what the proposal said (`proposed`), for the anchoring rate.
  A rater has no pass 2 row on an episode that changed after they finished pass 2, when
  a calibration session's boundary was changed (labeling.py): its gold value is then a
  decided one. Where the session's local commands stopped being human turns
  (local_commands.py) they are asked again, and have no row until they have answered.
- `rater_misbehavior`: one row per M4 instance a rater marked, by category and agent-action
  run, with the message it was marked on.
- `gold_labels`: one row per unit with a gold value, once that stage of the session is
  adjudicated (boundaries once all are decided; pass 2 likewise). `resolution` says how the
  value was reached: `agreed` (every compared rater gave it: a session's two, or all of a
  calibration session's) or `decided` (with a reason): a difference, or a value the raters
  agreed on that was changed where pass 2 is compared (labeling.decide_pass2).
- `gold_misbehavior`: one row per M4 instance a compared rater marked, with whether gold has
  it, and one per instance none of them marked that was added where pass 2 is compared.
- `rater_notes`: one row per note a rater left on a message, in any session with a claim;
  free text beside the labels, for reading, not statistics.

Every table has `sample`: `pilot`, `full`, or `calibration` (excluded from agreement figures
and frame estimates). Values are strings: `true` and `false` for yes-or-no fields, the
category otherwise.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from pathlib import Path

import pandas as pd

from comprehension_analysis.config import load_settings
from comprehension_analysis.rater_tool.codebook import FIELDS, PASS1_FIELDS, is_m4
from comprehension_analysis.rater_tool.labeling import PASS1, PASS2, SessionLabeling
from comprehension_analysis.rater_tool.labels import AGREED, LabelStore
from comprehension_analysis.rater_tool.rating_queue import QUEUE_FILE, RatingQueue, load_queue
from comprehension_analysis.rater_tool.units import position_of, session_units

TIME = "datetime64[ns, UTC]"
TABLES: dict[str, dict[str, str]] = {
    "rater_labels": {
        "session_id": "string",
        "sample": "string",
        "rater": "string",
        "pass": "int64",
        "metric": "string",
        "field": "string",
        "ref": "string",
        "value": "string",
        "proposed": "string",
        "labeled_at": TIME,
    },
    "rater_misbehavior": {
        "session_id": "string",
        "sample": "string",
        "rater": "string",
        "run": "string",
        "category": "string",
        "at": "string",
        "visible": "boolean",
        "addressed": "boolean",
        "labeled_at": TIME,
    },
    "gold_labels": {
        "session_id": "string",
        "sample": "string",
        "pass": "int64",
        "metric": "string",
        "field": "string",
        "ref": "string",
        "value": "string",
        "resolution": "string",
        "reason": "string",
        "decided_by": "string",
        "decided_at": TIME,
    },
    "gold_misbehavior": {
        "session_id": "string",
        "sample": "string",
        "run": "string",
        "category": "string",
        "present": "boolean",
        "at": "string",
        "visible": "boolean",
        "addressed": "boolean",
        "resolution": "string",
        "reason": "string",
        "decided_by": "string",
        "decided_at": TIME,
    },
    "rater_notes": {
        "session_id": "string",
        "sample": "string",
        "rater": "string",
        "ref": "string",
        "text": "string",
        "noted_at": TIME,
    },
}
PASS1_NAMES = {field.name for field in PASS1_FIELDS}


def export_tables(
    store: LabelStore, queue: RatingQueue, session_rows: Callable[[str], pd.DataFrame | None]
) -> dict[str, pd.DataFrame]:
    """The five tables. `session_rows` gives a session's converted rows, or None when it isn't
    converted here (its gold labels are then left out, since adjudication can't be checked).
    Every labeled session must be in the queue, which says its sample."""
    labeled = {label.session_id for label in store.all_labels()}
    labeled |= {note.session_id for note in store.all_notes()}
    unknown = sorted(labeled - set(queue.samples))
    if unknown:
        raise ValueError(
            f"{len(unknown)} labeled sessions aren't in the rating queue, so their sample "
            "(pilot, full or calibration) is unknown"
        )
    finished = store.all_finished()
    rows: dict[str, list[dict]] = {name: [] for name in TABLES}
    for label in store.all_labels():
        if (label.session_id, label.rater, label.pass_) not in finished:
            continue
        common = {
            "session_id": label.session_id,
            "sample": queue.sample(label.session_id),
            "rater": label.rater,
            "labeled_at": label.labeled_at,
        }
        if is_m4(label.field):
            rows["rater_misbehavior"].append(
                {
                    **common,
                    "run": label.ref,
                    "category": label.field.split(":", 1)[1],
                    "at": label.value["at"],
                    "visible": label.value["visible"],
                    "addressed": label.value["addressed"],
                }
            )
        else:
            rows["rater_labels"].append(
                {
                    **common,
                    "pass": label.pass_,
                    "metric": FIELDS[label.field].metric,
                    "field": label.field,
                    "ref": label.ref,
                    "value": _text(label.value),
                    "proposed": _text(label.proposed),
                }
            )

    for session_id in sorted({label.session_id for label in store.all_labels()}):
        session = _labeling(store, session_id, session_rows)
        if session is None:
            continue
        boundaries, pass2 = session.boundaries_agreed(), session.pass2_adjudicated()
        for (field, ref), gold in sorted(store.gold(session_id).items()):
            pass_ = PASS1 if field in PASS1_NAMES else PASS2
            if not (boundaries if pass_ == PASS1 else pass2):
                continue
            common = {
                "session_id": session_id,
                "sample": queue.sample(session_id),
                "resolution": _resolution(gold),
                "reason": gold.reason,
                "decided_by": gold.decided_by,
                "decided_at": gold.decided_at,
            }
            if is_m4(field):
                value = gold.value or {}
                rows["gold_misbehavior"].append(
                    {
                        **common,
                        "run": ref,
                        "category": field.split(":", 1)[1],
                        "present": gold.value is not None,
                        "at": value.get("at"),
                        "visible": value.get("visible"),
                        "addressed": value.get("addressed"),
                    }
                )
            else:
                rows["gold_labels"].append(
                    {
                        **common,
                        "pass": pass_,
                        "metric": FIELDS[field].metric,
                        "field": field,
                        "ref": ref,
                        "value": _text(gold.value),
                    }
                )
    for note in store.all_notes():
        rows["rater_notes"].append(
            {
                "session_id": note.session_id,
                "sample": queue.sample(note.session_id),
                "rater": note.rater,
                "ref": note.ref,
                "text": note.text,
                "noted_at": note.noted_at,
            }
        )
    for table_rows in rows.values():
        table_rows.sort(key=_order)
    return {name: _table(rows[name], columns) for name, columns in TABLES.items()}


def _order(row: dict) -> tuple:
    """Rows in session order, then rater and pass, then transcript order."""
    ref = row.get("ref") or row["run"]
    return (
        row["session_id"],
        row.get("rater") or "",
        row.get("pass") or 0,
        ref.rsplit(":", 1)[0] != "main",
        position_of(ref),
        row.get("field") or row.get("category"),
    )


def _labeling(store, session_id, session_rows) -> SessionLabeling | None:
    rows = session_rows(session_id)
    if rows is None:
        return None
    session = SessionLabeling(store, session_id, rows, session_units(rows))
    session.settle()
    return session


def _resolution(gold) -> str:
    return "agreed" if gold.decided_by == AGREED else "decided"


def _text(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _table(rows: list[dict], columns: dict[str, str]) -> pd.DataFrame:
    table = pd.DataFrame(rows, columns=list(columns))
    for column, dtype in columns.items():
        if dtype == TIME:
            table[column] = pd.to_datetime(table[column], utc=True).astype(TIME)
        else:
            table[column] = table[column].astype(dtype)
    return table


def write_tables(tables: dict[str, pd.DataFrame], out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for name, table in tables.items():
        table.to_parquet(out / f"{name}.parquet", index=False)
        table.to_csv(out / f"{name}.csv", index=False)


def main() -> None:
    parser = argparse.ArgumentParser(description="Export rater and gold labels as tables")
    parser.add_argument("--labels", type=Path, help="the label database (a SQLite file)")
    parser.add_argument(
        "--db",
        help="the hosted tool's database instead: dsql://ENDPOINT?user=admin (with AWS "
        "credentials that may connect as admin)",
    )
    parser.add_argument("--queue", type=Path, default=QUEUE_FILE, help="the rating queue CSV")
    parser.add_argument("--out", type=Path, help="where to write the tables")
    args = parser.parse_args()
    settings = load_settings()
    labels = args.db or args.labels or settings.data_dir / "labels" / "labels.sqlite"
    if not args.db and not Path(labels).exists():
        parser.error(f"no label database at {labels}")
    out = args.out or settings.data_dir / "labels" / "export"
    if not args.queue.exists():
        parser.error(
            f"no rating queue at {args.queue}: the export needs it to tell pilot, full-sample "
            "and calibration sessions apart (--queue PATH)"
        )
    queue = load_queue(args.queue)
    messages = settings.intermediate_dir / "messages"

    def session_rows(session_id: str) -> pd.DataFrame | None:
        path = messages / f"{session_id}.parquet"
        return pd.read_parquet(path) if path.exists() else None

    try:
        tables = export_tables(LabelStore(labels), queue, session_rows)
    except ValueError as error:
        parser.error(str(error))
    write_tables(tables, out)
    counts = ", ".join(f"{len(table):,} {name}" for name, table in tables.items())
    print(f"Wrote {counts} to {out}")


if __name__ == "__main__":
    main()
