"""The promise on the box, for three kinds of app: it got worse, and this step broke."""

import subprocess
import sys
from pathlib import Path

import pytest

from regressa import demo, session
from regressa.config.loader import load_project
from regressa.demo import DEMOS, Demo


def compare(folder: Path, base: str, candidate: str | None) -> session.Outcome:
    plan = session.Plan(base=session.Wanted(ref=base), candidate=session.Wanted(ref=candidate), trials=2)
    return session.execute(load_project(folder), plan, say=lambda _: None)


def git(folder: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=folder, check=True)


@pytest.mark.parametrize("app", DEMOS, ids=lambda d: d.name)
def test_names_the_step_that_broke(app: Demo, tmp_path: Path) -> None:
    demo.create(demo.find(app.name), tmp_path)
    outcome = compare(tmp_path, "before", "after")
    assert outcome.analysis.verdict.result == "FAIL"
    assert outcome.analysis.blame is not None
    assert outcome.analysis.blame.step == app.broken_step
    assert outcome.report.is_file()


def test_the_same_version_twice_is_not_worse(tmp_path: Path) -> None:
    demo.create(demo.find("agent"), tmp_path)
    git(tmp_path, "checkout", "--quiet", "before")
    agent = tmp_path / "agent.py"
    slips = "random.random() > 1 / 30"
    code = agent.read_text("utf-8")
    assert slips in code
    agent.write_text(code.replace(slips, "True"), "utf-8")
    identity = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
    git(tmp_path, *identity, "commit", "--quiet", "-am", "steady")
    outcome = compare(tmp_path, "HEAD", "HEAD")
    # This agent never slips, so any lost run is a mistake of Regressa, not bad luck.
    assert [trial for trial in outcome.run.trials if not trial.passed] == []
    assert outcome.analysis.verdict.result == "PASS"


def test_the_command_fails_a_build_and_leaves_the_working_copy_alone(tmp_path: Path) -> None:
    demo.create(demo.find("agent"), tmp_path)
    notes = tmp_path / "notes.txt"
    notes.write_text("not committed", encoding="utf-8")
    args = [sys.executable, "-m", "regressa", "compare", "before", "--trials", "1", "--summary", "pr.md"]
    done = subprocess.run(args, cwd=tmp_path, capture_output=True, text=True, check=False, timeout=120)
    assert done.returncode == 1, done.stderr
    assert done.stdout.startswith("FAIL")
    assert "`act`" in (tmp_path / "pr.md").read_text("utf-8")
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=tmp_path, capture_output=True, text=True, check=True
    )
    assert sorted(status.stdout.split()) == ["??", "??", "notes.txt", "pr.md"]
    assert notes.read_text("utf-8") == "not committed"
