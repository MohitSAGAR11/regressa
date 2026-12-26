"""The whole analysis of a run, from trials to verdict."""

import random

import pytest
from analysis_builders import Words, items_run, make_run, same

from regressa.analysis import NEVER, analyse

RAG = ("retrieve", "rerank", "answer")


def test_a_planted_drop_in_one_step() -> None:
    now: Words = {**same(8, ["fail:rerank"] * 3), **same(4, ["ok"] * 3, "d")}
    found = analyse(make_run({**same(8, ["ok"] * 3), **same(4, ["ok"] * 3, "d")}, now, steps=RAG))
    assert (found.verdict.result, found.verdict.exit_code) == ("FAIL", 1)
    assert found.score.base == 1 and found.score.candidate == pytest.approx(1 / 3)
    assert found.blame is not None and found.blame.step == "rerank"
    assert [step.broke for step in found.steps] == [False, True, False]
    assert [case.outcome for case in found.cases] == ["lost"] * 8 + ["same"] * 4
    assert found.errored == {"base": 0, "candidate": 0}


def test_identical_versions_pass() -> None:
    run = make_run(same(30, ["ok"] * 3), same(30, ["ok"] * 3))
    found = analyse(run)
    assert found.verdict.result == "PASS"
    assert found.score.difference == 0
    assert found.smallest_detectable_drop is not None and 0.1 < found.smallest_detectable_drop < 0.3
    assert found.blame is not None and found.blame.reason == "No step clearly got worse."


def test_two_cases_with_one_flip_only_warn() -> None:
    found = analyse(make_run(same(2, ["ok"] * 3), {"c0": ["ok"] * 3, "c1": ["ok", "ok", "fail:answer"]}))
    assert found.verdict.result == "WARN"


def test_a_design_too_small_to_catch_anything_says_so() -> None:
    found = analyse(make_run(same(2, ["ok"]), same(2, ["ok"])))
    assert found.smallest_detectable_drop == NEVER


@pytest.mark.parametrize(
    ("before", "now", "outcome"),
    [
        (["ok", "ok"], ["ok", "fail:answer"], "lost"),
        (["ok"] * 3, ["ok", "ok", "fail:answer"], "same"),
        (["fail:answer"] * 3, ["ok"] * 3, "gained"),
        (["ok"] * 3, ["outage"] * 3, "unknown"),
        (["outage"], ["ok"], "unknown"),
    ],
)
def test_case_outcomes(before: list[str], now: list[str], outcome: str) -> None:
    case = analyse(make_run({"a": before}, {"a": now})).cases[0]
    assert case.outcome == outcome
    assert case.base_total == sum(word != "outage" for word in before)
    assert case.candidate_passed == now.count("ok")


def test_unusable_trials_are_reported_per_side() -> None:
    found = analyse(make_run(same(4, ["ok"] * 5), {**same(3, ["ok"] * 5), "c3": ["outage"] * 5}))
    assert found.errored == {"base": 0, "candidate": 0.25}
    assert found.verdict.result == "INVALID"


def test_a_single_version_is_scored_on_its_own() -> None:
    found = analyse(make_run(None, {"a": ["ok", "ok"], "b": ["fail:answer", "ok"]}, must_pass=["a"]))
    assert found.verdict.result == "PASS"
    assert found.score.candidate == 0.75 and found.score.base is None
    assert found.blame is None and found.smallest_detectable_drop is None
    assert found.errored == {"candidate": 0}
    assert found.cases[0].outcome == "unknown"
    assert analyse(make_run(None, {"a": ["crash"]}, must_pass=["a"])).verdict.result == "FAIL"


def test_f1_can_decide() -> None:
    base = {f"c{n}": [(3, 0, 0)] * 3 for n in range(10)}
    now = {f"c{n}": [(1, 2, 2)] * 3 for n in range(10)}
    found = analyse(items_run(base, now, score="f1"))
    assert found.score_name == "f1" and found.verdict.result == "FAIL"
    assert found.verdict.reasons[0].startswith("The F1 score fell 66.7 points, from 100 to 33.3")
    assert found.smallest_detectable_drop is None
    assert "f1" not in found.metrics
    assert set(found.metrics) == {"pass_rate", "precision", "recall"}


def test_costs_are_measured_but_do_not_decide() -> None:
    run = make_run(same(5, ["ok"] * 3), same(5, ["ok"] * 3))
    slower = tuple(
        trial.model_copy(update={"duration_ms": 9000}) if trial.key.side == "candidate" else trial
        for trial in run.trials
    )
    found = analyse(run.model_copy(update={"trials": slower}))
    assert found.metrics["seconds"].difference == 8
    assert found.metrics["seconds"].interval is not None and found.metrics["seconds"].interval.low > 0
    assert found.verdict.result == "PASS"
    assert "pass_rate" not in found.metrics and "input_tokens" not in found.metrics


def test_stored_order_does_not_matter() -> None:
    words = same(5, ["ok", "ok", "fail:rerank"]), same(5, ["fail:retrieve", "ok", "crash"])
    run = make_run(*words, steps=RAG)
    trials = list(run.trials)
    random.Random(1).shuffle(trials)
    assert analyse(run.model_copy(update={"trials": tuple(trials)})) == analyse(run)


def test_an_empty_run_is_invalid() -> None:
    run = make_run(same(2, ["ok"]), same(2, ["ok"]), steps=RAG).model_copy(update={"trials": ()})
    found = analyse(run)
    assert found.verdict.result == "INVALID"
    assert found.errored == {"base": 1, "candidate": 1}
    assert found.score.difference is None and found.smallest_detectable_drop is None
    single = analyse(run.model_copy(update={"versions": run.versions[1:]}))
    assert single.verdict.result == "INVALID"


def test_trials_of_unknown_cases_are_ignored() -> None:
    run = make_run(same(6, ["ok"] * 3), {**same(6, ["ok"] * 3), "gone": ["fail:answer"] * 3})
    run = run.model_copy(update={"cases": run.cases[:6]})
    assert analyse(run).score.difference == 0
