"""tools: which tools an agent called."""

from typing import Any

import pytest
from checks_support import load_error, run_check

from regressa.trace.events import Event, StepEvent, ToolEvent


def calls(*tools: str | tuple[str, Any]) -> tuple[Event, ...]:
    pairs = [(tool, None) if isinstance(tool, str) else tool for tool in tools]
    return (StepEvent(step="plan"), *(ToolEvent(tool=name, args=args) for name, args in pairs))


@pytest.mark.parametrize(
    ("arg", "events"),
    [
        (["search", "book"], calls("book", "search", "log")),
        ({"required": ["search"], "forbidden": ["delete_*"]}, calls("search", "delete")),
        ({"required": ["a", "b"], "ordered": True}, calls("x", "a", "x", "b")),
        ({"required": ["mcp__*__read"]}, calls("mcp__github__read")),
        ({"max_calls": 2}, calls("a", "b")),
        ({"max_calls": 0}, calls()),
        ({"forbidden": ["pay"]}, calls()),
        ({"required": ["f[1]?"]}, calls("f[1]?")),
        # The first call fits both entries, so each needs its own.
        ([{"tool": "*"}, {"tool": "a", "args": {"x": 1}}], calls(("a", {"x": 1}), "b")),
    ],
)
def test_passes(arg: Any, events: tuple[Event, ...]) -> None:
    assert run_check("tools", arg, events=events).status == "passed"


@pytest.mark.parametrize(
    ("arg", "events", "detail"),
    [
        (["search", "book"], calls("search"), "never called book; called: search"),
        (["search"], calls(), "never called search; no tool calls were recorded"),
        (["a", "a"], calls("a"), "called a too few times"),
        ({"forbidden": ["delete_*"]}, calls("delete_all"), "called delete_all, which is forbidden"),
        ({"required": ["a", "b"], "ordered": True}, calls("b", "a"), "b was not called after a; called: b"),
        ({"max_calls": 1}, calls("a", "b"), "made 2 tool calls, more than 1"),
        ({"required": ["*rch"]}, calls("Search_"), "never called *rch"),
    ],
)
def test_fails(arg: Any, events: tuple[Event, ...], detail: str) -> None:
    outcome = run_check("tools", arg, events=events)
    assert outcome.status == "failed" and detail in outcome.detail


def test_reports_every_problem() -> None:
    arg = {"required": ["a"], "forbidden": ["b"], "max_calls": 0}
    detail = run_check("tools", arg, events=calls("b")).detail
    assert "never called a" in detail and "forbidden" in detail and "more than 0" in detail


@pytest.mark.parametrize(
    ("expected", "actual", "same"),
    [
        ({"q": "Returns"}, {"q": "returns ", "limit": 5}, True),
        ({"q": "*return*"}, {"q": "what is the return policy"}, True),
        ({"q": "return"}, {"q": "what is the return policy"}, False),
        ({"where": {"id": 3}}, {"where": {"id": 3, "x": 1}}, True),
        ({"where": {"id": 3}}, {"where": {"id": 4}}, False),
        ({"where": {"id": 3}}, {"where": 3}, False),
        ({"ids": [1, {"a": 1}]}, {"ids": [1, {"a": 1, "b": 2}]}, True),
        ({"ids": [1]}, {"ids": [1, 2]}, False),
        ({"q": "x"}, '{"q": "x"}', True),
        ({"q": "x"}, "not json", False),
        ({"q": "x"}, None, False),
        ({"q": None}, {}, False),
        ({"n": 1}, {"n": True}, False),
        ({}, None, True),
    ],
)
def test_arguments_match_in_part(expected: Any, actual: Any, same: bool) -> None:
    arg = [{"tool": "t", "args": expected}]
    assert (run_check("tools", arg, events=calls(("t", actual))).status == "passed") is same


def test_shows_the_arguments_it_was_called_with() -> None:
    arg = [{"tool": "t", "args": {"id": 1}}]
    detail = run_check("tools", arg, events=calls(("t", {"id": 2}))).detail
    assert detail == 'never called t with {"id": 1}; called: t with {"id": 2}'


@pytest.mark.parametrize(
    ("arg", "message"),
    [
        ({}, "needs at least one of: required, forbidden, max_calls"),
        ([], "needs at least one of"),
        ({"forbidden": ["a"], "ordered": True}, "`ordered` needs `required`"),
        ("search", "needs a list of tools"),
        ([3], "a tool is a name or {tool: name, args: {...}}"),
        ([{"name": "a"}], "a tool is a name or"),
        ([""], "a tool is a name or"),
        ([{"tool": "a", "args": [1]}], "at required.0.args"),
        ({"max_calls": -1}, "at max_calls"),
        ({"requires": ["a"]}, "at requires: Extra inputs"),
    ],
)
def test_rejects_bad_arguments(arg: Any, message: str) -> None:
    assert message in load_error("tools", arg)
