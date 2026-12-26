"""The smallest drop a design can catch, checked against what the real interval does."""

import time

import numpy as np
import pytest

from regressa.analysis import NEVER, power
from regressa.analysis.bootstrap import FloatArray, Pair, paired_interval
from regressa.analysis.power import CaseDesign, Counts, smallest_detectable_drop, upper_ends
from regressa.analysis.scores import average


def design(cases: int, trials: int = 3, passed: int | None = None) -> list[CaseDesign]:
    return [CaseDesign(trials if passed is None else passed, trials, trials)] * cases


def test_more_cases_and_trials_catch_smaller_drops() -> None:
    by_cases = [smallest_detectable_drop(design(n), 0) for n in (8, 20, 50, 200)]
    assert by_cases == sorted(by_cases, reverse=True)
    assert by_cases[0] > 0.25 and by_cases[-1] < 0.06
    flaky = [smallest_detectable_drop(design(20, t, t * 2 // 3), 0) for t in (3, 12)]
    assert flaky[0] > flaky[1]


def test_an_allowed_drop_must_be_exceeded() -> None:
    assert smallest_detectable_drop(design(50), 0.1) > smallest_detectable_drop(design(50), 0) + 0.05


@pytest.mark.parametrize("cases", [design(1), design(2, 1), design(4, 1), design(10, 3, 0)])
def test_a_design_that_cannot_catch_anything(cases: list[CaseDesign]) -> None:
    assert smallest_detectable_drop(cases, 0) == NEVER


def test_is_quick_and_repeatable() -> None:
    started = time.perf_counter()
    first = smallest_detectable_drop(design(200, 5, 4), 0)
    assert time.perf_counter() - started < 2
    assert smallest_detectable_drop(design(200, 5, 4), 0) == first


def test_the_shortcut_for_many_trials_agrees_too(monkeypatch: pytest.MonkeyPatch) -> None:
    exact = smallest_detectable_drop(design(60, 4, 3), 0)
    monkeypatch.setattr(power, "MANY_TRIALS", 0)
    assert smallest_detectable_drop(design(60, 4, 3), 0) == pytest.approx(exact, abs=0.015)


def real_upper_end(base: Counts, candidate: Counts, base_runs: Counts, candidate_runs: Counts) -> float:
    def trials(passed: int, runs: int) -> FloatArray:
        return np.array([[1.0]] * passed + [[0.0]] * (runs - passed))

    pairs = [
        Pair(trials(before, before_runs), trials(now, now_runs))
        for before, now, before_runs, now_runs in zip(base, candidate, base_runs, candidate_runs, strict=True)
    ]
    return paired_interval(pairs, average, rate=True).high


def test_agrees_with_the_real_interval() -> None:
    """The quick version decides many made-up runs at once, so it must match the one the gate uses."""
    rng = np.random.default_rng(5)
    base_runs, candidate_runs = np.array([3] * 9 + [2] * 3), np.array([3] * 8 + [1] * 4)
    base = rng.binomial(base_runs, 0.9, (60, 12))
    candidate = rng.binomial(candidate_runs, 0.55, (60, 12))
    quick = upper_ends(base, candidate, base_runs, candidate_runs)
    real = np.array([real_upper_end(base[i], candidate[i], base_runs, candidate_runs) for i in range(60)])
    assert np.mean((quick < 0) == (real < 0)) > 0.9
    assert np.mean(np.abs(quick - real)) < 0.02
