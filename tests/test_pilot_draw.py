"""The pilot draw (spec §6, #73): the frame from the converter, the calibration check, the
stratified draw under the cluster cap, and inclusion probabilities. Synthetic data only."""

import sys
from collections import Counter

import pandas as pd
import pytest

from comprehension_analysis import pilot_draw
from comprehension_analysis.cluster_split import FULL, PILOT, split_clusters, user_clusters
from comprehension_analysis.pilot_draw import (
    STRATA,
    CalibrationError,
    DrawError,
    FrameError,
    allocate,
    design,
    draw_pilot,
    frame_sides,
    frame_status,
    inclusion_probabilities,
    run_draw,
)

N_SESSIONS, N_OWNERS = 400, 80  # 5 sessions per owner, one cluster each


def _world():
    """A release of 400 sessions in 80 clusters, all qualifying and in the frame, with the
    cluster split made the way cluster_split.py makes it."""
    ids = [f"s{i:03d}" for i in range(N_SESSIONS)]
    release = pd.DataFrame(
        {
            "session_id": ids,
            "user_id": [f"user-secret-{i % N_OWNERS}" for i in range(N_SESSIONS)],
            "owner_id": [f"owner-secret-{i % N_OWNERS}" for i in range(N_SESSIONS)],
            "agent": "Claude Code",
            "prompt_count": 3,
        }
    )
    manifest = pd.DataFrame({"session_id": ids, "converted": True})
    fields = pd.DataFrame(
        {
            "session_id": ids,
            "in_population": True,
            "human_turns": [1 + (i * 7) % 30 for i in range(N_SESSIONS)],
            "rendered_tokens": 50_000,
        }
    )
    labels = pd.DataFrame(
        {
            "session_id": ids,
            "status": "completed",
            "behavior_present": [i % 3 == 0 for i in range(N_SESSIONS)],
        }
    )
    clusters = user_clusters(release)
    split = split_clusters(clusters.value_counts(), seed=5)
    return release, manifest, fields, labels, split, clusters


def _picks(clusters, split, n=5):
    """Calibration picks on the pilot side, two of them from one cluster."""
    pilot = [s for s in clusters.index if split[clusters[s]] == PILOT]
    first = pilot[0]
    same = [s for s in pilot if clusters[s] == clusters[first]][1]
    others = [s for s in pilot if clusters[s] != clusters[first]]
    return [first, same, *others[: n - 2]]


def _draw(world=None, picks=None, **kwargs):
    release, manifest, fields, labels, split, clusters = world or _world()
    return draw_pilot(
        release=release,
        proxy_ids=set(release["session_id"]),
        manifest=manifest,
        fields=fields,
        labels=labels,
        split=split,
        picks=picks or _picks(clusters, split),
        estimate_seeds=kwargs.pop("estimate_seeds", range(1, 201)),
        **kwargs,
    )


def test_the_frame_keeps_population_sessions_with_a_label_that_fit_one_judge_call():
    manifest = pd.DataFrame(
        {"session_id": ["ok", "edge", "codex", "left", "pending", "long"],
         "converted": [True, True, False, True, True, True]}
    )  # fmt: skip
    fields = pd.DataFrame(
        {"session_id": ["ok", "edge", "left", "pending", "long"],
         "in_population": [True, True, False, True, True],
         "human_turns": [3, 4, 0, 5, 6],
         "rendered_tokens": [10, 800_000, 5, 10, 800_001]}
    )  # fmt: skip
    labels = pd.DataFrame(
        {"session_id": ["ok", "edge", "codex", "left", "pending", "long"],
         "status": ["completed", "completed", "completed", "completed", "pending", "completed"],
         "behavior_present": [True, False, True, False, None, True]}
    )  # fmt: skip

    status = frame_status(manifest, fields, labels)

    assert list(status.index[status["in_frame"]]) == ["ok", "edge"]
    assert not status.at["codex", "claude_code_log"]
    assert not status.at["left", "in_population"]
    assert not status.at["pending", "transluce_labeled"]
    assert not status.at["long", "fits_judge_call"]


def test_session_fields_from_an_older_converter_are_refused():
    _, manifest, fields, labels, *_ = _world()
    old = fields.rename(columns={"in_population": "qualifies"})
    with pytest.raises(FrameError, match="older converter"):
        frame_status(manifest, old, labels)

    mixed = pd.concat([old.iloc[:10], fields.iloc[10:]], ignore_index=True)
    with pytest.raises(FrameError, match="older converter"):
        frame_status(manifest, mixed, labels)


