"""Small made-up runs for the analysis and gate tests.

Each trial is one word: `ok`, `fail:<step>`, `crash:<step>` (the app died before
that step), `crash` (it died with every check passed) or `outage`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from regressa.config.models import AppConfig, Case, CheckSpec, Config
from regressa.records import CheckResult, Counts, Run, Side, Trial, TrialKey, VersionInfo
from regressa.trace.events import Usage

Words = Mapping[str, Sequence[str]]


def make_trial(side: Side, case_id: str, number: int, word: str, steps: Sequence[str]) -> Trial:
    kind, _, where = word.partition(":")
    checks = tuple(
        CheckResult(
            index=index,
            step=step,
            kind="contains",
            name=f"contains {step}",
            status="failed" if step == where else "passed",
            detail=f"{step} is wrong" if step == where else "",
        )
        for index, step in enumerate(steps)
    )
    return Trial(
        key=TrialKey(side=side, case_id=case_id, trial=number),
        status={"crash": "failed", "outage": "errored"}.get(kind, "ok"),  # type: ignore[arg-type]
        checks=() if kind == "outage" else checks,
        duration_ms=1000,
        usage=Usage(requests=1, usd=0.01),
    )


def make_run(
    base: Words | None,
    candidate: Words,
    *,
    steps: Sequence[str] = ("answer",),
    must_pass: Sequence[str] = (),
    **config: Any,
) -> Run:
    sides: tuple[tuple[Side, Words], ...] = (("candidate", candidate),)
    if base is not None:
        sides = (("base", base), *sides)
    planned = max((len(row) for _, words in sides for row in words.values()), default=1)
    config = {"trials": max(planned, 1), **config}
    ids = dict.fromkeys(case_id for _, words in sides for case_id in words)
    checks = tuple(CheckSpec(kind="contains", arg="x", at=step) for step in steps)
    labels = {"base": "main", "candidate": "working copy"}
    return Run(
        id="r1",
        created_at="2026-01-01T00:00:00+00:00",
        config=Config(app=AppConfig(run="x"), steps=tuple(steps), **config),
        cases=tuple(Case(id=i, input=1, checks=checks, must_pass=i in must_pass) for i in ids),
        versions=tuple(VersionInfo(side=side, label=labels[side]) for side, _ in sides),
        trials=tuple(
            make_trial(side, case_id, number, word, steps)
            for side, words in sides
            for case_id, row in words.items()
            for number, word in enumerate(row)
        ),
    )


def items_trial(side: Side, case_id: str, number: int, counts: tuple[int, int, int] | None) -> Trial:
    """A trial with one `items` check. None means the app crashed."""
    if counts is None:
        return Trial(key=TrialKey(side=side, case_id=case_id, trial=number), status="failed")
    matched, extra, missed = counts
    check = CheckResult(
        index=0,
        step="answer",
        kind="items",
        name="items",
        status="passed" if extra == missed == 0 else "failed",
        counts=Counts(matched=matched, extra=extra, missed=missed),
    )
    return Trial(key=TrialKey(side=side, case_id=case_id, trial=number), status="ok", checks=(check,))


ItemRows = Mapping[str, Sequence[tuple[int, int, int] | None]]


def items_run(base: ItemRows | None, candidate: ItemRows, **config: Any) -> Run:
    words = {case_id: ["ok"] for case_id in {**(base or {}), **candidate}}
    run = make_run(None if base is None else words, words, **config)
    checks = (CheckSpec(kind="items", arg=["x"]),)
    sides: tuple[tuple[Side, ItemRows], ...] = (("candidate", candidate),)
    if base is not None:
        sides = (("base", base), *sides)
    return run.model_copy(
        update={
            "cases": tuple(case.model_copy(update={"checks": checks}) for case in run.cases),
            "trials": tuple(
                items_trial(side, case_id, number, counts)
                for side, rows in sides
                for case_id, row in rows.items()
                for number, counts in enumerate(row)
            ),
        }
    )


def same(count: int, row: Sequence[str], prefix: str = "c") -> dict[str, Sequence[str]]:
    """`count` cases with the same trials."""
    return {f"{prefix}{number}": row for number in range(count)}
