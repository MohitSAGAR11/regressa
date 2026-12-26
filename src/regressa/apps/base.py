"""The contract every kind of app implements."""

from __future__ import annotations

from pathlib import Path
from types import TracebackType
from typing import Protocol, Self

from pydantic import Field, JsonValue

from regressa.model import Frozen
from regressa.records import TrialKey, TrialStatus

RETRYABLE_EXIT = 75
"""EX_TEMPFAIL: an app exits with this to say "rate limited, do not count me"."""

TRACE_ENV = "REGRESSA_TRACE"
WORKSPACE_ENV = "REGRESSA_WORKSPACE"
TRACE_HEADER = "X-Regressa-Trace"
"""HTTP apps get the trace file's path in this header, one per request."""
WORKSPACE_HEADER = "X-Regressa-Workspace"


class AppRequest(Frozen):
    key: TrialKey
    input: JsonValue
    trace_path: Path
    """The app appends events here. The file does not exist yet."""
    workspace: Path | None = None
    seconds: float
    env: dict[str, str] = Field(default_factory=dict)
    """Extra variables for this trial, from the recorder. Ignored by HTTP apps."""


class AppReply(Frozen):
    """Does not include events; the runner reads those from `trace_path`."""

    status: TrialStatus
    output: JsonValue = None
    """Parsed JSON when the app printed JSON, its text otherwise."""
    error: str | None = None
    duration_ms: int = 0


class App(Protocol):
    """One version of the app. `call` must be safe to use from several threads."""

    def __enter__(self) -> Self: ...

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None: ...

    def call(self, request: AppRequest) -> AppReply: ...
