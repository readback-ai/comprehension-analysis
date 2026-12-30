"""The AI R&D corpus: sessions that do AI research, and the work next to it (#31).

    uv run ai-rnd-corpus

It reads the labels sessions were given (`$CA_DATA_DIR/ai-rnd/labels.csv`), says which are in
the corpus and why, and joins what is on this machine: the October SWE-chat release's
conversions and the sessions `collect-sessions` brought in. docs/ai-rnd-corpus.md has how the
labels were made.

Each session was read by one or two labellers, who gave one of: R, the session itself does AI
research (designs, runs, analyses or writes up experiments, training, evaluations, research
data or methods); I, support work in a project whose purpose is AI research; E, AI engineering
in a project that isn't; N, neither; U, can't tell.

- **Core**: every labeller who read it said R.
- **Adjacent**: the rest of what is close to AI research, so that a thin corpus is less thin.
  In order: a labeller said R; a labeller said I; or it is any other session with a human
  prompt in an AI research project. A project is one if it was labelled so from its
  description, if a labeller said so when reading any of its sessions, or if at least a
  quarter of its labelled sessions are core.

It writes `corpus.csv` (session IDs: it stays outside git), `corpus.md` (counts only) and
`download_list.csv` (where the other repos' sessions are, for `download-sessions`) beside the
labels.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from comprehension_analysis.cluster_split import user_clusters
from comprehension_analysis.collect import FOLDER as COLLECTED
from comprehension_analysis.config import RELEASES, SWE_CHAT_REVISION, load_settings
from comprehension_analysis.converter import _inside_git_work_tree
from comprehension_analysis.reconcile import FRAME_CUT_TOKENS, load_session_fields
from comprehension_analysis.swe_chat import fetch_sessions_parquet

FOLDER = "ai-rnd"
SWE_CHAT, GITHUB = "swe-chat", "github"  # where a session is from
CORE, ADJACENT = "core", "adjacent"
RESEARCH_SHARE = 0.25  # of a project's labelled sessions, for it to be a research project

LIST_COLUMNS = ["repo", "checkpoint", "place", "session_id", "raw_sha256", "agent", "license"]
LIST_COLUMNS += ["tier"]

ALL_R = "every labeller said research"
ONE_R = "one of two labellers said research"
SUPPORT = "support work in a research project"
IN_PROJECT = "other session of a research project"
WHY = [ALL_R, ONE_R, SUPPORT, IN_PROJECT]


def select(labels: pd.DataFrame) -> pd.DataFrame:
    """The labelled sessions that are in the corpus, with `tier`, `why` and `topic`."""
    first, second = labels["label_1"], labels["label_2"]
    either = lambda label: (first == label) | (second == label)  # noqa: E731
    core = (first == "R") & (second.isna() | (second == "R"))
    projects = [labels["source"], labels["project"]]
    share = core.groupby(projects).transform("mean")
    said_so = (labels["in_project"] == "yes").groupby(projects).transform("any")
    project = (
        (labels["project_label"] == "research")
        & (labels["source"] == SWE_CHAT)  # the outside repos' own labels were a first guess
        | said_so
        | (share >= RESEARCH_SHARE)
    )
    why = pd.Series(None, index=labels.index, dtype="object")
    why[project & (labels["prompts"] > 0)] = IN_PROJECT
    why[either("I")] = SUPPORT
    why[either("R")] = ONE_R
    why[core] = ALL_R
    out = labels.assign(
        why=why,
        tier=why.map(lambda one: CORE if one == ALL_R else ADJACENT),
        topic=labels["topic_2"].where(second == "R").fillna(labels["topic_1"].where(first == "R")),
    )
    columns = ["source", "session_id", "project", "agent", "prompts", "tier", "why", "topic"]
    return out.loc[why.notna(), columns].reset_index(drop=True)


def join(
    corpus: pd.DataFrame, fields: dict[str, pd.DataFrame], manifest: pd.DataFrame
) -> pd.DataFrame:
    """The corpus with what is known of each session here: whether it is converted, its size
    and its counts (`fields`: session fields by source), and whether its repo's license lets it
    be passed on (`manifest`; a SWE-chat release can be, with its attribution)."""
    wanted = ["session_id", "in_population", "human_turns", "agent_actions", "rendered_tokens"]
    wanted += ["started_at", "models"]
    tables = [
        table.reindex(columns=wanted).assign(source=source)
        for source, table in fields.items()
        if len(table)
    ]
    known = pd.concat(tables) if tables else pd.DataFrame(columns=[*wanted, "source"])
    out = corpus.merge(known, on=["source", "session_id"], how="left", validate="1:1")
    out["converted"] = out["in_population"].notna()
    out["in_population"] = out["in_population"].eq(True)
    held = manifest.set_index("session_id")
    free = held["may_pass_on"].astype(str) == "True"
    kept = held["failure"].fillna("") == ""
    outside = out["source"] == GITHUB
    # One that hasn't been collected has no license on record, so it isn't taken to have one.
    out["may_pass_on"] = ~outside | out["session_id"].map(free).eq(True)
    out["collected"] = outside & out["session_id"].isin(held.index)
    out["here"] = out["converted"] | (outside & out["session_id"].map(kept).eq(True))
    return out


def fields_in(place: Path) -> pd.DataFrame:
    """The fields of the sessions converted into `place`: none where the folder isn't there, or
    holds no session. `collect-sessions` leaves it empty when every session it collects again
    fails to convert."""
    if not place.is_dir() or not any(place.glob("*.parquet")):
        return pd.DataFrame()
    return load_session_fields(place)


def download_list(corpus: pd.DataFrame, manifest: pd.DataFrame) -> pd.DataFrame:
    """Where each of the corpus's sessions from other repos is on GitHub, for `download-sessions`:
    pointers and hashes, and nothing of what a session says."""
    held = manifest[manifest["failure"].fillna("") == ""].drop(columns="agent", errors="ignore")
    outside = corpus[corpus["source"] == GITHUB]
    return outside.merge(held, on="session_id", validate="1:1")[LIST_COLUMNS]


def report(corpus: pd.DataFrame, clusters: pd.Series | None = None) -> str:
    """What the corpus holds, as Markdown. Counts only: no session, project or user."""
    usable = corpus[corpus["in_population"]]
    sources = {SWE_CHAT: "SWE-chat, October 2026", GITHUB: "Other public GitHub repos"}
    out = ["# AI R&D corpus", "", f"{len(corpus):,} sessions in {_projects(corpus):,} projects."]
    out += ["", "| | Core | Adjacent | All | Projects |", "| --- | --- | --- | --- | --- |"]
    for source, name in sources.items():
        out.append(_row(name, corpus[corpus["source"] == source]))
    out.append(_row("All", corpus))
    out.append(_row("Claude Code sessions converted, in the study population", usable))
    no_license = corpus[corpus["collected"] & ~corpus["may_pass_on"]]
    out.append(_row("From repos with no license to pass them on", no_license))
    out += ["", "| Why it is in | Sessions |", "| --- | --- |"]
    out += [f"| {why} | {int((corpus['why'] == why).sum()):,} |" for why in WHY]
    out += ["", "| Topic of the research sessions | Sessions |", "| --- | --- |"]
    out += [f"| {topic} | {n:,} |" for topic, n in corpus["topic"].value_counts().items()]
    out += ["", "| Agent | Sessions |", "| --- | --- |"]
    out += [f"| {agent} | {n:,} |" for agent, n in corpus["agent"].value_counts().items()]
    if len(usable):
        largest = usable.groupby(["source", "project"]).size().sort_values(ascending=False)
        long = int((usable["rendered_tokens"] > FRAME_CUT_TOKENS).sum())
        began = pd.to_datetime(usable["started_at"], utc=True).dropna()
        out += [
            "",
            "In the converted sessions of the study population:",
            "",
            f"- {int(usable['human_turns'].sum()):,} human turns, a median of "
            f"{usable['human_turns'].median():.0f} a session; "
            f"{int((usable['human_turns'] >= 2).sum()):,} sessions have two or more.",
            f"- The largest three projects hold {largest.head(3).sum() / len(usable):.0%} of the "
            f"sessions ({', '.join(f'{n:,}' for n in largest.head(3))}).",
            f"- {long:,} render to more than {FRAME_CUT_TOKENS:,} tokens, too long for one judge "
            "call.",
        ]
        if len(began):  # none where no converted session's log has the time it began
            out.append(f"- They began between {began.min():%Y-%m-%d} and {began.max():%Y-%m-%d}.")
        if clusters is not None:
            held = usable.loc[usable["source"] == SWE_CHAT, "session_id"].map(clusters)
            counts = held.value_counts()
            if len(counts):  # none where only the other repos' sessions are converted
                out.append(
                    f"- The SWE-chat ones are from {len(counts):,} user clusters; the largest "
                    f"holds {counts.iloc[0] / len(held):.0%} of them."
                )
    absent = int(((corpus["source"] == GITHUB) & ~corpus["collected"]).sum())
    if absent:
        out += ["", f"{absent:,} sessions of other GitHub repos aren't collected on this machine."]
    missing = corpus[(corpus["agent"] == "Claude Code") & ~corpus["converted"]]
    if len(missing):
        out += ["", f"{len(missing):,} Claude Code sessions aren't converted on this machine."]
    return "\n".join(out) + "\n"


def _projects(corpus: pd.DataFrame) -> int:
    return len(corpus[["source", "project"]].drop_duplicates())


def _row(name: str, part: pd.DataFrame) -> str:
    core = int((part["tier"] == CORE).sum())
    counts = [core, len(part) - core, len(part), _projects(part)]
    return f"| {name} | " + " | ".join(f"{n:,}" for n in counts) + " |"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--labels", type=Path, help="default: $CA_DATA_DIR/ai-rnd/labels.csv")
    parser.add_argument(
        "--ids", action="store_true", help="only write swe_chat_ids.txt, for convert-sessions"
    )
    args = parser.parse_args()
    settings = load_settings().at_release(RELEASES["october"])
    folder = settings.data_dir / FOLDER
    if _inside_git_work_tree(folder.resolve()):
        raise SystemExit(f"Refusing to write into {folder}: it is inside a git working tree.")
    labels_path = args.labels or folder / "labels.csv"
    if not labels_path.exists():
        raise SystemExit(f"{labels_path} not found: docs/ai-rnd-corpus.md says what makes it")
    corpus = select(pd.read_csv(labels_path))
    folder.mkdir(parents=True, exist_ok=True)
    ids = corpus.loc[corpus["source"] == SWE_CHAT, "session_id"]
    (folder / "swe_chat_ids.txt").write_text("\n".join(ids) + "\n")
    if args.ids:
        print(f"Wrote {len(ids):,} SWE-chat session IDs ({SWE_CHAT_REVISION[:8]})")
        return

    collected = settings.data_dir / COLLECTED
    fields = {}
    for source, place in (
        (SWE_CHAT, settings.intermediate_dir / "sessions"),
        (GITHUB, collected / "intermediate" / "sessions"),
    ):
        fields[source] = fields_in(place)
    manifest_path = collected / "manifest.csv"
    manifest = (
        pd.read_csv(manifest_path)
        if manifest_path.exists()
        else pd.DataFrame(columns=["session_id", "may_pass_on", "failure"])
    )
    if len(manifest):
        download_list(corpus, manifest).to_csv(folder / "download_list.csv", index=False)
    corpus = join(corpus, fields, manifest)
    release = pd.read_parquet(
        fetch_sessions_parquet(settings), columns=["session_id", "user_id", "owner_id"]
    )
    text = report(corpus, user_clusters(release))
    corpus.to_csv(folder / "corpus.csv", index=False)
    (folder / "corpus.md").write_text(text)
    print(text)


if __name__ == "__main__":
    main()
