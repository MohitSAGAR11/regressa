"""When a run blocks a change, and what it says about it."""

from collections.abc import Mapping

import pytest

from regressa.analysis.models import CaseChange, Change, Interval, Verdict
from regressa.config.models import AppConfig, Config, RecordConfig
from regressa.gate.decision import decide, points
from regressa.records import Side

CLEAN = {"base": 0.0, "candidate": 0.0}


def change(difference: float, low: float, high: float) -> Change:
    return Change(
        base=0.9, candidate=0.9 + difference, difference=difference, interval=Interval(low=low, high=high)
    )


def case(
    base: tuple[int, int] = (3, 3), now: tuple[int, int] = (3, 3), *, must: bool = True, name: str = "vital"
) -> CaseChange:
    known = base[1] and now[1]
    return CaseChange(
        case_id=name,
        must_pass=must,
        base_passed=base[0],
        base_total=base[1],
        candidate_passed=now[0],
        candidate_total=now[1],
        outcome="same" if known else "unknown",
    )


STEADY = change(0, -0.05, 0.05)
FELL = change(-0.5, -0.7, -0.3)


def verdict(
    score: Change = STEADY,
    cases: tuple[CaseChange, ...] = (case(),),
    errored: Mapping[str, float] = CLEAN,
    *,
    compares: bool = True,
    trials: int = 3,
    allowed: float = 0,
    silent: Mapping[Side, str] | None = None,
    record: RecordConfig | None = None,
) -> Verdict:
    config = Config(app=AppConfig(run="x"), trials=trials, allowed_drop=allowed, record=record)
    return decide(
        score=score, cases=cases, errored=errored, silent=silent or {}, config=config, compares=compares
    )


def test_two_versions_that_only_crash_are_not_equally_good() -> None:
    why = "exit code 1: Traceback\n  File x\nRuntimeError: no API key"
    found = verdict(change(0, -0.05, 0.05), silent={"base": why, "candidate": why})
    assert (found.result, found.exit_code) == ("INVALID", 2)
    assert found.reasons[0] == (
        "The old version never gave an answer: exit code 1: Traceback RuntimeError: no API key"
    )


def test_an_old_version_that_only_crashes_proves_no_improvement() -> None:
    assert verdict(change(1, 0.8, 1), silent={"base": "no such file"}).result == "INVALID"


def test_a_new_version_that_only_crashes_is_worse_and_says_why() -> None:
    found = verdict(FELL, silent={"candidate": "KeyError: 'question'"})
    assert found.result == "FAIL"
    assert "The new version never gave an answer: KeyError: 'question'" in found.reasons


def test_a_replay_with_a_missing_recording_proves_nothing() -> None:
    replay = RecordConfig(mode="replay")
    found = verdict(errored={"base": 0.0, "candidate": 0.02}, record=replay)
    assert found.result == "INVALID" and "run live and commit the new ones" in found.reasons[0]
    assert verdict(record=replay).result == "PASS"


def test_a_must_pass_case_that_never_ran_is_not_a_pass() -> None:
    cases = (case(now=(0, 0)), *(case(name=f"c{i}", must=False) for i in range(20)))
    found = verdict(cases=cases, errored={"base": 0.0, "candidate": 0.05})
    assert found.result == "INVALID" and "`vital`" in found.reasons[0]


@pytest.mark.parametrize(
    ("score", "allowed", "result"),
    [
        (FELL, 0, "FAIL"),
        (FELL, 30, "WARN"),
        (FELL, 29, "FAIL"),
        (FELL, 71, "PASS"),
        (change(-0.05, -0.12, 0.0), 0, "WARN"),
        (change(-0.05, -0.08, -0.01), 10, "PASS"),
        (change(-0.05, -0.2, 0.1), 10, "WARN"),
        (change(0.05, -0.2, 0.3), 10, "PASS"),
        (STEADY, 0, "PASS"),
    ],
)
def test_the_whole_interval_decides(score: Change, allowed: float, result: str) -> None:
    found = verdict(score, allowed=allowed)
    assert found.result == result
    assert found.exit_code == (1 if result == "FAIL" else 0)


def test_reasons_have_numbers_in_points() -> None:
    assert verdict(FELL).reasons == (
        "The pass rate fell 50 points, from 90 to 40 (95% interval: -70 to -30).",
    )
    assert verdict(FELL, allowed=5).reasons == (
        "The pass rate fell 50 points, from 90 to 40 (95% interval: -70 to -30); 5 points are allowed.",
    )
    assert verdict(change(-0.05, -0.12, 0.02)).reasons == (
        "The pass rate fell 5 points, from 90 to 85, but that could be chance (95% interval: -12 to +2).",
    )
    assert verdict(change(-0.05, -0.2, 0.1), allowed=10).reasons == (
        "The pass rate fell 5 points, from 90 to 85, and a fall of more than the 10 points allowed "
        "is possible (95% interval: -20 to +10).",
    )
    assert verdict(change(-0.05, -0.08, -0.01), allowed=10).reasons == (
        "The pass rate fell 5 points, from 90 to 85, within the 10 points allowed (95% interval: -8 to -1).",
    )
    assert verdict(change(0.05, -0.02, 0.1)).reasons == (
        "The pass rate rose 5 points, from 90 to 95 (95% interval: -2 to +10).",
    )
    assert verdict().reasons == ("The pass rate stayed at 90 (95% interval: -5 to +5).",)


