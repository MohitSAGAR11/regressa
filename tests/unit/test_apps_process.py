"""Child processes: limits, environment and placeholders."""

import os
import shlex
import stat
import sys
import threading
import time
from pathlib import Path

import psutil
import pytest

from regressa.apps.environment import build_env
from regressa.apps.placeholders import Places, fill, host_places
from regressa.apps.process import TAIL_CHARS, Processes, decode, remove_tree, tail
from regressa.config.models import AppConfig, Case, CheckSpec, Config, Project, RecordConfig
from regressa.errors import AppError
from regressa.records import VersionInfo
from regressa.trace.redact import Redactor
from regressa.versions.base import ReadyVersion

CASE = Case(id="one", input=1, checks=(CheckSpec(kind="contains", arg="x"),))


def make_project(root: Path, app: AppConfig, record: RecordConfig | None = None) -> Project:
    return Project(root=root, config=Config(app=app, record=record), cases=(CASE,))


def make_ready(folder: Path, env: dict[str, str] | None = None) -> ReadyVersion:
    info = VersionInfo(side="candidate", label="working copy", env=env or {})
    return ReadyVersion(info=info, checkout=folder, cwd=folder)


def python(code: str) -> tuple[str, ...]:
    return (sys.executable, "-c", code)


def test_captures_both_streams_and_the_exit_code(tmp_path: Path) -> None:
    code = "import sys; print(sys.stdin.read()); print('oops', file=sys.stderr); sys.exit(3)"
    done = Processes().run(python(code), cwd=tmp_path, env=dict(os.environ), stdin=b"hello", seconds=20)
    assert (done.code, done.problem) == (3, None)
    assert done.stdout.strip() == b"hello"
    assert done.stderr.strip() == "oops"
    assert done.duration_ms > 0


def test_a_large_log_does_not_block_the_app(tmp_path: Path) -> None:
    code = "import sys; sys.stderr.write('x' * 3_000_000 + 'end'); print('done')"
    done = Processes().run(python(code), cwd=tmp_path, env=dict(os.environ), seconds=20)
    assert done.code == 0 and done.stdout.strip() == b"done"
    assert done.stderr.endswith("end") and len(done.stderr) < 10_000


def test_stops_an_app_that_prints_too_much(tmp_path: Path) -> None:
    code = "import sys\nwhile True: sys.stdout.write('x' * 100_000)"
    done = Processes().run(python(code), cwd=tmp_path, env=dict(os.environ), seconds=20, max_output=1_000_000)
    assert done.code is None and done.problem is not None and "printed more than 1 MB" in done.problem
    assert len(done.stdout) <= 1_000_000


def _alive(pid: int) -> bool:
    return psutil.pid_exists(pid) and psutil.Process(pid).status() != psutil.STATUS_ZOMBIE


def test_a_timeout_kills_grandchildren_too(tmp_path: Path) -> None:
    child = "import os, time, pathlib; pathlib.Path('pid').write_text(str(os.getpid())); time.sleep(60)"
    code = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {child!r}])"
    done = Processes().run(python(code), cwd=tmp_path, env=dict(os.environ), seconds=3)
    assert done.code is None and done.problem == "gave no answer within 3 seconds"
    assert not _alive(int((tmp_path / "pid").read_text()))


def test_closing_stops_what_is_running_and_refuses_more(tmp_path: Path) -> None:
    processes = Processes()
    timer = threading.Timer(0.5, processes.close)
    timer.start()
    started = time.monotonic()
    processes.run(python("import time; time.sleep(60)"), cwd=tmp_path, env=dict(os.environ), seconds=50)
    assert time.monotonic() - started < 20
    with pytest.raises(AppError, match="stopped"):
        processes.run(python("1"), cwd=tmp_path, env=dict(os.environ), seconds=5)


def test_a_missing_program_is_explained(tmp_path: Path) -> None:
    with pytest.raises(AppError, match="could not start no-such-program"):
        Processes().run(("no-such-program",), cwd=tmp_path, env=dict(os.environ), seconds=5)


SECRET = "sk-0123456789abcdefghijklmnopqrstuvwxyz"


@pytest.mark.parametrize("after", [TAIL_CHARS - 20, TAIL_CHARS - 1, TAIL_CHARS, 0])
def test_a_secret_across_the_cut_is_removed_whole(tmp_path: Path, after: int) -> None:
    log = tmp_path / "log"
    log.write_text("start " * 100_000 + SECRET + "." * after)
    end = tail(log, Redactor([SECRET]))
    assert len(end) == TAIL_CHARS
    assert not any(SECRET[n : n + 6] in end for n in range(len(SECRET) - 5))


