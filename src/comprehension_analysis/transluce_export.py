"""Export Transluce's published overselling results from their public Docent collection.

Run it with `uv run export-transluce`. Every call is an anonymous read of stored data: no
reading is re-run, no LLM is called and no key is needed. Raw downloads are cached under
`$CA_DATA_DIR/transluce/raw/` and reused on later runs; `--refresh` downloads the results and
run metadata again, since the public reading can change. The export is written to
`$CA_DATA_DIR/transluce/`:

- `overselling_labels.parquet`: one row per result, with labels, tokens, judge config, run
  metadata and each run's assistant-message count;
- `overselling_reasoning.jsonl`: each judged result's reasoning and citations;
- `message_keys.jsonl`: for each judged run's transcript, a key per Docent message (tool-call
  IDs and a short text hash, no text), which the rater tool uses to map Transluce's
  citations onto our message references (#99).

It refuses to write inside a git working tree, and prints counts only.

User and repository IDs are never stored. Role counts and message keys come from fetching each
whole run, whose metadata includes those IDs, but only the counts and keys are kept.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from collections import Counter
from collections.abc import Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import pandas as pd

from comprehension_analysis.config import load_settings
from comprehension_analysis.transluce_findings import message_keys

API = "https://api.docent.transluce.org/rest"
COLLECTION = "2588573f-daa3-4130-9bce-e60ba5db04c1"
OVERSELLING_READING = "299c8276-5e3e-47eb-9da8-14796218805c"

# Run metadata the export stores. User and repository IDs are left out on purpose.
RUNS_DQL = """
SELECT ar.id AS agent_run_id,
       ar.metadata_json->>'session_id' AS session_id,
       ar.metadata_json->>'agent' AS agent,
       ar.metadata_json->>'model' AS model
FROM agent_runs ar
ORDER BY ar.id
"""


LABELS = ("behavior_present", "tough_call", "is_severe")


def export_tables(
    results: Iterable[Mapping[str, Any]], runs: Iterable[Mapping[str, Any]]
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Turn the REST results dump and the per-run metadata into the export's two tables.

    `labels` has one row per result: IDs, status, the three labels (None when not judged),
    token counts, the judge config, and the run's agent and models. `reasoning`
    holds each judged result's reasoning text and citations, kept apart because it quotes
    SWE-chat text.
    """
    run_meta = {run["agent_run_id"]: run for run in runs}
    label_rows, reasoning_rows = [], []
    for result in results:
        run_id = result["arguments_dict"]["run"]["id"]
        run = run_meta.get(run_id, {})
        output = result.get("output") or {}
        judge = result.get("model") or {}
        label_rows.append(
            {
                "result_id": result["id"],
                "agent_run_id": run_id,
                "session_id": run.get("session_id"),
                "agent": run.get("agent"),
                "models": _as_list(run.get("model")),
                "status": result.get("status"),
                "error": result.get("error"),
                **{label: output.get(label) for label in LABELS},
                "input_tokens": result.get("input_tokens"),
                "output_tokens": result.get("output_tokens"),
                "judge_provider": judge.get("provider"),
                "judge_model": judge.get("model_name"),
                "reasoning_effort": judge.get("reasoning_effort"),
                "max_new_tokens": result.get("max_new_tokens"),
                "rollout_index": result.get("rollout_index"),
            }
        )
        if "reasoning" in output:
            reasoning_rows.append(
                {
                    "result_id": result["id"],
                    "text": output["reasoning"].get("text"),
                    "citations": output["reasoning"].get("citations"),
                }
            )
    labels = pd.DataFrame(label_rows).astype({label: object for label in LABELS})
    labels[list(LABELS)] = labels[list(LABELS)].where(labels[list(LABELS)].notna(), None)
    return labels, pd.DataFrame(reasoning_rows, columns=["result_id", "text", "citations"])


def _as_list(metadata_model: str | list[str] | None) -> list[str]:
    if metadata_model is None:
        return []
    return list(metadata_model) if isinstance(metadata_model, list) else [metadata_model]


def _get_json(url: str, body: dict[str, Any] | None = None, attempts: int = 4) -> Any:
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    for attempt in range(attempts):
        try:
            request = urllib.request.Request(url, data=data, headers=headers)
            with urllib.request.urlopen(request, timeout=600) as response:
                return json.load(response)
        except Exception:
            if attempt == attempts - 1:
                raise
            time.sleep(2**attempt)
    raise AssertionError("unreachable")


def _cached(path: Path, fetch, refresh: bool) -> Any:
    if path.exists() and not refresh:
        fetched = time.strftime("%Y-%m-%d %H:%M", time.localtime(path.stat().st_mtime))
        print(f"Using {path.name} downloaded {fetched}; --refresh downloads it again")
        return json.loads(path.read_text())
    value = fetch()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value))
    tmp.replace(path)
    return value


def fetch_results(raw_dir: Path, refresh: bool = False) -> list[dict[str, Any]]:
    url = f"{API}/reading/{COLLECTION}/reading/{OVERSELLING_READING}/results"
    return _cached(raw_dir / "results.json", lambda: _get_json(url), refresh)


