"""Finds the step where quality dropped. It can say where, never why.

Each trial is reduced to one fact: the first step it failed at, if any. A step
is then judged only on trials that got through every earlier step, so when
`retrieve` loses the passage, `answer` is not blamed for answering without it.

Several steps are tested, so one could fall by luck. Each step's interval is
therefore held to a stricter level, 5% divided by the number of steps
(Bonferroni). Together they are 95% intervals: if no step changed, the chance
of naming any step stays at 2.5% or less, and an unchanged early step is not
named before the one that really broke. The price is that small drops
in an app with many steps may be reported without a step.

Known limit: counting only trials that passed the earlier steps is a selection.
If a change makes an earlier step pass with worse output that its checks do not
notice, the loss shows at a later step.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from regressa.analysis.bootstrap import CONFIDENCE, FloatArray
from regressa.analysis.models import Blame, Change, Example, StepChange
from regressa.analysis.scores import Rows, average, change
from regressa.records import CheckResult, Run, Trial, TrialKey

BIG_MOVE = 0.5
"""A case is lost or gained when its pass rate moves by at least this much."""

MAX_NAMED_STEPS = 3


@dataclass(frozen=True)
class _StepRows:
    step: str
    base: Rows
    candidate: Rows


def step_changes(run: Run) -> tuple[StepChange, ...]:
    """One entry per step that has checks, in the order the app runs them."""
    steps = _step_rows(run)
    confidence = 1 - (1 - CONFIDENCE) / max(len(steps), 1)
    return tuple(_step_change(rows, run.compares, confidence) for rows in steps)


def find_blame(run: Run, steps: Sequence[StepChange], score: Change) -> Blame | None:
    """The first step that broke, or a sentence saying that none clearly did."""
    if not run.compares:
        return None
    rows = {found.step: found for found in _step_rows(run)}
    broken = next((step for step in steps if step.broke), None)
    if broken is not None:
        name, numbers = _quote(broken.step), _passes(rows[broken.step])
        sentence = f"{name} passed {numbers}{_condition(broken.step, steps)}."
        if len(steps) == 1:
            sentence = f"Only {name} is checked, so that is where the drop shows: it passed {numbers}."
        return Blame(step=broken.step, reason=sentence, example=_example(run, rows[broken.step]))
    if all(step.change.difference is None for step in steps):
        return Blame(reason="No step has usable runs of both versions to compare.")
    if score.interval is None or score.interval.high >= 0:
        return Blame(reason="No step clearly got worse.")
    worst = min(steps, key=lambda step: step.change.difference or 0)
    if not (worst.change.difference or 0) < 0:
        return Blame(reason="The score fell clearly, but no step's checks pass less often than before.")
    return Blame(
        reason=f"The score fell clearly, but no single step did. The largest fall was at "
        f"{_quote(worst.step)}: {_passes(rows[worst.step])}{_condition(worst.step, steps)}."
    )


def _step_change(rows: _StepRows, compares: bool, confidence: float) -> StepChange:
    found = change(rows.base if compares else None, rows.candidate, average, rate=True, confidence=confidence)
    counted = _comparable(rows)
    losses = _losses(rows)
    return StepChange(
        step=rows.step,
        change=found,
        base_runs=sum(len(row) for row in counted.base.values()),
        candidate_runs=sum(len(row) for row in counted.candidate.values()),
        lost_cases=tuple(case_id for case_id, loss in losses.items() if loss >= BIG_MOVE - 1e-9),
        broke=compares and found.interval is not None and found.interval.high < 0,
    )


def _step_rows(run: Run) -> tuple[_StepRows, ...]:
    """Pass or fail per counted trial, by case, for each step that has something to count."""
    names = run.config.step_names
    last = len(names) - 1
    trials = sorted((trial for trial in run.trials if trial.usable), key=lambda trial: trial.key.trial)
    failures = [(trial.key, _failed_at(trial, names)) for trial in trials]
    failed_last = {key.case_id for key, failed_at in failures if failed_at == last}
    found = []
    for position, name in enumerate(names):
        cases = [
            case.id
            for case in run.cases
            if any((check.at or names[last]) == name for check in case.checks)
            or (position == last and case.id in failed_last)
        ]
        if cases:
            base, candidate = (_counted(failures, side, position, cases) for side in ("base", "candidate"))
            found.append(_StepRows(name, base, candidate))
    return tuple(found)


def _counted(
    failures: Sequence[tuple[TrialKey, int]], side: str, position: int, cases: Sequence[str]
) -> dict[str, FloatArray]:
    """1 for a pass and 0 for a fail at this step, for trials of one side that got that far."""
    by_case: dict[str, list[list[float]]] = {case_id: [] for case_id in cases}
    for key, failed_at in failures:
        if key.side == side and key.case_id in by_case and failed_at >= position:
            by_case[key.case_id].append([float(failed_at != position)])
    return {case_id: np.array(rows, dtype=np.float64) for case_id, rows in by_case.items() if rows}


def _failed_at(trial: Trial, names: Sequence[str]) -> int:
    """Position of the first step the trial failed at, or `len(names)` if it passed.

    A crash counts where its first check failed, because steps the app never
    reached have no output to pass on. If it died with every check passed, the
    final answer is what is missing.
    """
    positions = [_position(check, names) for check in trial.checks if check.status == "failed"]
    if positions:
        return min(positions)
    return len(names) - 1 if trial.status == "failed" else len(names)


def _position(check: CheckResult, names: Sequence[str]) -> int:
    return names.index(check.step) if check.step in names else len(names) - 1


def _comparable(rows: _StepRows) -> _StepRows:
    """Only cases seen on both sides, which is what the rates are averaged over."""
    shared = [case_id for case_id in rows.base if case_id in rows.candidate]
    if not shared:
        return rows
    return _StepRows(rows.step, {i: rows.base[i] for i in shared}, {i: rows.candidate[i] for i in shared})


def _losses(rows: _StepRows) -> Mapping[str, float]:
    """How far each case's pass rate fell at this step."""
    return {
        case_id: float(before.mean() - rows.candidate[case_id].mean())
        for case_id, before in rows.base.items()
        if case_id in rows.candidate
    }


