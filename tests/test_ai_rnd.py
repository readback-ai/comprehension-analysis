"""Which labelled sessions are in the AI R&D corpus, and what its report says."""

from __future__ import annotations

import pandas as pd

from comprehension_analysis import ai_rnd
from comprehension_analysis.ai_rnd import (
    ADJACENT,
    ALL_R,
    CORE,
    GITHUB,
    IN_PROJECT,
    ONE_R,
    SUPPORT,
    SWE_CHAT,
    download_list,
    join,
    report,
    select,
)


def _labels(*rows) -> pd.DataFrame:
    """Rows of (session, project, project label, first label, second label)."""
    return pd.DataFrame(
        [
            {
                "source": SWE_CHAT,
                "session_id": session,
                "project": project,
                "project_label": label,
                "agent": "Claude Code",
                "prompts": 2,
                "label_1": first,
                "topic_1": "training" if first == "R" else None,
                "label_2": second,
                "topic_2": "evaluation" if second == "R" else None,
                "in_project": None,
            }
            for session, project, label, first, second in rows
        ]
    )


def _why(labels) -> dict:
    return select(labels).set_index("session_id")["why"].to_dict()


def test_core_is_what_every_labeller_called_research():
    labels = _labels(
        ("both", "p", "mixed", "R", "R"),
        ("only-read-once", "p", "mixed", "R", None),
        ("first", "p", "mixed", "R", "E"),
        ("second", "p", "mixed", "N", "R"),
        ("support", "p", "mixed", "E", "I"),
    )
    chosen = select(labels).set_index("session_id")

    assert chosen["why"].to_dict() == {
        "both": ALL_R,
        "only-read-once": ALL_R,
        "first": ONE_R,
        "second": ONE_R,
        "support": SUPPORT,
    }
    assert chosen["tier"].to_dict() == {
        "both": CORE,
        "only-read-once": CORE,
        "first": ADJACENT,
        "second": ADJACENT,
        "support": ADJACENT,
    }
    assert chosen.loc["first", "topic"] == "training"
    assert chosen.loc["both", "topic"] == chosen.loc["second", "topic"] == "evaluation"


def test_a_research_projects_other_sessions_are_adjacent():
    labels = _labels(
        ("a", "research", "research", "N", None),
        ("b", "quarter", "mixed", "R", None),
        *[(f"q{n}", "quarter", "mixed", "E", None) for n in range(3)],
        ("c", "fifth", "mixed", "R", None),
        *[(f"f{n}", "fifth", "mixed", "E", None) for n in range(4)],
        ("d", "product", "engineering", "E", None),
    )
    assert _why(labels) == {
        "a": IN_PROJECT,
        "b": ALL_R,
        "q0": IN_PROJECT,
        "q1": IN_PROJECT,
        "q2": IN_PROJECT,
        "c": ALL_R,
    }


def test_a_session_without_a_prompt_is_in_only_if_it_was_labelled_so():
    labels = _labels(("r", "p", "research", "R", None), ("n", "p", "research", "U", None))
    assert set(_why(labels.assign(prompts=0))) == {"r"}


def test_projects_of_two_sources_with_one_name_are_apart():
    labels = _labels(("a", "p", "mixed", "R", None), ("b", "p", "mixed", "E", None))
    labels.loc[1, "source"] = GITHUB
    assert set(_why(labels)) == {"a"}
    # An outside repo's label was a guess from its description: a labeller's word counts.
    labels.loc[1, "project_label"] = "research"
    assert set(_why(labels)) == {"a"}
    labels.loc[1, "in_project"] = "yes"
    assert set(_why(labels)) == {"a", "b"}


def test_the_report_counts_and_names_nobody():
    labels = _labels(
        ("session-one", "secret-project", "research", "R", "R"),
        ("session-two", "secret-project", "research", "E", None),
        ("session-three", "other-project", "mixed", "R", None),
    )
    labels.loc[2, "source"] = GITHUB
    fields = pd.DataFrame(
        {
            "session_id": ["session-one"],
            "in_population": [True],
            "human_turns": [4],
            "agent_actions": [9],
            "rendered_tokens": [900_000],
            "started_at": [pd.Timestamp("2026-06-01", tz="UTC")],
            "models": [["m"]],
        }
    )
    manifest = pd.DataFrame(
        {"session_id": ["session-three"], "may_pass_on": [False], "failure": [None]}
    )
    corpus = join(select(labels), {SWE_CHAT: fields, GITHUB: pd.DataFrame()}, manifest)
    clusters = pd.Series({"session-one": "hash"})
    text = report(corpus, clusters)
    assert "aren't collected" not in text
    none = join(select(labels), {SWE_CHAT: fields, GITHUB: pd.DataFrame()}, manifest.iloc[:0])
    before = report(none, clusters)
    assert "1 sessions of other GitHub repos aren't collected" in before
    assert "| From repos with no license to pass them on | 0 | 0 | 0 | 0 |" in before

    known = corpus.set_index("session_id")
    assert known["may_pass_on"].to_dict() == {
        "session-one": True,
        "session-two": True,
        "session-three": False,
    }
    assert known["here"].to_dict() == {
        "session-one": True,
        "session-two": False,
        "session-three": True,
    }
    assert "3 sessions in 2 projects." in text
    assert "| From repos with no license to pass them on | 1 | 0 | 1 | 1 |" in text
    assert "1 render to more than 800,000 tokens" in text
    assert "2 Claude Code sessions aren't converted" in text
    for name in ("session-", "secret-project", "other-project", "hash"):
        assert name not in text