def test_an_answer_that_was_cut_off_is_not_kept(tmp_path: Path) -> None:
    code = f"print('x' * 990 + {SECRET!r})"
    done = Processes().run(python(code), cwd=tmp_path, env=dict(os.environ), seconds=20, max_output=1000)
    assert done.problem and done.stdout == b""


def test_decode_survives_other_encodings() -> None:
    assert decode(b"\xef\xbb\xbfhi") == "hi"
    assert decode("é".encode("latin-1")) == "�"


def test_remove_tree_handles_read_only_files(tmp_path: Path) -> None:
    folder = tmp_path / "a" / "b"
    folder.mkdir(parents=True)
    file = folder / "f"
    file.write_text("x")
    file.chmod(stat.S_IREAD)
    folder.chmod(stat.S_IREAD | stat.S_IEXEC)
    remove_tree(tmp_path / "a")
    assert not (tmp_path / "a").exists()


def test_environment_is_built_in_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LISTED", "from shell")
    monkeypatch.setenv("UNLISTED", "private")
    monkeypatch.setenv("MODEL", "from shell")
    app = AppConfig(run="x", env=("LISTED", "MODEL", "ABSENT"), set={"MODEL": "from set", "A": "set"})
    env = build_env(
        make_ready(tmp_path, {"A": "version", "B": "version"}), make_project(tmp_path, app), {"B": "request"}
    )
    assert env["LISTED"] == "from shell" and env["MODEL"] == "from set"
    assert env["A"] == "version" and env["B"] == "request"
    assert "UNLISTED" not in env and "ABSENT" not in env
    assert env["PATH"] == os.environ["PATH"]


def test_the_real_key_never_reaches_a_recorded_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REAL_KEY", "sk-real-key")
    monkeypatch.setenv("COPY", "sk-real-key")
    monkeypatch.setenv("OTHER", "fine")
    app = AppConfig(run="x", env=("REAL_KEY", "COPY", "OTHER"))
    project = make_project(tmp_path, app, RecordConfig(key_env="REAL_KEY"))
    env = build_env(make_ready(tmp_path), project, {})
    assert "sk-real-key" not in env.values() and env["OTHER"] == "fine"
    assert build_env(make_ready(tmp_path), project, {"REAL_KEY": "throwaway"})["REAL_KEY"] == "throwaway"


@pytest.mark.skipif(sys.platform != "win32", reason="names differ only by case on Windows alone")
def test_windows_names_do_not_repeat(tmp_path: Path) -> None:
    app = AppConfig(run="x", set={"Path": "mine", "PythonPath": "mine"})
    env = build_env(make_ready(tmp_path), make_project(tmp_path, app), {})
    assert [name for name in env if name.upper() == "PATH"] == ["Path"]
    paths = [value for name, value in env.items() if name.upper() == "PYTHONPATH"]
    assert len(paths) == 1 and paths[0].endswith(";mine")


def places(posix: bool) -> Places:
    return Places(project="/my app", version="/v1", python="/usr/bin/python3", port=81, posix=posix)


@pytest.mark.parametrize(
    ("command", "posix", "expected"),
    [
        ("{python} {project}/run.py", True, "/usr/bin/python3 '/my app'/run.py"),
        ("{python} {project}/run.py", False, '"/usr/bin/python3" "/my app"/run.py'),
        ('node "{project}/run.js"', True, 'node "/my app/run.js"'),
        ('node "{project}/run.js" {version}', False, 'node "/my app/run.js" "/v1"'),
        ("serve --port {port} ${version} '{\"a\": 1}' {other}", True, None),
    ],
)
def test_fills_placeholders(command: str, posix: bool, expected: str | None) -> None:
    filled = fill(command, places(posix))
    assert filled == (expected or "serve --port 81 ${version} '{\"a\": 1}' {other}")


def test_places_on_this_machine(tmp_path: Path) -> None:
    ready = make_ready(tmp_path / "v")
    assert host_places(ready, make_project(tmp_path, AppConfig(run="x"))).python == sys.executable
    relative = make_project(tmp_path, AppConfig(run="x", python=".venv/bin/python"))
    assert host_places(ready, relative).python == str(tmp_path / "v" / ".venv/bin/python")
    named = make_project(tmp_path, AppConfig(run="x", python="python3.12"))
    assert host_places(ready, named).python == "python3.12"
    shared = make_project(tmp_path, AppConfig(run="x", python="{project}/.venv/python"))
    assert host_places(ready, shared).python == str(Path(f"{tmp_path}/.venv/python"))
    if os.name == "posix":
        assert shlex.split(fill("{project}", host_places(ready, relative))) == [str(tmp_path)]
