"""One command from start to finish: prepare, run, store, analyse, report."""

from __future__ import annotations

import os
from collections.abc import Callable, Generator, Iterable
from contextlib import AbstractContextManager, closing, nullcontext
from datetime import UTC, datetime
from pathlib import Path

from pydantic import Field

from regressa import __version__
from regressa.analysis import analyse
from regressa.analysis.models import Analysis, ReportData
from regressa.checks.evaluate import rescore as rescore_trial
from regressa.checks.judge import HttpJudge
from regressa.config.models import Case, Config, Project
from regressa.errors import ConfigError, LimitReached, RegressaError
from regressa.guard import Guard
from regressa.model import Frozen
from regressa.progress import Progress
from regressa.proxy import start_recorder
from regressa.records import Run, Trial, TrialKey, VersionInfo
from regressa.report import write as write_report
from regressa.runner.suite import run_suite
from regressa.store.repository import Store
from regressa.versions.base import ReadyVersion
from regressa.versions.worktree import prepare

RECORDINGS = "regressa-recordings"
"""Outside the data folder, because recordings are meant to be committed."""

Say = Callable[[str], None]


class Wanted(Frozen):
    ref: str | None
    """None for the code as it is now."""
    env: dict[str, str] = Field(default_factory=dict)


class Plan(Frozen):
    candidate: Wanted
    base: Wanted | None = None
    trials: int | None = None
    case_ids: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    resume: bool = False
    replay: bool = False
    setup_working_copy: bool = False
    html: Path | None = None


class Outcome(Frozen):
    run: Run
    analysis: Analysis
    report: Path
    stopped: str | None = None
    """Why the run ended before every trial was done."""


def execute(project: Project, plan: Plan, *, say: Say) -> Outcome:
    project = narrow(project, plan)
    _check_server(project, plan)
    versions = _prepare(project, plan, say)
    with open_store(project) as store:
        run = _resumed(store, project, versions, say) if plan.resume else _started(store, project, versions)
        stopped = _fill(store, project, run, versions, say)
        return _conclude(store.load_run(run.id), project, plan.html, stopped)


def reopen(project: Project, run_id: str | None, html: Path | None) -> Outcome:
    with open_store(project) as store:
        return _conclude(store.load_run(run_id or store.latest_run_id()), project, html)


def rescore(project: Project, run_id: str | None, html: Path | None, *, say: Say) -> Outcome:
    """Scores stored answers with today's checks, as a new run. The old one is kept."""
    with open_store(project) as store:
        old = store.load_run(run_id or store.latest_run_id())
        cases = _same_questions(old, project)
        by_id = {case.id: case for case in cases}
        trials = [trial for trial in old.trials if trial.key.case_id in by_id]
        config = project.config.model_copy(update={"trials": old.config.trials})
        with make_judge(project) as judge:
            say(f"scoring {len(trials)} stored answers of {old.id}")
            scored = tuple(
                rescore_trial(
                    trial, by_id[trial.key.case_id], config=config, project_root=project.root, judge=judge
                )
                for trial in trials
            )
        # Only now, so that a judge that fails halfway leaves no half-scored run behind.
        new = _new_run(config, cases, old.versions).model_copy(update={"trials": scored})
        store.create_run(new)
        return _conclude(new, project, html)


def _same_questions(old: Run, project: Project) -> tuple[Case, ...]:
    """Today's version of the cases that ran. An answer says nothing about a changed question."""
    asked = {case.id: case.input for case in old.cases}
    cases = tuple(case for case in project.cases if case.id in asked)
    if changed := [case.id for case in cases if case.input != asked[case.id]]:
        raise RegressaError(f"the input changed since that run, so run again: {', '.join(changed)}")
    if not cases:
        raise RegressaError(f"none of the cases in {old.id} exist any more")
    return cases


def open_store(project: Project) -> Store:
    project.data_dir.mkdir(parents=True, exist_ok=True)
    ignore = project.data_dir / ".gitignore"
    if not ignore.exists():  # Keeps the folder out of git without editing the user's files.
        ignore.write_text("*\n", encoding="utf-8")
    return Store(project.data_dir / "runs.db")


def narrow(project: Project, plan: Plan) -> Project:
    """The project with the command line's choices applied."""
    known = {case.id for case in project.cases}
    if unknown := [case_id for case_id in plan.case_ids if case_id not in known]:
        raise ConfigError(f"no case named {', '.join(unknown)}")
    cases = tuple(case for case in project.cases if _chosen(case, plan))
    if not cases:
        raise ConfigError(f"no case has the tag {', '.join(plan.tags)}")
    config = project.config
    if plan.trials:
        config = config.model_copy(update={"trials": plan.trials})
    if plan.replay:
        if config.record is None:
            raise ConfigError("--replay needs `record:` in the config")
        config = config.model_copy(update={"record": config.record.model_copy(update={"mode": "replay"})})
    return project.model_copy(update={"config": config, "cases": cases})


def _check_server(project: Project, plan: Plan) -> None:
    """A server that Regressa does not start is one process, whatever version is asked for."""
    app = project.config.app
    if app.url is None or app.start is not None:
        return
    if plan.base or plan.candidate.env:
        raise ConfigError(
            "app.url has no app.start, so both versions would be the same running server. "
            "Add app.start with {port}, and Regressa starts each version itself"
        )
    if project.config.record:
        raise ConfigError("record: needs app.start, because only a server started here can be recorded")


