r"""Checks on text and single values.

- equals: "refund"                # any JSON value; whitespace around text is ignored
- contains: "30 days"             # ignores upper and lower case
- contains: ["30 days", "shoes"]  # all of them
- not_contains: { text: "TODO", case_sensitive: true }
- regex: '\b\d+ days\b'          # found anywhere; start with (?i) to ignore case
- number: { value: 42, tolerance: 0.5 }

`contains` also looks at each text inside a list or object, so quotes and line
breaks need no escaping. `number` passes if any number in the output matches.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterator
from typing import Annotated, Any

from pydantic import AfterValidator, Field, JsonValue, field_validator, model_validator

from regressa.checks import regex_worker
from regressa.checks.base import CheckContext, Outcome, errored, failed, passed, register
from regressa.checks.values import Text, bad_argument, difference, is_close, shorten
from regressa.model import Frozen

NUMBERS_SHOWN = 8


def _equals(expected: JsonValue, ctx: CheckContext) -> Outcome:
    found = difference(expected, ctx.output)
    if found and isinstance(expected, str) and not isinstance(ctx.output, str):
        # An app that prints 42 is read as a number, so read "42" in the same way.
        found = None if _same_when_parsed(expected, ctx.output) else found
    return failed(found) if found else passed()


def _same_when_parsed(expected: str, output: JsonValue) -> bool:
    try:
        return difference(json.loads(expected), output) is None
    except json.JSONDecodeError:
        return False


class ContainsArg(Frozen):
    text: tuple[Text, ...] = Field(min_length=1)
    case_sensitive: bool = False

    @model_validator(mode="before")
    @classmethod
    def _short_form(cls, value: Any) -> Any:
        return value if isinstance(value, dict) else {"text": value}

    @field_validator("text", mode="before")
    @classmethod
    def _one_or_many(cls, value: Any) -> Any:
        return value if isinstance(value, (list, tuple)) else (value,)

    def found_in(self, ctx: CheckContext) -> tuple[str, ...]:
        places = tuple(self._fold(text) for text in (ctx.text, *_texts(ctx.output)))
        return tuple(t for t in self.text if any(self._fold(t) in place for place in places))

    def _fold(self, text: str) -> str:
        return text if self.case_sensitive else text.casefold()


def _texts(value: JsonValue) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, (list, dict)):
        for item in value.values() if isinstance(value, dict) else value:
            yield from _texts(item)


def _contains(arg: ContainsArg, ctx: CheckContext) -> Outcome:
    found = arg.found_in(ctx)
    missing = [text for text in arg.text if text not in found]
    return failed(f"does not contain {_listed(missing)}") if missing else passed()


def _not_contains(arg: ContainsArg, ctx: CheckContext) -> Outcome:
    found = arg.found_in(ctx)
    return failed(f"contains {_listed(found)}") if found else passed()


def _listed(texts: list[str] | tuple[str, ...]) -> str:
    return ", ".join(shorten(text) for text in texts)


def _valid_pattern(pattern: str) -> str:
    try:
        re.compile(pattern)
    except (re.error, OverflowError, RecursionError) as err:
        raise bad_argument(f"not a valid pattern: {err}") from err
    return pattern


def _regex(pattern: str, ctx: CheckContext) -> Outcome:
    try:
        found = regex_worker.matches(pattern, ctx.text)
    except TimeoutError:
        return errored(f"the pattern took too long (over {regex_worker.SECONDS:g} s); simplify {pattern}")
    except OSError as err:
        return errored(f"could not run the pattern: {err}")
    return passed() if found else failed(f"nothing matches {pattern}")


class NumberArg(Frozen):
    value: float = Field(strict=True, allow_inf_nan=False)
    tolerance: float = Field(default=0, ge=0, strict=True, allow_inf_nan=False)

    @model_validator(mode="before")
    @classmethod
    def _short_form(cls, value: Any) -> Any:
        return value if isinstance(value, dict) else {"value": value}


_NUMBER = re.compile(
    r"""
    (?P<sign>(?<![\w)])[-\u2212][$€£₹]?)?      # not the dash in 10-20
    (?P<digits>
        \d{1,3}(?:,\d{3})+(?![\d,]) (?:\.\d+)?         # 1,234.5
      | \d{1,2}(?:,\d{2})+,\d{3}(?![\d,]) (?:\.\d+)?   # 1,00,000
      | \d+(?:\.\d+)?
      | (?<![\w.])\.\d+
    )
    (?P<exponent>[eE][-+]?\d+)?
    """,
    re.VERBOSE,
)


def numbers_in(text: str) -> tuple[float, ...]:
    """Every number, with 1,234.5 read as one. A decimal comma, as in 3,5, is not understood."""
    found = (
        float(f"{'-' if m['sign'] else ''}{m['digits'].replace(',', '')}{m['exponent'] or ''}")
        for m in _NUMBER.finditer(text)
    )
    return tuple(number for number in found if math.isfinite(number))


def _number(arg: NumberArg, ctx: CheckContext) -> Outcome:
    seen = numbers_in(ctx.text)
    if any(is_close(number, arg.value, arg.tolerance) for number in seen):
        return passed()
    within = f" (within {_plain(arg.tolerance)})" if arg.tolerance else ""
    shown = ", ".join(_plain(number) for number in seen[:NUMBERS_SHOWN]) or "no number"
    more = f", and {len(seen) - NUMBERS_SHOWN} more" if len(seen) > NUMBERS_SHOWN else ""
    return failed(f"expected {_plain(arg.value)}{within}, found {shown}{more}")


def _plain(number: float) -> str:
    return str(int(number)) if number.is_integer() and abs(number) < 1e15 else str(number)


register("equals", JsonValue, _equals)
register("contains", ContainsArg, _contains)
register("not_contains", ContainsArg, _not_contains)
register("regex", Annotated[Text, AfterValidator(_valid_pattern)], _regex)
register("number", NumberArg, _number)
