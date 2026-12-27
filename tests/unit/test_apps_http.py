"""HTTP apps, against small servers on this machine."""

import socket
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from regressa.apps import make_app
from regressa.apps.base import AppRequest
from regressa.apps.http import HttpApp, free_port
from regressa.config.models import AppConfig, Case, CheckSpec, Config, Project
from regressa.errors import AppError
from regressa.records import Side, TrialKey, VersionInfo
from regressa.versions.base import ReadyVersion

CASE = Case(id="one", input=1, checks=(CheckSpec(kind="contains", arg="x"),))
SERVER = """
import json, os, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if body == "die":
            print("out of memory", file=sys.stderr, flush=True)
            os._exit(9)
        if body == "hang":
            time.sleep(1.5)
            open("still-working", "w").close()
        if body == "slow":
            time.sleep(1)
        if body == "hang up":
            return self.connection.close()
        status = body if isinstance(body, int) else 200
        seen = {
            "body": body, "trace": self.headers["X-Regressa-Trace"], "host": self.headers["Host"],
            "workspace": self.headers["X-Regressa-Workspace"], "pid": os.getpid(),
            "key": os.environ.get("OPENAI_API_KEY"), "log": "x" * (6_000_000 if body == "long" else 0),
        }
        print("handled " * 20_000)
        self.send_response(status)
        self.end_headers()
        self.wfile.write(json.dumps(seen).encode())

import socket
socket.getfqdn = str  # HTTPServer asks for its own name, which takes 35 s on some Macs.
ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
"""


def setup(folder: Path, **app: Any) -> tuple[ReadyVersion, Project]:
    (folder / "server.py").write_text(SERVER, encoding="utf-8")
    options = {"start": "{python} server.py {port}", "url": "http://127.0.0.1:{port}/ask", **app}
    project = Project(root=folder, config=Config(app=AppConfig(**options)), cases=(CASE,))
    info = VersionInfo(side="candidate", label="working copy")
    return ReadyVersion(info=info, checkout=folder, cwd=folder), project


def request(value: Any, seconds: float = 20, workspace: Path | None = None) -> AppRequest:
    key = TrialKey(side="candidate", case_id="one", trial=0)
    return AppRequest(key=key, input=value, trace_path=Path("t.jsonl"), workspace=workspace, seconds=seconds)


@pytest.fixture(scope="module")
def app(tmp_path_factory: pytest.TempPathFactory) -> Iterator[HttpApp]:
    ready, project = setup(tmp_path_factory.mktemp("server"))
    with HttpApp(ready, project, {}) as running:
        yield running


def test_posts_the_case_and_reads_the_answer(app: HttpApp) -> None:
    reply = app.call(request({"q": "é"}, workspace=Path("w")))
    assert reply.status == "ok" and reply.duration_ms >= 0
    assert isinstance(reply.output, dict)
    assert reply.output["body"] == {"q": "é"}
    assert (reply.output["trace"], reply.output["workspace"]) == ("t.jsonl", "w")


@pytest.mark.parametrize(
    ("value", "status", "error"),
    [
        (429, "errored", "HTTP 429"),
        (503, "errored", "HTTP 503"),
        (500, "failed", "server log: "),
        (404, "failed", "HTTP 404"),
        ("hang up", "errored", "could not reach"),
        ("long", "failed", "more than 5 MB"),
    ],
)
def test_status_codes(app: HttpApp, value: Any, status: str, error: str) -> None:
    reply = app.call(request(value))
    assert reply.status == status and reply.output is None
    assert reply.error is not None and error in reply.error


def test_a_slow_answer_is_a_failure(app: HttpApp) -> None:
    started = time.monotonic()
    reply = app.call(request("hang", seconds=0.5))
    assert (reply.status, reply.error) == ("failed", "the app gave no answer within 0.5 seconds")
    assert time.monotonic() - started < 10


def test_a_server_that_ran_out_of_time_is_replaced_before_the_next_trial(tmp_path: Path) -> None:
    ready, project = setup(tmp_path)
    with HttpApp(ready, project, {}) as running:
        before = running.call(request("hi")).output
        assert running.call(request("hang", seconds=0.3)).status == "failed"
        time.sleep(1.7)
        after = running.call(request("hi")).output
    assert not (tmp_path / "still-working").exists()
    assert isinstance(before, dict) and isinstance(after, dict) and before["pid"] != after["pid"]


def test_replacing_a_server_waits_for_other_trials_on_it(tmp_path: Path) -> None:
    ready, project = setup(tmp_path)
    with HttpApp(ready, project, {}) as running, ThreadPoolExecutor(3) as pool:
        slow = pool.submit(running.call, request("slow"))
        time.sleep(0.2)
        late = pool.submit(running.call, request("hang", seconds=0.3))
        assert late.result().status == "failed" and not slow.done()
        following = pool.submit(running.call, request("hi"))
        outputs = [future.result().output for future in (slow, following)]
    assert all(isinstance(output, dict) for output in outputs)
    assert len({output["pid"] for output in outputs if isinstance(output, dict)}) == 2


