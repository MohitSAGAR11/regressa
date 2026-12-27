"""Whole runs of real apps: two git versions, real processes, all three demos."""

import _thread
import json
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import psutil
import pytest

from regressa import demo
from regressa.config.loader import load_project
from regressa.config.models import Limits, Project
from regressa.errors import AppError, LimitReached
from regressa.proxy.base import Traffic
from regressa.records import Side, Trial, TrialKey
from regressa.runner.suite import run_suite
from regressa.trace.events import ToolEvent
from regressa.versions.base import ReadyVersion
from regressa.versions.worktree import prepare


@pytest.fixture(autouse=True)
def own_temporary_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """So that a test can see whether anything was left behind."""
    folder = tmp_path / "temporary"
    folder.mkdir()
    for name in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.setenv(name, str(folder))
    monkeypatch.setattr(tempfile, "tempdir", None)
    # The machine's temporary folder may itself be inside a repository.
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.resolve().parent))
    return folder


def project_with(root: Path, code: str, app: str = "run: '{python} app.py'", cases: int = 1) -> Project:
    root.mkdir()
    (root / "app.py").write_text(code, encoding="utf-8")
    (root / "regressa.yaml").write_text(f"app: {{{app}}}\ncases: cases.yaml\ntrials: 2\n", encoding="utf-8")
    entries = [{"id": f"c{n}", "input": n, "checks": [{"contains": "yes"}]} for n in range(cases)]
    (root / "cases.yaml").write_text(json.dumps(entries), encoding="utf-8")
    return load_project(root)


def current(project: Project, side: Side = "candidate") -> ReadyVersion:
    return prepare(project, side=side, ref=None, env={})


def with_limits(project: Project, **limits: Any) -> Project:
    return project.model_copy(
        update={"config": project.config.model_copy(update={"limits": Limits(**limits)})}
    )


def rate(trials: list[Trial], side: Side, step: str) -> float:
    results = [c.status == "passed" for t in trials if t.key.side == side for c in t.checks if c.step == step]
    return sum(results) / len(results)


@pytest.mark.parametrize("name", ["shop", "support", "agent"])
def test_demos_lose_quality_in_the_broken_step(name: str, tmp_path: Path) -> None:
    if name == "support" and shutil.which("node") is None:
        pytest.skip("needs Node.js")
    chosen = demo.find(name)
    demo.create(chosen, tmp_path / "demo")
    project = load_project(tmp_path / "demo")
    config = project.config.model_copy(update={"trials": 1})
    project = project.model_copy(update={"config": config, "cases": project.cases[:8]})
    versions = [
        prepare(project, side="base", ref="before", env={}),
        prepare(project, side="candidate", ref=None, env={}),
    ]
    trials = list(run_suite(project, versions))
    assert len(trials) == 16 and all(t.status == "ok" for t in trials), [t.error for t in trials]
    fell = {
        step: rate(trials, "base", step) - rate(trials, "candidate", step)
        for step in project.config.step_names
    }
    assert fell[chosen.broken_step] >= 0.25
    first = project.config.step_names[0]
    assert first == chosen.broken_step or fell[first] < 0.2
    if name == "agent":
        assert any(isinstance(event, ToolEvent) for event in trials[0].events)


def test_nothing_is_left_behind(tmp_path: Path, own_temporary_folder: Path) -> None:
    code = "import os; open(os.environ['REGRESSA_TRACE'], 'w').write('oops'); print('yes')"
    project = project_with(tmp_path / "app", code)
    trials = list(run_suite(project, [current(project)]))
    assert [t.status for t in trials] == ["failed"] * 2 and "not JSON" in (trials[0].error or "")
    assert list(own_temporary_folder.iterdir()) == []


def test_skips_what_is_done(tmp_path: Path) -> None:
    project = project_with(tmp_path / "app", "print('yes')", cases=2)
    done = frozenset(TrialKey(side="candidate", case_id=c, trial=t) for c, t in (("c0", 0), ("c1", 1)))
    left = {(t.key.case_id, t.key.trial) for t in run_suite(project, [current(project)], skip=done)}
    assert left == {("c0", 1), ("c1", 0)}
    everything = frozenset(t.key for t in run_suite(project, [current(project)]))
    assert list(run_suite(project, [current(project)], skip=everything)) == []


