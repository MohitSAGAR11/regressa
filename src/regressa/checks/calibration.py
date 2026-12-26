"""Compares the judge with a person, for `regressa label` and `regressa calibrate`."""

from __future__ import annotations

import math
import random
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from typing import NamedTuple

from regressa.analysis.models import Interval
from regressa.checks.base import as_text
from regressa.checks.evaluate import find_path
from regressa.checks.judge import JudgeArg
from regressa.config.models import Case
from regressa.model import Frozen
from regressa.records import CheckResult, Run, Trial, TrialKey
from regressa.store.repository import Label

Z_95 = 1.959964

Labels = Mapping[str, Iterable[Label]]
"""By run id, as `Store.labels` returns them."""


class Sample(Frozen):
    """What the judge saw. It leaves out the verdict, so that it cannot sway the person labelling."""

    run_id: str
    key: TrialKey
    check_index: int
    question: str
    context: str
    """The case's input if the judge saw it, else empty."""
    output: str

    def label(self, *, passed: bool) -> Label:
        return Label(key=self.key, check_index=self.check_index, passed=passed)


class Agreement(Frozen):
    """Of a sample with as many yes as no verdicts, which is harder than the usual mix."""

    labelled: int
    agreed: int
    too_strict: int
    """The judge said no, the person yes."""
    too_lenient: int
    """The judge said yes, the person no."""
    without_verdict: int = 0
    """Labels not used, because their check errored or is gone since the run was scored again."""
    rate: float | None = None
    interval: Interval | None = None
    """95%, by Wilson's method."""
    kappa: float | None = None
    """Cohen's: 0 is no better than chance, 1 is full agreement. None if all verdicts are alike."""


class _Judged(NamedTuple):
    sample: Sample
    verdict: bool

    @property
    def place(self) -> tuple[str, TrialKey, int]:
        return self.sample.run_id, self.sample.key, self.sample.check_index

    @property
    def content(self) -> tuple[str, str, str, str]:
        sample = self.sample
        return sample.key.case_id, sample.question, sample.context, sample.output


def pick(runs: Iterable[Run], labels: Labels, count: int, *, seed: int = 0) -> tuple[Sample, ...]:
    """Up to `count` outputs to label: as many yes as no verdicts, from as many cases as possible.

    Labels given earlier count towards that balance, and nothing is asked twice.
    """
    rng = random.Random(seed)
    judged = [item for run in runs for item in _judged(run)]
    places = {(run_id, label.key, label.check_index) for run_id, given in labels.items() for label in given}
    labelled = [item for item in judged if item.place in places]
    asked = {item.content for item in labelled}
    # Shuffled first, so that ties below are broken at random. A dict keeps one of each content.
    different = {item.content: item for item in rng.sample(judged, len(judged))}
    pool = [item for content, item in different.items() if content not in asked]
    verdicts = Counter(item.verdict for item in labelled)
    cases = Counter(item.sample.key.case_id for item in labelled)
    chosen: list[Sample] = []
    while pool and len(chosen) < count:
        best = min(pool, key=lambda item: (verdicts[item.verdict], cases[item.sample.key.case_id]))
        pool.remove(best)
        verdicts[best.verdict] += 1
        cases[best.sample.key.case_id] += 1
        chosen.append(best.sample)
    # Shuffled again, because yes and no verdicts now alternate.
    return tuple(rng.sample(chosen, len(chosen)))


def agreement(runs: Iterable[Run], labels: Labels) -> Agreement:
    verdicts = {item.place: item.verdict for run in runs for item in _judged(run)}
    given = [((run_id, x.key, x.check_index), x.passed) for run_id, many in labels.items() for x in many]
    pairs = Counter((human, verdicts[place]) for place, human in given if place in verdicts)
    total = pairs.total()
    agreed = pairs[True, True] + pairs[False, False]
    return Agreement(
        labelled=total,
        agreed=agreed,
        too_strict=pairs[True, False],
        too_lenient=pairs[False, True],
        without_verdict=len(given) - total,
        rate=agreed / total if total else None,
        interval=_wilson(agreed, total) if total else None,
        kappa=_kappa(pairs) if total else None,
    )


def _wilson(hits: int, total: int) -> Interval:
    """Unlike the usual formula, still a real interval when all or none agree."""
    rate, z2 = hits / total, Z_95**2
    centre = rate + z2 / (2 * total)
    spread = Z_95 * math.sqrt(rate * (1 - rate) / total + z2 / (4 * total**2))
    scale = 1 + z2 / total
    return Interval(low=max(0.0, (centre - spread) / scale), high=min(1.0, (centre + spread) / scale))


def _kappa(pairs: Counter[tuple[bool, bool]]) -> float | None:
    total = pairs.total()
    human_yes = pairs[True, True] + pairs[True, False]
    judge_yes = pairs[True, True] + pairs[False, True]
    by_chance = human_yes * judge_yes + (total - human_yes) * (total - judge_yes)
    if by_chance == total**2:
        return None
    agreed = (pairs[True, True] + pairs[False, False]) * total
    return (agreed - by_chance) / (total**2 - by_chance)


def _judged(run: Run) -> Iterator[_Judged]:
    cases = {case.id: case for case in run.cases}
    for trial in run.trials:
        for check in trial.checks:
            if check.kind != "judge" or check.status == "errored":
                continue
            sample = _sample(run, cases[trial.key.case_id], trial, check)
            if sample is not None:
                yield _Judged(sample, check.status == "passed")


def _sample(run: Run, case: Case, trial: Trial, check: CheckResult) -> Sample | None:
    """None when the check failed without asking the judge, because there was no output to show it."""
    spec = case.checks[check.index]
    arg = JudgeArg.model_validate(spec.arg)
    reported, output = trial.step_output(check.step, final=run.config.final_step)
    if not reported:
        return None
    try:
        output = find_path(output, spec.path) if spec.path else output
    except LookupError:
        return None
    return Sample(
        run_id=run.id,
        key=trial.key,
        check_index=check.index,
        question=arg.question,
        context=as_text(case.input) if arg.context else "",
        output=as_text(output),
    )
