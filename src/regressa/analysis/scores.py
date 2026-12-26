"""Turns trials into numbers: one row per usable trial, then one score per version.

Rows are averaged within a case before cases are combined, so a case that lost
a trial to an outage weighs as much as the others.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass

import numpy as np

from regressa.analysis.bootstrap import (
    CONFIDENCE,
    Combine,
    FloatArray,
    Pair,
    paired_interval,
    single_interval,
)
from regressa.analysis.models import Change
from regressa.records import Run, Side, Trial

Rows = Mapping[str, FloatArray]
"""Case id to a row per trial and a column per part of the score."""

Parts = Callable[[Trial], tuple[float, ...] | None]
"""What one trial adds. None when nothing is known about it."""

ExpectedItems = Mapping[str, Mapping[int, int]]
"""Case id, then position of the check, to how many items it expects."""

_COSTS: dict[str, Parts] = {
    "seconds": lambda trial: (trial.duration_ms / 1000,),
    "usd": lambda trial: (trial.usage.usd,),
    "input_tokens": lambda trial: (trial.usage.input_tokens,),
    "output_tokens": lambda trial: (trial.usage.output_tokens,),
    "requests": lambda trial: (trial.usage.requests,),
}


@dataclass(frozen=True)
class Measure:
    parts: Parts
    combine: Combine
    rate: bool
    """Between 0 and 1, as opposed to seconds or money."""


def measure_all(run: Run) -> dict[str, Change]:
    """Every score and cost of the run. Costs that are zero everywhere are left out."""
    usable = [trial for trial in run.trials if trial.usable]
    return {
        name: _measure(run, measure)
        for name, measure in _measures(run).items()
        if name not in _COSTS or any(any(measure.parts(trial) or ()) for trial in usable)
    }


def change(
    base: Rows | None,
    candidate: Rows,
    combine: Combine,
    *,
    rate: bool,
    confidence: float = CONFIDENCE,
) -> Change:
    """Compares cases that have rows on both sides.

    Both averages cover those same cases, so candidate - base is exactly the
    difference. Without a case in common, each side shows its own average.
    """
    if base is None:
        if not candidate:
            return Change()
        rows = tuple(candidate.values())
        return Change(candidate=_score(rows, combine), interval=single_interval(rows, combine, rate=rate))
    shared = [case_id for case_id in base if case_id in candidate]
    if not shared:
        return Change(
            base=_score(base.values(), combine) if base else None,
            candidate=_score(candidate.values(), combine) if candidate else None,
        )
    before = _score((base[case_id] for case_id in shared), combine)
    after = _score((candidate[case_id] for case_id in shared), combine)
    pairs = [Pair(base[case_id], candidate[case_id]) for case_id in shared]
    return Change(
        base=before,
        candidate=after,
        difference=round(after - before, 12) + 0.0,
        interval=paired_interval(pairs, combine, rate=rate, confidence=confidence),
    )


def rows(run: Run, side: Side, parts: Parts) -> dict[str, FloatArray]:
    """Usable trials in the order of the run's cases, then by trial number.

    The order matters only because the random draws are fixed: the same results
    must give the same interval, whatever order they were stored in.
    """
    found: dict[str, list[tuple[float, ...]]] = {case.id: [] for case in run.cases}
    for trial in sorted(run.side(side), key=lambda trial: trial.key.trial):
        row = parts(trial) if trial.usable and trial.key.case_id in found else None
        if row is not None:
            found[trial.key.case_id].append(row)
    return {case_id: np.array(values, dtype=np.float64) for case_id, values in found.items() if values}


def pass_parts(trial: Trial) -> tuple[float, ...]:
    return (float(trial.passed),)


def average(means: FloatArray) -> FloatArray:
    """The score for a measure with a single part."""
    first: FloatArray = means[..., 0]
    return first


def _measure(run: Run, measure: Measure) -> Change:
    base = rows(run, "base", measure.parts) if run.compares else None
    return change(base, rows(run, "candidate", measure.parts), measure.combine, rate=measure.rate)


def _measures(run: Run) -> dict[str, Measure]:
    counted: dict[str, Combine] = {"precision": _precision, "recall": _recall, "f1": _f1}
    expected = _expected_items(run)
    items = {name: Measure(_item_parts(expected), combine, rate=True) for name, combine in counted.items()}
    return {
        "pass_rate": Measure(pass_parts, average, rate=True),
        **(items if expected else {}),
        **{name: Measure(parts, average, rate=False) for name, parts in _COSTS.items()},
    }


def _score(cases: Iterable[FloatArray], combine: Combine) -> float:
    means = np.stack([case.mean(axis=0) for case in cases])
    return round(float(combine(means.mean(axis=0))), 12) + 0.0


def _expected_items(run: Run) -> ExpectedItems:
    """How many items each `items` check on the final answer looks for.

    Learned from any trial of the case on either side, since both versions are
    marked by the same checks.
    """
    expected: dict[str, dict[int, int]] = {}
    for trial in run.trials:
        for check in trial.checks:
            if check.kind == "items" and check.step == run.config.final_step and check.counts:
                known = expected.setdefault(trial.key.case_id, {})
                total = check.counts.matched + check.counts.missed
                known[check.index] = max(total, known.get(check.index, 0))
    return expected


def _item_parts(expected: ExpectedItems) -> Parts:
    """(matched, extra, missed) of one trial, over all its `items` checks.

    A crashed app delivered no answer, so it found nothing: every expected item
    is missed, even if it reported a partial answer first. The same goes for an
    answer too malformed to count. Precision is untouched, as nothing wrong was
    reported. If no trial of a case ever gave counts, the number of expected
    items is unknown and the case is left out of these scores; the pass rate
    still shows it. A crash on a case with nothing to find also costs nothing
    here and shows only in the pass rate.
    """

    def parts(trial: Trial) -> tuple[float, ...] | None:
        checks = expected.get(trial.key.case_id)
        if checks is None:
            return None
        if trial.status == "failed":
            return (0, 0, sum(checks.values()))
        found = {check.index: check.counts for check in trial.checks if check.counts}
        counts = [found[index] for index in checks if index in found]
        unknown = sum(total for index, total in checks.items() if index not in found)
        return (
            sum(count.matched for count in counts),
            sum(count.extra for count in counts),
            sum(count.missed for count in counts) + unknown,
        )

    return parts


def _ratio(top: FloatArray, bottom: FloatArray, otherwise: FloatArray) -> FloatArray:
    empty = bottom <= 0
    ratio: FloatArray = np.where(empty, otherwise, top / np.where(empty, 1, bottom))
    return ratio


def _precision(means: FloatArray) -> FloatArray:
    """Reporting nothing scores 0 when there was something to find, and 1 when there was not."""
    matched, extra, missed = np.moveaxis(means, -1, 0)
    return _ratio(matched, matched + extra, (missed <= 0).astype(np.float64))


def _recall(means: FloatArray) -> FloatArray:
    matched, _, missed = np.moveaxis(means, -1, 0)
    return _ratio(matched, matched + missed, np.ones_like(matched))


def _f1(means: FloatArray) -> FloatArray:
    matched, extra, missed = np.moveaxis(means, -1, 0)
    return _ratio(2 * matched, 2 * matched + extra + missed, np.ones_like(matched))
