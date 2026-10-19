"""User clusters and the size-paired cluster split (spec §6 and §10, Sampling design)."""

import pandas as pd

from comprehension_analysis.cluster_split import FULL, PILOT, split_clusters, user_clusters


def _sessions(rows):
    return pd.DataFrame(rows, columns=["session_id", "user_id", "owner_id"])


def test_user_clusters_link_sessions_by_shared_user_or_owner():
    sessions = _sessions(
        [
            ("s1", "alice", "acme"),
            ("s2", "alice", "beta"),  # same user as s1, other owner: links acme and beta
            ("s3", "bob", "beta"),  # shares owner beta, so joins via the chain
            ("s4", None, "acme"),  # no user: joins its owner's cluster
            ("s5", "carol", "gamma"),  # unrelated
            ("s6", None, "delta"),  # no user, owner seen nowhere else: its own cluster
        ]
    )

    clusters = user_clusters(sessions)

    assert clusters["s1"] == clusters["s2"] == clusters["s3"] == clusters["s4"]
    assert len({clusters["s1"], clusters["s5"], clusters["s6"]}) == 3


def test_split_puts_each_size_neighbour_pair_on_opposite_sides():
    sizes = pd.Series({"a": 10, "b": 9, "c": 5, "d": 4, "e": 1})

    sides = split_clusters(sizes, seed=7)

    assert {sides["a"], sides["b"]} == {PILOT, FULL}
    assert {sides["c"], sides["d"]} == {PILOT, FULL}
    assert sides["e"] == PILOT  # the odd cluster out goes to the pilot side


def test_split_breaks_size_ties_by_cluster_id():
    sizes = pd.Series({"z": 3, "x": 3, "w": 3, "y": 3})

    sides = split_clusters(sizes, seed=7)

    assert {sides["w"], sides["x"]} == {PILOT, FULL}
    assert {sides["y"], sides["z"]} == {PILOT, FULL}


def test_split_is_reproducible_from_its_seed():
    sizes = pd.Series({f"c{i:02d}": 40 - i for i in range(40)})

    assert split_clusters(sizes, seed=11).equals(split_clusters(sizes, seed=11))
