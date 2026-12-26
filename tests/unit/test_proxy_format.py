"""Reading OpenAI-style answers, including the odd ones providers send."""

import json
from typing import Any

import pytest

from regressa.proxy import openai_format as fmt
from regressa.proxy.trim import MAX_CHARS, trim
from regressa.trace.events import Usage


def sse(*events: Any, end: str = "\n\n") -> str:
    return "".join(f"data: {json.dumps(event)}{end}" for event in events) + f"data: [DONE]{end}"


def delta(content: Any = None, *, index: int = 0, finish: str | None = None, **more: Any) -> dict[str, Any]:
    change = {**({"content": content} if content is not None else {}), **more}
    return {"model": "m-1", "choices": [{"index": index, "delta": change, "finish_reason": finish}]}


def fragment(index: int | None, call_id: str | None, name: str | None, arguments: str) -> dict[str, Any]:
    call = {"index": index, "id": call_id, "function": {"name": name, "arguments": arguments}}
    return {key: value for key, value in call.items() if value is not None}


def test_rebuilds_a_chat_stream() -> None:
    usage = {"prompt_tokens": 5, "completion_tokens": 2, "cost": 0.001}
    text = ": OPENROUTER PROCESSING\n\n" + sse(
        delta(role="assistant", content=""),
        delta("Hel"),
        delta("lo", finish="stop"),
        {"usage": usage, "choices": []},
    )
    answer = fmt.rebuild_stream(text)
    assert answer["choices"] == [
        {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "Hello"}}
    ]
    assert answer["model"] == "m-1"
    assert fmt.usage_of(answer) == Usage(requests=1, input_tokens=5, output_tokens=2, usd=0.001)


@pytest.mark.parametrize("end", ["\n\n", "\r\n\r\n", "\r\r"])
def test_accepts_every_line_ending(end: str) -> None:
    answer = fmt.rebuild_stream(sse(delta("a"), delta("b"), end=end))
    assert answer["choices"][0]["message"]["content"] == "ab"


def test_keeps_choices_and_reasoning_apart() -> None:
    answer = fmt.rebuild_stream(sse(delta("a", reasoning="why"), delta("x", index=1), delta("b")))
    assert [c["message"].get("content") for c in answer["choices"]] == ["ab", "x"]
    assert answer["choices"][0]["message"]["reasoning"] == "why"


def test_joins_an_emoji_split_between_chunks() -> None:
    answer = fmt.rebuild_stream(sse(delta("ok \ud83d"), delta("\ude00")))
    assert answer["choices"][0]["message"]["content"] == "ok 😀"


def test_rebuilds_streamed_tool_calls() -> None:
    answer = fmt.rebuild_stream(
        sse(
            delta(tool_calls=[fragment(0, "a", "search", "")]),
            delta(tool_calls=[fragment(0, None, None, '{"q": ')]),
            delta(tool_calls=[fragment(1, "b", "add", '{"x":1}'), fragment(0, None, None, '"hi"}')]),
        )
    )
    assert fmt.tool_calls(answer) == (("a", "search", {"q": "hi"}), ("b", "add", {"x": 1}))


@pytest.mark.parametrize("index", [0, None])
def test_separates_parallel_calls_that_share_an_index(index: int | None) -> None:
    parts = [fragment(index, "a", "f", "{}"), fragment(index, "b", "f", '{"x":1}')]
    answer = fmt.rebuild_stream(sse(delta(tool_calls=parts)))
    assert [call.id for call in fmt.tool_calls(answer)] == ["a", "b"]


def test_rebuilds_a_legacy_completion_stream() -> None:
    parts = [{"choices": [{"index": 0, "text": text}]} for text in ("a", "b")]
    assert fmt.rebuild_stream(sse(*parts))["choices"][0]["text"] == "ab"


def responses_events(last: str) -> list[dict[str, Any]]:
    item = {"type": "function_call", "call_id": "c1", "name": "f", "arguments": '{"a": 1}'}
    whole = {"model": "m-2", "output": [item], "usage": {"input_tokens": 3, "output_tokens": 4, "cost": 0.5}}
    return [
        {"type": "response.created", "response": {"model": "m-2", "output": []}},
        {"type": "response.output_item.done", "item": item},
        {"type": last, "response": whole},
    ]


