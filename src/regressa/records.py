"""What one run produced. Written by the runner, read by analysis and the report."""

from __future__ import annotations

from typing import Literal, Self

from pydantic import Field, JsonValue, model_validator

from regressa.config.models import Case, Config
from regressa.model import Frozen
from regressa.trace.events import Event, StepEvent, Usage

Side = Literal["base", "candidate"]
"""`base` is the old version, `candidate` the new one."""

TrialStatus = Literal["ok", "failed", "errored"]
"""ok: the app answered. failed: it crashed or ran out of time, which counts
against it. errored: a rate limit or outage, which does not count at all."""

CheckStatus = Literal["passed", "failed", "errored"]


class TrialKey(Frozen):
    side: Side
    case_id: str
    trial: int = Field(ge=0)


class Counts(Frozen):
    """From an `items` check. Precision and recall are pooled from these."""

    matched: int = Field(ge=0)
    extra: int = Field(ge=0)
    missed: int = Field(ge=0)


class CheckResult(Frozen):
    index: int
    """Position in the case's list of checks."""
    step: str
    kind: str
    name: str
    status: CheckStatus
    detail: str = ""
    counts: Counts | None = None


class Trial(Frozen):
    key: TrialKey
    status: TrialStatus
    output: JsonValue = None
    events: tuple[Event, ...] = ()
    checks: tuple[CheckResult, ...] = ()
    error: str | None = None
    duration_ms: int = 0
    usage: Usage = Usage()

    @property
    def usable(self) -> bool:
        """False when nothing can be concluded: an outage hit the app or a check."""
        return self.status != "errored" and all(c.status != "errored" for c in self.checks)

    @property
    def passed(self) -> bool:
        return self.usable and self.status == "ok" and all(c.status == "passed" for c in self.checks)

    def step_output(self, step: str, *, final: str) -> tuple[bool, JsonValue]:
        """(reported, output) for a step. If it ran more than once, the last time counts."""
        for event in reversed(self.events):
            if isinstance(event, StepEvent) and event.step == step:
                return True, event.output
        if step == final and self.status == "ok":
            return True, self.output
        return False, None


class VersionInfo(Frozen):
    side: Side
    label: str
    """What the user typed, or `working copy`."""
    commit: str | None = None
    dirty: bool = False
    env: dict[str, str] = Field(default_factory=dict)
    """Settings that differ from the config, such as another model."""


class Run(Frozen):
    id: str
    created_at: str
    config: Config
    cases: tuple[Case, ...]
    versions: tuple[VersionInfo, ...] = Field(min_length=1, max_length=2)
    trials: tuple[Trial, ...] = ()

    @model_validator(mode="after")
    def _candidate_last(self) -> Self:
        if self.versions[-1].side != "candidate":
            raise ValueError("a run needs a candidate, listed last")
        return self

    @property
    def compares(self) -> bool:
        return len(self.versions) == 2

    def side(self, side: Side) -> tuple[Trial, ...]:
        return tuple(t for t in self.trials if t.key.side == side)
