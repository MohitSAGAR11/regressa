"""Choosing judged outputs for a person to label, and comparing the two."""

from collections import Counter
from typing import Any

import pytest

from regressa.checks.calibration import Agreement, Sample, agreement, pick
from regressa.config.models import AppConfig, Case, CheckSpec, Config, JudgeConfig
from regressa.records import CheckResult, CheckStatus, Run, Trial, TrialKey, VersionInfo
from regressa.store.repository import Label
from regressa.trace.events import StepEvent

CONFIG = Config(app=AppConfig(run="x"), steps=("find", "answer"), judge=JudgeConfig(model="m"))
JUDGE = CheckSpec(kind="judge", arg="Is it polite?")


def make_case(case_id: str = "one", *checks: CheckSpec) -> Case:
    return Case(id=case_id, input={"q": case_id}, checks=checks or (JUDGE,))


def judged(
    case_id: str, trial: int, status: CheckStatus, output: Any, *, step: str = "answer", index: int = 0
) -> Trial:
    return Trial(
        key=TrialKey(side="candidate", case_id=case_id, trial=trial),
        status="ok",
        output=output,
        checks=(CheckResult(index=index, step=step, kind="judge", name="j", status=status, detail="why"),),
    )


def make_run(cases: tuple[Case, ...], trials: tuple[Trial, ...], run_id: str = "r1") -> Run:
    versions = (VersionInfo(side="candidate", label="working copy"),)
    return Run(id=run_id, created_at="t", config=CONFIG, cases=cases, versions=versions, trials=trials)


def many(cases: int = 6, trials: int = 10, passing: int = 8) -> Run:
    """Every output differs. In each case the judge passes the first `passing` trials."""
    names = [f"c{n}" for n in range(cases)]
    results = tuple(
        judged(name, n, "passed" if n < passing else "failed", f"{name} {n}")
        for name in names
        for n in range(trials)
    )
    return make_run(tuple(make_case(name) for name in names), results)


def verdicts(run: Run, samples: tuple[Sample, ...]) -> Counter[str]:
    status = {trial.key: trial.checks[0].status for trial in run.trials}
    return Counter(status[sample.key] for sample in samples)


def test_picks_are_balanced_spread_and_repeatable() -> None:
    run = many()
    samples = pick([run], {}, 12, seed=1)
    assert verdicts(run, samples) == {"passed": 6, "failed": 6}
    assert Counter(s.key.case_id for s in samples) == {f"c{n}": 2 for n in range(6)}
    assert samples == pick([run], {}, 12, seed=1) != pick([run], {}, 12, seed=2)


def test_order_does_not_give_the_verdict_away() -> None:
    run = many()
    status = {trial.key: trial.checks[0].status for trial in run.trials}
    orders = {tuple(status[s.key] for s in pick([run], {}, 6, seed=seed)) for seed in range(8)}
    assert len(orders) > 4


def test_takes_what_there_is() -> None:
    run = many(cases=1, trials=3, passing=3)
    assert len(pick([run], {}, 50)) == 3
    assert pick([run], {}, 0) == () == pick([], {}, 5)


def test_a_sample_shows_what_the_judge_saw_but_not_what_it_said() -> None:
    spec = CheckSpec(kind="judge", arg={"question": "Is it?", "context": True}, at="find", path="hits.0.text")
    trial = judged("one", 0, "passed", "final", step="find", index=1).model_copy(
        update={"events": (StepEvent(step="find", output={"hits": [{"text": "found"}]}),)}
    )
    (sample,) = pick([make_run((make_case("one", JUDGE, spec),), (trial,))], {}, 5)
    assert (sample.question, sample.output, sample.context) == ("Is it?", "found", '{"q": "one"}')
    assert "why" not in sample.model_dump_json() and "passed" not in sample.model_dump_json()
    assert sample.label(passed=False) == Label(key=trial.key, check_index=1, passed=False)


