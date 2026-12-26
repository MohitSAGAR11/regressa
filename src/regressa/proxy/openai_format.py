"""Reads OpenAI-style answers: what the model said, which tools it asked for, what it cost.

Everything here comes from another program, so any field can be missing or odd.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping
from typing import Any, NamedTuple, NoReturn

from regressa.trace.events import Usage

Json = dict[str, Any]

_LAST_EVENTS = frozenset({"response.completed", "response.incomplete", "response.failed"})
_ERROR_CODES = {"rate_limit_exceeded": 429, "server_error": 500}


class ToolCall(NamedTuple):
    id: str
    name: str
    args: Any


def parse_json(raw: bytes | str) -> Any:
    """Raises ValueError for anything that is not standard JSON."""
    try:
        return _storable(_load(raw))
    except RecursionError as err:
        raise ValueError("JSON is nested too deeply") from err


def _load(raw: bytes | str) -> Any:
    return json.loads(raw, parse_constant=_reject_constant)


def _reject_constant(name: str) -> NoReturn:
    raise ValueError(f"{name} is not valid JSON")


def _storable(value: Any) -> Any:
    """Joins the halves of a split emoji, which cannot be written as UTF-8, or replaces them."""
    text = json.dumps(value, ensure_ascii=False, allow_nan=False)
    try:
        text.encode()
    except UnicodeEncodeError:
        return json.loads(text.encode("utf-16", "surrogatepass").decode("utf-16", "replace"))
    return value


def stream_events(text: str) -> list[Json]:
    """The JSON objects in a server-sent event stream."""
    blocks = text.replace("\r\n", "\n").replace("\r", "\n").split("\n\n")
    found = []
    for block in blocks:
        data = "\n".join(line[5:].strip() for line in block.split("\n") if line.startswith("data:"))
        try:
            event = _load(data)
        except ValueError:  # `[DONE]`, a comment, or an event cut off by a disconnect
            continue
        if isinstance(event, dict):
            found.append(event)
    return found


def stream_finished(text: str) -> bool:
    """True once the answer itself is complete, even if usage is still to come."""
    if "data: [DONE]" in text:
        return True
    events = stream_events(text)
    return any(
        event.get("type") in _LAST_EVENTS or any(c.get("finish_reason") for c in _dicts(event.get("choices")))
        for event in events
    )


def rebuild_stream(text: str) -> Json:
    """The answer as it would have looked without streaming."""
    events = stream_events(text)
    is_responses_api = any(event.get("type") for event in events)
    return _dict(_storable(_rebuild_response(events) if is_responses_api else _rebuild_chat(events)))


def _rebuild_response(events: list[Json]) -> Json:
    snapshots = [event["response"] for event in events if isinstance(event.get("response"), dict)]
    latest = snapshots[-1] if snapshots else {}
    items = [e["item"] for e in events if e.get("type") == "response.output_item.done" and "item" in e]
    answer = {**latest, "output": latest.get("output") or items}
    failure = next((event for event in events if event.get("type") == "error"), None)
    if failure is None:
        return answer
    return {**answer, "error": failure.get("error") or {k: failure.get(k) for k in ("code", "message")}}


def _rebuild_chat(events: list[Json]) -> Json:
    fields = {k: v for event in events for k, v in event.items() if k != "choices" and v is not None}
    parts = [choice for event in events for choice in _dicts(event.get("choices"))]
    indexes = sorted({_count(part.get("index")) for part in parts})
    choices = [_merge_choice(i, [p for p in parts if _count(p.get("index")) == i]) for i in indexes]
    return {**fields, "choices": choices}


def _merge_choice(index: int, parts: list[Json]) -> Json:
    last = {k: v for part in parts for k, v in part.items() if v is not None and k not in ("delta", "text")}
    if any("text" in part for part in parts):
        return {**last, "index": index, "text": "".join(_text(part.get("text")) for part in parts)}
    deltas = [_dict(part.get("delta")) for part in parts]
    names = {name for delta in deltas for name, value in delta.items() if isinstance(value, str)} - {"role"}
    message: Json = {"role": "assistant"}
    message |= {name: "".join(_text(delta.get(name)) for delta in deltas) for name in sorted(names)}
    calls = _merge_tool_calls(call for delta in deltas for call in _dicts(delta.get("tool_calls")))
    return {**last, "index": index, "message": message | ({"tool_calls": calls} if calls else {})}


def _merge_tool_calls(fragments: Iterable[Json]) -> list[Json]:
    calls: list[Json] = []
    current: dict[int, Json] = {}
    for fragment in fragments:
        index, call_id = _count(fragment.get("index")), _text(fragment.get("id"))
        function = _dict(fragment.get("function"))
        call = current.get(index)
        # Some providers send parallel calls under one index, told apart only by id.
        if call is None or (call_id and call["id"] and call_id != call["id"]):
            call = {"id": call_id, "type": "function", "function": {"name": "", "arguments": ""}}
            current[index] = call
            calls.append(call)
        call["id"] = call["id"] or call_id
        call["function"]["name"] = call["function"]["name"] or _text(function.get("name"))
        call["function"]["arguments"] += _text(function.get("arguments"))
    return calls


def tool_calls(answer: Any) -> tuple[ToolCall, ...]:
    """Tool calls the model asked for, in chat completions and in the responses API."""
    body = _dict(answer)
    messages = [_dict(choice.get("message")) for choice in _dicts(body.get("choices"))]
    asked = [call for message in messages for call in _dicts(message.get("tool_calls"))]
    chat = [(call.get("id"), _dict(call.get("function"))) for call in asked if call.get("function")]
    items = [i for i in _dicts(body.get("output")) if i.get("type") == "function_call"]
    pairs = [*chat, *((item.get("call_id"), item) for item in items)]
    return tuple(ToolCall(_text(i), _text(f.get("name")), _arguments(f.get("arguments"))) for i, f in pairs)


def _arguments(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    try:
        return parse_json(value or "{}")
    except ValueError:
        return value


def tool_results(request: Any) -> dict[str, Any]:
    """Results the app sent back, by tool call id. When an id repeats, the last one counts."""
    body = _dict(request)
    messages = [m for m in _dicts(body.get("messages")) if m.get("role") == "tool"]
    items = [i for i in _dicts(body.get("input")) if i.get("type") == "function_call_output"]
    chat = {_text(m.get("tool_call_id")): m.get("content") for m in messages}
    return chat | {_text(i.get("call_id")): i.get("output") for i in items}


def usage_of(answer: Any) -> Usage:
    """Tokens and cost of one request."""
    usage = _dict(_dict(answer).get("usage"))
    return Usage(
        requests=1,
        input_tokens=_count(usage.get("prompt_tokens") or usage.get("input_tokens")),
        output_tokens=_count(usage.get("completion_tokens") or usage.get("output_tokens")),
        usd=cost_of(answer) or 0,
    )


def cost_of(answer: Any) -> float | None:
    """US dollars, which OpenRouter reports and OpenAI does not."""
    cost = _dict(_dict(answer).get("usage")).get("cost")
    if not isinstance(cost, (int, float)) or isinstance(cost, bool):
        return None
    return float(cost) if math.isfinite(cost) and cost >= 0 else None


def error_status(answer: Any) -> int | None:
    """Status of an error sent with HTTP 200, which happens once an answer has begun."""
    error = _error(answer)
    if error is None:
        return None
    code = error.get("code")
    if isinstance(code, int) and 400 <= code <= 599:
        return code
    # The responses API names its errors; all but these two are about the request.
    return _ERROR_CODES.get(code, 400) if isinstance(code, str) and code else 500


def error_text(answer: Any) -> str:
    error = _error(answer) or {}
    parts = (error.get("message"), _dict(error.get("metadata")).get("raw"))
    return "; ".join(part for part in parts if isinstance(part, str) and part)


def _error(answer: Any) -> Json | None:
    body = _dict(answer)
    candidates = [body.get("error"), *(choice.get("error") for choice in _dicts(body.get("choices")))]
    return next((error for error in candidates if isinstance(error, dict)), None)


def _dict(value: Any) -> Json:
    return dict(value) if isinstance(value, Mapping) else {}


def _dicts(value: Any) -> list[Json]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0