def test_frame_sessions_take_the_side_of_the_split_clusters_they_join():
    release = pd.DataFrame(
        [
            ("a1", "ann", "acme", 3),
            ("b1", "bob", "beta", 3),
            ("a2", "ann", "newco", 1),  # outside the proxy (1 prompt), joins ann's cluster
            ("c1", "cat", "gamma", 1),  # outside the proxy, and so is everyone it links to
        ],
        columns=["session_id", "user_id", "owner_id", "prompt_count"],
    )
    proxy = {"a1", "b1"}
    clusters = user_clusters(release[release["session_id"].isin(proxy)])
    split = pd.Series({clusters["a1"]: PILOT, clusters["b1"]: FULL})
    frame = pd.Index(["a1", "a2", "b1", "c1"], name="session_id")

    sides = frame_sides(release, frame, proxy, split)

    assert sides.loc["a2", "side"] == PILOT and sides.loc["b1", "side"] == FULL
    assert sides.loc["a2", "cluster_id"] == sides.loc["a1", "cluster_id"]
    assert pd.isna(sides.loc["c1", "side"])

    bridge = pd.DataFrame(
        [("x1", "ann", "beta", 1)], columns=["session_id", "user_id", "owner_id", "prompt_count"]
    )  # ann's cluster and beta's are on opposite sides
    with pytest.raises(FrameError, match="both sides"):
        frame_sides(pd.concat([release, bridge]), frame.append(pd.Index(["x1"])), proxy, split)


def test_allocation_puts_half_rounded_up_on_flagged_strata_in_proportion():
    sizes = {
        (1, True): 10,
        (2, True): 20,
        (3, True): 70,
        (1, False): 60,
        (2, False): 30,
        (3, False): 10,
    }

    quotas = allocate(sizes, total=45)

    # flagged: 23 of 2.3, 4.6, 16.1; unflagged: 22 of 13.2, 6.6, 2.2
    assert quotas == {
        (1, True): 2,
        (2, True): 5,
        (3, True): 16,
        (1, False): 13,
        (2, False): 7,
        (3, False): 2,
    }


def test_allocation_refuses_too_few_candidates_for_a_flag():
    sizes = {s: (5 if s[1] else 100) for s in STRATA}
    with pytest.raises(DrawError, match="15 flagged candidates for 23"):
        allocate(sizes, total=45)


def test_the_draw_fills_each_quota_within_the_cluster_cap_counting_calibration_sessions():
    world = _world()
    release, *_, split, clusters = world
    picks = _picks(clusters, split)

    sample = _draw(world, picks).sample

    calibration = sample[sample["role"] == "calibration"]
    drawn = sample[sample["role"] == "drawn"]
    assert list(calibration["session_id"]) == sorted(picks, key=lambda s: _key(sample, s))
    assert len(drawn) == 45 and not set(drawn["session_id"]) & set(picks)
    assert all(split[clusters[s]] == PILOT for s in sample["session_id"])
    per_cluster = Counter(clusters[s] for s in sample["session_id"])
    assert max(per_cluster.values()) <= 2
    assert per_cluster[clusters[picks[0]]] == 2  # the two calibration sessions fill it
    assert drawn["oversold"].sum() == 23
    assert drawn["inclusion_probability"].between(0, 1, inclusive="neither").all()
    assert calibration["inclusion_probability"].isna().all()
    assert list(sample.columns) == [
        "session_id", "role", "tercile", "oversold", "human_turns", "inclusion_probability"
    ]  # fmt: skip


def _key(sample, session_id):
    row = sample.set_index("session_id").loc[session_id]
    return (row["tercile"], row["oversold"], session_id)


def test_each_stratum_gets_its_quota():
    world = _world()
    result = _draw(world)
    drawn = result.sample[result.sample["role"] == "drawn"]
    counts = Counter(zip(drawn["tercile"], drawn["oversold"], strict=True))
    for line in result.note.splitlines():
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) == 7 and cells[0] in {"1", "2", "3"}:
            stratum = (int(cells[0]), cells[1] == "yes")
            assert int(cells[4]) == int(cells[5]) == counts[stratum]


def test_the_draw_is_reproducible_from_its_seed():
    world = _world()
    first, again = _draw(world).sample, _draw(world).sample
    other = _draw(world, seed=7).sample

    assert first.equals(again)
    assert set(first["session_id"]) != set(other["session_id"])


