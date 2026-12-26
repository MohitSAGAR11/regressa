"""items: lists of results, fields or findings."""

from typing import Any

import pytest
from checks_support import load_error, run_check

from regressa.records import Counts

BUG_RULES = {"line": {"within": 3}}
BUG = {"file": "cart.py", "line": 12}


def counts(matched: int, extra: int, missed: int) -> Counts:
    return Counts(matched=matched, extra=extra, missed=missed)


def test_finds_plain_items_ignoring_case_order_and_extras() -> None:
    outcome = run_check("items", ["doc-1", "Doc-2"], ["doc-2 ", "doc-9", "DOC-1"])
    assert outcome.status == "passed"
    assert outcome.counts == counts(2, 1, 0)
    assert outcome.detail == '1 extra: "doc-9"'


def test_plain_items_are_not_matched_by_part_unless_asked() -> None:
    outcome = run_check("items", ["doc-1"], ["doc-12"])
    assert outcome.status == "failed" and outcome.counts == counts(0, 1, 1)
    assert outcome.detail == 'missed 1 of 1: "doc-1"; 1 extra: "doc-12"'
    arg = {"expected": ["within 30 days"], "match": "contains"}
    assert run_check("items", arg, ["Returns are accepted Within 30 days."]).status == "passed"


@pytest.mark.parametrize(
    ("line", "status"), [(12, "passed"), (15, "passed"), ("9", "passed"), (16, "failed"), (None, "failed")]
)
def test_matches_findings_on_file_and_nearby_line(line: Any, status: str) -> None:
    arg = {"expected": [BUG], "match": BUG_RULES}
    output = [{"file": "cart.py", "line": line, "title": "off by one"}]
    assert run_check("items", arg, output).status == status


def test_file_must_match_too() -> None:
    outcome = run_check("items", {"expected": [BUG], "match": BUG_RULES}, [{"file": "tax.py", "line": 12}])
    assert outcome.status == "failed" and outcome.counts == counts(0, 1, 1)


def test_plain_items_and_objects_never_match() -> None:
    assert run_check("items", [BUG], ["cart.py"]).counts == counts(0, 1, 1)
    assert run_check("items", ["cart.py"], [BUG]).counts == counts(0, 1, 1)


def test_each_reported_item_counts_once() -> None:
    first, second = {"file": "a", "line": 10}, {"file": "a", "line": 12}
    arg = {"expected": [first, second], "match": BUG_RULES}
    assert run_check("items", arg, [{"file": "a", "line": 11}]).counts == counts(1, 0, 1)


def test_pairs_items_so_that_most_match() -> None:
    # Taking the first match for line 10 would use up line 12, the only one close enough to line 15.
    arg = {"expected": [{"line": 10}, {"line": 15}], "match": BUG_RULES}
    assert run_check("items", arg, [{"line": 12}, {"line": 8}]).counts == counts(2, 0, 0)


def test_repeating_a_finding_counts_as_extra() -> None:
    arg = {"expected": [BUG], "allow_extra": False}
    outcome = run_check("items", arg, [BUG, BUG])
    assert outcome.status == "failed" and outcome.counts == counts(1, 1, 0)


def test_forbidden_items_fail_even_when_extras_are_allowed() -> None:
    arg = {"expected": [BUG], "forbidden": [{"file": "tax.py", "line": 40}], "match": BUG_RULES}
    assert run_check("items", arg, [BUG, {"file": "tax.py", "line": 50}]).status == "passed"
    outcome = run_check("items", arg, [BUG, {"file": "tax.py", "line": 41}])
    assert outcome.status == "failed" and outcome.counts == counts(1, 1, 0)
    assert outcome.detail == '1 forbidden: {"file": "tax.py", "line": 41}'


def test_an_item_that_is_expected_is_never_forbidden() -> None:
    arg = {"expected": [{"line": 10}], "forbidden": [{"line": 14}], "match": BUG_RULES}
    assert run_check("items", arg, [{"line": 12}]).status == "passed"
    outcome = run_check("items", arg, [{"line": 13}, {"line": 11}])
    assert outcome.status == "failed" and '1 forbidden: {"line": 13}' in outcome.detail


def test_optional_items_count_neither_way() -> None:
    arg = {"expected": ["a"], "optional": ["b", "c"], "allow_extra": False}
    outcome = run_check("items", arg, ["b", "a"])
    assert outcome.status == "passed" and outcome.counts == counts(1, 0, 0)
    assert run_check("items", arg, ["a", "d"]).status == "failed"


def test_an_expected_match_wins_over_an_optional_one() -> None:
    arg = {"expected": [{"line": 10}], "optional": [{"line": 12}], "match": BUG_RULES}
    assert run_check("items", arg, [{"line": 12}]).counts == counts(1, 0, 0)


def test_recall_and_precision_limits() -> None:
    arg = {"expected": ["a", "b", "c"], "min_recall": 0.6, "min_precision": 0.5}
    assert run_check("items", arg, ["a", "b", "x", "y"]).status == "passed"
    assert run_check("items", arg, ["a", "x"]).status == "failed"
    outcome = run_check("items", arg, ["a", "b", "x", "y", "z"])
    assert outcome.status == "failed" and "precision 0.40 is under 0.5" in outcome.detail


