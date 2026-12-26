"""The order of trials, and running several at a time."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor

from regressa.records import Side, Trial, TrialKey

POLL_SECONDS = 0.05


def plan(
    case_ids: Sequence[str], sides: Sequence[Side], trials: int, skip: frozenset[TrialKey]
) -> tuple[TrialKey, ...]:
    """Both versions of a trial next to each other, so a slow hour at the model API hits both.

    They take turns at going first. All cases run once before any runs twice, so a run
    that stops early has seen as many cases as possible.
    """
    keys = (
        TrialKey(side=side, case_id=case_id, trial=trial)
        for trial in range(trials)
        for position, case_id in enumerate(case_ids)
        for side in (sides if (trial + position) % 2 == 0 else tuple(reversed(sides)))
    )
    return tuple(key for key in keys if key not in skip)


class _Stopped(Exception):
    """This trial did not run, or was cut short by us."""


def run_all(
    keys: Sequence[TrialKey], run: Callable[[TrialKey], Trial], *, parallel: int, cancel: Callable[[], None]
) -> Iterator[Trial]:
    """Yields trials as they finish, in the caller's thread.

    After an error, no new trial starts, those under way are yielded, and then the error
    is raised. After Ctrl+C, `cancel` cuts short those under way, and they are dropped.
    """
    results: list[Trial | BaseException] = []
    stop, cancelled = threading.Event(), threading.Event()

    def work(key: TrialKey) -> None:
        try:
            result: Trial | BaseException = _Stopped() if stop.is_set() else run(key)
        except BaseException as err:  # Raised again in the caller's thread.
            stop.set()
            result = err
        results.append(_Stopped() if cancelled.is_set() else result)

    def interrupt() -> None:
        stop.set()
        cancelled.set()
        cancel()

    pool = ThreadPoolExecutor(parallel, thread_name_prefix="regressa-trial")
    try:
        for key in keys:
            pool.submit(work, key)
        yield from _collect(results, len(keys), interrupt)
    finally:
        interrupt()
        pool.shutdown()


def _collect(
    results: Sequence[Trial | BaseException], expected: int, interrupt: Callable[[], None]
) -> Iterator[Trial]:
    """Only reads `results`. Ctrl+C can arrive between any two steps, so a result taken out
    of a queue could be lost on its way here, and waiting for it would never end."""
    problem: BaseException | None = None
    seen = 0
    while seen < expected:
        try:
            while len(results) == seen:
                time.sleep(POLL_SECONDS)  # Unlike waiting for a lock, Ctrl+C ends this on Windows too.
        except KeyboardInterrupt as err:
            problem = err
            interrupt()
        else:
            result = results[seen]
            seen += 1
            if isinstance(result, Trial):
                yield result
            elif not isinstance(result, _Stopped):
                problem = problem or result
    if problem:
        raise problem
