"""Plays thousands of made-up comparisons where the truth is known.

The suite runs a short version. The full table takes a few minutes:

    uv run python tests/unit/test_analysis_simulation.py
"""

from __future__ import annotations

import os
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from typing import NamedTuple

import numpy as np
import pytest
from analysis_builders import items_run, make_run

from regressa.analysis.blame import find_blame, step_changes
from regressa.analysis.models import Change
from regressa.analysis.power import CaseDesign, smallest_detectable_drop, upper_ends
from regressa.analysis.scores import average, change, measure_all
from regressa.gate.decision import fell_too_far

Rng = np.random.Generator
RAG = ("retrieve", "rerank", "answer")
MIXED = "mixed"
"""Every case has its own pass rate, and most always or never pass, as with real apps."""


class Shape(NamedTuple):
    cases: int
    trials: int
    rate: float | str
    drop: float = 0
    """Average fall over all cases, as a fraction."""
    pattern: str = "even"
    """even: every case gets worse by the same share. some: a few cases break completely."""


def case_rates(shape: Shape, rng: Rng) -> tuple[np.ndarray, np.ndarray]:
    rates = (
        rng.beta(0.5, 0.25, shape.cases) if shape.rate == MIXED else np.full(shape.cases, float(shape.rate))
    )
    share = shape.drop / (2 / 3 if shape.rate == MIXED else float(shape.rate))
    kept = rng.random(shape.cases) >= share if shape.pattern == "some" else 1 - share
    return rates, rates * kept


def score_change(shape: Shape, rng: Rng) -> Change:
    before, now = case_rates(shape, rng)
    base, candidate = (
        {str(case): (rng.random((shape.trials, 1)) < rate).astype(float) for case, rate in enumerate(rates)}
        for rates in (before, now)
    )
    return change(base, candidate, average, rate=True)


def play_score(shape: Shape, rng: Rng) -> str:
    return "FAIL" if fell_too_far(score_change(shape, rng), 0) else "ok"


def play_coverage(shape: Shape, rng: Rng) -> str:
    interval = score_change(shape, rng).interval
    assert interval is not None
    return "covered" if interval.low - 1e-9 <= -shape.drop <= interval.high + 1e-9 else "missed"


def play_churn(shape: Shape, rng: Rng) -> str:
    """As many cases start to always pass as start to always fail: a change, but no drop on average."""
    before = (rng.random(shape.cases) < float(shape.rate)).astype(float)
    redrawn = (rng.random(shape.cases) < float(shape.rate)).astype(float)
    now = np.where(rng.random(shape.cases) < shape.drop, redrawn, before)
    base, candidate = (
        {str(case): np.full((shape.trials, 1), rate) for case, rate in enumerate(rates)}
        for rates in (before, now)
    )
    return "FAIL" if fell_too_far(change(base, candidate, average, rate=True), 0) else "ok"


def play_f1(shape: Shape, rng: Rng) -> str:
    """Three items to find per case, each found with the given chance, plus one possible wrong one."""

    def side(rate: float) -> dict[str, list[tuple[int, int, int]]]:
        found = rng.binomial(3, rate, (shape.cases, shape.trials))
        extra = rng.binomial(1, 0.3, (shape.cases, shape.trials))
        return {
            f"c{case}": [(int(m), int(e), 3 - int(m)) for m, e in zip(found[case], extra[case], strict=True)]
            for case in range(shape.cases)
        }

    run = items_run(side(float(shape.rate)), side(float(shape.rate) - shape.drop))
    return "FAIL" if fell_too_far(measure_all(run)["f1"], 0) else "ok"


def play_blame(broken: int | None, shape: Shape, rng: Rng) -> str:
    """Three steps, one of them planted to get worse. Says which one is named, relative to it."""

    def side(rates: Sequence[float]) -> dict[str, list[str]]:
        passes = rng.random((shape.cases, shape.trials, len(RAG))) < np.array(rates)
        return {
            f"c{case}": ["ok" if row.all() else f"fail:{RAG[int(row.argmin())]}" for row in passes[case]]
            for case in range(shape.cases)
        }

    before = [float(shape.rate)] * len(RAG)
    now = [rate - shape.drop * (step == broken) for step, rate in enumerate(before)]
    run = make_run(side(before), side(now), steps=RAG)
    blame = find_blame(run, step_changes(run), Change())
    assert blame is not None
    if blame.step is None:
        return "none"
    named = RAG.index(blame.step)
    if broken is None:
        return "wrong"
    return "right" if named == broken else "later" if named > broken else "earlier"


