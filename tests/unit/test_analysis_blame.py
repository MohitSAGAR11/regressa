"""The step that broke is named, and later steps are not blamed for it."""

from analysis_builders import Words, make_run, same

from regressa.analysis.blame import find_blame, step_changes
from regressa.analysis.models import Blame, Change, Interval, StepChange
from regressa.records import Run

RAG = ("retrieve", "rerank", "answer")
FELL = Change(base=1, candidate=0.5, difference=-0.5, interval=Interval(low=-0.7, high=-0.3))
STEADY = Change(base=1, candidate=1, difference=0, interval=Interval(low=-0.1, high=0.1))


def blamed(run: Run, score: Change = FELL) -> tuple[Blame, dict[str, StepChange]]:
    steps = step_changes(run)
    blame = find_blame(run, steps, score)
    assert blame is not None
    return blame, {step.step: step for step in steps}


def test_names_the_step_with_numbers_and_an_example() -> None:
    base: Words = {**same(3, ["ok"] * 3), "x": ["fail:rerank", "ok", "ok"]}
    candidate: Words = {**same(3, ["ok", "fail:rerank", "fail:rerank"]), "x": ["fail:rerank"] * 3}
    blame, steps = blamed(make_run(base, candidate, steps=RAG))
    assert blame.step == "rerank"
    assert blame.reason == (
        "`rerank` passed 11 of 12 runs before and 3 of 12 now, counting only runs where `retrieve` passed."
    )
    assert blame.example is not None
    assert (blame.example.case_id, blame.example.base_trial, blame.example.candidate_trial) == ("c0", 0, 1)
    assert blame.example.check.name == "contains rerank"
    assert steps["rerank"].lost_cases == ("c0", "c1", "c2", "x")
    assert steps["rerank"].broke and not steps["retrieve"].broke and not steps["answer"].broke
    assert (steps["answer"].base_runs, steps["answer"].candidate_runs) == (9, 3)


def test_the_example_comes_from_the_case_that_lost_the_most() -> None:
    base = same(8, ["ok"] * 3)
    now: Words = {**same(8, ["ok", "fail:rerank", "fail:rerank"]), "c5": ["fail:rerank"] * 3}
    blame, _ = blamed(make_run({**base, "c5": ["fail:rerank", "ok", "ok"]}, now, steps=RAG))
    assert blame.example is not None and blame.example.case_id == "c0"
    blame, _ = blamed(make_run(base, now, steps=RAG))
    assert blame.example is not None and blame.example.case_id == "c5"


def test_a_later_step_is_not_blamed_for_an_earlier_loss() -> None:
    run = make_run(same(6, ["ok"] * 3), same(6, ["fail:retrieve"] * 2 + ["ok"]), steps=RAG)
    also_wrong = tuple(
        t.model_copy(update={"checks": tuple(c.model_copy(update={"status": "failed"}) for c in t.checks)})
        if not t.passed
        else t
        for t in run.trials
    )
    blame, steps = blamed(run.model_copy(update={"trials": also_wrong}))
    assert blame.step == "retrieve"
    assert blame.reason == "`retrieve` passed 18 of 18 runs before and 6 of 18 now."
    assert steps["answer"].change.difference == 0
    assert steps["answer"].candidate_runs == 6


def test_later_steps_have_nothing_to_compare_after_a_total_loss() -> None:
    _, steps = blamed(make_run(same(4, ["ok"] * 3), same(4, ["fail:retrieve"] * 3), steps=RAG))
    assert steps["answer"].change == Change(base=1)
    assert (steps["answer"].base_runs, steps["answer"].candidate_runs) == (12, 0)
    assert not steps["answer"].broke and steps["answer"].lost_cases == ()


def test_the_first_of_two_broken_steps_is_named() -> None:
    now = ["fail:retrieve", "fail:retrieve", "fail:retrieve", "fail:answer", "fail:answer", "fail:answer"]
    blame, steps = blamed(make_run(same(6, ["ok"] * 6), same(6, now), steps=RAG))
    assert steps["retrieve"].broke and steps["answer"].broke
    assert blame.step == "retrieve"


