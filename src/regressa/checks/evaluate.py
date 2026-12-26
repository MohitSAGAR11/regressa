"""Scores one trial against its case."""

from __future__ import annotations

import sys
from collections.abc import Iterable
from pathlib import Path

from pydantic import JsonValue

from regressa.checks import KINDS, CheckContext, Judge, Outcome, as_text, errored, failed, parse_arg
from regressa.config.models import Case, CheckSpec, Config
from regressa.errors import LimitReached
from regressa.records import CheckResult, Trial, TrialKey, TrialStatus
from regressa.trace.events import Event

MAX_NAME = 80
_TYPE_NAMES = {str: "text", bool: "true or false", int: "a number", float: "a number", type(None): "empty"}


def evaluate(
    case: Case,
    trial_status: TrialStatus,
    output: JsonValue,
    events: Iterable[Event],
    *,
    config: Config,
    project_root: Path,
    workspace: Path | None,
    judge: Judge | None,
) -> tuple[CheckResult, ...]:
    """Leaves out checks that need the app's files when those are gone; see `rescore`."""
    if trial_status == "errored":
        return ()
    trial = Trial(
        key=TrialKey(side="candidate", case_id=case.id, trial=0),
        status=trial_status,
        output=output,
        events=tuple(events),
    )

    def check(spec: CheckSpec) -> Outcome:
        step = spec.at or config.final_step
        reported, value = trial.step_output(step, final=config.final_step)
        if not reported:
            return failed(f"step `{step}` was not reported")
        if spec.path is not None:
            try:
                value = find_path(value, spec.path)
            except LookupError as err:
                return failed(f"`{spec.path}` is not in the output of `{step}`: {err.args[0]}")
        python = _python(config, project_root)
        context = CheckContext(case, value, trial.events, project_root, workspace, judge, python)
        return _run(spec, context)

    return tuple(
        _result(index, spec, check(spec), config)
        for index, spec in enumerate(case.checks)
        if not _lacks_files(spec, case, workspace)
    )


def _python(config: Config, project_root: Path) -> str:
    """`app.python` of the current checkout: checks are the same for both versions."""
    python = config.app.python
    if python is None:
        return sys.executable
    is_path = "/" in python or "\\" in python
    return str(project_root / config.app.cwd / python) if is_path else python


def rescore(trial: Trial, case: Case, *, config: Config, project_root: Path, judge: Judge | None) -> Trial:
    """Scores a stored trial again. The app's files are gone, so checks that read them keep
    their old result, and one that has none is `errored`."""
    if trial.status == "errored":
        return trial
    fresh = evaluate(
        case,
        trial.status,
        trial.output,
        trial.events,
        config=config,
        project_root=project_root,
        workspace=None,
        judge=judge,
    )
    done = {result.index: result for result in fresh}
    checks = tuple(
        done.get(index) or _earlier(trial, index, spec, config) for index, spec in enumerate(case.checks)
    )
    return trial.model_copy(update={"checks": checks})


def find_path(value: JsonValue, path: str) -> JsonValue:
    """The part of `value` that a dotted path names. Raises LookupError saying where it ends."""
    seen: list[str] = []
    for part in path.split("."):
        value = _enter(value, part, f"`{'.'.join(seen)}`" if seen else "the output")
        seen.append(part)
    return value


def _enter(value: JsonValue, part: str, where: str) -> JsonValue:
    if isinstance(value, dict):
        if part not in value:
            known = f", only: {', '.join(value)}"[:200] if value else "; it is empty"
            raise LookupError(f"{where} has no `{part}`{known}")
        return value[part]
    if isinstance(value, list):
        size = f"{len(value)} {'entry' if len(value) == 1 else 'entries'}"
        if not part.isdecimal():
            raise LookupError(f"{where} is a list of {size}, so it needs a number, not `{part}`")
        if int(part) >= len(value):
            raise LookupError(f"{where} has {size}")
        return value[int(part)]
    raise LookupError(f"{where} is {_TYPE_NAMES[type(value)]}, not an object")


def _run(spec: CheckSpec, context: CheckContext) -> Outcome:
    try:
        arg = parse_arg(spec)
        return KINDS[spec.kind].run(arg, context)
    except LimitReached:
        raise
    except Exception as err:  # Kinds include the user's own code.
        return errored(f"the check itself failed: {type(err).__name__}: {err}")


def _result(index: int, spec: CheckSpec, outcome: Outcome, config: Config) -> CheckResult:
    return CheckResult(
        index=index,
        step=spec.at or config.final_step,
        kind=spec.kind,
        name=_name(spec),
        status=outcome.status,
        detail=outcome.detail,
        counts=outcome.counts,
    )


def _name(spec: CheckSpec) -> str:
    name = spec.name or f"{spec.kind}: {as_text(spec.arg)}"
    return name if len(name) <= MAX_NAME else f"{name[: MAX_NAME - 3]}..."


def _lacks_files(spec: CheckSpec, case: Case, workspace: Path | None) -> bool:
    kind = KINDS.get(spec.kind)
    return bool(kind and kind.needs_workspace and case.workspace and workspace is None)


def _earlier(trial: Trial, index: int, spec: CheckSpec, config: Config) -> CheckResult:
    """The result of the same check, which may have moved within the case since."""
    same = (spec.at or config.final_step, spec.kind, _name(spec))
    for old in trial.checks:
        if (old.step, old.kind, old.name) == same:
            return old.model_copy(update={"index": index})
    return _result(index, spec, errored("needs the app's files, which are not kept; run it again"), config)
