"""How sure we are of a difference between two versions.

If nothing changed, a drop can still appear for two reasons:

1. **Which cases are in the set.** Another set of cases might not show the drop.
   Answered by a percentile bootstrap that redraws whole cases, each bringing
   both versions. Trials of one case are never redrawn as if independent: ten
   trials of one question say far less than one trial of ten questions.
2. **How the trials happened to fall.** A flaky case can pass 3 of 3 and then
   1 of 3 with no change at all. Answered by a permutation test inside each
   case: if the versions are the same, the labels "old" and "new" on its trials
   are arbitrary, so shuffling them shows what luck alone produces.

The interval is the wider of the two at each end, so it lies below zero only
when neither kind of luck explains the drop.

What this guarantees: if the two versions behave the same, a drop is called at
most 2.5% of the time (half of 5%, one side), for any number of cases, trials
or mix of pass rates. That follows from the permutation test being exact, apart
from the small error of sampling 10,000 shuffles. It assumes trials of a case
do not influence each other, so an app must not carry state between them.

What it does not guarantee:
- 95% coverage of the true size of a change. In simulations it was 93 to 99%
  when every case got a little worse, but 89 to 96% when some cases broke
  completely, and 78% at worst: eight cases can miss a rare kind that broke.
- Anything about cases unlike those in the set.

Why not something simpler: on 5 to 8 cases the case bootstrap alone calls a
drop between identical versions up to 7% of the time, and three cases that all
collapse give it a zero-width interval. The permutation test alone calls a drop
up to 17% of the time when a change helps as many cases as it hurts. Redrawing
trials inside redrawn cases counts trial noise twice, which costs power: it
caught 40% of 30-point drops on eight cases where this catches 47%.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from itertools import combinations
from statistics import NormalDist

import numpy as np
from numpy.typing import NDArray

from regressa.analysis.models import Interval

FloatArray = NDArray[np.float64]
Combine = Callable[[FloatArray], FloatArray]
"""Turns averages over cases, one column per part, into a score: (..., parts) -> (...)."""

RESAMPLES = 10_000
CONFIDENCE = 0.95
_SEED = 20_260_101
"""Fixed, so the same stored run always gets the same verdict."""


@dataclass(frozen=True)
class Pair:
    """One case: a row per usable trial and a column per part of the score."""

    base: FloatArray
    candidate: FloatArray


def paired_interval(
    pairs: Sequence[Pair], combine: Combine, *, rate: bool, confidence: float = CONFIDENCE
) -> Interval:
    """Interval for candidate - base. `rate` marks scores between 0 and 1."""
    tail = (1 - confidence) / 2
    base = np.stack([pair.base.mean(axis=0) for pair in pairs])
    candidate = np.stack([pair.candidate.mean(axis=0) for pair in pairs])
    difference = float(combine(candidate.mean(axis=0)) - combine(base.mean(axis=0)))
    draws = _case_draws(len(pairs))
    redrawn = combine(draws @ candidate) - combine(draws @ base)
    shuffled = _shuffled_differences(pairs, combine)
    luck_low, luck_high = np.quantile(shuffled, (tail, 1 - tail), method="inverted_cdf")
    low = min(float(np.quantile(redrawn, tail)), difference - float(luck_high))
    high = max(float(np.quantile(redrawn, 1 - tail)), difference - float(luck_low))
    if not rate:
        return _interval(low, high)
    if math.isclose(low, high, abs_tol=1e-12):
        room = _unseen(min(sum(len(p.base) for p in pairs), sum(len(p.candidate) for p in pairs)), tail)
        low, high = low - room, high + room
    return _interval(max(low, -1.0), min(high, 1.0))


def single_interval(cases: Sequence[FloatArray], combine: Combine, *, rate: bool) -> Interval:
    """Interval for one version's own score.

    The case bootstrap, widened for rates by the Wilson interval that counts
    each trial once. Without it, two cases that always pass would give 100 to 100.
    """
    tail = (1 - CONFIDENCE) / 2
    means = np.stack([case.mean(axis=0) for case in cases])
    redrawn = combine(_case_draws(len(cases)) @ means)
    low, high = (float(end) for end in np.quantile(redrawn, (tail, 1 - tail)))
    if not rate:
        return _interval(low, high)
    wilson = _wilson(float(combine(means.mean(axis=0))), sum(len(case) for case in cases), tail)
    return _interval(min(low, wilson.low), max(high, wilson.high))


@lru_cache(maxsize=2)
def _case_draws(count: int) -> FloatArray:
    """Each row redraws `count` cases with replacement, as the weight every case gets."""
    drawn = np.random.default_rng(_SEED).multinomial(count, np.full(count, 1 / count), size=RESAMPLES)
    weights: FloatArray = drawn / count
    weights.setflags(write=False)
    return weights


def _shuffled_differences(pairs: Sequence[Pair], combine: Combine) -> FloatArray:
    """Differences seen after shuffling the version labels on each case's trials."""
    rng = np.random.default_rng(_SEED + 1)
    shape = (RESAMPLES, pairs[0].base.shape[1])
    base, candidate = np.zeros(shape), np.zeros(shape)
    for pair in pairs:
        runs = np.vstack((pair.base, pair.candidate))
        if (runs == runs[0]).all():
            base += runs[0]
            candidate += runs[0]
            continue
        splits = _splits(len(pair.base), len(pair.candidate))
        given = splits @ runs
        drawn = rng.integers(0, len(splits), RESAMPLES)
        candidate += (given / len(pair.candidate))[drawn]
        base += ((runs.sum(axis=0) - given) / len(pair.base))[drawn]
    return combine(candidate / len(pairs)) - combine(base / len(pairs))


@lru_cache(maxsize=64)
def _splits(base_runs: int, candidate_runs: int) -> FloatArray:
    """Ways to pick which trials are labelled candidate: all of them, or a sample when too many."""
    total = base_runs + candidate_runs
    if math.comb(total, candidate_runs) <= RESAMPLES:
        picked = np.array(list(combinations(range(total), candidate_runs)))
    else:
        order = np.random.default_rng(_SEED + 2).random((RESAMPLES, total)).argsort(axis=1)
        picked = order[:, :candidate_runs]
    splits = np.zeros((len(picked), total))
    np.put_along_axis(splits, picked, 1.0, axis=1)
    splits.setflags(write=False)
    return splits


def _unseen(trials: int, tail: float) -> float:
    """Highest rate that could still show up zero times in this many trials.

    The exact form of the "rule of three". Used when every trial agreed, where
    resampling sees no variation and would claim certainty.
    """
    return float(1 - tail ** (1 / trials))


def _wilson(value: float, trials: int, tail: float) -> Interval:
    z = NormalDist().inv_cdf(1 - tail)
    shrink = 1 + z**2 / trials
    centre = (value + z**2 / (2 * trials)) / shrink
    half = z * math.sqrt(value * (1 - value) / trials + z**2 / (4 * trials**2)) / shrink
    return Interval(low=max(centre - half, 0.0), high=min(centre + half, 1.0))


def _interval(low: float, high: float) -> Interval:
    """Rounded, so a sum of thirds that should be zero does not land just below it."""
    return Interval(low=round(low, 12) + 0.0, high=round(high, 12) + 0.0)