def _passes(rows: _StepRows) -> str:
    counted = _comparable(rows)
    before, now = (
        (int(sum(row.sum() for row in side.values())), sum(len(row) for row in side.values()))
        for side in (counted.base, counted.candidate)
    )
    return f"{before[0]} of {before[1]} runs before and {now[0]} of {now[1]} now"


def _condition(name: str, steps: Sequence[StepChange]) -> str:
    """Which runs were counted: those that got through the checked steps before this one."""
    checked = [step.step for step in steps]
    earlier = checked[: checked.index(name)]
    if not earlier:
        return ""
    if len(earlier) > MAX_NAMED_STEPS:
        return f", counting only runs where the {len(earlier)} earlier steps passed"
    names = [_quote(step) for step in earlier]
    listed = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
    return f", counting only runs where {listed} passed"


def _quote(name: str) -> str:
    """Step names are free text, so they must not end the quotes themselves."""
    return f"`{' '.join(name.replace('`', chr(39)).split())}`"


def _example(run: Run, rows: _StepRows) -> Example | None:
    """A passing old trial and a failing new one, from the case that lost the most.

    None when no failing trial has a failing check to show, such as a crash
    after every check had passed.
    """
    names = run.config.step_names
    position = names.index(rows.step)
    losses = _losses(rows)
    trials = sorted((t for t in run.trials if t.usable), key=lambda trial: trial.key.trial)
    for case_id in sorted(losses, key=lambda case_id: -losses[case_id]):
        mine = [trial for trial in trials if trial.key.case_id == case_id]
        good = [t for t in mine if t.key.side == "base" and _failed_at(t, names) > position]
        bad = [t for t in mine if t.key.side == "candidate" and _failed_at(t, names) == position]
        shown = [(t, check) for t in bad for check in t.checks if _shows(check, position, names)]
        if losses[case_id] > 0 and good and shown:
            before = next((trial for trial in good if trial.passed), good[0])
            now, check = shown[0]
            return Example(
                case_id=case_id, base_trial=before.key.trial, candidate_trial=now.key.trial, check=check
            )
    return None


def _shows(check: CheckResult, position: int, names: Sequence[str]) -> bool:
    return check.status == "failed" and _position(check, names) == position
