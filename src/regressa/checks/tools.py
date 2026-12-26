"""tools: which tools an agent called, and with what.

- tools: [search, book]                  # each called at least once
- tools:
    required:
      - search
      - { tool: book, args: { city: "Pune", guest: { name: "*rao*" } } }
    ordered: true                        # in this order; other calls may come between
    forbidden: ["delete_*", { tool: pay, args: { currency: USD } }]
    max_calls: 6

`*` stands for any text, in tool names and in arguments. Arguments that are not
written here are ignored, also inside objects; lists must have the same length.
Text in arguments ignores case, tool names do not. Every required entry needs a
call of its own, so `[search, search]` means at least two.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from fnmatch import fnmatchcase
from typing import Annotated, Any

from pydantic import BeforeValidator, Field, JsonValue, model_validator

from regressa.checks.base import CheckContext, Outcome, failed, passed, register
from regressa.checks.values import bad_argument, best_pairs, difference, fold, shorten
from regressa.model import Frozen
from regressa.trace.events import ToolEvent

CALLS_SHOWN = 10


class ToolCall(Frozen):
    tool: str
    args: dict[str, JsonValue] = Field(default_factory=dict)

    def fits(self, call: ToolEvent) -> bool:
        return _like(self.tool, call.tool) and (not self.args or _includes(self.args, _arguments(call)))

    def __str__(self) -> str:
        return _shown(self.tool, self.args)


def _tool(value: object) -> object:
    if isinstance(value, str):
        value = {"tool": value}
    if not isinstance(value, dict) or not isinstance(value.get("tool"), str) or not value["tool"]:
        raise bad_argument("a tool is a name or {tool: name, args: {...}}")
    return value


Entry = Annotated[ToolCall, BeforeValidator(_tool)]


class ToolsArg(Frozen):
    required: tuple[Entry, ...] = ()
    forbidden: tuple[Entry, ...] = ()
    ordered: bool = False
    max_calls: int | None = Field(default=None, ge=0, strict=True)

    @model_validator(mode="before")
    @classmethod
    def _short_form(cls, value: Any) -> Any:
        if isinstance(value, list):
            return {"required": value}
        if not isinstance(value, dict):
            raise bad_argument("needs a list of tools, or {required: [...]}")
        return value

    @model_validator(mode="after")
    def _says_something(self) -> ToolsArg:
        if self.ordered and not self.required:
            raise bad_argument("`ordered` needs `required`")
        if not self.required and not self.forbidden and self.max_calls is None:
            raise bad_argument("needs at least one of: required, forbidden, max_calls")
        return self


def _tools(arg: ToolsArg, ctx: CheckContext) -> Outcome:
    calls = [event for event in ctx.events if isinstance(event, ToolEvent)]
    problems = _missing(arg, calls)
    if problems:
        problems = [*problems, _summary(calls)]
    bad = [call for call in calls if any(entry.fits(call) for entry in arg.forbidden)]
    problems = [*problems, *dict.fromkeys(f"called {_call(c)}, which is forbidden" for c in bad)]
    if arg.max_calls is not None and len(calls) > arg.max_calls:
        problems = [*problems, f"made {len(calls)} tool calls, more than {arg.max_calls}"]
    return failed("; ".join(problems)) if problems else passed()


def _missing(arg: ToolsArg, calls: Sequence[ToolEvent]) -> list[str]:
    fits = [[float(entry.fits(call)) for call in calls] for entry in arg.required]
    never = [f"never called {entry}" for entry, row in zip(arg.required, fits, strict=True) if not any(row)]
    if never:
        return never
    pairs = best_pairs(fits)
    if len(pairs) < len(arg.required):
        few = dict.fromkeys(str(entry) for n, entry in enumerate(arg.required) if n not in pairs)
        return [f"called {entry} too few times" for entry in few]
    return _out_of_order(arg, calls) if arg.ordered else []


def _out_of_order(arg: ToolsArg, calls: Sequence[ToolEvent]) -> list[str]:
    """Taking the earliest call that fits each entry finds the order whenever there is one."""
    start = 0
    for number, entry in enumerate(arg.required):
        position = next((n for n in range(start, len(calls)) if entry.fits(calls[n])), None)
        if position is None:
            return [f"{entry} was not called after {arg.required[number - 1]}"]
        start = position + 1
    return []


def _like(pattern: str, name: str) -> bool:
    """Only `*` is special; fnmatch would also give a meaning to ? and [."""
    return fnmatchcase(name, pattern.replace("[", "[[]").replace("?", "[?]"))


def _includes(expected: JsonValue, actual: JsonValue) -> bool:
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            name in actual and _includes(value, actual[name]) for name, value in expected.items()
        )
    if isinstance(expected, list):
        return (
            isinstance(actual, list)
            and len(expected) == len(actual)
            and all(_includes(e, a) for e, a in zip(expected, actual, strict=True))
        )
    if isinstance(expected, str) and isinstance(actual, str):
        return _like(fold(expected), fold(actual))
    return difference(expected, actual) is None


def _arguments(call: ToolEvent) -> JsonValue:
    """Some model APIs give arguments as JSON text."""
    if not isinstance(call.args, str):
        return call.args
    try:
        parsed: JsonValue = json.loads(call.args)
    except json.JSONDecodeError:
        return call.args
    return parsed


def _summary(calls: Sequence[ToolEvent]) -> str:
    if not calls:
        return "no tool calls were recorded"
    more = f", and {len(calls) - CALLS_SHOWN} more" if len(calls) > CALLS_SHOWN else ""
    return f"called: {', '.join(_call(call) for call in calls[:CALLS_SHOWN])}{more}"


def _call(call: ToolEvent) -> str:
    return _shown(call.tool, _arguments(call))


def _shown(name: str, args: JsonValue) -> str:
    return f"{name} with {shorten(args)}" if args else name


register("tools", ToolsArg, _tools)