def test_a_crash_counts_against_the_app_and_the_server_comes_back(app: HttpApp) -> None:
    before = app.call(request(1000 - 800)).output
    reply = app.call(request("die"))
    assert reply.status == "failed"
    assert reply.error is not None and "the server stopped" in reply.error and "out of memory" in reply.error
    after = app.call(request("hi"))
    assert after.status == "ok" and isinstance(after.output, dict) and isinstance(before, dict)
    assert after.output["pid"] != before["pid"]


def test_localhost_and_port_variable(tmp_path: Path) -> None:
    server = SERVER.replace("int(sys.argv[1])", "int(os.environ['PORT'])")
    ready, project = setup(tmp_path, start="{python} server.py", url="http://localhost:{port}/")
    (tmp_path / "server.py").write_text(server, encoding="utf-8")
    with HttpApp(ready, project, {"OPENAI_API_KEY": "token"}) as running:
        output = running.call(request("hi")).output
        assert isinstance(output, dict)
        assert output["key"] == "token" and str(output["host"]).startswith("localhost:")
    port = int(str(output["host"]).split(":")[1])
    with socket.socket() as probe:
        probe.settimeout(1)
        assert probe.connect_ex(("127.0.0.1", port)) != 0


@pytest.mark.parametrize(
    ("app", "message"),
    [
        ({"start": "{python} -c \"import sys; sys.exit('no such module')\""}, "no such module"),
        ({"start": '{python} -c "import time; time.sleep(60)"'}, "did not open port"),
        ({"start": None}, "app.start"),
        ({"start": None, "url": "ftp://x/"}, "http"),
        ({"url": "localhost"}, "http"),
    ],
)
def test_a_server_that_cannot_start_is_explained(tmp_path: Path, app: dict[str, Any], message: str) -> None:
    ready, project = setup(tmp_path, **app)
    with pytest.raises(AppError, match=message), HttpApp(ready, project, {}, start_seconds=2):
        pass


SECRET = "sk-0123456789abcdefghijklmnopqrstuvwxyz"


def test_secrets_stay_out_of_what_is_said_about_a_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LISTED", SECRET)
    dies = "import os, sys; sys.exit('bad key ' + os.environ['LISTED'] + '.' * 1980)"
    ready, project = setup(tmp_path, start=f'{{python}} -c "{dies}"', env=("LISTED",))
    with pytest.raises(AppError, match="stopped with exit code 1") as stopped, HttpApp(ready, project, {}):
        pass
    assert "wxyz" not in str(stopped.value)
    ready, project = setup(tmp_path, env=("LISTED",))
    echo = SERVER.replace("json.dumps(seen)", "('.' * 1980 + os.environ['LISTED'])")
    (tmp_path / "server.py").write_text(echo, encoding="utf-8")
    with HttpApp(ready, project, {}) as running:
        error = running.call(request(404)).error or ""
    assert error.startswith("HTTP 404: ...") and "sk-012" not in error


def test_a_taken_port_is_not_mistaken_for_the_app(tmp_path: Path) -> None:
    with socket.create_server(("127.0.0.1", 0)) as other:
        port = other.getsockname()[1]
        ready, project = setup(tmp_path, url=f"http://127.0.0.1:{port}/")
        with pytest.raises(AppError, match="already in use"), HttpApp(ready, project, {}):
            pass


class FakeRecorder:
    def server_env(self, side: Side) -> dict[str, str]:
        return {"OPENAI_API_KEY": f"token-{side}"}


def test_a_running_server_needs_no_start(tmp_path: Path) -> None:
    port = free_port()
    url = f"http://localhost:{port}/"
    ready, served = setup(tmp_path, start=f"{{python}} server.py {port}", url=url)
    _, project = setup(tmp_path, start=None, url=url)
    with make_app(ready, served, None), make_app(ready, project, None) as running:
        assert running.call(request("hi")).status == "ok"
    _, unreachable = setup(tmp_path, start=None, url=f"http://127.0.0.1:{free_port()}/")
    with make_app(ready, unreachable, None) as running:
        reply = running.call(request("hi"))
    assert reply.status == "errored" and "could not reach" in (reply.error or "")


def test_the_server_gets_the_recorder_settings(tmp_path: Path) -> None:
    ready, project = setup(tmp_path)
    with make_app(ready, project, FakeRecorder()) as running:  # type: ignore[arg-type]
        output = running.call(request("hi")).output
    assert isinstance(output, dict) and output["key"] == "token-candidate"
