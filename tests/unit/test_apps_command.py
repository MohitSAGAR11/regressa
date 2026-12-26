"""Command and function apps, run for real as child processes."""

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from regressa.apps import make_app
from regressa.apps.base import AppReply, AppRequest
from regressa.apps.command import parse_output
from regressa.config.models import AppConfig, Case, CheckSpec, Config, Project, RecordConfig
from regressa.errors import AppError
from regressa.records import TrialKey, VersionInfo
from regressa.versions.base import ReadyVersion

CASE = Case(id="one", input=1, checks=(CheckSpec(kind="contains", arg="x"),))
KEY = TrialKey(side="candidate", case_id="one", trial=0)


def ask(
    folder: Path,
    app: AppConfig,
    value: Any = None,
    *,
    seconds: float = 20,
    env: dict[str, str] | None = None,
    record: RecordConfig | None = None,
    workspace: Path | None = None,
) -> AppReply:
    project = Project(root=folder, config=Config(app=app, record=record), cases=(CASE,))
    info = VersionInfo(side="candidate", label="working copy", env={"FROM_VERSION": "yes"})
    ready = ReadyVersion(info=info, checkout=folder, cwd=folder)
    request = AppRequest(
        key=KEY, input=value, trace_path=folder / "trace", workspace=workspace, seconds=seconds, env=env or {}
    )
    with make_app(ready, project, None) as running:
        return running.call(request)


def command(folder: Path, code: str, value: Any = None, **options: Any) -> AppReply:
    (folder / "app.py").write_text(code, encoding="utf-8")
    return ask(folder, AppConfig(run="{python} app.py", **options.pop("app", {})), value, **options)


def function(folder: Path, code: str, value: Any = None, name: str = "app:ask", **options: Any) -> AppReply:
    (folder / "app.py").write_text(code, encoding="utf-8")
    return ask(folder, AppConfig(function=name), value, **options)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{"a": [1, null]}\n', {"a": [1, None]}),
        ("  plain words \n", "plain words"),
        ("", ""),
        ("NaN", "NaN"),
        ('{"a": Infinity}', '{"a": Infinity}'),
        ("9" * 5000, "9" * 5000),
        ("[" * 5000 + "]" * 5000, "[" * 5000 + "]" * 5000),
    ],
)
def test_output_is_json_or_text(text: str, expected: Any) -> None:
    assert parse_output(text) == expected


def test_command_gets_json_and_answers(tmp_path: Path) -> None:
    code = "import json, sys; print(json.dumps({'said': json.load(sys.stdin)['q']}, ensure_ascii=False))"
    reply = command(tmp_path, code, {"q": "café ₹ 日本"})
    assert (reply.status, reply.output, reply.error) == ("ok", {"said": "café ₹ 日本"}, None)


def test_command_sees_trace_workspace_and_settings(tmp_path: Path) -> None:
    names = ["REGRESSA_TRACE", "REGRESSA_WORKSPACE", "FROM_VERSION", "TOKEN"]
    code = f"import json, os; print(json.dumps([os.environ.get(n) for n in {names}]))"
    reply = command(tmp_path, code, env={"TOKEN": "t"}, workspace=tmp_path / "w")
    assert reply.output == [str(tmp_path / "trace"), str(tmp_path / "w"), "yes", "t"]
    assert command(tmp_path, code).output == [str(tmp_path / "trace"), None, "yes", None]


@pytest.mark.parametrize(
    ("ending", "status", "error"),
    [
        ("sys.exit(75)", "errored", "slow down"),
        ("sys.exit(4)", "failed", "exit code 4: slow down"),
        ("raise ValueError('bad input')", "failed", "ValueError: bad input"),
    ],
)
def test_exit_codes(tmp_path: Path, ending: str, status: str, error: str) -> None:
    reply = command(tmp_path, f"import sys; print('slow down', file=sys.stderr); {ending}")
    assert reply.status == status and reply.output is None
    assert reply.error is not None and error in reply.error


def test_a_failure_without_stderr_shows_what_was_printed(tmp_path: Path) -> None:
    reply = command(tmp_path, "import sys; print('no config'); sys.exit(1)")
    assert reply.error == "exit code 1: no config"
    assert command(tmp_path, "import sys; sys.exit(2)").error == "exit code 2"
    assert "exit code 75" in (command(tmp_path, "import sys; sys.exit(75)").error or "")


