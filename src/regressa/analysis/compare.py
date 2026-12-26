"""Puts the analysis of one run together."""

from __future__ import annotations

from collections.abc import Sequence

from regressa.analysis.blame import BIG_MOVE, find_blame, step_changes
from regressa.analysis.models import Analysis, CaseChange, CaseOutcome, Change
from regressa.analysis.power import CaseDesign, smallest_detectable_drop
from regressa.analysis.scores import measure_all
from regressa.gate.decision import decide
from regressa.records import Run, Side, Trial


def analyse(run: Run) -> Analysis:
    """Everything the report and the gate need. The same run always gives the same answer."""
    changes = measure_all(run)
    score = changes.get(run.config.score, Change())
    cases = _case_changes(run)
    steps = step_changes(run)
    errored: dict[str, float] = {
        version.side: _unusable_share(run.side(version.side)) for version in run.versions
    }
    return Analysis(
        score_name=run.config.score,
        score=score,
        smallest_detectable_drop=_detectable(run, cases),
        cases=cases,
        steps=steps,
        blame=find_blame(run, steps, score),
        metrics={name: change for name, change in changes.items() if name != run.config.score},
        errored=errored,
        verdict=decide(score=score, cases=cases, errored=errored, config=run.config, compares=run.compares),
    )


def _case_changes(run: Run) -> tuple[CaseChange, ...]:
    usable: dict[tuple[Side, str], list[bool]] = {}
    for trial in run.trials:
        if trial.usable:
            usable.setdefault((trial.key.side, trial.key.case_id), []).append(trial.passed)
    changes = []
    for case in run.cases:
        base = usable.get(("base", case.id), []) if run.compares else []
        candidate = usable.get(("candidate", case.id), [])
        changes.append(
            CaseChange(
                case_id=case.id,
                must_pass=case.must_pass,
                base_passed=sum(base),
                base_total=len(base),
                candidate_passed=sum(candidate),
                candidate_total=len(candidate),
                outcome=_outcome(base, candidate),
            )
        )
    return tuple(changes)


def _outcome(base: Sequence[bool], candidate: Sequence[bool]) -> CaseOutcome:
    if not base or not candidate:
        return "unknown"
    moved = sum(candidate) / len(candidate) - sum(base) / len(base)
    if abs(moved) < BIG_MOVE - 1e-9:
        return "same"
    return "gained" if moved > 0 else "lost"


def _unusable_share(trials: Sequence[Trial]) -> float:
    return sum(not trial.usable for trial in trials) / len(trials) if trials else 0.0


def _detectable(run: Run, cases: Sequence[CaseChange]) -> float | None:
    """Known only for a comparison decided by the pass rate, with a case seen on both sides."""
    designs = [
        CaseDesign(case.base_passed, case.base_total, case.candidate_total)
        for case in cases
        if case.outcome != "unknown"
    ]
    if run.config.score != "pass_rate" or not designs:
        return None
    return smallest_detectable_drop(designs, run.config.allowed_drop / 100)
