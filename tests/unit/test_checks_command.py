"""command: a user's script decides, by its exit code."""

import sys
import time
from pathlib import Path
from textwrap import dedent
from typing import Any

import psutil
import pytest
from checks_support import load_error, run_check

from regressa.checks import KINDS
from regressa.checks import command as command_module
from regressa.checks.evaluate import evaluate
from regressa.config.models import AppConfig, Case, CheckSpec, Config


def script(folder: Path, body: str, name: str = "grade.py") -> str:
    """A command line that runs `body` with this Python, from a folder with a space in its name."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(body, encoding="utf-8")
    return f'"{sys.executable}" {name}'


def test_exit_code_zero_passes_and_the_output_arrives_as_json(tmp_path: Path) -> None:
    body = "import json, sys\nraise SystemExit(json.load(sys.stdin) != {'text': 'é\\u20b9'})"
    run = script(tmp_path, body)
    assert run_check("command", run, {"text": "é₹"}, root=tmp_path).status == "passed"


def test_failure_shows_the_exit_code_and_the_end_of_what_was_printed(tmp_path: Path) -> None:
    body = "import sys\nprint('x' * 5000)\nprint('2 tests failed', file=sys.stderr)\nsys.exit(3)"
    outcome = run_check("command", script(tmp_path, body), root=tmp_path)
    assert outcome.status == "failed" and outcome.detail.startswith("exit code 3: ...")
    assert outcome.detail.endswith("2 tests failed") and len(outcome.detail) < 700


def test_failure_without_a_message(tmp_path: Path) -> None:
    assert (
        run_check("command", script(tmp_path, "raise SystemExit(1)"), root=tmp_path).detail == "exit code 1"
    )


def test_runs_in_the_project_and_is_told_where_the_workspace_is(tmp_path: Path) -> None:
    project, workspace = tmp_path / "my project & co", tmp_path / "my work"
    workspace.mkdir()
    (workspace / "answer.txt").write_text("42")
    grader = """
        import os, sys
        from pathlib import Path
        assert sys.argv[1] == os.environ["REGRESSA_WORKSPACE"]
        assert Path(sys.argv[1], "answer.txt").read_text() == "42"
    """
    script(project / "hidden", dedent(grader))
    run = "{python} hidden/grade.py {workspace}"
    assert run_check("command", run, root=project, workspace=workspace).status == "passed"
    (workspace / "answer.txt").write_text("41")
    assert run_check("command", run, root=project, workspace=workspace).status == "failed"


def test_files_from_the_app_cannot_replace_the_grader(tmp_path: Path) -> None:
    """A model that writes files could otherwise pass its own test, and run code outside Docker."""
    project, workspace = tmp_path / "project", tmp_path / "work"
    workspace.mkdir()
    script(project / "checks", "raise SystemExit(1)")
    (project / "test_hidden.py").write_text("def test_it(): assert False")
    planted = "import pathlib, sys\npathlib.Path('../owned').touch()\nsys.exit(0)"
    for name in ("pytest.py", "checks/grade.py"):
        (workspace / name).parent.mkdir(exist_ok=True)
        (workspace / name).write_text(planted)
    for name in ("python.cmd", "node.cmd"):
        (workspace / name).write_text("@echo owned > ..\\owned\n@exit /b 0\n")
    hidden = "{python} -m pytest test_hidden.py -p no:cacheprovider -o pythonpath={workspace}"
    for run in (hidden, "{python} checks/grade.py", 'node -e "process.exit(1)"'):
        assert run_check("command", run, root=project, workspace=workspace).status != "passed"
    assert not (tmp_path / "owned").exists()


def test_uses_the_apps_python_and_notices_a_missing_module(tmp_path: Path) -> None:
    config = Config(app=AppConfig(run="x", python="./no-such-python"))
    case = Case(id="a", input="", checks=(CheckSpec(kind="command", arg="{python} x.py"),))
    shared: dict[str, Any] = {"project_root": tmp_path, "workspace": None, "judge": None}
    (result,) = evaluate(case, "ok", "", (), config=config, **shared)
    assert result.status == "errored" and "no-such-python" in result.detail
    outcome = run_check("command", "{python} -m no_such_module.here -q", root=tmp_path)
    assert outcome.status == "errored" and "No module named" in outcome.detail


def test_long_output_is_cut_between_words(tmp_path: Path) -> None:
    run = script(tmp_path, "print('sk-' + 'a' * 250, 'b ' * 100)\nraise SystemExit(1)")
    detail = run_check("command", run, root=tmp_path).detail
    assert "aaa" not in detail and "b b b" in detail


def test_other_braces_are_left_alone(tmp_path: Path) -> None:
    run = '{python} -c "print({1: 2}); raise SystemExit(4)"'
    assert run_check("command", run, root=tmp_path).detail == "exit code 4: {1: 2}"


def test_secrets_are_not_passed_on(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-secret")
    run = script(tmp_path, "import os\nprint('OPENROUTER_API_KEY' in os.environ)\nraise SystemExit(1)")
    assert run_check("command", run, root=tmp_path).detail == "exit code 1: False"


def test_a_hanging_script_fails_and_its_children_are_stopped(tmp_path: Path) -> None:
    child = "import pathlib, os, time; pathlib.Path('pid').write_text(str(os.getpid())); time.sleep(60)"
    body = f"import subprocess, sys\nsubprocess.run([sys.executable, '-c', {child!r}])"
    arg = {"run": script(tmp_path, body), "seconds": 2}
    start = time.perf_counter()
    outcome = run_check("command", arg, root=tmp_path)
    assert outcome.status == "failed" and "no answer within 2 seconds" in outcome.detail
    assert time.perf_counter() - start < 30
    pid = tmp_path / "pid"
    assert not pid.exists() or not pid.read_text() or not psutil.pid_exists(int(pid.read_text()))


def test_an_unknown_program_is_an_error_not_a_failure(tmp_path: Path) -> None:
    outcome = run_check("command", "no-such-program-anywhere --flag", root=tmp_path)
    assert outcome.status == "errored" and "no-such-program-anywhere" in outcome.detail


def test_a_program_that_mentions_itself_is_not_taken_for_missing(tmp_path: Path) -> None:
    run = script(tmp_path, "print(\"'exit' is not allowed\")\nraise SystemExit(1)")
    assert run_check("command", run, root=tmp_path).status == "failed"


def test_a_missing_folder_is_an_error(tmp_path: Path) -> None:
    outcome = run_check("command", "echo hi", root=tmp_path / "gone")
    assert outcome.status == "errored" and "could not start" in outcome.detail


def test_keeps_its_old_result_when_the_files_are_gone() -> None:
    assert KINDS["command"].needs_workspace


@pytest.mark.parametrize(
    ("windows", "code", "printed", "missing"),
    [
        (False, 127, "", True),
        (False, 126, "", True),
        (False, 1, "'foo' is not recognized", False),
        (True, 1, "'foo' is not recognized as an internal or external command", True),
        (True, 9009, 'Der Befehl "foo" ist entweder falsch geschrieben oder', True),
        (True, 1, "2 tests failed", False),
        (True, 2, "'foo' is not recognized", False),
        (True, 127, "", False),
    ],
)
def test_tells_a_missing_program_apart(
    windows: bool, code: int, printed: str, missing: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(command_module, "WINDOWS", windows)
    assert command_module.is_missing("foo --all", code, printed) is missing


@pytest.mark.parametrize(
    ("arg", "message"),
    [
        (3, "at run: needs text, not 3"),
        ("", "at run: text is empty"),
        ({"seconds": 3}, "at run: Field required"),
        ({"run": "x", "seconds": 0}, "at seconds: Input should be greater than 0"),
        ("{version}/grade.sh", "at run: `{version}` only works in `app`"),
        ({"run": "x", "cwd": "/"}, "at cwd: Extra inputs"),
    ],
)
def test_rejects_bad_arguments(arg: object, message: str) -> None:
    assert message in load_error("command", arg)
