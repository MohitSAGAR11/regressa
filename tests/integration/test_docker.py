"""Docker mode against a real daemon. Set REGRESSA_TEST_IMAGE to any image that has `sh`.

The image must already be on this machine, so that the tests never use the network.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from regressa.apps import make_app
from regressa.apps.base import AppReply, AppRequest
from regressa.config.models import AppConfig, Case, CheckSpec, Config, DockerConfig, Project
from regressa.errors import AppError
from regressa.records import TrialKey, VersionInfo
from regressa.trace.events import StepEvent, read_trace
from regressa.versions.base import ReadyVersion

IMAGE = os.environ.get("REGRESSA_TEST_IMAGE", "alpine:3")
CASE = Case(id="one", input=1, checks=(CheckSpec(kind="contains", arg="x"),))


def _docker(*args: str) -> str | None:
    if shutil.which("docker") is None:
        return None
    done = subprocess.run(["docker", *args], capture_output=True, text=True, check=False, timeout=60)
    return done.stdout if done.returncode == 0 else None


@pytest.fixture(scope="module", autouse=True)
def image() -> None:
    if _docker("image", "inspect", IMAGE) is None:
        pytest.skip(f"needs Docker with the image {IMAGE}")


pytestmark = pytest.mark.docker


def ask(
    folder: Path, script: str, *, seconds: float = 60, workspace: Path | None = None, network: bool = False
) -> AppReply:
    (folder / "app.sh").write_text(script, encoding="utf-8", newline="\n")
    config = Config(
        app=AppConfig(run="sh {version}/app.sh", env=("LISTED",)),
        docker=DockerConfig(image=IMAGE, network=network, memory_mb=128),
    )
    info = VersionInfo(side="candidate", label="working copy")
    ready = ReadyVersion(info=info, checkout=folder, cwd=folder)
    request = AppRequest(
        key=TrialKey(side="candidate", case_id="one", trial=0),
        input={"q": "é"},
        trace_path=folder / "trace.jsonl",
        workspace=workspace,
        seconds=seconds,
    )
    with make_app(ready, Project(root=folder, config=config, cases=(CASE,)), None) as app:
        return app.call(request)


def containers() -> str | None:
    return _docker("ps", "--all", "--quiet", "--filter", "name=regressa-")


def test_runs_shut_in_and_brings_files_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LISTED", "listed-secret")
    monkeypatch.setenv("UNLISTED", "private")
    version, workspace = tmp_path / "v", tmp_path / "w"
    version.mkdir()
    workspace.mkdir()
    (workspace / "old.txt").write_text("old")
    script = """
        cat > input; id -u; echo "$LISTED|$UNLISTED"; cat input; echo; echo "path=$PYTHONPATH"
        grep CapEff /proc/self/status; ls /sys/class/net
        echo '{"step": "find", "output": 1}' >> "$REGRESSA_TRACE"
        cd "$REGRESSA_WORKSPACE" && cat old.txt && echo new > new.txt && rm old.txt && ln -s /etc link
    """
    reply = ask(version, script, workspace=workspace)
    assert reply.status == "ok", reply.error
    said = str(reply.output).split()
    assert said[:2] == ["1000", "listed-secret|"] and "path=/regressa/version" in said
    assert '{"q":' in said and said[said.index("CapEff:") + 1].strip("0") == "" and "eth0" not in said
    assert read_trace(version / "trace.jsonl") == (StepEvent(step="find", output=1),)
    assert {p.name: p.read_text() for p in workspace.iterdir()} == {"new.txt": "new\n"}
    assert containers() == ""


def test_exit_codes_and_timeouts(tmp_path: Path) -> None:
    reply = ask(tmp_path, "echo busy >&2; exit 75")
    assert (reply.status, reply.error) == ("errored", "exit code 75: busy")
    report = 'echo \'{"step": "find"}\' >> "$REGRESSA_TRACE"; sleep 60'
    reply = ask(tmp_path, report, seconds=5)
    assert reply.status == "failed" and "gave no answer within 5 seconds" in (reply.error or "")
    assert read_trace(tmp_path / "trace.jsonl") == (StepEvent(step="find"),)
    assert containers() == ""


def test_an_unknown_image_is_explained(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("test_docker.IMAGE", "Not An Image")
    with pytest.raises(AppError, match="docker pull failed"):
        ask(tmp_path, "true")
