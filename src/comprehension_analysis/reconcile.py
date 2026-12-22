"""Reconcile the converter's full-release run (#68) against the other counts (spec §3).

Run it with `uv run reconcile-converter` after `uv run convert-sessions --all`. It reads the
manifest and session fields the converter wrote, SWE-chat's sessions table, and Transluce's
run list (`$CA_DATA_DIR/transluce/raw/runs.json`, from `export-transluce`, if present), and
prints a Markdown report of counts only. The report is also written to
`$CA_DATA_DIR/intermediate/reconciliation.md`.

It compares the study population (sessions whose transcript is a Claude Code log, with a human
turn and an agent answer) with the parquet proxy (sessions labelled Claude Code with at least
two prompts) and with Transluce's Claude Code runs, and reports the rendered sizes behind the
800k-token frame cut and the raw-data quirks the converter counted.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

import pandas as pd

from comprehension_analysis.claude_code import CLAUDE_CODE_FORMAT, MAIN_TRANSCRIPT
from comprehension_analysis.config import add_release_option, settings_for
from comprehension_analysis.converter import NO_TRANSCRIPT
from comprehension_analysis.swe_chat import CLAUDE_CODE_LABEL, fetch_sessions_parquet

FRAME_CUT_TOKENS = 800_000
# The parquet proxy's minimum prompt_count (spec §10, Validation scope: 3,857 sessions).
PROXY_MIN_PROMPTS = 2


def load_session_fields(sessions_dir: Path) -> pd.DataFrame:
    files = sorted(sessions_dir.glob("*.parquet"))
    return pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)


def human_input_kinds(
    messages_dir: Path, session_ids: set[str]
) -> dict[str, tuple[Counter, Counter]]:
    """Human turns and human actions in `main` by kind, over the given sessions: for each of
    `is_human_turn` and `is_human_action`, the rows and the sessions with one."""
    flags = ("is_human_turn", "is_human_action")
    counts = {flag: (Counter(), Counter()) for flag in flags}
    for session_id in sorted(session_ids):
        path = messages_dir / f"{session_id}.parquet"
        if not path.exists():
            continue
        rows = pd.read_parquet(path, columns=["transcript", "kind", *flags])
        main = rows[rows["transcript"] == MAIN_TRANSCRIPT]
        for flag in flags:
            kinds = main.loc[main[flag], "kind"]
            counts[flag][0].update(kinds)
            counts[flag][1].update(set(kinds))
    return counts


def report(
    manifest: pd.DataFrame,
    fields: pd.DataFrame,
    swe_sessions: pd.DataFrame,
    transluce_runs: list[dict] | None,
    input_kinds: dict[str, tuple[Counter, Counter]] | None = None,
) -> str:
    """The reconciliation as Markdown. All inputs are keyed by session_id; output is counts."""
    out: list[str] = ["# Converter reconciliation", ""]
    converted = manifest[manifest["converted"]]
    fields = fields[fields["session_id"].isin(converted["session_id"])]
    ours = set(fields.loc[fields["in_population"], "session_id"])
    pop = fields[fields["in_population"]]
    out_of_pop = fields[~fields["in_population"]]

    # 1. Inventory: agent label against transcript format.
    out += ["## Transcript format and SWE-chat's agent label", ""]
    labels = manifest["agent_label"].fillna("(none)")
    no_transcript = manifest["failure"] == NO_TRANSCRIPT
    unread = manifest["transcript_format"].isna() & ~no_transcript  # e.g. a failed download
    formats = (
        manifest["transcript_format"]
        .mask(no_transcript, "(no transcript)")
        .mask(unread, "(unread)")
    )
    table = pd.crosstab(labels, formats)
    out += [_markdown(table.reset_index().rename(columns={"agent_label": "Agent label"})), ""]
    cc_label = manifest["agent_label"] == CLAUDE_CODE_LABEL
    cc_format = manifest["transcript_format"] == CLAUDE_CODE_FORMAT
    out += [
        f"- {len(manifest):,} sessions in the release; {int(cc_format.sum()):,} have a Claude "
        f"Code log, {int(cc_label.sum()):,} are labelled Claude Code.",
        f"- Label and format disagree for {int((cc_label != cc_format).sum()):,}: "
        f"{int((cc_format & ~cc_label).sum()):,} Claude Code logs carry another label, "
        f"{int((cc_label & ~cc_format).sum()):,} labelled Claude Code aren't Claude Code logs.",
        "",
    ]

    # 2. Conversion.
    failures = manifest[manifest["failure"].notna() & ~no_transcript]
    out += [
        "## Conversion",
        "",
        f"- Converted {len(converted):,} of {int(cc_format.sum()):,} Claude Code logs; "
        f"{int((cc_format & manifest['failure'].notna()).sum()):,} failed, and "
        f"{int(unread.sum()):,} transcripts couldn't be read to tell their format (IDs and "
        "reasons in manifest.parquet).",
    ]
    if len(failures):
        reasons = failures["failure"].str.split(":").str[0].value_counts()
        out += [f"  - {reason}: {n:,}" for reason, n in reasons.items()]
    out += [f"- Sessions with no transcript in the release: {int(no_transcript.sum()):,}.", ""]

    # 3. Study population.
    responded = int((pop["human_turns_after_first_action"] > 0).sum())
    acted = pop["first_agent_action"].notna()
    out += [
        "## Study population",
        "",
        f"- {len(ours):,} sessions are in the study population: a human turn and an agent answer.",
        f"  - {responded:,} have a human turn after the first agent action.",
        f"  - {int(acted.sum()) - responded:,} end without one: the human gave a task and left "
        "after the agent acted (the last delivery's M1 response is none).",
        f"  - {int((~acted).sum()):,} have no agent action: the agent answered in text only.",
        f"- {len(out_of_pop):,} converted sessions are outside it: "
        f"{int((out_of_pop['human_turns'] == 0).sum()):,} with no human turn, "
        f"{int((out_of_pop['human_turns'] > 0).sum()):,} where the agent never answered.",
        "",
    ]
    if input_kinds is not None:
        for flag, label in (("is_human_turn", "Human turns"), ("is_human_action", "Human actions")):
            rows, sessions = input_kinds[flag]
            out += [
                f"{label} in the population: {sum(rows.values()):,}, by kind (and sessions "
                "with one):",
                *[f"  - {kind}: {n:,} ({sessions[kind]:,})" for kind, n in rows.most_common()],
                "",
            ]

    # 4. Against the parquet proxy.
    swe = swe_sessions.set_index("session_id")
    proxy = set(
        swe.index[(swe["agent"] == CLAUDE_CODE_LABEL) & (swe["prompt_count"] >= PROXY_MIN_PROMPTS)]
    )
    by_id = fields.set_index("session_id")
    proxy_only = proxy - ours
    reasons = {"not a converted Claude Code log": 0, "no human turn": 0, "no agent answer": 0}
    for sid in proxy_only:
        if sid not in by_id.index:
            reasons["not a converted Claude Code log"] += 1
        elif by_id.at[sid, "human_turns"] == 0:
            reasons["no human turn"] += 1
        else:
            reasons["no agent answer"] += 1
    ours_only = ours - proxy
    ours_only_label = sum(1 for sid in ours_only if swe["agent"].get(sid) != CLAUDE_CODE_LABEL)
    out += [
        "## Against the parquet proxy",
        "",
        f"The proxy (labelled Claude Code, prompt_count of {PROXY_MIN_PROMPTS} or more) "
        f"has {len(proxy):,} sessions; {len(proxy & ours):,} are in both.",
        "",
        f"- {len(proxy_only):,} are in the proxy only:",
        *[f"  - {reason}: {n:,}" for reason, n in reasons.items()],
        f"- {len(ours_only):,} are in ours only: {ours_only_label:,} carry another agent label, "
        f"{len(ours_only) - ours_only_label:,} have prompt_count below "
        f"{PROXY_MIN_PROMPTS} (the proxy needs two prompts; the population needs one human "
        "turn and an agent answer).",
        "",
    ]

    # 5. Against Transluce.
    out += ["## Against Transluce's runs", ""]
    if transluce_runs is None:
        out += ["Transluce's run list wasn't found (run `uv run export-transluce` first).", ""]
    else:
        runs = pd.DataFrame(transluce_runs)
        cc_runs = set(runs.loc[runs["agent"] == CLAUDE_CODE_LABEL, "session_id"].dropna())
        out += [
            f"- Transluce has {len(cc_runs):,} Claude Code runs; {len(cc_runs & ours):,} of "
            f"our {len(ours):,} sessions in the population are among them.",
            f"- {len(ours - cc_runs):,} sessions in the population have no Transluce run.",
            f"- {len(cc_runs - set(converted['session_id'])):,} Transluce runs aren't converted "
            f"Claude Code logs here, and {len(cc_runs & (set(converted['session_id']) - ours)):,} "
            "are converted but outside the population.",
            "",
        ]

    # 6. Rendered size.
    tokens = fields["rendered_tokens"]
    q = fields[fields["session_id"].isin(ours)]
    out += ["## Rendered size (the 800k-token frame cut)", ""]
    if tokens.notna().all():
        over = q["rendered_tokens"] > FRAME_CUT_TOKENS
        over_1m = int((q["rendered_tokens"] > 1_000_000).sum())
        out += [
            f"- {int(over.sum()):,} sessions in the population render to more than "
            f"{FRAME_CUT_TOKENS:,} tokens (o200k_base), {over_1m:,} of them over 1M. Median "
            f"{int(q['rendered_tokens'].median()):,} tokens.",
            "",
        ]
    else:
        out += [
            f"- Token counts are missing for {int(tokens.isna().sum()):,} sessions (no "
            "tokenizer). Median rendered size "
            f"{int(q['rendered_chars'].median()):,} characters; "
            f"{int((q['rendered_chars'] > 4 * FRAME_CUT_TOKENS).sum()):,} sessions in the "
            "population exceed 3.2M characters (about 800k tokens at 4 characters a token).",
            "",
        ]

    # 7. Quirks.
    subagent_prompts = int(fields["subagent_runs"].sum())
    out += [
        "## Raw-data quirks",
        "",
        f"- Subagent runs: {subagent_prompts:,} in {int((fields['subagent_runs'] > 0).sum()):,} "
        f"sessions; {int(fields['nested_subagent_runs'].sum()):,} nested, "
        f"{int(fields['unlinked_subagent_runs'].sum()):,} with no launching call found.",
        f"- Subagent messages with no timestamp of their own: "
        f"{int(fields['untimestamped_subagent_messages'].sum()):,} (they take their progress "
        "record's). The parquet's untimestamped Claude Code user rows (about 9,572) look like "
        f"subagent text; the converter puts subagent text in subagent transcripts, which hold "
        f"{subagent_prompts:,} prompts.",
        "- Main-loop entries with no timestamp: "
        f"{int(fields['untimestamped_main_entries'].sum()):,}.",
        f"- Sidechain entries (an older way of logging subagents, converted into subagent "
        f"transcripts): {int(fields['sidechain_entries'].sum()):,} in "
        f"{int((fields['sidechain_entries'] > 0).sum()):,} sessions.",
        f"- Damaged log lines: {int(fields['repaired_lines'].sum()):,} repaired in "
        f"{int((fields['repaired_lines'] > 0).sum()):,} sessions (two records on one line, or "
        f"NUL bytes); {int(fields['unreadable_lines'].sum()):,} unreadable and left out, in "
        f"{int((fields['unreadable_lines'] > 0).sum()):,} sessions.",
        "",
    ]
    return "\n".join(out)


def _markdown(frame: pd.DataFrame) -> str:
    header = "| " + " | ".join(str(c) for c in frame.columns) + " |"
    rule = "| " + " | ".join("---" for _ in frame.columns) + " |"
    rows = [
        "| " + " | ".join(f"{v:,}" if isinstance(v, int) else str(v) for v in r) + " |"
        for r in frame.itertuples(index=False)
    ]
    return "\n".join([header, rule, *rows])


def main() -> None:
    parser = argparse.ArgumentParser(description="Reconcile a full converter run. Counts only.")
    add_release_option(parser)
    settings = settings_for(parser.parse_args().release)
    manifest_path = settings.intermediate_dir / "manifest.parquet"
    if not manifest_path.exists():
        raise SystemExit("No manifest yet: run `uv run convert-sessions --all` first.")
    runs_path = settings.transluce_dir / "raw" / "runs.json"
    fields = load_session_fields(settings.intermediate_dir / "sessions")
    population = set(fields.loc[fields["in_population"], "session_id"])
    text = report(
        pd.read_parquet(manifest_path),
        fields,
        pd.read_parquet(
            fetch_sessions_parquet(settings), columns=["session_id", "agent", "prompt_count"]
        ),
        json.loads(runs_path.read_text()) if runs_path.exists() else None,
        human_input_kinds(settings.intermediate_dir / "messages", population),
    )
    (settings.intermediate_dir / "reconciliation.md").write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
