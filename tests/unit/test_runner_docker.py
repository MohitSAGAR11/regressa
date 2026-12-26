"""The Docker commands and what comes back, without Docker."""

import io
import tarfile
from pathlib import Path
from typing import Any

import pytest

from regressa.apps.base import AppRequest
from regressa.apps.process import Finished
from regressa.config.models import AppConfig, Case, CheckSpec, Config, DockerConfig, Project, RecordConfig
from regressa.errors import AppError, ConfigError
from regressa.records import TrialKey, VersionInfo
from regressa.runner.archive import pack, unpack
from regressa.runner.docker import DockerApp
from regressa.versions.base import ReadyVersion

CASE = Case(id="one", input=1, checks=(CheckSpec(kind="contains", arg="x"),))


def make_app(
    root: Path, app: AppConfig, record: RecordConfig | None = None, env: Any = None, **docker: Any
) -> DockerApp:
    config = Config(app=app, record=record, docker=DockerConfig(image="img", **docker))
    info = VersionInfo(side="base", label="v1", env=env or {})
    ready = ReadyVersion(info=info, checkout=root, cwd=root / "sub")
    return DockerApp(ready, Project(root=root, config=config, cases=(CASE,)))


def request(root: Path, workspace: Path | None = None, env: Any = None) -> AppRequest:
    key = TrialKey(side="base", case_id="one", trial=0)
    return AppRequest(
        key=key, input=1, trace_path=root / "trace", workspace=workspace, seconds=5, env=env or {}
    )


def options(args: tuple[str, ...], name: str) -> list[str]:
    return [args[n + 1] for n, arg in enumerate(args) if arg == name]


def test_the_container_has_no_way_out(tmp_path: Path) -> None:
    app = make_app(tmp_path, AppConfig(run="{python} {version}/a.py"), network=False, pids=99)
    args = app.create_command("box", request(tmp_path))
    joined = " ".join(args)
    for option in ("--cap-drop ALL", "--security-opt no-new-privileges", "--pids-limit 99", "--memory 1024m"):
        assert option in joined
    assert options(args, "--network") == ["none"] and float(options(args, "--cpus")[0]) == 1
    assert options(args, "--user")[0].split(":")[0] not in ("0", "root")
    assert options(args, "--workdir") == ["/regressa/version/sub"]
    assert not {"-v", "--volume", "--mount", "--privileged"} & set(args) and "docker.sock" not in joined
    assert args[-4:] == ("img", "sh", "-c", "python /regressa/version/a.py")


def test_secrets_are_not_on_the_command_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LISTED", "listed-secret")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-real")
    listed = AppConfig(run="x", env=("LISTED", "OPENROUTER_API_KEY"), set={"MODE": "test"})
    app = make_app(tmp_path, listed, RecordConfig(), env={"MODEL": "m"})
    recorded = {"OPENAI_API_KEY": "token", "OPENAI_BASE_URL": "http://127.0.0.1:81/v1"}
    args = app.create_command("box", request(tmp_path, workspace=tmp_path, env=recorded))
    passed = options(args, "--env")
    assert {"LISTED", "OPENAI_API_KEY", "MODE=test", "MODEL=m"} <= set(passed)
    assert "REGRESSA_TRACE=/regressa/trial/trace.jsonl" in passed
    assert "REGRESSA_WORKSPACE=/regressa/workspace" in passed
    assert "OPENROUTER_API_KEY" not in passed
    assert "secret" not in " ".join(args) and "token" not in " ".join(args)
    env = app.secrets(request(tmp_path, env=recorded))
    assert env["LISTED"] == "listed-secret"
    assert env["OPENAI_BASE_URL"] == "http://host.docker.internal:81/v1"


