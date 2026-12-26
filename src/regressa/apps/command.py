"""Apps started once per trial: the case on stdin, the answer on stdout."""

from __future__ import annotations

import json
from types import TracebackType
from typing import NoReturn, Self

from pydantic import JsonValue, TypeAdapter

from regressa.apps.base import RETRYABLE_EXIT, TRACE_ENV, WORKSPACE_ENV, AppReply, AppRequest
from regressa.apps.environment import build_env, redactor
from regressa.apps.placeholders import fill, host_places
from regressa.apps.process import TAIL_CHARS, Finished, Processes, decode
from regressa.config.models import Project
from regressa.trace.redact import Redactor
from regressa.versions.base import ReadyVersion

_JSON: TypeAdapter[JsonValue] = TypeAdapter(JsonValue)


class CommandApp:
    def __init__(self, ready: ReadyVersion, project: Project) -> None:
        self._ready = ready
        self._project = project
        self._clean = redactor(project.config)
        self._processes = Processes(self._clean)
        self._args = self._command()

    def _command(self) -> str | tuple[str, ...]:
        return fill(self._project.config.app.run or "", host_places(self._ready, self._project))

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self._processes.close()

    def call(self, request: AppRequest) -> AppReply:
        extra = {**request.env, **trial_env(request)}
        done = self._processes.run(
            self._args,
            cwd=self._ready.cwd,
            env=build_env(self._ready, self._project, extra),
            stdin=encode_input(request.input),
            seconds=request.seconds,
        )
        return self._reply(done)

    def _reply(self, done: Finished) -> AppReply:
        return to_reply(done, self._clean)


def trial_env(request: AppRequest) -> dict[str, str]:
    env = {TRACE_ENV: str(request.trace_path)}
    return {**env, WORKSPACE_ENV: str(request.workspace)} if request.workspace else env


def encode_input(value: JsonValue) -> bytes:
    """Escaped to ASCII, so it is valid UTF-8 and also survives a wrong default encoding."""
    return json.dumps(value).encode("ascii")


def to_reply(done: Finished, clean: Redactor) -> AppReply:
    if done.code == 0:
        return AppReply(status="ok", output=parse_output(decode(done.stdout)), duration_ms=done.duration_ms)
    said = done.stderr or clean.text(decode(done.stdout)).strip()[-TAIL_CHARS:]
    what = f"the app {done.problem}" if done.problem else f"exit code {done.code}"
    return AppReply(
        status="errored" if done.code == RETRYABLE_EXIT else "failed",
        error=f"{what}: {said}" if said else what,
        duration_ms=done.duration_ms,
    )


def parse_output(text: str) -> JsonValue:
    try:
        return _JSON.validate_python(json.loads(text, parse_constant=_not_json))
    except (ValueError, RecursionError):
        return text.strip()


def _not_json(name: str) -> NoReturn:
    raise ValueError(f"{name} is not JSON")
