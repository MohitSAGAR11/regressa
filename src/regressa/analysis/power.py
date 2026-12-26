"""How small a drop this set of cases and trials could have caught.

"No drop found" means little if only a huge drop would have been found. This
plays the comparison many times with a planted drop, applies the same rule as
the gate, and looks for the smallest drop that fails at least 80% of the time.

The planted drop breaks some cases completely and leaves the others alone. For
the same average fall this is the hardest pattern to tell from chance, and a
common one: a prompt change loses certain questions. A drop spread evenly over
all cases is caught earlier, so the answer errs on the careful side.

The old pass rates are estimated from a few trials, so 3 of 3 does not mean a
case always passes. Each rate is pulled towards the average of all cases, by the
weight of one extra trial.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from statistics import NormalDist
from typing import NamedTuple

import numpy as np
from numpy.typing import NDArray

from regressa.analysis import NEVER
from regressa.analysis.bootstrap import CONFIDENCE, FloatArray

Counts = NDArray[np.int64]

TARGET = 0.8
_REPEATS = 400
_RESAMPLES = 1000
"""Fewer than the gate uses: errors average out over the repeats."""
MANY_TRIALS = 600
"""Above this, shuffled differences are close to a normal curve, which is far quicker to work out."""
_HALVINGS = 7
"""Narrows the answer to under one point."""
_TOLERANCE = 1e-9
_SEED = 20_260_104


class CaseDesign(NamedTuple):
    base_passed: int
    base_runs: int
    candidate_runs: int


def smallest_detectable_drop(cases: Sequence[CaseDesign], allowed_drop: float) -> float:
    """As a fraction. `allowed_drop` is one too. `NEVER` when no drop would be caught."""
    passed, base_runs, candidate_runs = (np.array(column) for column in zip(*cases, strict=True))
    overall = (passed.sum() + 1) / (base_runs.sum() + 2)
    rates = (passed + overall) / (base_runs + 1)
    rng = np.random.default_rng(_SEED)
    shape = (_REPEATS, len(cases))
    base = rng.binomial(base_runs, rates, shape)
    unharmed = rng.binomial(candidate_runs, rates, shape)
    luck = rng.random(shape)

    def caught(broken_share: float) -> bool:
        candidate = np.where(luck < broken_share, 0, unharmed)
        ends = upper_ends(base, candidate, base_runs, candidate_runs)
        return bool(np.mean(ends < -allowed_drop - _TOLERANCE) >= TARGET)

    if not caught(1.0):
        return NEVER
    low, high = 0.0, 1.0
    for _ in range(_HALVINGS):
        middle = (low + high) / 2
        low, high = (low, middle) if caught(middle) else (middle, high)
    return round(high * float(rates.mean()), 4)


def upper_ends(base: Counts, candidate: Counts, base_runs: Counts, candidate_runs: Counts) -> FloatArray:
    """The upper end of the gate's interval for many made-up runs at once.

    `base` and `candidate` hold passes, a row per made-up run and a column per
    case. Same method as `bootstrap.paired_interval`, limited to pass rates so
    that all rows can share one matrix product.
    """
    tail = (1 - CONFIDENCE) / 2
    count = base.shape[1]
    differences = candidate / candidate_runs - base / base_runs
    draws = np.random.default_rng(_SEED + 1).multinomial(count, np.full(count, 1 / count), _RESAMPLES)
    from_cases = np.quantile(draws @ differences.T / count, 1 - tail, axis=0)
    if (base_runs + candidate_runs).sum() > MANY_TRIALS:
        luck_low = NormalDist().inv_cdf(tail) * _shuffled_spread(base + candidate, base_runs, candidate_runs)
    else:
        shuffled = _shuffled(base + candidate, base_runs, candidate_runs)
        luck_low = np.quantile(shuffled, tail, axis=0, method="inverted_cdf")
    ends: FloatArray = np.maximum(from_cases, differences.mean(axis=1) - luck_low)
    return ends


def _shuffled(passed: Counts, base_runs: Counts, candidate_runs: Counts) -> FloatArray:
    """Differences after shuffling version labels: a row per shuffle, a column per made-up run.

    What a shuffle can give depends only on a case's total of passes, so each
    shuffle is worked out once per possible total and then looked up.
    """
    uniform = np.random.default_rng(_SEED + 2).random((_RESAMPLES, passed.shape[1]))
    total = np.zeros((_RESAMPLES, len(passed)))
    for before, now in sorted(set(zip(base_runs.tolist(), candidate_runs.tolist(), strict=True))):
        columns = (base_runs == before) & (candidate_runs == now)
        for passes in range(1, before + now):
            holds = passed[:, columns] == passes
            if holds.any():
                won = np.searchsorted(_chances(passes, before, now), uniform[:, columns])
                total += (won / now - (passes - won) / before) @ holds.T.astype(np.float64)
    differences: FloatArray = total / passed.shape[1]
    return differences


def _shuffled_spread(passed: Counts, base_runs: Counts, candidate_runs: Counts) -> FloatArray:
    """Standard deviation of what `_shuffled` would give, from the hypergeometric formula."""
    runs = base_runs + candidate_runs
    share = passed / runs
    variances = share * (1 - share) * runs**2 / (base_runs * candidate_runs * (runs - 1))
    spread: FloatArray = np.sqrt(variances.sum(axis=1)) / passed.shape[1]
    return spread


def _chances(passes: int, base_runs: int, candidate_runs: int) -> FloatArray:
    """Chance that at most 0, 1, 2... of a case's passes land on the candidate (hypergeometric)."""
    ways = [
        math.comb(passes, won) * math.comb(base_runs + candidate_runs - passes, candidate_runs - won)
        for won in range(candidate_runs + 1)
    ]
    chances: FloatArray = np.cumsum(
        [way / math.comb(base_runs + candidate_runs, candidate_runs) for way in ways]
    )
    chances[-1] = 1.0
    return chances
