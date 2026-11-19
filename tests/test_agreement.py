"""Agreement statistics (spec §6 and §10) on worked examples with known answers."""

import pytest

from comprehension_analysis.agreement import (
    Agreement,
    Match,
    agreement,
    match,
    weighted_macro_kappa,
)


def _pairs(table):
    """Pairs from a table of counts: {(first's label, second's label): units}."""
    return [pair for pair, count in table.items() for _ in range(count)]


def test_cohens_kappa_on_a_two_by_two_table():
    # 50 units: both yes 20, both no 15, 5 and 10 the two ways they differ. Observed
    # agreement 0.7; chance 0.5 * 0.6 + 0.5 * 0.4 = 0.5; kappa (0.7 - 0.5) / 0.5 = 0.4.
    found = agreement(
        _pairs({("yes", "yes"): 20, ("yes", "no"): 5, ("no", "yes"): 10, ("no", "no"): 15})
    )

    assert found.units == 50
    assert found.raw == pytest.approx(0.7)
    assert found.kappa == pytest.approx(0.4)
    # Gwet's chance term: the average yes share is 0.55, so 2 * 0.55 * 0.45 = 0.495.
    assert found.ac1 == pytest.approx((0.7 - 0.495) / (1 - 0.495))
    assert found.first == {"no": 25, "yes": 25} and found.second == {"no": 20, "yes": 30}
    assert found.minority == 25


def test_ac1_stays_high_where_kappa_collapses_on_a_rare_class():
    # Gwet's example of the kappa paradox: 125 units, 118 both yes, none both no. The
    # two agree on 94.4% of units, yet kappa is below zero; AC1 is 0.94.
    found = agreement(
        _pairs({("yes", "yes"): 118, ("yes", "no"): 5, ("no", "yes"): 2}), ("no", "yes")
    )

    assert found.raw == pytest.approx(0.944)
    assert found.kappa == pytest.approx(-0.0234, abs=1e-4)
    assert found.ac1 == pytest.approx(0.9408, abs=1e-4)
    assert found.minority == 2  # the first set's "no"


def test_cohens_kappa_on_three_categories():
    # 40 units, 32 on the diagonal: observed 0.8. Row totals 12, 12, 16 and column totals
    # 13, 12, 15 give chance (156 + 144 + 240) / 1600 = 0.3375, so kappa 0.4625 / 0.6625.
    table = {
        ("a", "a"): 10, ("a", "b"): 2,
        ("b", "a"): 3, ("b", "b"): 8, ("b", "c"): 1,
        ("c", "b"): 2, ("c", "c"): 14,
    }  # fmt: skip

    found = agreement(_pairs(table))

    assert found.raw == pytest.approx(0.8)
    assert found.kappa == pytest.approx(0.4625 / 0.6625)
    assert found.minority == 12
    # AC1: the average shares are 25/80, 24/80 and 31/80, so its chance term is
    # (0.3125 * 0.6875 + 0.3 * 0.7 + 0.3875 * 0.6125) / (3 - 1) = 0.33109375.
    assert found.ac1 == pytest.approx((0.8 - 0.33109375) / (1 - 0.33109375))
    # Per category: of the second set's 13 "a", the first has "a" on 10; of the first set's
    # 12 "a", the second has "a" on 10.
    assert found.precision("a") == pytest.approx(10 / 13)
    assert found.recall("a") == pytest.approx(10 / 12)
    assert found.precision("c") == pytest.approx(14 / 15) and found.recall("c") == 14 / 16
    assert found.precision("d") is None and found.recall("d") is None  # nobody used it


def test_the_minority_class_is_among_the_metrics_own_classes():
    # The second set has no answer on two units. That marker is one more label for kappa
    # (it never agrees), but it isn't a class of the metric: the first set's rarest
    # class is still "b" with 3 units, not the marker with none.
    pairs = [("a", "a")] * 5 + [("b", "b")] * 2 + [("b", "(no answer)"), ("a", "(no answer)")]

    found = agreement(pairs, ("a", "b"))

    assert found.minority == 3 and found.classes == ("a", "b")
    assert found.second == {"(no answer)": 2, "a": 5, "b": 2}
    # Observed 7/9; chance (6 * 5 + 3 * 2) / 81 = 4/9; kappa (7/9 - 4/9) / (5/9) = 0.6.
    assert found.kappa == pytest.approx(0.6)
    assert found.recall("a") == pytest.approx(5 / 6) and found.precision("a") == 1.0
    # A class of the metric that the first set never has makes the minority count 0.
    assert agreement(pairs, ("a", "b", "c")).minority == 0


def test_a_metric_with_one_class_has_no_kappa_but_an_ac1():
    # Every unit "no" from both: chance agreement is 1, so kappa is undefined. With the
    # metric's two categories named, AC1 is 1 and the minority class is empty.
    found = agreement([("no", "no")] * 7, ("no", "yes"))

    assert found.kappa is None
    assert found.ac1 == pytest.approx(1.0)
    assert found.minority == 0
    # Without them there is only one category, and no AC1 either.
    assert agreement([("no", "no")] * 7).ac1 is None


def test_no_units_no_figures():
    found = agreement([])

    assert (found.units, found.raw, found.kappa, found.ac1, found.minority) == (
        0,
        None,
        None,
        None,
        0,
    )


def test_weighted_macro_kappa_leaves_out_thin_parts_and_rescales():
    def part(units, kappa):
        return Agreement(units, None, kappa, None)

    parts = {
        "m6": part(20, 0.5),
        "m2": part(30, 0.8),
        "m1": part(5, 0.2),  # fewer than 10 units: left out
        "m5": part(40, None),  # no kappa: left out
    }
    weights = {"m6": 3.0, "m2": 2.0, "m1": 1.0, "m5": 1.0, "m7": 1.0}  # m7 wasn't scored

    value, left_out = weighted_macro_kappa(parts, weights)

    assert value == pytest.approx((3 * 0.5 + 2 * 0.8) / 5)
    assert left_out == ["m1", "m5", "m7"]
    # With a lower floor the 5-unit part counts: (1.5 + 1.6 + 0.2) / 6.
    assert weighted_macro_kappa(parts, weights, min_units=5)[0] == pytest.approx(3.3 / 6)
    assert weighted_macro_kappa({}, weights) == (None, list(weights))


def test_match_counts_give_precision_recall_and_f1():
    # The judge has 3 episodes and gold 4; they share 2 (None is the session end).
    found = match({4, 7, None}, {7, None, 12, 15})

    assert found == Match(matched=2, predicted=3, actual=4)
    assert found.precision == pytest.approx(2 / 3)
    assert found.recall == pytest.approx(0.5)
    assert found.f1 == pytest.approx(4 / 7)
    # Counts add up across sessions before the rates are taken.
    assert (found + Match(1, 1, 2)).f1 == pytest.approx(6 / 10)
    assert Match().f1 is None and Match().precision is None and Match().recall is None
