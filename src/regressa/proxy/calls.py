"""One model call: the request, the reply, and what the trace says about them."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from pydantic import JsonValue

from regressa.model import Frozen
from regressa.proxy import openai_format as fmt
from regressa.proxy.base import Traffic
from regressa.proxy.trim import trim
from regressa.trace.events import ModelCallEvent, ToolEvent, Usage
from regressa.trace.redact import Redactor

JSON_TYPE = "application/json"
STREAM_TYPE = "text/event-stream"
APP_LEFT = 499
"""Nginx's status for a client that hung up. Not an outage: the app chose to stop waiting."""

VOLATILE = frozenset({"metadata", "prompt_cache_key", "safety_identifier", "session_id", "trace", "user"})
"""Labels that do not reach the model and may differ on every run."""

_OUTAGES = frozenset({401, 402, 408, 429})
"""Besides 5xx. 401 and 402 are about the real key, which the app never sees."""


class ApiRequest(Frozen):
    """What the app asked for, with secrets already removed."""

    method: str
    path: str
    """With the query string, if there is one."""
    body: JsonValue = None

    @property
    def model(self) -> str:
        model = self.body.get("model") if isinstance(self.body, dict) else None
        return model if isinstance(model, str) else ""

    def fingerprint(self) -> str:
        """Equal for requests that ask the model the same thing."""
        body = self.body
        if isinstance(body, dict):
            body = {key: value for key, value in body.items() if key not in VOLATILE}
        canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(f"{self.method}\n{self.path}\n{canonical}".encode()).hexdigest()


class Reply(Frozen):
    status: int
    content_type: str = JSON_TYPE
    content: bytes = b""
    partial: bool = False
    """The app stopped listening before the stream ended."""
    failure: str | None = None
    """Why there is no complete answer from the model API."""

    @property
    def streamed(self) -> bool:
        return self.content_type.lower().startswith(STREAM_TYPE)


@dataclass(frozen=True, slots=True)
class FinishedCall:
    fingerprint: str
    started: float
    ended: float
    event: ModelCallEvent | None
    """None for a request that is not a model call, such as listing models."""
    asked: tuple[fmt.ToolCall, ...]
    results: dict[str, Any]
    failure: str | None
    cost: float | None
    """None when the model API did not say."""

    @property
    def answered(self) -> bool:
        return self.failure is None and (self.event is None or self.event.status != APP_LEFT)


def describe(
    request: ApiRequest, reply: Reply, *, redactor: Redactor, started: float, ended: float, sent: bool
) -> FinishedCall:
    """`sent` is false when the call was refused here and never reached the model API."""
    # Before anything is shortened: half a secret would not be recognised later.
    answer = redactor.json(read_answer(reply))
    status = reply.status
    if status < 400:
        status = fmt.error_status(answer) or status
    failure = reply.failure
    if failure is None and (status in _OUTAGES or status >= 500):
        detail = fmt.error_text(answer)
        failure = f"the model API answered {status}{f': {detail[:300]}' if detail else ''}"
    model = answer.get("model") if isinstance(answer, dict) else None
    event = ModelCallEvent(
        model=model if isinstance(model, str) else request.model,
        status=status,
        usage=fmt.usage_of(answer) if sent else Usage(),
        duration_ms=round((ended - started) * 1000),
        request=trim(request.body),
        response=trim(answer),
    )
    return FinishedCall(
        fingerprint=request.fingerprint(),
        started=started,
        ended=ended,
        event=event if request.method == "POST" else None,
        asked=fmt.tool_calls(answer),
        results=fmt.tool_results(request.body),
        failure=failure,
        cost=fmt.cost_of(answer),
    )


def read_answer(reply: Reply) -> Any:
    """The answer as JSON, with a stream put together into one."""
    text = reply.content.decode("utf-8", "replace")
    if reply.streamed:
        return fmt.rebuild_stream(text)
    try:
        return fmt.parse_json(text)
    except ValueError:
        return text or None


def summarize(finished: Iterable[FinishedCall]) -> Traffic:
    calls = sorted(finished, key=lambda call: call.started)
    tools = [
        ToolEvent(tool=asked.name, args=trim(asked.args), result=trim(_result(asked, call, calls)))
        for call in calls
        for asked in call.asked
    ]
    return Traffic(
        calls=tuple(call.event for call in calls if call.event is not None),
        tools=tuple(tools),
        outage=next((call.failure for call in calls if call.failure and not _recovered(call, calls)), None),
    )


def _result(asked: fmt.ToolCall, call: FinishedCall, calls: list[FinishedCall]) -> Any:
    """From the first later request that has one, because some models reuse ids."""
    later = (c.results for c in calls if c.started >= call.ended)
    return next((results[asked.id] for results in later if asked.id in results), None)


def _recovered(failed: FinishedCall, calls: list[FinishedCall]) -> bool:
    return any(
        c.answered and c.fingerprint == failed.fingerprint and c.started >= failed.ended for c in calls
    )
