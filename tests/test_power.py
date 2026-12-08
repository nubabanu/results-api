# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zuhal Karadavut

import json
import os
import random
from math import comb
from pathlib import Path

import pytest

import build_data
from results_api import power
from results_api.power import Change, PairedCounts
from results_api.snapshot import SqlResults

SOURCES_ENV = "RESULTS_API_SOURCES"
FIRST_RUN_COMMIT = "de7854c6c10dfb33b3329477a094388d0ccf203d"  # results/ holds the 200-question run


@pytest.fixture(scope="module")
def changes() -> tuple[Change, ...]:
    return SqlResults.load().candidate_changes


def test_sign_test_textbook_values() -> None:
    assert power.sign_test_p(0, 0) == 1.0
    assert power.sign_test_p(10, 0) == 2 / 1024
    assert power.sign_test_p(3, 3) == 1.0
    assert power.sign_test_p(7, 2) == power.sign_test_p(2, 7)


def test_sign_test_reproduces_the_published_p_values() -> None:
    # sql-under-compression README: q8_0 p = 1.000, q5_k_m p = 0.392; release-gate: q4_k_m p = 0.00045
    assert round(power.sign_test_p(6, 5), 3) == 1.0
    assert round(power.sign_test_p(14, 20), 3) == 0.392
    assert round(power.sign_test_p(59, 26), 5) == 0.00045


def test_only_a_significant_loss_counts_as_detected() -> None:
    assert power.detects_loss(59, 26)
    assert not power.detects_loss(26, 59)
    assert not power.detects_loss(6, 5)


def test_the_full_set_always_detects_the_loss(changes: tuple[Change, ...]) -> None:
    population = PairedCounts.of(changes)
    assert population == PairedCounts(lost=59, gained=26, same=949)
    assert power.detection_probability(population, population.total) == 1.0
    assert power.detection_probability(population, 1) == 0.0


def test_exact_probability_agrees_with_simulation(changes: tuple[Change, ...]) -> None:
    population = PairedCounts.of(changes)
    rng = random.Random(1)
    draws = 4000
    hits = 0
    for _ in range(draws):
        drawn = PairedCounts.of([changes[i] for i in rng.sample(range(len(changes)), 200)])
        hits += power.detects_loss(drawn.lost, drawn.gained)
    standard_error = (0.25 / draws) ** 0.5
    assert abs(hits / draws - power.detection_probability(population, 200)) < 4 * standard_error


def test_with_replacement_the_same_rule_gives_the_published_27_percent(changes: tuple[Change, ...]) -> None:
    # The dataset card and the article draw 20,000 runs of 200 questions with replacement and find the
    # loss in 27.0 % of them.
    # Summing the multinomial probability of every split exactly gives the same number; without
    # replacement no question can come twice, the split varies less, and fewer samples cross the line.
    population = PairedCounts.of(changes)
    n = 200
    flagged = sum(
        comb(n, lost)
        * comb(n - lost, gained)
        * population.lost**lost
        * population.gained**gained
        * population.same ** (n - lost - gained)
        for lost in range(n + 1)
        for gained in range(n - lost + 1)
        if power.detects_loss(lost, gained)
    )
    assert round(flagged / population.total**n, 3) == 0.269
    assert round(power.detection_probability(population, n), 3) == 0.246


def test_sample_counts_for_the_seed_of_the_first_run(changes: tuple[Change, ...]) -> None:
    assert power.sample(changes, 200, 42) == PairedCounts(lost=10, gained=6, same=184)
    assert power.sample(changes, len(changes), 7) == PairedCounts.of(changes)


@pytest.mark.skipif(
    SOURCES_ENV not in os.environ,
    reason=f"needs a clone of sql-under-compression; set {SOURCES_ENV} (the CI trace job does)",
)
def test_seed_42_picks_the_questions_of_the_first_run() -> None:
    repository = Path(os.environ[SOURCES_ENV]) / "sql-under-compression"
    first_run = json.loads(build_data.git(repository, "show", f"{FIRST_RUN_COMMIT}:results/q4_k_m.json"))
    asked = [question["index"] for question in first_run["per_question"]]
    assert asked == sorted(random.Random(42).sample(range(1034), 200))
