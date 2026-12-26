"""equals, contains, not_contains, regex and number."""

import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from checks_support import load_error, run_check

from regressa.checks import regex_worker
from regressa.checks.regex_worker import RegexWorker
from regressa.checks.text import numbers_in


@pytest.mark.parametrize(
    ("expected", "output"),
    [
        ("yes", " yes\n"),
        (3, 3.0),
        (None, None),
        ({"a": [1, " x "]}, {"a": [1, "x"]}),
        ("42", 42),
        ("1.50", 1.5),
        ("true", True),
    ],
)
def test_equals_passes(expected: Any, output: Any) -> None:
    assert run_check("equals", expected, output).status == "passed"


@pytest.mark.parametrize(
    ("expected", "output", "detail"),
    [
        ("yes", "Yes", 'expected "yes", got "Yes"'),
        (1, True, "expected 1, got true"),
        (42, "42", 'expected 42, got "42"'),
        ("a", None, 'expected "a", got null'),
        ({"a": {"b": [1, 2]}}, {"a": {"b": [1, 3]}}, "at a.b.1: expected 2, got 3"),
        ({"a": 1}, {}, "missing `a`"),
        ({"x": {}}, {"x": {"b": 1}}, "at x: unexpected `b`"),
        ([1, 2], [1], "expected 2 items, got 1"),
        ([1], {"a": 1}, 'expected [1], got {"a": 1}'),
    ],
)
def test_equals_says_where_it_differs(expected: Any, output: Any, detail: str) -> None:
    outcome = run_check("equals", expected, output)
    assert (outcome.status, outcome.detail) == ("failed", detail)


def test_equals_shows_the_part_of_a_long_text_that_differs() -> None:
    detail = run_check("equals", "a" * 500 + " thirty days", "a" * 500 + " sixty days").detail
    assert "thirty" in detail and "sixty" in detail and len(detail) < 200


@pytest.mark.parametrize(
    ("arg", "output"),
    [
        ("30 Days", "within 30 days."),
        (["30", "DAYS"], "within 30 days."),
        ({"text": "Days", "case_sensitive": True}, "30 Days"),
        ("30", 30),
        ('say "hi"', ['they say "hi" back']),
        ("one\ntwo", {"passages": ["one\ntwo"]}),
    ],
)
def test_contains_passes(arg: Any, output: Any) -> None:
    assert run_check("contains", arg, output).status == "passed"
    assert run_check("not_contains", arg, output).status == "failed"


def test_contains_names_what_is_missing() -> None:
    outcome = run_check("contains", ["30", "refund", "shoes"], "30 days")
    assert (outcome.status, outcome.detail) == ("failed", 'does not contain "refund", "shoes"')


def test_not_contains_needs_all_of_them_absent() -> None:
    assert run_check("not_contains", ["refund", "sorry"], "30 days").status == "passed"
    outcome = run_check("not_contains", ["refund", "sorry"], "Sorry, no.")
    assert (outcome.status, outcome.detail) == ("failed", 'contains "sorry"')


def test_case_sensitive_applies_to_not_contains() -> None:
    assert run_check("not_contains", {"text": "TODO", "case_sensitive": True}, "todo").status == "passed"


@pytest.mark.parametrize("kind", ["contains", "not_contains"])
@pytest.mark.parametrize(
    ("arg", "message"),
    [
        (30, "needs text, not 30; put it in quotes"),
        (["a", True], "at text.1: needs text, not true; put it in quotes"),
        (None, "needs text, not null"),
        ("", "text is empty"),
        ([], "at least 1 item"),
        ({"text": "a", "case": True}, "at case: Extra inputs"),
        ({"case_sensitive": True}, "at text: Field required"),
    ],
)
def test_contains_rejects_bad_arguments(kind: str, arg: Any, message: str) -> None:
    assert message in load_error(kind, arg)


def test_regex_searches_anywhere() -> None:
    assert run_check("regex", r"\b\d+ days?\b", "within 30 days.").status == "passed"
    assert run_check("regex", r"^\{", {"é": 1}).status == "passed"
    outcome = run_check("regex", r"^\d+$", "30 days")
    assert (outcome.status, outcome.detail) == ("failed", r"nothing matches ^\d+$")


@pytest.mark.parametrize(
    ("arg", "message"),
    [("[a", "not a valid pattern: unterminated character set"), (3, "needs text, not 3"), ("", "is empty")],
)
def test_regex_rejects_bad_arguments(arg: Any, message: str) -> None:
    assert message in load_error("regex", arg)


