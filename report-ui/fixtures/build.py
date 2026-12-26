"""Shared pieces for building sample runs."""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import JsonValue

from regressa.checks.base import as_text
from regressa.config.models import AppConfig, Case, CheckSpec, Config, JudgeConfig, RecordConfig
from regressa.records import CheckResult, Run, Side, Trial, TrialKey, VersionInfo
from regressa.trace.events import Event, ModelCallEvent, StepEvent, Usage, total_usage

OLD = VersionInfo(side="base", label="main", commit="8f41c2de90b7a6f3315bb0de77a1c94e02f6d8aa")
NEW = VersionInfo(
    side="candidate", label="working copy", commit="8f41c2de90b7a6f3315bb0de77a1c94e02f6d8aa", dirty=True
)
CREATED = "2026-12-20T09:31:44+00:00"


def contains(index: int, step: str, words: str, output: JsonValue) -> CheckResult:
    found = words.casefold() in as_text(output).casefold()
    return CheckResult(
        index=index,
        step=step,
        kind="contains",
        name=f'contains "{words}"',
        status="passed" if found else "failed",
        detail="" if found else f"does not contain {words!r}",
    )


def model_call(prompt: str, answer: str, ms: int, *, status: int = 200) -> ModelCallEvent:
    usage = Usage(requests=1, input_tokens=len(prompt) // 4, output_tokens=len(answer) // 4)
    priced = usage.model_copy(
        update={"usd": round(usage.input_tokens * 1.5e-7 + usage.output_tokens * 6e-7, 8)}
    )
    return ModelCallEvent(
        model="google/gemini-2.5-flash-lite",
        status=status,
        usage=priced,
        duration_ms=ms,
        request={"messages": [{"role": "user", "content": prompt}], "temperature": 0.2},
        response={"choices": [{"message": {"role": "assistant", "content": answer}}]},
    )


def finished(
    key: TrialKey, output: JsonValue, events: Sequence[Event], checks: Sequence[CheckResult], ms: int
) -> Trial:
    return Trial(
        key=key,
        status="ok",
        output=output,
        events=tuple(events),
        checks=tuple(checks),
        duration_ms=ms,
        usage=total_usage(events),
    )


def rate_limited(side: Side, case_id: str, trial: int, events: Sequence[Event] = ()) -> Trial:
    return Trial(
        key=TrialKey(side=side, case_id=case_id, trial=trial),
        status="errored",
        events=tuple(events),
        error="429 from openrouter.ai: rate limit exceeded, retry in 31 s",
        duration_ms=2210,
    )


def step(name: str, output: JsonValue) -> StepEvent:
    return StepEvent(step=name, output=output)


def make_run(
    run_id: str,
    cases: Sequence[Case],
    trials: Sequence[Trial],
    *,
    steps: tuple[str, ...] = (),
    versions: tuple[VersionInfo, ...] = (OLD, NEW),
    count: int = 3,
    allowed_drop: float = 0,
    command: str = "python -m app",
    recorded: bool = True,
) -> Run:
    config = Config(
        app=AppConfig(
            setup="uv sync --frozen", run=command, env=("OPENROUTER_API_KEY",), set={"TEMPERATURE": "0.2"}
        ),
        steps=steps,
        trials=count,
        allowed_drop=allowed_drop,
        record=RecordConfig(mode="auto") if recorded else None,
        judge=JudgeConfig(model="anthropic/claude-haiku-4.5") if recorded else None,
    )
    return Run(
        id=run_id,
        created_at=CREATED,
        config=config,
        cases=tuple(cases),
        versions=versions,
        trials=tuple(trials),
    )


def spec(kind: str, arg: JsonValue, at: str | None = None) -> CheckSpec:
    return CheckSpec(kind=kind, arg=arg, at=at)