def test_a_crash_counts_at_the_first_failing_check() -> None:
    blame, _ = blamed(make_run(same(6, ["ok"] * 3), same(6, ["crash:rerank"] * 3), steps=RAG))
    assert blame.step == "rerank"


def test_a_crash_with_no_failing_check_counts_against_the_final_step() -> None:
    blame, steps = blamed(make_run(same(6, ["ok"] * 3), same(6, ["crash"] * 3), steps=RAG))
    assert blame.step == "answer"
    assert steps["rerank"].change.candidate == 1
    assert blame.example is None


def test_a_crash_counts_even_when_the_final_step_has_no_checks() -> None:
    run = make_run(same(6, ["ok"] * 3), same(6, ["crash"] * 3), steps=("retrieve",))
    config = run.config.model_copy(update={"steps": ("retrieve", "answer")})
    run = run.model_copy(update={"config": config})
    blame, steps = blamed(run)
    assert blame.step == "answer" and list(steps) == ["retrieve", "answer"]


def test_steps_without_checks_are_left_out() -> None:
    run = make_run(same(2, ["ok"]), same(2, ["ok"]), steps=("answer",))
    config = run.config.model_copy(update={"steps": ("retrieve", "answer")})
    assert [s.step for s in step_changes(run.model_copy(update={"config": config}))] == ["answer"]


def test_one_step_does_not_pretend_to_know_more() -> None:
    blame, _ = blamed(make_run(same(6, ["ok"] * 3), same(6, ["fail:answer"] * 3)))
    assert blame.step == "answer"
    assert blame.reason == (
        "Only `answer` is checked, so that is where the drop shows: it passed 18 of 18 runs before "
        "and 0 of 18 now."
    )


def test_says_so_when_no_single_step_clearly_fell() -> None:
    base = same(3, ["ok"] * 3)
    now: Words = {"c0": ["fail:retrieve", "ok", "ok"], "c1": ["fail:rerank"] * 2 + ["ok"], "c2": ["ok"] * 3}
    run = make_run(base, now, steps=RAG)
    blame, _ = blamed(run)
    assert blame.step is None and blame.example is None
    assert blame.reason == (
        "The score fell clearly, but no single step did. The largest fall was at `rerank`: "
        "9 of 9 runs before and 6 of 8 now, counting only runs where `retrieve` passed."
    )
    assert blamed(run, STEADY)[0].reason == "No step clearly got worse."


def test_says_so_when_only_the_score_fell() -> None:
    blame, _ = blamed(make_run(same(3, ["ok"]), same(3, ["ok"]), steps=RAG))
    assert blame.reason == "The score fell clearly, but no step's checks pass less often than before."


def test_nothing_to_blame_without_two_versions() -> None:
    run = make_run(None, same(3, ["ok", "fail:rerank"]), steps=RAG)
    steps = step_changes(run)
    assert find_blame(run, steps, Change(candidate=0.5)) is None
    assert steps[1].change.candidate == 0.5 and steps[1].change.interval is not None
    assert steps[1].base_runs == 0


def test_many_earlier_steps_are_not_listed() -> None:
    names = ("a", "b", "c", "d", "e")
    blame, _ = blamed(make_run(same(8, ["ok"] * 3), same(8, ["fail:e"] * 3), steps=names))
    assert blame.reason.endswith("counting only runs where the 4 earlier steps passed.")
    blame, _ = blamed(make_run(same(8, ["ok"] * 3), same(8, ["fail:c"] * 3), steps=names))
    assert blame.reason.endswith("counting only runs where `a` and `b` passed.")


def test_step_names_cannot_break_out_of_their_quotes() -> None:
    steps = ("find`\n@you", "answer")
    blame, _ = blamed(make_run(same(8, ["ok"] * 3), same(8, [f"fail:{steps[0]}"] * 3), steps=steps))
    assert blame.reason.startswith("`find' @you` passed")


def test_outages_are_not_counted_as_runs() -> None:
    run = make_run(same(4, ["ok", "ok", "outage"]), same(4, ["ok", "outage", "ok"]), steps=RAG)
    assert [(s.base_runs, s.candidate_runs) for s in step_changes(run)] == [(8, 8)] * 3