def _chosen(case: Case, plan: Plan) -> bool:
    by_id = not plan.case_ids or case.id in plan.case_ids
    return by_id and (not plan.tags or bool(set(plan.tags) & set(case.tags)))


def _prepare(project: Project, plan: Plan, say: Say) -> tuple[ReadyVersion, ...]:
    ready = []
    for side, wanted in (("base", plan.base), ("candidate", plan.candidate)):
        if wanted is None:
            continue
        say(f"preparing {wanted.ref or 'the working copy'}")
        ready.append(
            prepare(
                project,
                side=side,  # type: ignore[arg-type]
                ref=wanted.ref,
                env=wanted.env,
                setup_working_copy=plan.setup_working_copy,
            )
        )
    return tuple(ready)


def _started(store: Store, project: Project, versions: tuple[ReadyVersion, ...]) -> Run:
    run = _new_run(project.config, project.cases, tuple(version.info for version in versions))
    store.create_run(run)
    return run


def _new_run(config: Config, cases: tuple[Case, ...], versions: tuple[VersionInfo, ...]) -> Run:
    now = datetime.now(UTC)
    return Run(
        id=now.strftime("%Y%m%d-%H%M%S-%f")[:-3],
        created_at=now.isoformat(timespec="milliseconds"),
        config=config,
        cases=cases,
        versions=versions,
    )


def _resumed(store: Store, project: Project, versions: tuple[ReadyVersion, ...], say: Say) -> Run:
    """Only the same comparison can be continued; anything else would mix two experiments."""
    run = store.load_run(store.latest_run_id())
    changed = [
        name
        for name, before, now in (
            ("versions", _same_code(run.versions), _same_code(version.info for version in versions)),
            ("cases", run.cases, project.cases),
            ("config", _identity(run.config), _identity(project.config)),
        )
        if before != now
    ]
    if changed:
        raise RegressaError(f"cannot resume {run.id}: its {' and '.join(changed)} changed since")
    if any(version.dirty for version in (*run.versions, *(version.info for version in versions))):
        say("note: the working copy has uncommitted changes; make sure they are the same as before")
    return run


def _same_code(versions: Iterable[VersionInfo]) -> list[VersionInfo]:
    """Without `dirty`: a first sitting may itself leave new files, such as recordings."""
    return [version.model_copy(update={"dirty": False}) for version in versions]


def _identity(config: Config) -> Config:
    """The config without what may differ between two sittings."""
    record = config.record and config.record.model_copy(update={"mode": "live"})
    return config.model_copy(update={"limits": None, "record": record})


def _fill(
    store: Store, project: Project, run: Run, versions: tuple[ReadyVersion, ...], say: Say
) -> str | None:
    """Runs every trial without a usable result yet. Returns why it stopped early, if it did."""
    done = frozenset(trial.key for trial in run.trials if trial.usable)
    total = len(versions) * len(project.cases) * project.config.trials - len(done)
    if total == 0:
        say("nothing left to run")
        return None
    sides = "both versions" if len(versions) > 1 else "one version"
    say(f"running {len(project.cases)} cases, {project.config.trials} times each, on {sides}")
    progress, guard = Progress(total, say), Guard(project.config)
    try:
        # Closed at once, so that whatever ends the loop also ends the apps still running.
        with closing(_trials(project, versions, done)) as trials:
            for trial in trials:
                store.save_trial(run.id, trial)
                progress.add(trial)
                if not progress.complete:
                    guard.check(trial)
    except LimitReached as err:
        return str(err)
    finally:
        progress.close()
    return None


def _trials(
    project: Project, versions: tuple[ReadyVersion, ...], done: frozenset[TrialKey]
) -> Generator[Trial]:
    config = project.config
    recording = (
        start_recorder(
            config.record,
            config.limits,
            project.root / RECORDINGS,
            real_key=os.environ.get(config.record.key_env),
            secrets=[os.environ[name] for name in config.app.env if name in os.environ],
        )
        if config.record
        else nullcontext()
    )
    with recording as recorder, make_judge(project) as judge:
        yield from run_suite(project, versions, judge=judge, recorder=recorder, skip=done)


def make_judge(project: Project) -> AbstractContextManager[HttpJudge | None]:
    config = project.config.judge
    if config is None or not any(c.kind == "judge" for case in project.cases for c in case.checks):
        return nullcontext()
    key = os.environ.get(config.key_env)
    if not key:
        raise ConfigError(f"the judge needs {config.key_env} to be set")
    return HttpJudge(config, key, project.config.limits.max_requests)


def _conclude(run: Run, project: Project, html: Path | None, stopped: str | None = None) -> Outcome:
    analysis = analyse(run)
    data = ReportData(
        generated_at=datetime.now(UTC).isoformat(timespec="seconds"),
        regressa_version=__version__,
        run=run,
        analysis=analysis,
    )
    path = write_report(data, (html or project.data_dir / "reports" / f"{run.id}.html").resolve())
    return Outcome(run=run, analysis=analysis, report=path, stopped=stopped)
