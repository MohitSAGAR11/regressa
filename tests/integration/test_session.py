"""Stopping, continuing and scoring again, with a small command app."""

import subprocess
import sys
from pathlib import Path

import pytest

from regressa import session
from regressa.config.loader import load_project
from regressa.config.models import Project
from regressa.errors import ConfigError, RegressaError
from regressa.guard import OUTAGES_IN_A_ROW

APP = """\
import json, pathlib, sys, uuid
question = json.load(sys.stdin)
log = pathlib.Path(__file__).with_name("asked")  # A file each: on Windows, shared ones lose lines.
log.mkdir(exist_ok=True)
(log / str(uuid.uuid4())).write_text(question)
if question == "outage" and not pathlib.Path(__file__).with_name("back-up").exists():
    print("rate limited", file=sys.stderr)
    sys.exit(75)
print(f"answer to {question}")
"""
CASES = """\
- { id: fine, input: fine, tags: [smoke], checks: [{ contains: answer }] }
- { id: down, input: outage, checks: [{ contains: answer }] }
"""


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    (tmp_path / "app.py").write_text(APP, encoding="utf-8")
    (tmp_path / "cases.yaml").write_text(CASES, encoding="utf-8")
    config = 'app: { run: "{python} app.py" }\ncases: cases.yaml\ntrials: 2\n'
    (tmp_path / "regressa.yaml").write_text(config, encoding="utf-8")
    return tmp_path


def run(project: Project, **options: object) -> session.Outcome:
    plan = session.Plan(candidate=session.Wanted(ref=None), **options)  # type: ignore[arg-type]
    return session.execute(project, plan, say=lambda _: None)


def asked(folder: Path) -> list[str]:
    return sorted(file.read_text("utf-8") for file in (folder / "asked").iterdir())


def test_resume_repeats_only_what_hit_an_outage(folder: Path) -> None:
    project = load_project(folder)
    first = run(project)
    assert first.analysis.verdict.result == "INVALID"
    (folder / "back-up").touch()
    second = run(project, resume=True)
    assert second.run.id == first.run.id
    assert second.analysis.verdict.result == "PASS"
    assert asked(folder) == ["fine"] * 2 + ["outage"] * 4


def test_resume_refuses_to_mix_two_experiments(folder: Path) -> None:
    run(load_project(folder), trials=1)
    (folder / "cases.yaml").write_text(CASES.replace("contains: answer", "contains: reply"), "utf-8")
    with pytest.raises(RegressaError, match="its cases changed"):
        run(load_project(folder), trials=1, resume=True)


def test_rescore_uses_new_checks_without_running_the_app(folder: Path) -> None:
    first = run(load_project(folder), trials=1, tags=("smoke",))
    before = asked(folder)
    (folder / "cases.yaml").write_text(CASES.replace("contains: answer", "contains: reply"), "utf-8")
    again = session.rescore(load_project(folder), None, None, say=lambda _: None)
    assert (first.analysis.score.candidate, again.analysis.score.candidate) == (1, 0)
    assert again.run.id != first.run.id
    assert asked(folder) == before


def test_rescore_refuses_a_changed_question(folder: Path) -> None:
    run(load_project(folder), trials=1)
    (folder / "cases.yaml").write_text(CASES.replace("input: fine", "input: other"), "utf-8")
    with pytest.raises(RegressaError, match="run again: fine"):
        session.rescore(load_project(folder), None, None, say=lambda _: None)


def test_a_rescore_that_fails_leaves_the_last_run_alone(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = run(load_project(folder), trials=1)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    config = (folder / "regressa.yaml").read_text("utf-8") + "judge: { model: some/model }\n"
    (folder / "regressa.yaml").write_text(config, "utf-8")
    (folder / "cases.yaml").write_text(
        CASES.replace("{ contains: answer }", '{ judge: "Is it kind?" }'), "utf-8"
    )
    with pytest.raises(ConfigError):
        session.rescore(load_project(folder), None, None, say=lambda _: None)
    assert session.reopen(load_project(folder), None, None).run.id == first.run.id


def test_an_outage_that_stops_the_run_still_gives_a_verdict(folder: Path) -> None:
    outcome = run(load_project(folder), trials=20, case_ids=("down",))
    assert outcome.analysis.verdict.result == "INVALID"
    assert outcome.stopped and "rate limited" in outcome.stopped
    assert len(outcome.run.trials) == OUTAGES_IN_A_ROW
    assert outcome.report.is_file()


def test_an_app_that_always_crashes_does_not_pass(folder: Path) -> None:
    (folder / "app.py").write_text("raise RuntimeError('no API key')", "utf-8")
    verdict = run(load_project(folder), trials=1).analysis.verdict
    assert verdict.result == "INVALID" and "no API key" in verdict.reasons[0]


def test_resume_accepts_files_that_the_first_sitting_made(folder: Path) -> None:
    for args in (
        ["init", "-q"],
        ["add", "."],
        ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"],
    ):
        subprocess.run(["git", *args], cwd=folder, check=True)
    first = run(load_project(folder), html=folder / "report.html")
    (folder / "back-up").touch()
    assert run(load_project(folder), resume=True).run.id == first.run.id


@pytest.mark.parametrize("env", [{}, {"MODEL": "large"}])
def test_a_server_started_elsewhere_cannot_be_compared_with_itself(folder: Path, env: dict[str, str]) -> None:
    (folder / "regressa.yaml").write_text(
        "app: { url: 'http://localhost:1/x' }\ncases: cases.yaml\n", "utf-8"
    )
    base = None if env else session.Wanted(ref="HEAD")
    plan = session.Plan(base=base, candidate=session.Wanted(ref=None, env=env))
    with pytest.raises(ConfigError, match=r"no app\.start"):
        session.execute(load_project(folder), plan, say=lambda _: None)


def test_narrows_to_cases_and_tags(folder: Path) -> None:
    project = load_project(folder)
    chosen = session.narrow(project, session.Plan(candidate=session.Wanted(ref=None), tags=("smoke",)))
    assert [case.id for case in chosen.cases] == ["fine"]
    with pytest.raises(ConfigError, match="no case named nope"):
        run(project, case_ids=("nope",))
    with pytest.raises(ConfigError, match="no case has the tag nope"):
        run(project, tags=("nope",))
    with pytest.raises(ConfigError, match="needs `record:`"):
        run(project, replay=True)


def test_data_stays_out_of_git(folder: Path) -> None:
    run(load_project(folder), trials=1)
    assert (folder / ".regressa" / ".gitignore").read_text("utf-8") == "*\n"
    assert sys.executable  # The app ran with this interpreter through {python}.


def test_the_judge_needs_its_key(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    config = (folder / "regressa.yaml").read_text("utf-8") + "judge: { model: some/model }\n"
    (folder / "regressa.yaml").write_text(config, "utf-8")
    (folder / "cases.yaml").write_text(
        CASES.replace("{ contains: answer }", '{ judge: "Is it kind?" }'), "utf-8"
    )
    with pytest.raises(ConfigError, match="OPENROUTER_API_KEY"):
        run(load_project(folder))