Play = Callable[[Shape, Rng], str]


def share(play: Play, shape: Shape, repeats: int, seed: int = 0) -> Counter[str]:
    rng = np.random.default_rng([seed, shape.cases, shape.trials])
    return Counter(play(shape, rng) for _ in range(repeats))


@pytest.mark.parametrize("rate", [0.5, 0.8, 0.95, MIXED])
@pytest.mark.parametrize("cases", [8, 20, 50])
def test_identical_versions_rarely_fail(cases: int, rate: float | str) -> None:
    """Uses the quick form of the rule, which another test holds equal to the real one."""
    rng = np.random.default_rng(cases)
    shape = Shape(cases, 3, rate)
    rates = np.stack([case_rates(shape, rng)[0] for _ in range(1000)])
    runs = np.full(cases, 3)
    ends = upper_ends(rng.binomial(3, rates), rng.binomial(3, rates), runs, runs)
    assert np.mean(ends < -1e-9) < 0.05


def test_the_real_rule_rarely_fails_identical_versions() -> None:
    fails = sum(share(play_score, Shape(20, 3, rate), 100)["FAIL"] for rate in (0.5, 0.8, 0.95, MIXED))
    assert fails / 400 < 0.05


@pytest.mark.parametrize("rate", [0.5, 0.8, 0.95])
def test_a_large_drop_fails(rate: float) -> None:
    assert share(play_score, Shape(30, 3, rate, drop=0.3), 100)["FAIL"] > 0.9 * 100


@pytest.mark.parametrize("broken", [0, 1, 2])
def test_the_planted_step_is_named(broken: int) -> None:
    found = share(partial(play_blame, broken), Shape(30, 3, 0.95, drop=0.3), 50)
    assert found["right"] > 0.9 * 50
    assert found["later"] <= 0.05 * 50


def full_table() -> list[tuple[str, Play, Shape]]:
    rates = (0.5, 0.8, 0.95, MIXED)
    rows: list[tuple[str, Play, Shape]] = [
        *(("same", play_score, Shape(n, 3, rate)) for n in (3, 5, 8, 20, 50) for rate in rates),
        *(("same", play_score, Shape(20, trials, 0.8)) for trials in (1, 2, 5, 10)),
        *(("churn", play_churn, Shape(n, 3, 0.8, moved)) for n in (8, 20, 50) for moved in (0.3, 1.0)),
        *(("same, F1", play_f1, Shape(n, 3, 0.8)) for n in (8, 20)),
        ("drop, F1", play_f1, Shape(30, 3, 0.8, 0.3)),
    ]
    for pattern in ("even", "some"):
        rows += [("drop", play_score, Shape(30, 3, rate, 0.3, pattern)) for rate in rates]
        rows += [("coverage", play_coverage, Shape(n, 3, 0.8, 0.3, pattern)) for n in (5, 8, 20, 50)]
    for cases, passed in ((12, 3), (20, 3), (30, 2), (50, 3)):
        found = smallest_detectable_drop([CaseDesign(passed, 3, 3)] * cases, 0)
        rate = 0.995 if passed == 3 else 2 / 3
        rows += [("at limit", play_score, Shape(cases, 3, rate, found, how)) for how in ("some", "even")]
    rows += [("steps same", partial(play_blame, None), Shape(n, 3, 0.9)) for n in (8, 20, 30)]
    for cases, rate in ((30, 0.95), (30, 0.8), (20, 0.9), (12, 0.9)):
        rows += [
            (f"broke {RAG[step]}", partial(play_blame, step), Shape(cases, 3, rate, 0.3)) for step in range(3)
        ]
    return rows


def main(repeats: int = 2000, parts: int = 20) -> None:
    rows = full_table()
    workers = max(1, (os.cpu_count() or 2) - 6)
    with ProcessPoolExecutor(workers) as pool:
        jobs = [
            [pool.submit(share, play, shape, repeats // parts, part) for part in range(parts)]
            for _, play, shape in rows
        ]
        for (name, _, shape), futures in zip(rows, jobs, strict=True):
            total = sum((future.result() for future in futures), Counter[str]())
            shares = "  ".join(f"{key} {100 * n / total.total():.1f}%" for key, n in sorted(total.items()))
            label = f"{shape.cases:>3} cases x {shape.trials:<2} rate {shape.rate!s:<6.6}"
            sys.stdout.write(f"{name:15} {label} drop {shape.drop:<6.3f} {shape.pattern:5} {shares}\n")


if __name__ == "__main__":
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    main()