def test_rebuilds_a_responses_stream() -> None:
    answer = fmt.rebuild_stream(sse(*responses_events("response.completed")))
    assert fmt.tool_calls(answer) == (("c1", "f", {"a": 1}),)
    assert fmt.usage_of(answer) == Usage(requests=1, input_tokens=3, output_tokens=4, usd=0.5)


def test_rebuilds_an_unfinished_responses_stream() -> None:
    answer = fmt.rebuild_stream(sse(*responses_events("response.completed")[:2]))
    assert answer["model"] == "m-2" and len(fmt.tool_calls(answer)) == 1


def test_reads_an_error_event_from_the_responses_api() -> None:
    answer = fmt.rebuild_stream(sse({"type": "error", "code": "server_error", "message": "oops"}))
    assert fmt.error_status(answer) == 500 and fmt.error_text(answer) == "oops"


@pytest.mark.parametrize(
    ("events", "finished"),
    [
        ([delta("a")], False),
        ([delta("a", finish="stop")], True),
        (responses_events("response.completed"), True),
        (responses_events("response.completed")[:2], False),
    ],
)
def test_knows_when_the_answer_is_complete(events: list[dict[str, Any]], finished: bool) -> None:
    text = "".join(f"data: {json.dumps(event)}\n\n" for event in events)
    assert fmt.stream_finished(text) is finished
    assert fmt.stream_finished(text + "data: [DONE]\n\n")


def test_reads_tool_results_from_both_apis() -> None:
    chat = {"messages": [{"role": "user"}, {"role": "tool", "tool_call_id": "a", "content": "1"}]}
    responses = {"input": [{"type": "function_call_output", "call_id": "b", "output": "2"}, "text"]}
    assert fmt.tool_results(chat) == {"a": "1"}
    assert fmt.tool_results(responses) == {"b": "2"}


@pytest.mark.parametrize("arguments", ["{broken", {"a": 1}, None])
def test_keeps_arguments_it_cannot_parse(arguments: Any) -> None:
    call = {"id": "a", "function": {"name": "f", "arguments": arguments}}
    answer = {"choices": [{"message": {"tool_calls": [call]}}]}
    assert fmt.tool_calls(answer)[0].args == arguments


@pytest.mark.parametrize(
    "answer", [None, "text", [1], {"choices": "x", "output": 1, "usage": [], "error": "e"}]
)
def test_survives_unexpected_shapes(answer: Any) -> None:
    assert fmt.tool_calls(answer) == () and fmt.tool_results(answer) == {}
    assert fmt.usage_of(answer) == Usage(requests=1)
    assert fmt.error_status(answer) is None and fmt.error_text(answer) == ""


@pytest.mark.parametrize(
    ("cost", "usd"), [(1, 1.0), (0, 0.0), (-1, None), (True, None), ("1", None), (1e999, None)]
)
def test_reads_only_a_sensible_cost(cost: Any, usd: float | None) -> None:
    assert fmt.cost_of({"usage": {"cost": cost}}) == usd


@pytest.mark.parametrize(
    ("error", "status"),
    [
        ({"code": 502}, 502),
        ({"code": "rate_limit_exceeded"}, 429),
        ({"code": "invalid_prompt"}, 400),
        ({"message": "?"}, 500),
        ({"code": 7}, 500),
    ],
)
def test_finds_errors_sent_with_status_200(error: dict[str, Any], status: int) -> None:
    assert fmt.error_status({"error": error}) == status
    assert fmt.error_status({"choices": [{"error": error}]}) == status


@pytest.mark.parametrize("raw", ["", "nope", "NaN", '{"a": 1e999}', "[" * 200_000])
def test_rejects_what_is_not_json(raw: str) -> None:
    with pytest.raises(ValueError):
        fmt.parse_json(raw)


def test_replaces_half_an_emoji() -> None:
    assert fmt.parse_json(b'"a\\ud83d"') == "a\ufffd"


def test_trim_marks_what_it_cut() -> None:
    assert trim({"a": [1, "b"]}) == {"a": [1, "b"]}
    long = trim({"text": "x" * 30_000, "vector": [0.5] * 1536})
    assert long["text"].endswith("[cut 10000 characters]")
    assert long["vector"][-1] == "[cut 1336 items]" and len(long["vector"]) == 201


def test_trim_keeps_the_whole_within_bounds() -> None:
    messages = [{"content": "x" * 15_000} for _ in range(100)]
    assert len(json.dumps(trim(messages))) <= MAX_CHARS
    assert trim({f"k{i}": "x" * 100 for i in range(5_000)}).startswith("[cut ")