def test_the_versions_own_code_comes_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "sub" / "src").mkdir(parents=True)
    ours = "/regressa/version/sub/src:/regressa/version/sub:/regressa/version"

    def path(app: AppConfig, **env: Any) -> list[str]:
        passed = options(make_app(tmp_path, app, **env).create_command("box", request(tmp_path)), "--env")
        return [entry for entry in passed if entry.startswith("PYTHONPATH")]

    assert path(AppConfig(run="x")) == [f"PYTHONPATH={ours}"]
    assert path(AppConfig(run="x", set={"PYTHONPATH": "/mine"})) == [f"PYTHONPATH={ours}:/mine"]
    monkeypatch.setenv("PYTHONPATH", "/listed")
    listed = AppConfig(run="x", env=("PYTHONPATH",))
    assert path(listed) == ["PYTHONPATH"]
    assert make_app(tmp_path, listed).secrets(request(tmp_path))["PYTHONPATH"] == f"{ours}:/listed"


def test_the_images_own_python_path_is_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def answer(self: DockerApp, args: tuple[str, ...], **_: Any) -> Finished:
        told = b'["PATH=/bin","PYTHONPATH=/image"]' if args[0] == "image" else b""
        return Finished(code=0, stdout=told, stderr="", problem=None, duration_ms=1)

    monkeypatch.setattr("shutil.which", lambda name: name)
    monkeypatch.setattr(DockerApp, "_docker_run", answer)
    (tmp_path / "sub").mkdir()
    with make_app(tmp_path, AppConfig(run="x")) as app:
        passed = options(app.create_command("box", request(tmp_path)), "--env")
    assert "PYTHONPATH=/regressa/version/sub:/regressa/version:/image" in passed


@pytest.mark.parametrize(
    ("machine", "config", "refused"),
    [
        (("Linux", "Ubuntu 24.04.1 LTS"), (RecordConfig(), True), True),
        (("Linux", "Docker Desktop"), (RecordConfig(), True), False),
        (("Linux", "Ubuntu 24.04.1 LTS"), (None, True), False),
        (("Linux", "Ubuntu 24.04.1 LTS"), (RecordConfig(), False), False),
        (("Windows", "Docker Desktop"), (RecordConfig(), True), False),
    ],
)
def test_recording_needs_an_engine_that_reaches_this_machine(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    machine: tuple[str, str],
    config: tuple[RecordConfig | None, bool],
    refused: bool,
) -> None:
    (system, engine), (record, network) = machine, config
    asked: list[str] = []

    def answer(self: DockerApp, args: tuple[str, ...], **_: Any) -> Finished:
        asked.append(args[0])
        return Finished(code=0, stdout=engine.encode(), stderr="", problem=None, duration_ms=1)

    monkeypatch.setattr("platform.system", lambda: system)
    monkeypatch.setattr("shutil.which", lambda name: name)
    monkeypatch.setattr(DockerApp, "_docker_run", answer)
    (tmp_path / "sub").mkdir()
    app = make_app(tmp_path / "sub", AppConfig(run="x"), record, network=network)
    if refused:
        with pytest.raises(ConfigError, match="needs Docker Desktop"), app:
            pass
        assert asked == ["info"]
    else:
        with app:
            assert "image" in asked


def test_docker_must_be_installed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(AppError, match="docker was not found"), make_app(tmp_path, AppConfig(run="x")):
        pass


def test_packs_everything_but_git_stored_runs_and_keys(tmp_path: Path) -> None:
    source = tmp_path / "v"
    for name in (
        "a.txt",
        "deep/b.txt",
        ".git/config",
        ".regressa/runs.db",
        ".env",
        "sub/.env.local",
        "sub/.env.example",
        "sub/.regressa/x",
        "node_modules/m/.git/x",
    ):
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        (source / name).write_text(name)
    pack(tmp_path / "x.tar", {"version": source})
    with tarfile.open(tmp_path / "x.tar") as archive:
        members = {m.name: m for m in archive}
    assert {"regressa/version/a.txt", "regressa/version/deep/b.txt"} <= set(members)
    assert "regressa/version/node_modules/m/.git/x" in members
    assert not any("/version/.git" in name or ".regressa" in name for name in members)
    assert {name for name in members if "/.env" in name} == {"regressa/version/sub/.env.example"}
    assert {m.uid for m in members.values()} == {1000}
    assert all(m.mode & 0o600 == 0o600 for m in members.values())


