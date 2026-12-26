"""The interval is wide enough for both kinds of luck: which cases, and how trials fell."""

import numpy as np
import pytest
from numpy.typing import NDArray

from regressa.analysis.bootstrap import Pair, paired_interval, single_interval


def first(means: NDArray[np.float64]) -> NDArray[np.float64]:
    return means[..., 0]


def pairs(*cases: tuple[str, str]) -> list[Pair]:
    """`("111", "000")` is a case that always passed and now always fails."""
    return [Pair(*(np.array([[float(x)] for x in side]) for side in case)) for case in cases]


def interval(*cases: tuple[str, str], confidence: float = 0.95) -> tuple[float, float]:
    found = paired_interval(pairs(*cases), first, rate=True, confidence=confidence)
    return found.low, found.high


@pytest.mark.parametrize(
    "cases",
    [
        [("111", "000")] * 3,
        [("111", "000")] * 2,
        [("111", "000")] * 3 + [("111", "111")],
        [("11111", "00000")],
        [("1", "0")] * 6,
        [("111", "110")] * 8,
    ],
)
def test_strong_evidence_excludes_zero(cases: list[tuple[str, str]]) -> None:
    assert interval(*cases)[1] < 0


@pytest.mark.parametrize(
    "cases",
    [
        [("111", "110"), ("111", "111")],
        [("111", "000")],
        [("111", "110")] * 3,
        [("111", "110")] * 3 + [("111", "111")] * 5,
        [("1", "0")] * 5,
        [("111", "000")] * 3 + [("111", "111")] * 16 + [("000", "111")],
    ],
)
def test_weak_evidence_reaches_zero(cases: list[tuple[str, str]]) -> None:
    low, high = interval(*cases)
    assert low < 0 <= high


def test_a_total_collapse_is_not_reported_as_certain() -> None:
    low, high = interval(*[("111", "000")] * 3)
    assert low == -1
    assert -0.7 < high < -0.3


def test_identical_results_still_leave_room_for_a_small_change() -> None:
    low, high = interval(*[("111", "111")] * 20)
    assert -0.1 < low < 0 < high < 0.1
    assert interval(("111", "111"))[0] < -0.5


def test_unchanged_costs_need_no_room() -> None:
    found = paired_interval(pairs(("55", "55"), ("33", "33")), first, rate=False)
    assert (found.low, found.high) == (0, 0)


def test_mirrored_data_gives_a_mirrored_interval() -> None:
    down = interval(*[("111", "010")] * 9, *[("011", "111")] * 3)
    up = interval(*[("010", "111")] * 9, *[("111", "011")] * 3)
    assert down == pytest.approx((-up[1], -up[0]), abs=0.03)


def test_higher_confidence_is_wider_and_results_repeat() -> None:
    cases = [("111", "010"), ("101", "100"), ("111", "111"), ("110", "000")] * 3
    assert interval(*cases) == interval(*cases)
    assert interval(*cases, confidence=0.99)[1] > interval(*cases)[1]


def test_more_trials_than_can_be_listed_are_sampled() -> None:
    low, high = interval(("1" * 20, "1" * 4 + "0" * 16))
    assert -1 <= low < -0.8 < high < 0


def test_unequal_trial_counts() -> None:
    assert interval(*[("111", "00")] * 4)[1] < 0


def test_single_version() -> None:
    perfect = single_interval([np.ones((3, 1))] * 20, first, rate=True)
    assert 0.9 < perfect.low < 0.97 and perfect.high == 1
    few = single_interval([np.ones((3, 1))] * 2, first, rate=True)
    assert few.low < 0.7
    mixed = single_interval([np.ones((3, 1)), np.zeros((3, 1))] * 10, first, rate=True)
    assert mixed.low < 0.35 and mixed.high > 0.65
    seconds = single_interval([np.full((2, 1), 4.0)] * 3, first, rate=False)
    assert (seconds.low, seconds.high) == (4, 4)