def test_a_runaway_regex_is_stopped_and_the_next_one_works(monkeypatch: pytest.MonkeyPatch) -> None:
    worker = RegexWorker()
    monkeypatch.setattr(regex_worker, "_WORKER", worker)
    assert run_check("regex", "a", "a").status == "passed"
    monkeypatch.setattr(regex_worker, "SECONDS", 0.2)
    outcome = run_check("regex", r"(a|a)+$", "a" * 60 + "b")
    assert outcome.status == "errored" and "too long" in outcome.detail
    monkeypatch.setattr(regex_worker, "SECONDS", 30)
    assert run_check("regex", "a", "a").status == "passed"
    worker.close()


def test_regex_reports_a_helper_that_cannot_start(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: object, **kwargs: object) -> None:
        raise OSError("no more processes")

    monkeypatch.setattr(regex_worker, "_WORKER", RegexWorker())
    monkeypatch.setattr(subprocess, "Popen", refuse)
    outcome = run_check("regex", "a", "a")
    assert outcome.status == "errored" and "no more processes" in outcome.detail


def test_regex_reports_a_helper_that_died(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(regex_worker, "_WORKER", RegexWorker())
    monkeypatch.setattr(regex_worker, "_HELPER", "raise SystemExit(3)")
    outcome = run_check("regex", "a", "a")
    assert outcome.status == "errored" and "stopped" in outcome.detail


def test_regex_from_several_threads() -> None:
    barrier = threading.Barrier(4)

    def search(n: int) -> bool:
        barrier.wait()
        return run_check("regex", f"^{n}$", str(n)).status == "passed"

    with ThreadPoolExecutor(4) as pool:
        assert all(pool.map(search, range(4)))


@pytest.mark.parametrize(
    ("text", "numbers"),
    [
        ("costs $1,234.50 or -5", [1234.5, -5]),
        ("₹1,00,000 a year", [100000]),
        ("Rs.500, USD20", [500, 20]),
        ("from 10-20 on 2024-05-01", [10, 20, 2024, 5, 1]),
        ("a list: 1,2,3", [1, 2, 3]),
        ("\u22123 and -$4 and .5 and 1.5e3", [-3, -4, 0.5, 1500]),
        ("ends with 42.", [42]),
        ("1e999", []),
        ("none", []),
    ],
)
def test_finds_numbers_in_text(text: str, numbers: list[float]) -> None:
    assert list(numbers_in(text)) == numbers


def test_finding_numbers_in_a_long_run_of_digits_is_quick() -> None:
    start = time.perf_counter()
    numbers_in("1,111" * 20_000 + "9" * 100_000)
    assert time.perf_counter() - start < 5


@pytest.mark.parametrize(
    ("arg", "output"),
    [
        (42, "The answer is 42."),
        ({"value": 42, "tolerance": 0.1}, 42.1),
        ({"value": -3}, {"delta": -3}),
        (1234.5, "Total: 1,234.50"),
        ({"value": 40, "tolerance": 5}, "from 10 to 44"),
    ],
)
def test_number_passes(arg: Any, output: Any) -> None:
    assert run_check("number", arg, output).status == "passed"


@pytest.mark.parametrize(
    ("arg", "output", "detail"),
    [
        (42, "3 or 17", "expected 42, found 3, 17"),
        ({"value": 42, "tolerance": 0.5}, 43, "expected 42 (within 0.5), found 43"),
        (42, "no idea", "expected 42, found no number"),
        (123456789012, 123456789013, "expected 123456789012, found 123456789013"),
        (1, True, "expected 1, found no number"),
        (5, " ".join(map(str, range(100, 200))), "106, 107, and 92 more"),
    ],
)
def test_number_says_what_it_saw(arg: Any, output: Any, detail: str) -> None:
    outcome = run_check("number", arg, output)
    assert outcome.status == "failed" and detail in outcome.detail


@pytest.mark.parametrize(
    ("arg", "message"),
    [
        ("42", "at value: Input should be a valid number"),
        (True, "at value: Input should be a valid number"),
        ({"value": 1, "tolerance": -1}, "at tolerance: Input should be greater than or equal to 0"),
        ({"tolerance": 1}, "at value: Field required"),
        (float("nan"), "finite"),
    ],
)
def test_number_rejects_bad_arguments(arg: Any, message: str) -> None:
    assert message in load_error("number", arg)
