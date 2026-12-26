"""What each trial contributes, and how it adds up to one number per version."""

import pytest
from analysis_builders import items_run, make_run, same

from regressa.analysis.models import Change
from regressa.analysis.scores import measure_all
from regressa.records import CheckResult, Run


def scored(run: Run) -> dict[str, Change]:
    return measure_all(run)


def test_pass_rate_weighs_cases_equally() -> None:
    run = make_run({"a": ["ok"] * 4, "b": ["fail:answer"]}, {"a": ["ok"] * 4, "b": ["ok"]})
    change = scored(run)["pass_rate"]
    assert (change.base, change.candidate, change.difference) == (0.5, 1.0, 0.5)


def test_outages_do_not_count_but_crashes_do() -> None:
    run = make_run({"a": ["ok", "outage", "ok"]}, {"a": ["ok", "crash", "outage"]})
    change = scored(run)["pass_rate"]
    assert (change.base, change.candidate) == (1.0, 0.5)


def test_only_cases_seen_on_both_sides_are_compared() -> None:
    run = make_run({"a": ["ok"], "b": ["ok"]}, {"a": ["ok"], "b": ["outage"]})
    change = scored(run)["pass_rate"]
    assert (change.base, change.candidate, change.difference) == (1.0, 1.0, 0.0)


def test_nothing_in_common_gives_no_difference() -> None:
    change = scored(make_run({"a": ["ok"]}, {"a": ["outage"]}))["pass_rate"]
    assert change == Change(base=1.0)
    assert scored(make_run({"a": ["outage"]}, {"a": ["outage"]}))["pass_rate"] == Change()


def test_a_single_version_has_its_own_interval() -> None:
    change = scored(make_run(None, {"a": ["ok", "ok"], "b": ["ok", "fail:answer"]}))["pass_rate"]
    assert change.base is None and change.difference is None
    assert change.candidate == 0.75
    assert change.interval is not None and change.interval.low < 0.75 < change.interval.high


def test_f1_is_pooled_over_cases() -> None:
    run = items_run({"a": [(2, 0, 0)], "b": [(1, 1, 1)]}, {"a": [(2, 2, 0)], "b": [(0, 0, 2)]})
    changes = scored(run)
    assert changes["precision"].base == pytest.approx(3 / 4)
    assert changes["recall"].base == pytest.approx(3 / 4)
    assert changes["f1"].base == pytest.approx(6 / 8)
    assert changes["precision"].candidate == pytest.approx(2 / 4)
    assert changes["recall"].candidate == pytest.approx(2 / 4)


def test_more_trials_do_not_give_a_case_more_weight() -> None:
    run = items_run(None, {"a": [(1, 0, 0)] * 9, "b": [(0, 0, 1)]})
    assert scored(run)["recall"].candidate == pytest.approx(0.5)


def test_a_crash_misses_every_expected_item() -> None:
    run = items_run({"a": [(3, 0, 1)], "b": [(4, 0, 0)]}, {"a": [None], "b": [(4, 0, 0)]})
    changes = scored(run)
    assert changes["recall"].base == pytest.approx(7 / 8)
    assert changes["recall"].candidate == pytest.approx(4 / 8)
    assert changes["precision"].candidate == 1


def test_a_crash_with_a_partial_answer_still_misses_everything() -> None:
    run = items_run(None, {"a": [(2, 0, 0), (2, 0, 0)]})
    crashed = run.trials[0].model_copy(update={"status": "failed"})
    run = run.model_copy(update={"trials": (crashed, run.trials[1])})
    assert scored(run)["recall"].candidate == pytest.approx(0.5)


def test_an_unreadable_answer_misses_every_expected_item() -> None:
    run = items_run(None, {"a": [(2, 0, 0), (2, 0, 0)]})
    check = CheckResult(index=0, step="answer", kind="items", name="items", status="failed")
    run = run.model_copy(
        update={"trials": (run.trials[0], run.trials[1].model_copy(update={"checks": (check,)}))}
    )
    assert scored(run)["recall"].candidate == pytest.approx(0.5)


def test_a_case_whose_expected_items_were_never_seen_is_left_out() -> None:
    changes = scored(items_run(None, {"a": [None], "b": [(1, 0, 1)]}))
    assert changes["recall"].candidate == pytest.approx(0.5)
    assert changes["pass_rate"].candidate == 0


def test_scores_without_items_to_count() -> None:
    clean = scored(items_run(None, {"a": [(0, 0, 0)]}))
    assert [clean[name].candidate for name in ("precision", "recall", "f1")] == [1, 1, 1]
    silent = scored(items_run(None, {"a": [(0, 0, 2)]}))
    assert [silent[name].candidate for name in ("precision", "recall", "f1")] == [0, 0, 0]


def test_costs_are_averaged_and_unused_ones_left_out() -> None:
    changes = scored(make_run(same(2, ["ok", "ok"]), same(2, ["ok", "crash"])))
    assert changes["seconds"].candidate == 1.0
    assert changes["usd"].base == pytest.approx(0.01)
    assert changes["requests"].difference == 0
    assert "input_tokens" not in changes and "f1" not in changes
