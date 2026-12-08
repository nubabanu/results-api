# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zuhal Karadavut

"""Exact paired sign test, and the chance that a random sample of questions shows a loss."""

import random
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from functools import cache
from math import comb
from typing import Self

ALPHA = 0.05  # the significance level the sql-under-compression README uses


class Change(Enum):
    LOST = "lost"  # baseline right, candidate wrong
    GAINED = "gained"  # baseline wrong, candidate right
    SAME = "same"


@dataclass(frozen=True, slots=True)
class PairedCounts:
    lost: int
    gained: int
    same: int

    @property
    def total(self) -> int:
        return self.lost + self.gained + self.same

    @classmethod
    def of(cls, changes: Sequence[Change]) -> Self:
        return cls(changes.count(Change.LOST), changes.count(Change.GAINED), changes.count(Change.SAME))


# The caches below are bounded by the input domain: at most (lost + 1) x (gained + 1)
# sign tests, and one detection probability per allowed sample size.


@cache
def sign_test_p(lost: int, gained: int) -> float:
    """Chance of a split at least this uneven if both versions were equally good (two-sided)."""
    trials = lost + gained
    if trials == 0:
        return 1.0
    tail = sum(comb(trials, k) for k in range(min(lost, gained) + 1))
    equally_likely_splits = 1 << trials  # 2 ** trials as an exact integer
    return min(1.0, 2 * tail / equally_likely_splits)


def detects_loss(lost: int, gained: int) -> bool:
    return lost > gained and sign_test_p(lost, gained) < ALPHA


@cache
def detection_probability(population: PairedCounts, n: int) -> float:
    """Exact chance that n questions drawn without replacement detect the loss.

    Adds up the multivariate hypergeometric probability of every (lost, gained) split
    that the test flags. The loop has at most (lost + 1) x (gained + 1) steps for any
    n, which bounds the work per request. Drawing with replacement, as the bootstrap on
    the dataset card does, allows any split up to n and gives a slightly different number.
    """
    flagged = 0
    for lost in range(min(population.lost, n) + 1):
        for gained in range(min(population.gained, n - lost) + 1):
            if detects_loss(lost, gained):
                flagged += (
                    comb(population.lost, lost)
                    * comb(population.gained, gained)
                    * comb(population.same, n - lost - gained)
                )
    return flagged / comb(population.total, n)


def sample(changes: Sequence[Change], n: int, seed: int) -> PairedCounts:
    """Counts in the sample the benchmark itself would draw with this seed.

    sqlbench/sampling.py in sql-under-compression picks questions with
    random.Random(seed).sample(range(total), n), so n=200 and seed=42 select the same
    200 questions as its first run.
    """
    chosen = random.Random(seed).sample(range(len(changes)), n)
    return PairedCounts.of([changes[index] for index in chosen])
