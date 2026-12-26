"""Order of trials, and stopping early without losing what has finished."""

import _thread
import threading
import time
from collections.abc import Callable, Iterator

import pytest

from regressa.errors import LimitReached
from regressa.records import Trial, TrialKey
from regressa.runner.schedule import plan, run_all


def keys(count: int) -> tuple[TrialKey, ...]:
    return tuple(TrialKey(side="candidate", case_id="one", trial=n) for n in range(count))


def finished(key: TrialKey) -> Trial:
    return Trial(key=key, status="ok")


def collect(trials: Iterator[Trial], into: list[int]) -> None:
    for trial in trials:
        into.append(trial.key.trial)


def test_versions_run_side_by_side_and_take_turns() -> None:
    order = [(k.trial, k.case_id, k.side[0]) for k in plan(["x", "y"], ["base", "candidate"], 2, frozenset())]
    assert order == [
        (0, "x", "b"), (0, "x", "c"), (0, "y", "c"), (0, "y", "b"),
        (1, "x", "c"), (1, "x", "b"), (1, "y", "b"), (1, "y", "c"),
    ]  # fmt: skip


def test_plan_leaves_out_what_is_done() -> None:
    done = TrialKey(side="candidate", case_id="x", trial=0)
    left = plan(["x"], ["candidate"], 2, frozenset({done}))
    assert [k.trial for k in left] == [1]


def test_runs_in_parallel_and_yields_in_the_callers_thread() -> None:
    together = threading.Barrier(3, timeout=10)
    seen: list[int] = []

    def run(key: TrialKey) -> Trial:
        together.wait()
        return finished(key)

    collect(run_all(keys(6), run, parallel=3, cancel=lambda: None), seen)
    assert sorted(seen) == list(range(6))


def test_an_error_lets_running_trials_finish_first() -> None:
    started: list[int] = []
    failing = threading.Event()

    def run(key: TrialKey) -> Trial:
        started.append(key.trial)
        if key.trial == 1:
            failing.set()
            raise LimitReached("used up")
        failing.wait(10)
        time.sleep(0.2)
        return finished(key)

    seen: list[int] = []
    with pytest.raises(LimitReached, match="used up"):
        collect(run_all(keys(50), run, parallel=2, cancel=lambda: None), seen)
    assert seen == [0] and len(started) < 5


def _interrupted(run: Callable[[TrialKey], Trial], cancel: Callable[[], None]) -> list[int]:
    seen: list[int] = []
    with pytest.raises(KeyboardInterrupt):
        collect(run_all(keys(50), run, parallel=2, cancel=cancel), seen)
    return seen


def test_ctrl_c_keeps_finished_trials_and_drops_the_rest() -> None:
    cut = threading.Event()

    def run(key: TrialKey) -> Trial:
        if key.trial == 1:
            time.sleep(0.3)
            _thread.interrupt_main()
        if key.trial > 0:
            assert cut.wait(10)
        return finished(key)

    started = time.monotonic()
    assert _interrupted(run, cut.set) == [0]
    assert time.monotonic() - started < 5


def test_ctrl_c_just_as_a_trial_finishes_still_ends_the_run() -> None:
    def run(key: TrialKey) -> Trial:
        time.sleep(0.1)
        if key.trial == 0:
            _thread.interrupt_main()
        return finished(key)

    for _ in range(5):
        assert len(_interrupted(run, lambda: None)) < 10


def test_a_caller_that_stops_reading_stops_the_run() -> None:
    cut = threading.Event()
    ran: list[int] = []

    def run(key: TrialKey) -> Trial:
        ran.append(key.trial)
        time.sleep(0.02)
        return finished(key)

    trials = run_all(keys(200), run, parallel=2, cancel=cut.set)
    next(trials)
    trials.close()  # type: ignore[attr-defined]
    assert cut.is_set() and len(ran) < 100
