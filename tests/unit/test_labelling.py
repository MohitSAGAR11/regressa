"""Labelling hides the verdict, saves at once, and calibration states its limits."""

from pathlib import Path

import pytest

from regressa.checks.calibration import Sample
from regressa.config.models import AppConfig, Case, CheckSpec, Config, JudgeConfig, Project
from regressa.errors import RegressaError
from regressa.labelling import _shown, ask_labels, calibration_text
from regressa.records import CheckResult, Run, Trial, TrialKey, VersionInfo
from regressa.session import open_store

QUESTION = "Is it polite?"


def judged(case_id: str, passed: bool) -> Trial:
    check = CheckResult(
        index=0,
        step="output",
        kind="judge",
        name=QUESTION,
        status="passed" if passed else "failed",
        detail="JUDGE REASON",
    )
    key = TrialKey(side="candidate", case_id=case_id, trial=0)
    return Trial(key=key, status="ok", output=f"answer {case_id}", checks=(check,))


@pytest.fixture
def project(tmp_path: Path) -> Project:
    config = Config(app=AppConfig(run="x"), judge=JudgeConfig(model="m"))
    checks = (CheckSpec(kind="judge", arg=QUESTION),)
    cases = tuple(Case(id=name, input="hi", checks=checks) for name in "abcd")
    made = Project(root=tmp_path, config=config, cases=cases)
    run = Run(
        id="r1",
        created_at="2026-01-01T00:00:00+00:00",
        config=config,
        cases=cases,
        versions=(VersionInfo(side="candidate", label="working copy"),),
        trials=tuple(judged(name, name in "ab") for name in "abcd"),
    )
    with open_store(made) as store:
        store.create_run(run)
    return made


def label(project: Project, *answers: str) -> tuple[int, str]:
    said: list[str] = []
    typed = iter(answers)
    given = ask_labels(project, None, 20, prompt=lambda _: next(typed), say=said.append)
    return given, "\n".join(said)


def test_shows_the_answer_but_not_the_verdict(project: Project) -> None:
    given, shown = label(project, "y", "what", "N", "s", "q")
    assert given == 2
    assert QUESTION in shown and "answer " in shown and "Please type" in shown
    assert "JUDGE REASON" not in shown


def test_model_output_cannot_control_the_terminal() -> None:
    key = TrialKey(side="candidate", case_id="a", trial=0)
    sample = Sample(
        run_id="r", key=key, check_index=0, question="q", context="", output="a\x1b]52;c;eA==\x07\nb\tc é"
    )
    shown = _shown(sample, "1 of 1")
    assert "\x1b" not in shown and "\x07" not in shown and "\nb\tc é" in shown


def test_never_asks_twice(project: Project) -> None:
    assert label(project, "y", "q")[0] == 1
    assert label(project, "y", "y", "y")[0] == 3
    with pytest.raises(RegressaError, match="no judge answers left"):
        label(project)


def test_calibration_counts_agreement_and_warns_about_few_labels(project: Project) -> None:
    with pytest.raises(RegressaError, match="no labels yet"):
        calibration_text(project)
    label(project, "y", "y", "y", "y")
    text = calibration_text(project)
    assert "2 of 4 answers (50%)" in text
    assert "Judge said no, you said yes: 2." in text
    assert "at least 60" in text
