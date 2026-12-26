"""Runs every case, several times, on one or two versions."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import ExitStack

from regressa.apps import make_app
from regressa.apps.base import App
from regressa.checks import Judge
from regressa.config.models import Project
from regressa.proxy.base import Recorder
from regressa.records import Side, Trial, TrialKey
from regressa.runner.schedule import plan, run_all
from regressa.runner.trial import TrialRunner
from regressa.versions.base import ReadyVersion


def run_suite(
    project: Project,
    versions: Sequence[ReadyVersion],
    *,
    judge: Judge | None = None,
    recorder: Recorder | None = None,
    skip: frozenset[TrialKey] = frozenset(),
) -> Iterator[Trial]:
    """Yields each trial as it finishes, in the caller's thread, so the caller can store it.

    When it has to stop early, it first yields what has finished and then raises the reason,
    such as LimitReached or KeyboardInterrupt.
    """
    config = project.config
    sides = tuple(version.info.side for version in versions)
    keys = plan([case.id for case in project.cases], sides, config.trials, skip)
    if not keys:
        return
    with ExitStack() as started:
        apps: dict[Side, App] = {
            version.info.side: started.enter_context(make_app(version, project, recorder))
            for version in versions
        }

        def cancel() -> None:
            for app in apps.values():
                app.__exit__(None, None, None)

        runner = TrialRunner(project, apps, judge, recorder)
        yield from run_all(keys, runner.run, parallel=config.limits.parallel, cancel=cancel)
