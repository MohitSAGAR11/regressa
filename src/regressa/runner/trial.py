"""One trial: run the app once, collect what it reported, and score it."""

from __future__ import annotations

import json
import shutil
import threading
from collections.abc import Mapping
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from typing import Any

from regressa.apps.base import App, AppReply, AppRequest
from regressa.apps.environment import redactor
from regressa.apps.process import scratch_folder
from regressa.checks import Judge
from regressa.checks.evaluate import evaluate
from regressa.config.models import Case, Config, Project
from regressa.errors import ConfigError
from regressa.proxy.base import Recorder, Traffic
from regressa.records import CheckResult, Side, Trial, TrialKey, TrialStatus
from regressa.trace.events import EVENTS, ErrorEvent, Event, StepEvent, ToolEvent, read_trace, total_usage

MAX_TRACE_BYTES = 50_000_000
_STRUCTURE = frozenset({"kind", "status", "usage", "duration_ms", "retryable"})


class TrialRunner:
    """Safe to use from several threads."""

    def __init__(
        self, project: Project, apps: Mapping[Side, App], judge: Judge | None, recorder: Recorder | None
    ) -> None:
        self._project = project
        self._apps = apps
        self._judge = judge
        self._recorder = recorder
        self._cases = {case.id: case for case in project.cases}
        self._cleaner = Cleaner(project.config)
        # The recorder tells a server's trials apart by time, so they must not overlap.
        one_by_one = recorder is not None and project.config.app.start is not None
        self._turns: Mapping[Side, AbstractContextManager[Any]] = {
            side: threading.Lock() if one_by_one else nullcontext() for side in apps
        }

    def run(self, key: TrialKey) -> Trial:
        if self._recorder:
            self._recorder.check_limits()
        case = self._cases[key.case_id]
        with scratch_folder() as folder:
            request = self._request(key, case, folder)
            with self._turns[key.side]:
                reply, traffic = self._call(request)
            events, unreadable = self._read(request.trace_path)
            trial = self._cleaner.trial(_observe(key, reply, traffic, events, unreadable))
            checks = evaluate(
                case,
                trial.status,
                trial.output,
                trial.events,
                config=self._project.config,
                project_root=self._project.root,
                workspace=request.workspace,
                judge=self._judge,
            )
            return trial.model_copy(update={"checks": tuple(map(self._cleaner.check, checks))})

    def _request(self, key: TrialKey, case: Case, folder: Path) -> AppRequest:
        per_trial = self._recorder is not None and self._project.config.app.url is None
        return AppRequest(
            key=key,
            input=case.input,
            trace_path=folder / "trace.jsonl",
            workspace=self._copy_workspace(case, folder / "workspace"),
            seconds=self._project.config.limits.seconds,
            env=self._recorder.trial_env(key) if self._recorder and per_trial else {},
        )

    def _copy_workspace(self, case: Case, target: Path) -> Path | None:
        if case.workspace is None:
            return None
        try:
            # Links are followed, so the app cannot reach the original through one.
            shutil.copytree(self._project.root / case.workspace, target, ignore_dangling_symlinks=True)
        except (OSError, shutil.Error) as err:
            raise ConfigError(f"case {case.id}: could not copy workspace {case.workspace}: {err}") from err
        return target

    def _call(self, request: AppRequest) -> tuple[AppReply, Traffic]:
        app = self._apps[request.key.side]
        if self._recorder is None:
            return app.call(request), Traffic()
        self._recorder.begin(request.key)
        try:
            reply = app.call(request)
        finally:
            traffic = self._recorder.finish(request.key)
        return reply, traffic

    def _read(self, trace: Path) -> tuple[tuple[Event, ...], str | None]:
        """(events, what is wrong with them)"""
        try:
            if trace.exists() and trace.stat().st_size > MAX_TRACE_BYTES:
                return (), f"the trace is over {MAX_TRACE_BYTES // 1_000_000} MB"
            return read_trace(trace, self._cleaner.text), None
        except RecursionError:
            return (), "a trace line is nested too deeply"
        except (ValueError, OSError) as err:
            return (), str(err)


def _observe(
    key: TrialKey, reply: AppReply, traffic: Traffic, events: tuple[Event, ...], unreadable: str | None
) -> Trial:
    status, error = _conclude(reply, events, unreadable, traffic.outage)
    tools = () if any(isinstance(event, ToolEvent) for event in events) else traffic.tools
    merged = (*events, *traffic.calls, *tools)
    return Trial(
        key=key,
        status=status,
        output=reply.output,
        events=merged,
        error=error,
        duration_ms=reply.duration_ms,
        usage=total_usage(merged),
    )


def _conclude(
    reply: AppReply, events: tuple[Event, ...], unreadable: str | None, outage: str | None
) -> tuple[TrialStatus, str | None]:
    retryable = (event.error for event in events if isinstance(event, ErrorEvent) and event.retryable)
    outage = outage or next(retryable, None)
    if outage is not None:
        return "errored", outage
    if unreadable and reply.status == "ok":
        return "failed", unreadable
    return reply.status, reply.error


class Cleaner:
    """Takes secrets out of everything a trial keeps, before it is judged, stored or shown."""

    def __init__(self, config: Config) -> None:
        self._redactor = redactor(config)
        self._steps = frozenset(config.step_names)

    def trial(self, trial: Trial) -> Trial:
        return trial.model_copy(
            update={
                "output": self._json(trial.output),
                "error": self._json(trial.error),
                "events": EVENTS.validate_python([self._event(event) for event in trial.events]),
            }
        )

    def check(self, result: CheckResult) -> CheckResult:
        return result.model_copy(
            update={"name": self._json(result.name), "detail": self._json(result.detail)}
        )

    def _event(self, event: Event) -> dict[str, Any]:
        # A listed variable may hold an ordinary word. Step names have to stay as they are.
        known = isinstance(event, StepEvent) and event.step in self._steps
        kept = _STRUCTURE | {"step"} if known else _STRUCTURE
        return {k: v if k in kept else self._json(v) for k, v in event.model_dump().items()}

    def _json(self, value: Any) -> Any:
        return self._redactor.json(_storable(value))

    def text(self, value: str) -> str:
        return self._redactor.text(value)


def _storable(value: Any) -> Any:
    """Replaces half characters, which apps in JavaScript make by cutting an emoji in two.
    They are allowed in JSON, but not in a file or a database."""
    return json.loads(json.dumps(value, ensure_ascii=False).encode("utf-8", "replace"))