SECRET = "sk-0123456789abcdefghijklmnopqrstuvwxyz"


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_a_secret_across_the_cut_does_not_reach_the_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stream: str
) -> None:
    monkeypatch.setenv("LISTED", SECRET)
    code = f"import os, sys; print(os.environ['LISTED'] + 'x' * 1980, file=sys.{stream}); sys.exit(1)"
    error = command(tmp_path, code, app={"env": ("LISTED",)}).error or ""
    assert error.startswith("exit code 1: ") and "wxyz" not in error


def test_running_out_of_time_is_a_failure(tmp_path: Path) -> None:
    reply = command(tmp_path, "import time; time.sleep(60)", seconds=1)
    assert (reply.status, reply.error) == ("failed", "the app gave no answer within 1 seconds")


def test_function_result_is_not_mixed_with_prints(tmp_path: Path) -> None:
    code = (
        "import os, subprocess, sys\n"
        "print('loading')\n"
        "def ask(case):\n"
        "    print('thinking'); os.write(1, b'raw'); subprocess.run([sys.executable, '-c', 'print(1)'])\n"
        "    return {'q': case['q'], 'n': '12'}\n"
    )
    assert function(tmp_path, code, {"q": "é"}).output == {"q": "é", "n": "12"}


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("async def ask(case):\n    await asyncio.sleep(0)\n    return 'later'", "later"),
        ("def ask(case):\n    return '12'", "12"),
        ("def ask(case):\n    return Answer('hi', [1])", {"text": "hi", "ids": [1]}),
        ("def ask(case):\n    return Model()", {"mode": "json"}),
        ("def ask(case):\n    return None", None),
        ("import http.client, json\ndef ask(case):\n    return http.client.OK", 200),
    ],
)
def test_function_results(tmp_path: Path, body: str, expected: Any) -> None:
    helpers = (
        "import asyncio, dataclasses\n"
        "@dataclasses.dataclass\nclass Answer:\n    text: str\n    ids: list\n"
        "class Model:\n    def model_dump(self, mode): return {'mode': mode}\n"
    )
    assert function(tmp_path, helpers + body).output == expected


@pytest.mark.parametrize(
    ("body", "name", "status", "error"),
    [
        ("def ask(case): return 1 / 0", "app:ask", "failed", "ZeroDivisionError"),
        ("def ask(case): return object()", "app:ask", "failed", "returned object, which is not JSON"),
        ("def ask(case): return float('nan')", "app:ask", "failed", "not JSON compliant"),
        ("def other(case): return 1", "app:ask", "failed", "has no attribute 'ask'"),
        ("def ask(case): return 1", "missing:ask", "failed", "No module named 'missing'"),
        ("import sys\ndef ask(case): sys.exit(75)", "app:ask", "errored", "exit code 75"),
    ],
)
def test_function_failures(tmp_path: Path, body: str, name: str, status: str, error: str) -> None:
    reply = function(tmp_path, body, name=name)
    assert reply.status == status
    assert reply.error is not None and error in reply.error


def test_function_can_be_a_method_in_a_package(tmp_path: Path) -> None:
    (tmp_path / "pkg").mkdir()
    code = "class Bot:\n    @staticmethod\n    def ask(case): return case\n"
    (tmp_path / "pkg" / "bot.py").write_text(code)
    assert ask(tmp_path, AppConfig(function="pkg.bot:Bot.ask"), [1]).output == [1]


def test_function_uses_the_chosen_python(tmp_path: Path) -> None:
    app = AppConfig(function="app:ask", python=str(tmp_path / "nope" / "python"))
    with pytest.raises(AppError, match="could not start"):
        ask(tmp_path, app)


def test_helper_needs_nothing_but_the_standard_library() -> None:
    from regressa.apps.function import HELPER

    source = HELPER.read_text(encoding="utf-8")
    imported = {line.split()[1] for line in source.splitlines() if line.startswith("import ")}
    assert imported and imported <= sys.stdlib_module_names
    assert "from regressa" not in source


def test_helper_loads_slow_modules_only_when_needed(tmp_path: Path) -> None:
    code = "import sys\nslow = {'asyncio', 'dataclasses', 'inspect', 'traceback', 'typing'}\n"
    loaded = function(tmp_path, f"{code}def ask(case): return sorted(slow & set(sys.modules))")
    assert (loaded.status, loaded.output) == ("ok", [])


def test_recorded_command_gets_the_token_not_the_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-very-real")
    code = "import json, os; print(json.dumps(dict(os.environ)))"
    reply = command(
        tmp_path,
        code,
        app={"env": ("OPENROUTER_API_KEY",)},
        record=RecordConfig(),
        env={"OPENAI_API_KEY": "throwaway"},
    )
    assert "sk-very-real" not in json.dumps(reply.output)
    assert isinstance(reply.output, dict) and reply.output["OPENAI_API_KEY"] == "throwaway"
