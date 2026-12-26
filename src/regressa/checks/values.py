"""Comparing, showing and finding JSON values. Shared by several checks."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Sequence
from typing import Annotated

from pydantic import BeforeValidator, JsonValue
from pydantic_core import PydanticCustomError

SHOWN_CHARS = 100
_BRACKET = re.compile(r"[{\[]")


def bad_argument(message: str) -> PydanticCustomError:
    """For validators. A ValueError would be shown with "Value error," in front."""
    return PydanticCustomError("check", "{message}", {"message": message})


def _quoted(value: object) -> object:
    if not isinstance(value, str):
        raise bad_argument(f"needs text, not {json.dumps(value, default=str)}; put it in quotes")
    if not value:
        raise bad_argument("text is empty")
    return value


Text = Annotated[str, BeforeValidator(_quoted)]
"""Non-empty text. YAML reads an unquoted 30 or yes as a number or true, which the message explains."""


def shorten(value: JsonValue, limit: int = SHOWN_CHARS) -> str:
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= limit else f"{text[:limit]}..."


def fold(value: str) -> str:
    return value.strip().casefold()


def as_number(value: JsonValue) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def is_close(a: float, b: float, tolerance: float) -> bool:
    """Inclusive, so that 42.1 is within 0.1 of 42 despite rounding."""
    return abs(a - b) <= tolerance + 4 * math.ulp(max(abs(a), abs(b)))


def difference(expected: JsonValue, actual: JsonValue, at: str = "") -> str | None:
    """Where two values first differ, or None. Whitespace around text is ignored."""
    if isinstance(expected, dict) and isinstance(actual, dict):
        return _object_difference(expected, actual, at)
    if isinstance(expected, list) and isinstance(actual, list):
        if len(expected) != len(actual):
            return f"{_where(at)}expected {len(expected)} items, got {len(actual)}"
        pairs = zip(expected, actual, strict=True)
        found = (difference(e, a, _join(at, n)) for n, (e, a) in enumerate(pairs))
        return next((text for text in found if text), None)
    if _same_scalar(expected, actual):
        return None
    if isinstance(expected, str) and isinstance(actual, str):
        expected, actual = _around_difference(expected.strip(), actual.strip())
    return f"{_where(at)}expected {shorten(expected)}, got {shorten(actual)}"


def json_values(text: str) -> list[JsonValue]:
    """The value the text consists of, or else every object and array in it, in order."""
    try:
        return [json.loads(text)]
    except (json.JSONDecodeError, RecursionError):
        pass
    decoder = json.JSONDecoder()
    found: list[JsonValue] = []
    end = 0
    while bracket := _BRACKET.search(text, end):
        start = bracket.start()
        try:
            value, end = decoder.raw_decode(text, start)
        except json.JSONDecodeError as err:
            # Go on from the mistake, so that parts of a broken object are not taken for the answer.
            end = max(err.pos, start + 1)
        except RecursionError:
            break
        else:
            found.append(value)
    return found


def largest(values: Sequence[JsonValue]) -> JsonValue:
    """The one most likely to be the answer when there is also a [1] or {name} in the text."""
    return max(values, key=lambda value: len(json.dumps(value)))


def best_pairs(scores: list[list[float]]) -> dict[int, int]:
    """Row to column, each used once, with the highest total score. Zero means not allowed."""
    if not scores or not scores[0]:
        return {}
    # Imported late because SciPy is slow to load and most projects never need it.
    from scipy.optimize import linear_sum_assignment  # type: ignore[import-untyped]

    rows, columns = linear_sum_assignment(scores, maximize=True)
    return {int(row): int(col) for row, col in zip(rows, columns, strict=True) if scores[row][col] > 0}


def _object_difference(expected: dict[str, JsonValue], actual: dict[str, JsonValue], at: str) -> str | None:
    missing = next((key for key in expected if key not in actual), None)
    if missing is not None:
        return f"{_where(at)}missing `{missing}`"
    unexpected = next((key for key in actual if key not in expected), None)
    if unexpected is not None:
        return f"{_where(at)}unexpected `{unexpected}`"
    found = (difference(value, actual[key], _join(at, key)) for key, value in expected.items())
    return next((text for text in found if text), None)


def _same_scalar(a: JsonValue, b: JsonValue) -> bool:
    if isinstance(a, str) and isinstance(b, str):
        return a.strip() == b.strip()
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    return a == b


def _around_difference(a: str, b: str) -> tuple[str, str]:
    same = next((n for n, (x, y) in enumerate(zip(a, b, strict=False)) if x != y), min(len(a), len(b)))
    start = same - SHOWN_CHARS // 3
    return (f"...{a[start:]}", f"...{b[start:]}") if start > 0 else (a, b)


def _join(at: str, key: str | int) -> str:
    return f"{at}.{key}" if at else str(key)


def _where(at: str) -> str:
    return f"at {at}: " if at else ""
