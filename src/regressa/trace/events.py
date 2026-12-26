"""What an app reports while it runs, one JSON object per line in `$REGRESSA_TRACE`.

{"step": "retrieve", "output": ["passage one", "passage two"]}
{"tool": "search", "args": {"query": "returns"}, "result": "..."}
{"usage": {"input_tokens": 900, "output_tokens": 120, "usd": 0.0004}}
{"error": "model overloaded", "retryable": true}
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, JsonValue, TypeAdapter, ValidationError

from regressa.model import Frozen

MAX_LINE_BYTES = 2_000_000


class StepEvent(Frozen):
    kind: Literal["step"] = "step"
    step: str
    output: JsonValue = None


class ToolEvent(Frozen):
    kind: Literal["tool"] = "tool"
    tool: str
    args: JsonValue = None
    result: JsonValue = None


class Usage(Frozen):
    requests: int = Field(default=0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    usd: float = Field(default=0, ge=0)

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            requests=self.requests + other.requests,
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            usd=self.usd + other.usd,
        )


class UsageEvent(Frozen):
    kind: Literal["usage"] = "usage"
    usage: Usage


class ErrorEvent(Frozen):
    kind: Literal["error"] = "error"
    error: str
    retryable: bool = False
    """True for a rate limit or outage: the trial is `errored`, not `failed`."""


class ModelCallEvent(Frozen):
    """Added by the recording proxy, never by the app."""

    kind: Literal["model_call"] = "model_call"
    model: str
    status: int
    usage: Usage = Usage()
    duration_ms: int = 0
    request: JsonValue = None
    response: JsonValue = None


Event = StepEvent | ToolEvent | UsageEvent | ErrorEvent | ModelCallEvent
_APP_EVENTS: tuple[type[Frozen], ...] = (StepEvent, ToolEvent, UsageEvent, ErrorEvent)
EVENTS: TypeAdapter[tuple[Event, ...]] = TypeAdapter(tuple[Event, ...])


def parse_line(line: str, clean: Callable[[str], str] = str) -> Event:
    """One line from an app. Raises ValueError with a message meant for its author, quoting
    the line's start after `clean` took the secrets out."""
    try:
        raw: Any = json.loads(line)
    except json.JSONDecodeError as err:
        raise ValueError(f"trace line is not JSON: {clean(line)[:80]!r}") from err
    if not isinstance(raw, dict):
        raise ValueError(f"trace line is not an object: {clean(line)[:80]!r}")
    for model in _APP_EVENTS:
        kind = model.model_fields["kind"].default
        if kind in raw:
            try:
                return model.model_validate(raw)  # type: ignore[return-value]
            except ValidationError as err:
                raise ValueError(f"bad `{kind}` trace line: {err.errors()[0]['msg']}") from err
    raise ValueError(f"trace line needs one of step, tool, usage, error: {clean(line)[:80]!r}")


def read_trace(path: Path, clean: Callable[[str], str] = str) -> tuple[Event, ...]:
    """All events an app wrote. A missing file means it reported nothing."""
    if not path.exists():
        return ()
    # Not `splitlines`, which also splits at characters that JSON may contain, such as U+2028.
    text = path.read_bytes().decode("utf-8", errors="replace")
    lines = [line.removesuffix("\r") for line in text.split("\n")]
    too_long = next((line for line in lines if len(line) > MAX_LINE_BYTES), None)
    if too_long is not None:
        raise ValueError(f"trace line is over {MAX_LINE_BYTES} characters")
    return tuple(parse_line(line, clean) for line in lines if line.strip())


def total_usage(events: Iterable[Event]) -> Usage:
    """Usage an app reported itself, or what the proxy saw when it reported none."""
    events = tuple(events)
    reported = [e.usage for e in events if isinstance(e, UsageEvent)]
    seen = [e.usage for e in events if isinstance(e, ModelCallEvent)]
    return sum(reported or seen, Usage())