def test_a_labellers_yes_to_a_project_covers_all_of_it():
    labels = _labels(
        ("read", "p", "mixed", "I", None),
        ("other", "p", "mixed", "E", None),
        ("elsewhere", "q", "mixed", "E", None),
    )
    labels.loc[labels["session_id"] == "read", "in_project"] = "yes"
    assert _why(labels) == {"read": SUPPORT, "other": IN_PROJECT}


def _manifest(*rows) -> pd.DataFrame:
    """Rows of (session, whether its license lets it be passed on, failure)."""
    return pd.DataFrame(
        [
            {
                "session_id": session,
                "repo": "a-dev/tool",
                "checkpoint": "abcdefabcdef",
                "place": "0",
                "raw_sha256": "0" * 64,
                "license": "MIT" if free else "",
                "may_pass_on": free,
                "failure": failure,
            }
            for session, free, failure in rows
        ]
    )


def test_a_corpus_with_only_github_sessions_converted_is_reported():
    labels = _labels(("a", "p", "mixed", "R", None)).assign(source=GITHUB)
    fields = pd.DataFrame(
        [
            {
                "session_id": "a",
                "in_population": True,
                "human_turns": 2,
                "agent_actions": 3,
                "rendered_tokens": 10,
                "started_at": "2026-10-01T00:00:00Z",
                "models": "m",
            }
        ]
    )
    corpus = join(select(labels), {GITHUB: fields}, _manifest(("a", True, "")))
    text = report(corpus, pd.Series({"another": 1}))
    assert "2 human turns" in text and "user clusters" not in text


def test_converted_sessions_with_no_start_time_are_reported_without_the_days():
    # A log can lack the timestamps a session's start is read from, and is converted all the
    # same. Where no converted session has one, the report leaves the days out.
    labels = _labels(("a", "p", "mixed", "R", None), ("b", "p", "mixed", "R", None))
    labels = labels.assign(source=GITHUB)
    manifest = _manifest(("a", True, ""), ("b", True, ""))

    def reported(*started) -> str:
        fields = pd.DataFrame(
            [
                {
                    "session_id": session,
                    "in_population": True,
                    "human_turns": 2,
                    "agent_actions": 3,
                    "rendered_tokens": 10,
                    "started_at": at,
                    "models": "m",
                }
                for session, at in zip("ab", started, strict=True)
            ]
        )
        return report(join(select(labels), {GITHUB: fields}, manifest))

    text = reported(None, None)
    assert "- 4 human turns" in text and "- 0 render to more than" in text
    assert "They began" not in text
    # One start time is enough to name the days. A session without one doesn't count there.
    text = reported(None, "2026-10-01T00:00:00Z")
    assert "- They began between 2026-10-01 and 2026-10-01." in text
    text = reported("2026-10-03T23:00:00Z", "2026-10-01T00:00:00Z")
    assert "- They began between 2026-10-01 and 2026-10-03." in text


def test_the_report_is_written_where_the_folder_of_conversions_holds_none(tmp_path, monkeypatch):
    # Collecting again can leave that folder empty: each old conversion is removed, and where
    # none converts this time, nothing is put in its place. That is a corpus with nothing
    # converted on this machine, and the command still says what the corpus holds.
    data = tmp_path / "data"
    folder = data / "ai-rnd"
    folder.mkdir(parents=True)
    labels = _labels(("a", "p", "mixed", "R", None)).assign(source=GITHUB)
    labels.to_csv(folder / "labels.csv", index=False)
    (data / "collected" / "intermediate" / "sessions").mkdir(parents=True)
    release = tmp_path / "sessions.parquet"
    pd.DataFrame({"session_id": ["s"], "user_id": ["u"], "owner_id": ["o"]}).to_parquet(release)
    monkeypatch.setenv("CA_DATA_DIR", str(data))
    monkeypatch.setattr(ai_rnd, "fetch_sessions_parquet", lambda settings: release)
    monkeypatch.setattr("sys.argv", ["ai-rnd-corpus"])
    monkeypatch.chdir(tmp_path)  # no .env of this machine's is read

    ai_rnd.main()

    text = (folder / "corpus.md").read_text()
    assert "1 sessions in 1 projects." in text
    assert "1 Claude Code sessions aren't converted on this machine." in text
    corpus = pd.read_csv(folder / "corpus.csv")
    assert corpus["session_id"].tolist() == ["a"] and not corpus["converted"].any()


def test_the_download_list_points_to_every_outside_session_and_holds_no_content():
    labels = pd.concat(
        [
            _labels(("free", "p", "mixed", "R", None), ("not", "p", "mixed", "R", None)).assign(
                source=GITHUB
            ),
            _labels(("swe", "q", "mixed", "R", None)),
        ],
        ignore_index=True,
    )
    listed = download_list(select(labels), _manifest(("free", True, ""), ("not", False, "")))
    assert listed["session_id"].tolist() == ["free", "not"]
    assert listed.columns.tolist() == [
        "repo", "checkpoint", "place", "session_id", "raw_sha256", "agent", "license", "tier",
    ]  # fmt: skip
