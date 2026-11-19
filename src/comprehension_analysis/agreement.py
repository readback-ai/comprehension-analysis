"""Agreement statistics for two sets of labels on the same units (spec §6 and §10).

Cohen's kappa for a judge against gold, with Gwet's AC1, raw agreement and each category's
precision and recall beside it; the weighted macro kappa the judge choice uses; and the match
counts behind precision, recall and F1 for a segmentation's episodes. They take plain values,
so the tests check them on worked examples.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Agreement:
    """How two sets of labels agree on one metric's units: the `first` (gold, where gold is
    one of them) and the `second` (a judge, the proposal, or another rater)."""

    units: int
    raw: float | None  # share of units with the same label
    kappa: float | None  # Cohen's kappa; None with no units, or when chance agreement is 1
    ac1: float | None  # Gwet's AC1; None with no units or fewer than two categories
    first: Mapping[str, int] = field(default_factory=dict)  # units per label in the first set
    second: Mapping[str, int] = field(default_factory=dict)
    both: Mapping[str, int] = field(default_factory=dict)  # units where both gave the label
    classes: tuple[str, ...] = ()  # the metric's own classes

    @property
    def minority(self) -> int:
        """Units in the first set's rarest class: the spec's minority-class count
        (section 6). A class the first set never has counts as 0."""
        return min((self.first.get(label, 0) for label in self.classes), default=0)

    def precision(self, label: str) -> float | None:
        """Of the units the second set gives `label`, the share the first does too."""
        given = self.second.get(label, 0)
        return self.both.get(label, 0) / given if given else None

    def recall(self, label: str) -> float | None:
        """Of the units the first set gives `label`, the share the second does too."""
        given = self.first.get(label, 0)
        return self.both.get(label, 0) / given if given else None


def agreement(
    pairs: Iterable[tuple[str, str]], categories: Sequence[str] | None = None
) -> Agreement:
    """Agreement over `pairs`, one (first set's label, second set's label) per unit.

    Cohen's kappa is (p_o - p_e) / (1 - p_e), with p_e the chance agreement from each set's
    own label shares. Gwet's AC1 has the same form with p_e the sum of pi_k * (1 - pi_k) over
    the categories, divided by q - 1, where pi_k is the two sets' average share of category
    k and q the number of categories.

    `categories` are the metric's own classes: a yes-or-no metric has two even when only one
    was used. Both statistics count them and any other label seen (a marker for no answer,
    say); the minority-class count is over the metric's classes only. Without `categories`,
    the classes are the labels seen.
    """
    pairs = list(pairs)
    n = len(pairs)
    if not n:
        return Agreement(0, None, None, None, classes=tuple(categories or ()))
    first = Counter(a for a, _ in pairs)
    second = Counter(b for _, b in pairs)
    both = Counter(a for a, b in pairs if a == b)
    observed = sum(both.values()) / n
    labels = sorted(set(first) | set(second) | set(categories or ()))
    chance = sum(first[label] * second[label] for label in labels) / (n * n)
    kappa = None if chance >= 1 else (observed - chance) / (1 - chance)
    ac1 = None
    if len(labels) >= 2:
        shares = [(first[label] + second[label]) / (2 * n) for label in labels]
        gwet = sum(share * (1 - share) for share in shares) / (len(labels) - 1)
        ac1 = None if gwet >= 1 else (observed - gwet) / (1 - gwet)
    return Agreement(
        n,
        observed,
        kappa,
        ac1,
        {label: first[label] for label in labels},
        {label: second[label] for label in labels},
        {label: both[label] for label in labels},
        tuple(categories) if categories is not None else tuple(labels),
    )


def weighted_macro_kappa(
    parts: Mapping[str, Agreement], weights: Mapping[str, float], min_units: int = 10
) -> tuple[float | None, list[str]]:
    """The weighted mean of the parts' kappas (spec §10, Judge choice), and the weighted parts
    left out of it: those with no kappa or fewer than `min_units` units, as the rater check
    leaves out metrics with fewer than 10 (spec §6). The weights of the parts that count are
    scaled to sum to 1. None when no part counts."""
    counted = {
        name: weight
        for name, weight in weights.items()
        if name in parts and parts[name].kappa is not None and parts[name].units >= min_units
    }
    left_out = [name for name in weights if name not in counted]
    total = sum(counted.values())
    if not total:
        return None, left_out
    return sum(parts[name].kappa * weight for name, weight in counted.items()) / total, left_out


@dataclass(frozen=True)
class Match:
    """Items two sets both have, out of what each has: the judge's (`predicted`) and
    gold's (`actual`)."""

    matched: int = 0
    predicted: int = 0
    actual: int = 0

    def __add__(self, other: Match) -> Match:
        return Match(
            self.matched + other.matched,
            self.predicted + other.predicted,
            self.actual + other.actual,
        )

    @property
    def precision(self) -> float | None:
        return self.matched / self.predicted if self.predicted else None

    @property
    def recall(self) -> float | None:
        return self.matched / self.actual if self.actual else None

    @property
    def f1(self) -> float | None:
        """2 * matched / (predicted + actual): the harmonic mean of precision and recall."""
        total = self.predicted + self.actual
        return 2 * self.matched / total if total else None


def match(predicted: Iterable, actual: Iterable) -> Match:
    """The match counts of two sets of items."""
    predicted, actual = set(predicted), set(actual)
    return Match(len(predicted & actual), len(predicted), len(actual))
