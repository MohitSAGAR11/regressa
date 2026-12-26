"""The answer to "did it get worse, and where?". Rates are fractions from 0 to 1."""

from __future__ import annotations

from typing import Literal

from regressa.config.models import ScoreName
from regressa.model import Frozen
from regressa.records import CheckResult, Run

VerdictName = Literal["PASS", "WARN", "FAIL", "INVALID"]
CaseOutcome = Literal["lost", "gained", "same", "unknown"]


class Interval(Frozen):
    """95% interval. Those of the steps are 95% together, so each is a little wider."""

    low: float
    high: float


class Change(Frozen):
    """`base` and everything that needs it are None when only one version ran."""

    base: float | None = None
    candidate: float | None = None
    difference: float | None = None
    """candidate - base, averaged over cases that both versions could be scored on."""
    interval: Interval | None = None
    """For the difference; for the candidate's own value when only one version ran."""


class CaseChange(Frozen):
    case_id: str
    must_pass: bool
    base_passed: int
    base_total: int
    candidate_passed: int
    candidate_total: int
    outcome: CaseOutcome
    """lost/gained: the pass rate moved by at least half. unknown: no usable trials on a side."""


class StepChange(Frozen):
    """Only runs where every earlier step passed are counted."""

    step: str
    change: Change
    base_runs: int
    candidate_runs: int
    lost_cases: tuple[str, ...] = ()
    broke: bool = False
    """The whole interval is below zero."""


class Example(Frozen):
    """A passing old run beside a failing new one of the same case."""

    case_id: str
    base_trial: int
    candidate_trial: int
    check: CheckResult
    """The failing check in the new run."""


class Blame(Frozen):
    step: str | None = None
    """First step that broke. None when none clearly did."""
    reason: str
    """One sentence with the numbers behind it."""
    example: Example | None = None


class Verdict(Frozen):
    result: VerdictName
    reasons: tuple[str, ...]
    exit_code: int


class Analysis(Frozen):
    score_name: ScoreName
    score: Change
    smallest_detectable_drop: float | None = None
    """Fraction. With this many cases and trials, a smaller drop would usually go unnoticed.

    1 means that even a total collapse would. None when it is not known.
    """
    cases: tuple[CaseChange, ...]
    steps: tuple[StepChange, ...]
    blame: Blame | None = None
    metrics: dict[str, Change]
    """Everything measured but not used to decide: precision, recall, f1, seconds, usd, input_tokens..."""
    errored: dict[str, float]
    """Share of the planned trials per side that could not be used, or never ran."""
    verdict: Verdict


class ReportData(Frozen):
    """Everything the HTML report shows, embedded in it as JSON."""

    generated_at: str
    regressa_version: str
    run: Run
    analysis: Analysis
