"""A checked-out version runs its own code, also when the project is installed as editable.

An editable install is a `.pth` file in the environment that names the working copy.
"""

import os
import sys
import venv
from pathlib import Path
from typing import Any

import pytest

from regressa.apps import make_app
from regressa.apps.base import AppReply, AppRequest
from regressa.apps.environment import build_env
from regressa.config.models import AppConfig, Case, CheckSpec, Config, Project
from regressa.errors import AppError
from regressa.records import TrialKey, VersionInfo
from regressa.versions.base import ReadyVersion

CASE = Case(id="one", input=1, checks=(CheckSpec(kind="contains", arg="x"),))
PYTHON = ".venv/Scripts/python.exe" if sys.platform == "win32" else ".venv/bin/python"
BOT = """
import os
import dep
WHO = {version!r}
def who(case): return WHO
def at_once(case):
    import shared
    return shared.WHO
def fails(case):
    import shared
    raise ValueError("old code met new code")
def leaves(case):
    import shared
    raise SystemExit(0)
def hangs(case): __import__("time").sleep(60)
"""
SERVER = """
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
import bot
class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))  # Unread, it can cut the answer off.
        self.send_response(200)
        self.end_headers()
        self.wfile.write(bot.WHO.encode())
import socket
socket.getfqdn = str  # HTTPServer asks for its own name, which takes 35 s on some Macs.
HTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
"""
APPS: list[dict[str, Any]] = [
    {"function": "bot:who"},
    {"run": '{python} -c "import bot; print(bot.WHO)"'},
    {"run": "{python} -m bot.main"},
    {"start": "{python} server.py {port}", "url": "http://127.0.0.1:{port}"},
]


def write(root: Path, version: str) -> None:
    files = {
        "src/bot/__init__.py": BOT.format(version=version),
        "src/bot/main.py": "import bot; print(bot.WHO)",
        "packages/shared/src/shared.py": f"WHO = {version!r}\ndef who(case): return WHO",
        "packages/shared/src/early.py": "import shared\ndef who(case): __import__('time').sleep(60)",
        "server.py": SERVER,
    }
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")


@pytest.fixture(scope="module")
def root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """`work` is the user's copy with an environment inside it, `old` is a checkout."""
    folder = tmp_path_factory.mktemp("imports").resolve()
    write(folder / "work", "new")
    write(folder / "old", "old")
    (folder / "work" / ".git").mkdir()
    venv.create(folder / "work" / ".venv", symlinks=sys.platform != "win32")
    packages = next((folder / "work" / ".venv").rglob("site-packages"))
    (packages / "dep.py").write_text("")
    sources = [folder / "work" / "src", folder / "work" / "packages" / "shared" / "src"]
    (packages / "__editable__.bot.pth").write_text("\n".join(map(str, sources)))
    return folder


def ask(root: Path, version: str, *, seconds: float = 20, **app: Any) -> AppReply:
    config = Config(app=AppConfig(python="{project}/" + PYTHON, **app))
    project = Project(root=root / "work", config=config, cases=(CASE,))
    info = VersionInfo(side="base", label="v1")
    ready = ReadyVersion(info=info, checkout=root / version, cwd=root / version)
    key = TrialKey(side="base", case_id="one", trial=0)
    request = AppRequest(key=key, input=1, trace_path=root / "trace", seconds=seconds)
    with make_app(ready, project, None) as running:
        return running.call(request)


@pytest.mark.parametrize("app", APPS, ids=lambda app: next(iter(app.values())))
def test_each_version_runs_its_own_code(root: Path, app: dict[str, Any]) -> None:
    replies = [ask(root, version, **app) for version in ("old", "work")]
    assert [(reply.output, reply.error) for reply in replies] == [("old", None), ("new", None)]


@pytest.mark.parametrize("function", ["shared:who", "early:who", "bot:at_once", "bot:fails", "bot:leaves"])
def test_a_function_that_reaches_the_users_copy_stops_the_run(root: Path, function: str) -> None:
    with pytest.raises(AppError) as stopped:
        ask(root, "old", function=function)
    message = str(stopped.value)
    file = root / "work" / "packages" / "shared" / "src"
    assert str(file) in message and "v1" in message and "`shared`" in message


def test_the_advice_in_that_error_works(root: Path) -> None:
    advice = {"PYTHONPATH": "packages/shared/src"}
    assert ask(root, "old", function="bot:at_once", set=advice).output == "old"
    assert ask(root, "work", function="bot:at_once").output == "new"


def test_a_function_that_only_fails_or_hangs_is_a_failed_trial(root: Path) -> None:
    failed = ask(root, "old", function="bot:nothing")
    assert failed.status == "failed" and "has no attribute 'nothing'" in (failed.error or "")
    late = ask(root, "old", function="bot:hangs", seconds=2)
    assert late.status == "failed" and "within 2 seconds" in (late.error or "")


def test_code_folders_come_before_the_users_own(tmp_path: Path) -> None:
    for name in ("sub/src", "src", "lib"):
        (tmp_path / name).mkdir(parents=True)

    def path(cwd: Path, **app: Any) -> list[str]:
        project = Project(root=tmp_path, config=Config(app=AppConfig(run="x", **app)), cases=(CASE,))
        ready = ReadyVersion(info=VersionInfo(side="base", label="v1"), checkout=tmp_path, cwd=cwd)
        return build_env(ready, project, {})["PYTHONPATH"].split(os.pathsep)

    everything = [str(tmp_path / name) for name in ("sub/src", "sub", "src", ".")]
    assert path(tmp_path / "sub") == everything
    assert path(tmp_path / "sub", set={"PYTHONPATH": "mine"}) == [*everything, "mine"]
    assert path(tmp_path / "lib") == [str(tmp_path / name) for name in ("lib", "src", ".")]
    assert path(tmp_path) == [str(tmp_path / "src"), str(tmp_path)]


@pytest.mark.parametrize("app", [{"function": "main:ask"}, {"run": "{python} main.py"}])
def test_a_plain_src_folder_does_not_hide_the_standard_library(tmp_path: Path, app: dict[str, Any]) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "logging.py").write_text("LEVEL = 'mine'")
    code = "import logging\nfrom src.logging import LEVEL\ndef ask(case): return LEVEL + str(logging.INFO)\n"
    (tmp_path / "main.py").write_text(code + "if __name__ == '__main__': print(ask(1))")
    project = Project(root=tmp_path, config=Config(app=AppConfig(**app)), cases=(CASE,))
    ready = ReadyVersion(info=VersionInfo(side="base", label="v1"), checkout=tmp_path, cwd=tmp_path)
    key = TrialKey(side="base", case_id="one", trial=0)
    with make_app(ready, project, None) as running:
        reply = running.call(AppRequest(key=key, input=1, trace_path=tmp_path / "trace", seconds=20))
    assert reply.output == "mine20", reply.error