def test_inclusion_probabilities_are_shares_of_runs_and_sum_to_the_sample_size():
    # 10 sessions in one big cluster, 10 in clusters of their own, all one stratum.
    candidates = pd.DataFrame(
        {
            "session_id": [f"s{i:02d}" for i in range(20)],
            "cluster_id": ["big"] * 10 + [f"c{i}" for i in range(10)],
            "tercile": 1,
            "oversold": True,
        }
    )
    quotas = {s: 0 for s in STRATA} | {(1, True): 6}
    plan = design(candidates, quotas, Counter())

    probabilities = inclusion_probabilities(plan, range(1, 2001))

    assert probabilities.sum() == pytest.approx(6)
    big, own = probabilities.iloc[:10], probabilities.iloc[10:]
    assert big.sum() <= 2  # the cap: at most 2 of the big cluster per run
    assert own.mean() > 2 * big.mean()


def test_a_cluster_filled_by_calibration_sessions_is_never_drawn():
    candidates = pd.DataFrame(
        {"session_id": ["a", "b", "c"], "cluster_id": ["full", "x", "y"]}
    ).assign(tercile=1, oversold=True)
    quotas = {s: 0 for s in STRATA} | {(1, True): 2}
    plan = design(candidates, quotas, Counter({"full": 2}))
    assert {plan.session_ids[i] for i in run_draw(plan, seed=1)} == {"b", "c"}

    with pytest.raises(DrawError, match="unfilled"):
        run_draw(design(candidates, quotas | {(1, True): 3}, Counter({"full": 2})), seed=1)


def test_a_calibration_pick_outside_the_frame_stops_the_draw_before_drawing():
    world = _world()
    release, manifest, fields, labels, split, clusters = world
    picks = _picks(clusters, split)
    full_side = next(s for s in clusters.index if split[clusters[s]] == FULL)
    picks[3] = full_side
    fields = fields.assign(in_population=fields["session_id"] != picks[1])

    with pytest.raises(CalibrationError) as caught:
        _draw((release, manifest, fields, labels, split, clusters), picks)

    assert caught.value.problems == [
        "pick 2: not in the study population (it needs a human turn and an agent answer)",
        "pick 4: not on the pilot side of the cluster split",
    ]


def test_the_note_has_counts_only():
    world = _world()
    result = _draw(world)

    assert "secret" not in result.note
    assert not any(s in result.note for s in world[0]["session_id"])
    assert "| 1 | yes |" in result.note and "at most 2 from any one" in result.note
    assert "All 5 qualify" in result.note


def test_main_writes_the_sample_or_nothing(tmp_path, monkeypatch):
    release, manifest, fields, labels, split, clusters = _world()
    data = tmp_path / "data"
    (data / "intermediate" / "sessions").mkdir(parents=True)
    (data / "transluce").mkdir()
    manifest.to_parquet(data / "intermediate" / "manifest.parquet")
    for _, row in fields.iterrows():
        row.to_frame().T.astype({"in_population": bool}).to_parquet(
            data / "intermediate" / "sessions" / f"{row['session_id']}.parquet", index=False
        )
    labels.to_parquet(data / "transluce" / "overselling_labels.parquet")
    release.to_parquet(tmp_path / "sessions.parquet")
    repo = tmp_path / "repo"
    (repo / "sampling").mkdir(parents=True)
    split.rename_axis("cluster_id").rename("side").reset_index().to_csv(
        repo / "sampling" / "cluster_split.csv", index=False
    )
    picks = _picks(clusters, split)
    pick_file = repo / "sampling" / "calibration_pick.csv"
    monkeypatch.chdir(repo)
    monkeypatch.setenv("CA_DATA_DIR", str(data))
    monkeypatch.setattr(
        sys, "argv", ["pilot-draw", "--sessions", str(tmp_path / "sessions.parquet")]
    )

    pd.DataFrame({"session_id": [picks[0], "not-a-session", *picks[2:]], "reason": "x"}).to_csv(
        pick_file, index=False
    )
    with pytest.raises(SystemExit, match="pick 2: not in the release"):
        pilot_draw.main()
    assert not (repo / "sampling" / "pilot_sample.csv").exists()

    pd.DataFrame({"session_id": picks, "reason": "x"}).to_csv(pick_file, index=False)
    pilot_draw.main()
    sample = pd.read_csv(repo / "sampling" / "pilot_sample.csv")
    assert len(sample) == 50 and (sample["role"] == "drawn").sum() == 45
    assert "secret" not in (repo / "sampling" / "pilot_sample.csv").read_text()
    assert (repo / "sampling" / "pilot_sample.md").read_text().startswith("# Pilot sample")