def test_skips_what_cannot_or_need_not_be_labelled() -> None:
    contains = CheckSpec(kind="contains", arg="x")
    other = CheckResult(index=1, step="answer", kind="contains", name="c", status="failed")
    at_find = CheckSpec(kind="judge", arg="Is it?", at="find")
    pathed = CheckSpec(kind="judge", arg="Is it?", path="a.b")
    case = make_case("one", JUDGE, contains, at_find, pathed)
    trials = (
        judged("one", 0, "errored", "outage"),
        judged("one", 1, "passed", "same"),
        judged("one", 2, "failed", "same"),
        judged("one", 3, "failed", "step was never reported", step="find", index=2),
        judged("one", 4, "failed", {"a": [1]}, index=3),
        judged("one", 5, "passed", "mixed").model_copy(update={"checks": (other,)}),
        judged("one", 6, "failed", "labelled"),
        judged("one", 7, "failed", "labelled"),
    )
    labels = {"r1": [Label(key=trials[6].key, check_index=0, passed=True)]}
    samples = pick([make_run((case,), trials)], labels, 50)
    assert [s.output for s in samples] == ["same"]


def test_the_same_output_in_another_case_or_question_is_kept() -> None:
    cases = (make_case("one", JUDGE, CheckSpec(kind="judge", arg="Is it short?")), make_case("two"))
    trials = (
        judged("one", 0, "passed", "hi"),
        judged("one", 1, "passed", "hi", index=1),
        judged("two", 0, "passed", "hi"),
    )
    assert len(pick([make_run(cases, trials)], {}, 50)) == 3


def test_earlier_labels_count_towards_the_balance() -> None:
    run = many()
    first = pick([run], {}, 6)
    passed = [s for s in first if verdicts(run, (s,))["passed"]]
    labels = {"r1": [s.label(passed=True) for s in passed]}
    assert verdicts(run, pick([run], labels, 3)) == {"failed": 3}


def compare(both_pass: int, both_fail: int, strict: int, lenient: int) -> Agreement:
    people = [True] * both_pass + [False] * both_fail + [True] * strict + [False] * lenient
    judge = [True] * both_pass + [False] * both_fail + [False] * strict + [True] * lenient
    trials = tuple(judged("one", n, "passed" if v else "failed", str(n)) for n, v in enumerate(judge))
    labels = [Label(key=t.key, check_index=0, passed=p) for t, p in zip(trials, people, strict=True)]
    return agreement([make_run((make_case(),), trials)], {"r1": labels})


def test_agreement_with_its_interval_and_kappa() -> None:
    result = compare(both_pass=20, both_fail=15, strict=10, lenient=5)
    assert (result.labelled, result.agreed) == (50, 35)
    assert (result.too_strict, result.too_lenient) == (10, 5)
    assert result.rate == 0.7 and result.kappa == pytest.approx(0.4)
    assert result.interval is not None
    assert (result.interval.low, result.interval.high) == pytest.approx((0.5625, 0.8090), abs=1e-4)


def test_full_agreement_is_not_reported_as_certainty() -> None:
    result = compare(both_pass=30, both_fail=30, strict=0, lenient=0)
    assert result.rate == 1 and result.kappa == 1
    assert result.interval is not None
    assert result.interval.low == pytest.approx(0.9398, abs=1e-4) and result.interval.high == 1


def test_one_sided_data_has_no_kappa() -> None:
    assert compare(both_pass=10, both_fail=0, strict=0, lenient=0).kappa is None
    assert compare(both_pass=0, both_fail=0, strict=10, lenient=0).kappa == 0


def test_no_labels() -> None:
    nothing = Agreement(labelled=0, agreed=0, too_strict=0, too_lenient=0)
    assert agreement([many()], {}) == nothing == agreement([], {"r1": []})


def test_counts_labels_that_no_longer_have_a_verdict() -> None:
    run = make_run((make_case(),), (judged("one", 0, "errored", "x"),))
    labels = [Label(key=run.trials[0].key, check_index=0, passed=True)]
    result = agreement([run], {"r1": labels, "gone": labels})
    assert result.labelled == 0 and result.without_verdict == 2