@pytest.mark.parametrize(
    ("base", "now", "trials", "result"),
    [
        ((3, 3), (0, 3), 3, "FAIL"),
        ((2, 3), (0, 2), 3, "FAIL"),
        ((2, 3), (0, 1), 3, "PASS"),
        ((1, 1), (0, 1), 1, "FAIL"),
        ((1, 2), (0, 3), 3, "PASS"),
        ((3, 3), (1, 3), 3, "PASS"),
        ((0, 0), (0, 3), 3, "INVALID"),
    ],
)
def test_a_must_pass_case_that_broke(
    base: tuple[int, int], now: tuple[int, int], trials: int, result: str
) -> None:
    others = tuple(case(must=False, name=f"c{n}") for n in range(20))
    found = verdict(cases=(case(base, now), *others), trials=trials)
    assert found.result == result
    if result == "FAIL":
        assert found.reasons[0] == (
            f"Must-pass case `vital` passed {base[0]} of {base[1]} runs before and 0 of {now[1]} now."
        )
    assert verdict(cases=(case(base, now, must=False), *others), trials=trials).result == "PASS"


def test_a_long_list_of_must_pass_cases_is_cut() -> None:
    cases = tuple(case((3, 3), (0, 3), name=f"c{n}") for n in range(9))
    reasons = verdict(cases=cases).reasons
    assert len(reasons) == 6 and reasons[-1] == "4 more must-pass cases broke too."
    assert verdict(cases=cases[:6]).reasons[-1] == "1 more must-pass case broke too."


def test_too_many_outages_make_a_run_invalid() -> None:
    assert verdict(errored={"base": 0.1, "candidate": 0.1}).result == "PASS"
    found = verdict(errored={"base": 0.0, "candidate": 0.25})
    assert (found.result, found.exit_code) == ("INVALID", 2)
    assert found.reasons == (
        "25% of the new version's runs could not be used (an outage, a check that could not run, "
        "or an early stop); at most 10% may.",
    )
    assert verdict(change(-0.05, -0.1, 0.1), errored={"base": 0.5, "candidate": 0}).result == "INVALID"


def test_a_clear_failure_is_not_hidden_by_outages() -> None:
    found = verdict(FELL, errored={"base": 0.0, "candidate": 0.25})
    assert (found.result, found.exit_code) == ("FAIL", 1)
    assert "fell 50 points" in found.reasons[0] and "25% of the new" in found.reasons[1]


def test_nothing_to_compare_is_invalid() -> None:
    found = verdict(Change(base=0.5), cases=(case(now=(0, 0)),))
    assert found.result == "INVALID"
    assert found.reasons == ("No case has a usable run of both versions, so there is nothing to compare.",)
    found = verdict(Change(), cases=(case((0, 0), (0, 0)),), compares=False)
    assert found.reasons == ("No case has a usable run, so there is nothing to score.",)


def test_a_score_that_could_not_be_measured_is_invalid() -> None:
    assert verdict(Change()).reasons == (
        "The pass rate could not be worked out for any case, so there is nothing to compare.",
    )


def test_a_run_that_stopped_early_is_invalid() -> None:
    cases = (
        *(case(name=f"c{n}") for n in range(8)),
        case(now=(0, 0), must=False),
        case((0, 0), (0, 0), must=False),
    )
    found = verdict(cases=cases)
    assert found.result == "INVALID"
    assert found.reasons == ("2 of 10 cases have no usable run of both versions; at most 10% may.",)


def test_a_single_version() -> None:
    score = Change(candidate=0.8, interval=Interval(low=0.6, high=0.9))
    passing = verdict(score, cases=(case((0, 0), (1, 3)),), compares=False)
    assert passing.result == "PASS"
    assert passing.reasons == ("The pass rate is 80 (95% interval: 60 to 90).",)
    failing = verdict(score, cases=(case((0, 0), (0, 3)),), compares=False)
    assert (failing.result, failing.exit_code) == ("FAIL", 1)
    assert failing.reasons == ("Must-pass case `vital` passed 0 of 3 runs.",)
    assert (
        verdict(score, cases=(case((0, 0), (0, 3)),), errored={"candidate": 0.2}, compares=False)
        .reasons[1]
        .startswith("20%")
    )
    assert verdict(score, errored={"candidate": 0.2}, compares=False).result == "INVALID"


@pytest.mark.parametrize(
    ("value", "text"),
    [(0.5, "50"), (2 / 3, "66.7"), (1 / 300, "0.3"), (0.0004, "0.04"), (0, "0"), (-0.0, "0"), (1, "100")],
)
def test_points(value: float, text: str) -> None:
    assert points(value) == text


def test_signed_points() -> None:
    assert [points(x, signed=True) for x in (0.1, -0.1, 0)] == ["+10", "-10", "0"]