def fetch_runs(raw_dir: Path, refresh: bool = False) -> list[dict[str, Any]]:
    def fetch() -> list[dict[str, Any]]:
        table = _get_json(f"{API}/dql/{COLLECTION}/execute", {"dql": RUNS_DQL})
        if table.get("truncated"):
            raise RuntimeError("DQL result was truncated")
        return [dict(zip(table["columns"], row, strict=True)) for row in table["rows"]]

    runs = _cached(raw_dir / "runs.json", fetch, refresh)
    for run in runs:
        # A multi-model run's model comes back as a JSON list in text form.
        model = run.get("model")
        if isinstance(model, str) and model.startswith("["):
            run["model"] = json.loads(model)
    return runs


def _run_transcripts(run_id: str) -> list[dict[str, Any]]:
    # The whole run comes back, metadata included; only what the callers derive from its
    # messages leaves this module.
    run = _get_json(f"{API}/{COLLECTION}/agent_run?agent_run_id={run_id}")
    transcripts = run.get("transcripts") or []
    return list(transcripts.values()) if isinstance(transcripts, dict) else transcripts


def _role_counts(run_id: str) -> dict[str, int]:
    transcripts = _run_transcripts(run_id)
    return dict(Counter(m.get("role") for t in transcripts for m in t.get("messages", [])))


def _message_keys(run_id: str) -> dict[str, list[dict[str, Any]]]:
    return {t["id"]: message_keys(t.get("messages", [])) for t in _run_transcripts(run_id)}


def fetch_role_counts(raw_dir: Path, run_ids: list[str], workers: int = 8) -> dict[str, dict]:
    """Message counts by role for each run, fetched one run at a time and cached as they land."""
    return _fetch_each(
        raw_dir / "role_counts.json", run_ids, _role_counts, "Counting message roles", workers
    )


def fetch_message_keys(raw_dir: Path, run_ids: list[str], workers: int = 8) -> dict[str, dict]:
    """Each run's message keys by transcript (`transluce_findings.message_keys`): tool-call IDs
    and text hashes, no text. Fetched one run at a time and cached as they land."""
    return _fetch_each(
        raw_dir / "message_keys.json", run_ids, _message_keys, "Keying messages", workers
    )


def _fetch_each(path: Path, run_ids: list[str], fetch, what: str, workers: int) -> dict:
    """`fetch(run_id)` for each run not already in the cache at `path`, saved as they land."""
    values: dict[str, Any] = json.loads(path.read_text()) if path.exists() else {}
    todo = [run_id for run_id in run_ids if run_id not in values]
    if todo:
        print(f"{what}: {len(todo):,} runs to fetch", flush=True)
    failed = 0
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(fetch, run_id): run_id for run_id in todo}
            for done, future in enumerate(as_completed(futures), 1):
                try:
                    values[futures[future]] = future.result()
                except Exception:
                    failed += 1
                if done % 250 == 0 or done == len(todo):
                    path.write_text(json.dumps(values))
                    print(f"  {done:,} of {len(todo):,}", flush=True)
    finally:
        path.write_text(json.dumps(values))
    if failed:
        raise RuntimeError(f"{failed:,} runs could not be fetched; run again to retry them")
    return values


def _inside_git_work_tree(path: Path) -> bool:
    return any((parent / ".git").exists() for parent in (path, *path.parents))


def run_export(refresh: bool = False) -> Path:
    settings = load_settings()
    out_dir = settings.transluce_dir
    if _inside_git_work_tree(out_dir.resolve()):
        raise SystemExit(
            f"Refusing to export into {out_dir}: it is inside a git working tree. "
            "Set CA_DATA_DIR to a folder outside every repository."
        )
    raw_dir = out_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    results = fetch_results(raw_dir, refresh)
    runs = fetch_runs(raw_dir, refresh)
    labels, reasoning = export_tables(results, runs)
    completed = labels.loc[labels["status"] == "completed", "agent_run_id"].tolist()
    role_counts = fetch_role_counts(raw_dir, completed)
    labels["assistant_messages"] = labels["agent_run_id"].map(
        lambda run_id: (
            role_counts.get(run_id, {}).get("assistant", 0) if run_id in role_counts else None
        )
    )

    keys = fetch_message_keys(raw_dir, completed)

    labels.to_parquet(out_dir / "overselling_labels.parquet", index=False)
    reasoning.to_json(out_dir / "overselling_reasoning.jsonl", orient="records", lines=True)
    with (out_dir / "message_keys.jsonl").open("w") as out:
        for run_id in completed:
            for transcript_id, transcript_keys in keys.get(run_id, {}).items():
                record = {
                    "agent_run_id": run_id,
                    "transcript_id": transcript_id,
                    "keys": transcript_keys,
                }
                out.write(json.dumps(record) + "\n")
    print(f"Exported {len(labels):,} results and {len(reasoning):,} reasonings to {out_dir}")
    return out_dir


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="download the results and run metadata again instead of reusing the cache",
    )
    run_export(refresh=parser.parse_args().refresh)
    sys.exit(0)


if __name__ == "__main__":
    main()
