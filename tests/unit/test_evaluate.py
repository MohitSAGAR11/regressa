"""Scoring one trial, with check kinds made up for these tests."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from pydantic import JsonValue

from regressa.checks.base import KINDS, CheckContext, Judge, JudgeAnswer, Outcome, failed, passed, register
from regressa.checks.evaluate import evaluate, find_path, rescore
from regressa.config.models import AppConfig, Case, CheckSpec, Config
from regressa.errors import LimitReached
from regressa.records import CheckResult, Counts, Trial, TrialKey, TrialStatus
from regressa.trace.events import Event, StepEvent

CONFIG = Config(app=AppConfig(run="x"), steps=("retrieve", "answer"))
ROOT = Path("root")


@pytest.fixture(autouse=True)
def kinds() -> Iterator[None]:
    def is_same(arg: Any, ctx: CheckContext) -> Outcome:
        return passed(counts=Counts(matched=1, extra=0, missed=0)) if arg == ctx.output else failed("differs")

    def breaks(arg: Any, ctx: CheckContext) -> Outcome:
        raise KeyError(arg)

    def stops(arg: Any, ctx: CheckContext) -> Outcome:
        raise LimitReached("used up")

    def asks(arg: str, ctx: CheckContext) -> Outcome:
        assert ctx.judge
        return passed(ctx.judge.ask(arg, ctx.text, "").reason)

    def has_file(arg: str, ctx: CheckContext) -> Outcome:
        assert ctx.workspace
        return passed() if (ctx.workspace / arg).exists() else failed(f"no {arg}")

    before = dict(KINDS)
    register("t_same", Any, is_same)
    register("t_breaks", Any, breaks)
    register("t_stops", Any, stops)
    register("t_asks", str, asks)
    register("t_file", str, has_file, needs_workspace=True)
    yield
    KINDS.clear()
    KINDS.update(before)


def spec(kind: str, arg: Any, **more: Any) -> CheckSpec:
    return CheckSpec(kind=kind, arg=arg, **more)


def case(*checks: CheckSpec, workspace: str | None = None) -> Case:
    return Case(id="one", input={"q": 1}, checks=checks, workspace=workspace)


def score(
    checked: Case,
    output: JsonValue = "yes",
    *,
    events: tuple[Event, ...] = (),
    status: TrialStatus = "ok",
    workspace: Path | None = None,
    judge: Judge | None = None,
) -> tuple[CheckResult, ...]:
    return evaluate(
        checked, status, output, events, config=CONFIG, project_root=ROOT, workspace=workspace, judge=judge
    )


def test_checks_the_final_answer_unless_told_otherwise() -> None:
    checked = case(spec("t_same", "yes"), spec("t_same", ["p"], at="retrieve", name="passage found"))
    first, second = score(checked, events=(StepEvent(step="retrieve", output=["p"]),))
    assert (first.index, first.step, first.status) == (0, "answer", "passed")
    assert first.counts == Counts(matched=1, extra=0, missed=0)
    assert (second.index, second.step, second.name) == (1, "retrieve", "passage found")
    assert second.status == "passed"


def test_names_say_what_is_checked() -> None:
    long = score(case(spec("t_same", "yes"), spec("t_same", {"a": "b" * 200})))
    assert long[0].name == "t_same: yes"
    assert long[1].name.startswith('t_same: {"a": "bbb') and len(long[1].name) <= 80


def test_a_missing_step_fails() -> None:
    checked = case(spec("t_same", 1, at="retrieve"), spec("t_same", "yes"))
    missing, answered = score(checked)
    assert (missing.status, missing.detail) == ("failed", "step `retrieve` was not reported")
    assert answered.status == "passed"
    crashed = score(checked, None, status="failed")
    assert [c.detail for c in crashed] == [f"step `{s}` was not reported" for s in ("retrieve", "answer")]


def test_nothing_is_scored_after_an_outage() -> None:
    assert score(case(spec("t_same", "yes")), status="errored") == ()


@pytest.mark.parametrize(
    ("path", "expected"),
    [("items.1.name", "b"), ("items", [{"name": "a"}, {"name": "b"}]), ("2024", "year"), ("a.b", None)],
)
def test_path_selects_part_of_the_output(path: str, expected: Any) -> None:
    value: JsonValue = {"items": [{"name": "a"}, {"name": "b"}], "2024": "year", "a": {"b": None}}
    assert find_path(value, path) == expected


@pytest.mark.parametrize(
    ("value", "path", "message"),
    [
        ({"items": [1]}, "items.1", "`items.1` is not in the output of `answer`: `items` has 1 entry"),
        ({"items": [1, 2]}, "items.x", "`items` is a list of 2 entries, so it needs a number, not `x`"),
        ({"a": {"b": 1}}, "a.c.d", "`a` has no `c`, only: b"),
        ("text", "a", "the output is text, not an object"),
        ({"a": 5}, "a.b", "`a` is a number, not an object"),
        ({}, "a", "the output has no `a`; it is empty"),
    ],
)
def test_a_missing_path_fails(value: JsonValue, path: str, message: str) -> None:
    result = score(case(spec("t_same", 1, path=path)), value)[0]
    assert result.status == "failed" and message in result.detail


def test_a_broken_check_is_not_the_apps_fault() -> None:
    broken, unknown = score(case(spec("t_breaks", "x"), spec("t_unknown", 1)))
    assert broken.status == "errored" and "KeyError: 'x'" in broken.detail
    assert unknown.status == "errored" and "unknown check `t_unknown`" in unknown.detail


def test_a_used_up_limit_is_passed_on() -> None:
    with pytest.raises(LimitReached):
        score(case(spec("t_stops", 1)))


class Yes:
    def ask(self, question: str, output: str, context: str) -> JudgeAnswer:
        return JudgeAnswer(reason=f"{question} {output}", passed=True)


def test_rescoring_keeps_what_it_cannot_repeat(tmp_path: Path) -> None:
    (tmp_path / "made").touch()
    before = case(spec("t_file", "made"), spec("t_same", "no"), workspace="w")
    results = score(before, workspace=tmp_path)
    trial = Trial(
        key=TrialKey(side="base", case_id="one", trial=0), status="ok", output="yes", checks=results
    )
    assert [c.status for c in results] == ["passed", "failed"]
    assert len(score(before)) == 1
    after = case(
        spec("t_same", "yes"),
        spec("t_file", "made"),
        spec("t_file", "other"),
        spec("t_asks", "polite?"),
        workspace="w",
    )
    again = rescore(trial, after, config=CONFIG, project_root=ROOT, judge=Yes())
    assert [(c.index, c.status) for c in again.checks] == [
        (0, "passed"),
        (1, "passed"),
        (2, "errored"),
        (3, "passed"),
    ]
    assert "run it again" in again.checks[2].detail and again.checks[3].detail == "polite? yes"
    assert trial.checks == results


def test_a_workspace_kind_still_runs_for_a_case_without_one() -> None:
    result = score(case(spec("t_file", "x")))[0]
    assert result.status == "errored"
