"""items: compares a list with the items that should be in it.

Search results, where the passages must be found and extra ones are fine:

- items: ["returns-policy", "shipping"]
- items: { expected: ["within 30 days"], match: contains }

A code reviewer, where line numbers may be a little off and noise matters:

- items:
    expected:
      - { file: src/cart.py, line: 12 }
    optional:                              # fine to report, fine to leave out
      - { file: src/cart.py, line: 30 }
    forbidden:                             # correct code that looks wrong
      - { file: src/tax.py, line: 40 }
    match: { line: { within: 3 } }
    min_recall: 1                          # share of expected items found
    min_precision: 0.5                     # share of reported items that were expected
    allow_extra: true

An item that is text or a number is compared as a whole. An object is compared on
the fields written here; other fields of the output are ignored. Rules in `match`:

- exact (default): the same, ignoring case and whitespace around it; 12 and "12" are the same
- contains: the output's text contains the expected text, ignoring case
- {within: 3}: numbers at most 3 apart

`match: contains` applies to everything and `match: {line: ...}` to one field;
"*" is the rule for all fields not named. Each item is matched at most once, in the
way that finds the most expected items, so repeating a finding makes it an extra.
`expected: []` with `allow_extra: false` says that nothing should be reported.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import Annotated, Any, Literal

from pydantic import BeforeValidator, Field, JsonValue, model_validator

from regressa.checks.base import CheckContext, Outcome, as_text, failed, passed, register
from regressa.checks.values import (
    as_number,
    bad_argument,
    best_pairs,
    difference,
    fold,
    is_close,
    json_values,
    largest,
    shorten,
)
from regressa.model import Frozen
from regressa.records import Counts

SHOWN = 5
EVERY_FIELD = "*"
ROUNDING = 1e-9


class Within(Frozen):
    within: float = Field(ge=0, strict=True, allow_inf_nan=False)


def _is_rule(value: object) -> bool:
    if isinstance(value, dict):
        limit = value.get("within")
        return (
            set(value) == {"within"}
            and isinstance(limit, (int, float))
            and not isinstance(limit, bool)
            and limit >= 0
        )
    return isinstance(value, Within) or value in ("exact", "contains")


def _rule(value: object) -> object:
    if not _is_rule(value):
        raise bad_argument("a rule is exact, contains or {within: 3}")
    return value


def _item(value: object) -> object:
    if value is None or value == {} or isinstance(value, (bool, list)):
        hint = "; put it in quotes" if isinstance(value, bool) else ""
        raise bad_argument(f"an item is text, a number or an object, not {shorten(value)}{hint}")
    return value


Rule = Annotated[Literal["exact", "contains"] | Within, BeforeValidator(_rule)]
Item = Annotated[JsonValue, BeforeValidator(_item)]


class ItemsArg(Frozen):
    expected: tuple[Item, ...]
    optional: tuple[Item, ...] = ()
    forbidden: tuple[Item, ...] = ()
    match: dict[str, Rule] = Field(default_factory=dict)
    allow_extra: bool = True
    min_recall: float = Field(default=1, ge=0, le=1)
    min_precision: float | None = Field(default=None, ge=0, le=1)

    @model_validator(mode="before")
    @classmethod
    def _short_forms(cls, value: Any) -> Any:
        if isinstance(value, list):
            return {"expected": value}
        if not isinstance(value, dict):
            raise bad_argument("needs a list of expected items, or {expected: [...]}")
        match = value.get("match")
        one_rule = "match" in value and (not isinstance(match, dict) or _is_rule(match))
        return {**value, "match": {EVERY_FIELD: match}} if one_rule else value

    @model_validator(mode="after")
    def _rules_fit(self) -> ItemsArg:
        items = (*self.expected, *self.optional, *self.forbidden)
        fields = {EVERY_FIELD}.union(*(item for item in items if isinstance(item, dict)))
        unused = next((name for name in self.match if name not in fields), None)
        if items and unused is not None:
            raise bad_argument(f"`match`: no item has a field `{unused}`")
        for value, rule in (pair for item in items for pair in self.rules_for(item)):
            if isinstance(rule, Within) and value is not None and as_number(value) is None:
                raise bad_argument(f"`within` needs a number, not {shorten(value)}")
        return self

    def rules_for(self, item: JsonValue) -> Iterator[tuple[JsonValue, Rule]]:
        everything = self.match.get(EVERY_FIELD, "exact")
        if isinstance(item, dict):
            yield from ((value, self.match.get(name, everything)) for name, value in item.items())
        else:
            yield item, everything


def _items(arg: ItemsArg, ctx: CheckContext) -> Outcome:
    reported = _as_list(ctx.output)
    if reported is None:
        counts = Counts(matched=0, extra=0, missed=len(arg.expected))
        return failed(f"expected a list, got {_not_a_list(ctx.output)}", counts)
    pairs = _pair(arg, reported)
    missed = [item for n, item in enumerate(arg.expected) if n not in pairs]
    left = [item for n, item in enumerate(reported) if n not in pairs.values()]
    forbidden = [item for item in left if any(_closeness(arg, f, item) for f in arg.forbidden)]
    counts = Counts(matched=len(arg.expected) - len(missed), extra=len(left), missed=len(missed))
    problems = _broken_limits(arg, counts)
    detail = "; ".join(
        [
            *_listed(f"missed {len(missed)} of {len(arg.expected)}", missed),
            *_listed(f"{len(forbidden)} forbidden", _known_fields(arg, forbidden)),
            *_listed(
                f"{len(left) - len(forbidden)} extra",
                _known_fields(arg, [item for item in left if item not in forbidden]),
            ),
            *problems,
        ]
    )
    fine = not forbidden and not problems and _recall(counts) >= arg.min_recall - ROUNDING
    return passed(detail, counts) if fine and (arg.allow_extra or not left) else failed(detail, counts)


def _broken_limits(arg: ItemsArg, counts: Counts) -> list[str]:
    reported = counts.matched + counts.extra
    precision = counts.matched / reported if reported else 1.0
    if arg.min_precision is None or precision >= arg.min_precision - ROUNDING:
        return []
    return [f"precision {precision:.2f} is under {arg.min_precision:g}"]


def _recall(counts: Counts) -> float:
    wanted = counts.matched + counts.missed
    return counts.matched / wanted if wanted else 1.0


def _pair(arg: ItemsArg, reported: Sequence[JsonValue]) -> dict[int, int]:
    """Expected, then optional, items by number, to the number of the reported item they match.

    An expected match outweighs any number of optional ones, and those outweigh
    being closer, which only decides between otherwise equal pairings.
    """
    wanted = (*arg.expected, *arg.optional)
    step = min(len(wanted), len(reported)) + 1
    weights = [step * step if n < len(arg.expected) else step for n in range(len(wanted))]
    closeness = [[_closeness(arg, item, other) for other in reported] for item in wanted]
    return best_pairs(
        [[close and close + weight for close in row] for row, weight in zip(closeness, weights, strict=True)]
    )


def _closeness(arg: ItemsArg, item: JsonValue, other: JsonValue) -> float:
    """0 when they do not match, up to 1 when they are the same."""
    if isinstance(item, dict):
        if not isinstance(other, dict):
            return 0
        others = [other.get(name) for name in item]
    else:
        others = [other]
    pairs = zip(arg.rules_for(item), others, strict=True)
    scores = [_compare(value, actual, rule) for (value, rule), actual in pairs]
    return sum(scores) / len(scores) if all(scores) else 0


def _compare(expected: JsonValue, actual: JsonValue, rule: Rule) -> float:
    if expected is None or actual is None:
        return float(expected is actual)
    if isinstance(rule, Within):
        a, b = as_number(expected), as_number(actual)
        if a is None or b is None or not is_close(a, b, rule.within):
            return 0
        return 1 - abs(a - b) / (rule.within + 1)
    if rule == "contains":
        return float(fold(as_text(expected)) in fold(as_text(actual)))
    if difference(expected, actual) is None:
        return 1
    nested = isinstance(expected, (list, dict)) or isinstance(actual, (list, dict))
    return float(not nested and fold(as_text(expected)) == fold(as_text(actual)))


def _as_list(output: JsonValue) -> list[JsonValue] | None:
    if isinstance(output, str):
        lists = [value for value in json_values(output) if isinstance(value, list)]
        output = largest(lists) if lists else None
    return output if isinstance(output, list) else None


def _not_a_list(output: JsonValue) -> str:
    if isinstance(output, dict):
        name = next((key for key, value in output.items() if isinstance(value, list)), None)
        return "an object" + (f"; add `path: {name}`" if name else "")
    return "text without one" if isinstance(output, str) else shorten(output)


def _known_fields(arg: ItemsArg, items: Sequence[JsonValue]) -> list[JsonValue]:
    """Only the fields that are compared, as findings can carry paragraphs of text."""
    entries = (*arg.expected, *arg.optional, *arg.forbidden)
    names = dict.fromkeys(name for entry in entries if isinstance(entry, dict) for name in entry)
    return [
        ({n: item[n] for n in names if n in item} or item) if isinstance(item, dict) else item
        for item in items
    ]


def _listed(title: str, items: Sequence[JsonValue]) -> list[str]:
    if not items:
        return []
    more = f", and {len(items) - SHOWN} more" if len(items) > SHOWN else ""
    return [f"{title}: {', '.join(shorten(item) for item in items[:SHOWN])}{more}"]


register("items", ItemsArg, _items)