@pytest.mark.parametrize("limit", [{"allow_extra": False}, {"min_precision": 0.5}])
def test_nothing_expected_means_nothing_reported(limit: dict[str, Any]) -> None:
    arg = {"expected": [], "match": BUG_RULES, **limit}
    clean = run_check("items", arg, [])
    assert clean.status == "passed" and clean.counts == counts(0, 0, 0)
    noisy = run_check("items", arg, [BUG])
    assert noisy.status == "failed" and noisy.counts == counts(0, 1, 0)


def test_extras_are_counted_even_when_allowed() -> None:
    outcome = run_check("items", [], ["x"])
    assert outcome.status == "passed" and outcome.counts == counts(0, 1, 0)


def test_one_rule_for_every_field_and_one_for_a_single_field() -> None:
    arg = {"expected": [{"title": "off by one", "file": "cart"}], "match": "contains"}
    found = {"title": "An off by one error", "file": "src/cart.py"}
    assert run_check("items", arg, [found]).status == "passed"
    mixed = {"expected": [{"title": "off", "line": 3}], "match": {"*": "contains", "line": {"within": 1}}}
    assert run_check("items", mixed, [{"title": "off by one", "line": 4}]).status == "passed"
    assert run_check("items", mixed, [{"title": "off by one", "line": 30}]).status == "failed"
    assert run_check("items", {"expected": [10], "match": {"within": 1}}, [11]).status == "passed"


@pytest.mark.parametrize(
    ("expected", "actual", "same"),
    [
        (12, "12", True),
        (1, 1.0, True),
        ("ACME", "Acme ", True),
        (None, None, True),
        ("a", None, False),
        ([1, 2], [1, 2], True),
        ([1, 2], [2, 1], False),
        ({"b": 1}, {"b": 1}, True),
        (True, "true", True),
    ],
)
def test_exact_fields(expected: Any, actual: Any, same: bool) -> None:
    assert (run_check("items", [{"k": expected}], [{"k": actual}]).status == "passed") is same


def test_a_missing_field_is_like_null() -> None:
    assert run_check("items", [{"name": "x", "vat": None}], [{"name": "x"}]).status == "passed"
    assert run_check("items", {"expected": [{"a": "u"}], "match": "contains"}, [{"b": 1}]).status == "failed"


def test_reads_a_list_out_of_text() -> None:
    assert run_check("items", ["a"], 'As in [1], {"n": [2]}: ["a", "b"]').status == "passed"


@pytest.mark.parametrize(
    ("output", "detail"),
    [
        ({"results": ["a"], "n": 1}, "expected a list, got an object; add `path: results`"),
        ({"n": 1}, "expected a list, got an object"),
        ("no findings", "expected a list, got text without one"),
        (None, "expected a list, got null"),
        (3, "expected a list, got 3"),
    ],
)
def test_output_that_is_not_a_list_misses_everything(output: Any, detail: str) -> None:
    outcome = run_check("items", ["a", "b"], output)
    assert outcome.status == "failed" and outcome.detail == detail and outcome.counts == counts(0, 0, 2)


def test_long_lists_are_cut_in_the_detail() -> None:
    detail = run_check("items", [], [f"item {n} " + "x" * 300 for n in range(50)]).detail
    assert detail.startswith("50 extra: ") and "and 45 more" in detail and len(detail) < 700


def test_inputs_are_not_changed() -> None:
    output = [{"line": 1}]
    run_check("items", {"expected": [{"line": 1}]}, output)
    assert output == [{"line": 1}]


@pytest.mark.parametrize(
    ("arg", "message"),
    [
        ("a", "needs a list"),
        (None, "needs a list"),
        ({"allow_extra": False}, "at expected: Field required"),
        ([[]], "an item is text, a number or an object, not []"),
        ([None], "not null"),
        ([{}], "not {}"),
        ([False], "not false; put it in quotes"),
        ({"expected": ["a"], "min_recall": 2}, "at min_recall"),
        ({"expected": ["a"], "min_precision": -1}, "at min_precision"),
        ({"expected": ["a"], "match": "fuzzy"}, "exact, contains or {within: 3}"),
        ({"expected": [{"a": 1}], "match": {"a": {"within": "x"}}}, "exact, contains or {within: 3}"),
        ({"expected": [{"line": 1}], "match": {"lnie": {"within": 3}}}, "no item has a field `lnie`"),
        ({"expected": ["a"], "match": {"line": {"within": 3}}}, "no item has a field `line`"),
        ({"expected": [{"line": "x"}], "match": BUG_RULES}, '`within` needs a number, not "x"'),
        ({"expected": ["x"], "match": {"within": 3}}, '`within` needs a number, not "x"'),
        ({"expected": ["a"], "optonal": []}, "at optonal: Extra inputs"),
    ],
)
def test_rejects_bad_arguments(arg: Any, message: str) -> None:
    assert message in load_error("items", arg)