def archive_of(path: Path, *members: tuple[str, bytes | str, bytes]) -> Path:
    with tarfile.open(path, "w") as archive:
        for name, body, kind in members:
            info = tarfile.TarInfo(name)
            info.type = kind
            if isinstance(body, str):
                info.linkname = body
            else:
                info.size = len(body)
            archive.addfile(info, io.BytesIO(body) if isinstance(body, bytes) else None)
    return path


def test_unpacks_files_but_no_links(tmp_path: Path) -> None:
    archive = archive_of(
        tmp_path / "x.tar",
        ("workspace", b"", tarfile.DIRTYPE),
        ("workspace/a/b.txt", b"hi", tarfile.REGTYPE),
        ("workspace/same.txt", "workspace/a/b.txt", tarfile.LNKTYPE),
        ("workspace/out", "/etc", tarfile.SYMTYPE),
        ("workspace/pipe", b"", tarfile.FIFOTYPE),
    )
    unpack(archive, tmp_path / "to", limit=1000)
    assert sorted(p.name for p in (tmp_path / "to").rglob("*")) == ["a", "b.txt", "same.txt"]
    assert (tmp_path / "to" / "same.txt").read_text() == "hi"


def test_many_links_to_one_file_cannot_fill_the_disk(tmp_path: Path) -> None:
    links = [(f"workspace/{n}", "workspace/big", tarfile.LNKTYPE) for n in range(100)]
    archive = archive_of(tmp_path / "x.tar", ("workspace/big", b"x" * 1000, tarfile.REGTYPE), *links)
    with pytest.raises(ValueError, match="more than"):
        unpack(archive, tmp_path / "to", limit=20_000)
    assert sum(p.stat().st_size for p in (tmp_path / "to").rglob("*")) <= 20_000
    unpack(archive, tmp_path / "all", limit=101_000)
    assert len(list((tmp_path / "all").iterdir())) == 101


def test_a_file_with_holes_counts_in_full(tmp_path: Path) -> None:
    info = tarfile.TarInfo("workspace/holes")
    info.size = 512
    info.pax_headers = {"GNU.sparse.map": "0,512", "GNU.sparse.size": "50000"}
    with tarfile.open(tmp_path / "x.tar", "w", format=tarfile.PAX_FORMAT) as archive:
        archive.addfile(info, io.BytesIO(b"x" * 512))
    with pytest.raises(ValueError, match="more than"):
        unpack(tmp_path / "x.tar", tmp_path / "to", limit=20_000)


def test_hard_links_that_lead_nowhere(tmp_path: Path) -> None:
    archive = archive_of(tmp_path / "x.tar", ("workspace/a", "workspace/gone", tarfile.LNKTYPE))
    with pytest.raises(ValueError, match="workspace/a links to workspace/gone, which is not there"):
        unpack(archive, tmp_path / "to", limit=1000)
    archive = archive_of(
        tmp_path / "y.tar",
        ("workspace/one", "two", tarfile.SYMTYPE),
        ("workspace/two", "one", tarfile.SYMTYPE),
        ("workspace/a", "workspace/one", tarfile.LNKTYPE),
    )
    unpack(archive, tmp_path / "to", limit=1000)
    assert not list((tmp_path / "to").rglob("*"))


@pytest.mark.parametrize("name", ["workspace/../../evil", "workspace/a/../../../evil", "../evil", "evil"])
def test_refuses_paths_that_lead_outside(tmp_path: Path, name: str) -> None:
    archive = archive_of(tmp_path / "x.tar", (name, b"x", tarfile.REGTYPE))
    with pytest.raises(ValueError, match="outside"):
        unpack(archive, tmp_path / "to" / "here", limit=1000)
    assert not list(tmp_path.rglob("evil"))