def test_ctrl_c_stops_the_apps_at_once(tmp_path: Path, own_temporary_folder: Path) -> None:
    code = (
        "import os, pathlib, sys, time\n"
        "if sys.stdin.read() == '0': print('yes'); sys.exit()\n"
        "pathlib.Path(f'pid{os.getpid()}').touch(); time.sleep(100)\n"
    )
    project = with_limits(project_with(tmp_path / "app", code, cases=3), parallel=3, seconds=100)

    def interrupt_when_running() -> None:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline and not list((tmp_path / "app").glob("pid*")):
            time.sleep(0.05)
        time.sleep(0.5)
        _thread.interrupt_main()

    threading.Thread(target=interrupt_when_running, daemon=True).start()
    seen: list[Trial] = []
    started = time.monotonic()
    with pytest.raises(KeyboardInterrupt):
        for trial in run_suite(project, [current(project)]):
            seen.append(trial)
    assert time.monotonic() - started < 70
    assert {t.key.case_id for t in seen} <= {"c0"} and all(t.status == "ok" for t in seen)
    pids = [int(p.name.removeprefix("pid")) for p in (tmp_path / "app").glob("pid*")]
    assert pids and not any(psutil.pid_exists(pid) for pid in pids)
    assert list(own_temporary_folder.iterdir()) == []


class OneAtATime:
    """Fails if two trials of one side overlap, and stops the run after a few."""

    def __init__(self, limit: int) -> None:
        self._limit = limit
        self._open: dict[Side, TrialKey] = {}
        self.finished: list[TrialKey] = []

    def trial_env(self, key: TrialKey) -> dict[str, str]:
        raise AssertionError("a server serves many trials")

    def server_env(self, side: Side) -> dict[str, str]:
        return {"OPENAI_API_KEY": f"token-{side}"}

    def begin(self, key: TrialKey) -> None:
        assert key.side not in self._open
        self._open = {**self._open, key.side: key}

    def finish(self, key: TrialKey) -> Traffic:
        self._open = {side: other for side, other in self._open.items() if side != key.side}
        self.finished.append(key)
        return Traffic()

    def check_limits(self) -> None:
        if len(self.finished) >= self._limit:
            raise LimitReached("reached limits.max_requests")


SERVER = """
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(("yes " + os.environ["OPENAI_API_KEY"]).encode())

import socket
socket.getfqdn = str  # HTTPServer asks for its own name, which takes 35 s on some Macs.
ThreadingHTTPServer(("127.0.0.1", int(os.environ["PORT"])), Handler).serve_forever()
"""


def test_a_recorded_server_answers_one_trial_at_a_time_until_the_limit(tmp_path: Path) -> None:
    app = "start: '{python} app.py', url: 'http://127.0.0.1:{port}/'"
    project = project_with(tmp_path / "app", SERVER, app=app, cases=10)
    recorder = OneAtATime(limit=8)
    seen: list[Trial] = []
    versions = [current(project, "base"), current(project)]
    with pytest.raises(LimitReached, match="max_requests"):
        for trial in run_suite(project, versions, recorder=recorder):
            seen.append(trial)
    assert {t.key for t in seen} == set(recorder.finished) and 8 <= len(seen) < 40
    assert all(t.output == f"yes token-{t.key.side}" for t in seen)


def test_a_server_that_does_not_start_stops_the_run(tmp_path: Path) -> None:
    app = "start: '{python} app.py', url: 'http://127.0.0.1:{port}/'"
    project = project_with(tmp_path / "app", "raise SystemExit('no model file')", app=app)
    with pytest.raises(AppError, match="no model file"):
        list(run_suite(project, [current(project)]))


def test_closing_the_run_early_stops_the_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = "start: '{python} app.py', url: 'http://127.0.0.1:{port}/'"
    code = SERVER.replace('"yes "', 'str(os.getpid()) + "yes "')
    project = project_with(tmp_path / "app", code, app=app, cases=20)
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    listed = project.config.app.model_copy(update={"env": ("OPENAI_API_KEY",)})
    config = project.config.model_copy(update={"app": listed})
    project = project.model_copy(update={"config": config})
    trials = run_suite(project, [current(project)])
    pid = int(str(next(trials).output).split("yes")[0])
    trials.close()  # type: ignore[attr-defined]
    assert not psutil.pid_exists(pid)


def test_code_from_the_users_copy_stops_the_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A failed trial would look as if the old version were worse."""
    code = "def ask(case):\n    import tool\n    return tool.WHO"
    project = project_with(tmp_path / "app", code, "function: 'app:ask', env: [PYTHONPATH]")
    tools = tmp_path / "app" / "packages"
    tools.mkdir()
    (tools / "tool.py").write_text("WHO = 'yes'")
    for args in (["init"], ["add", "--all"], ["commit", "--message", "first"]):
        identity = [
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "commit.gpgsign=false",
        ]
        subprocess.run(["git", *identity, *args], cwd=tmp_path / "app", check=True, capture_output=True)
    monkeypatch.setenv("PYTHONPATH", str(tools))
    assert [t.status for t in run_suite(project, [current(project)])] == ["ok", "ok"]
    old = prepare(project, side="base", ref="HEAD", env={})
    trials = run_suite(project, [old, current(project)])
    with pytest.raises(AppError, match=r"`tool`.*tool\.py"):
        for trial in trials:
            assert trial.key.side == "candidate" and trial.status == "ok"
