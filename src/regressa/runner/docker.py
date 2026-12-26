"""Command apps in a fresh container per trial, for apps that run code a model wrote.

Files go in and out by `docker cp`, so the container never sees the host's disk.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import tarfile
import tempfile
import uuid
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from types import TracebackType
from typing import Self

from regressa.apps.base import TRACE_ENV, WORKSPACE_ENV, AppReply, AppRequest
from regressa.apps.command import encode_input, parse_output, to_reply
from regressa.apps.environment import PYTHON_PATH, app_env, code_folders, merge, own_code_first, redactor
from regressa.apps.placeholders import Places, fill
from regressa.apps.process import Finished, Processes, decode, remove_tree, scratch_folder
from regressa.config.models import Project
from regressa.errors import AppError, ConfigError
from regressa.runner.archive import ROOT, UID, pack, unpack
from regressa.versions.base import ReadyVersion

TRACE = ROOT / "trial" / "trace.jsonl"
HOST = "host.docker.internal"
DOCKER_SECONDS = 300.0
MAX_TRACE_BYTES = 60_000_000
MAX_WORKSPACE_BYTES = 500_000_000
_THIS_MACHINE = re.compile(r"(?<=://)(127\.0\.0\.1|localhost)(?=[:/])")


class DockerApp:
    def __init__(self, ready: ReadyVersion, project: Project) -> None:
        self._ready = ready
        self._project = project
        self._clean = redactor(project.config)
        self._processes = Processes(self._clean)
        self._docker = "docker"
        self._folder: Path | None = None
        self._image_env: dict[str, str] = {}
        self._command = fill(
            project.config.app.run or "",
            Places(
                project=str(ROOT / "project"),
                version=str(ROOT / "version"),
                python=project.config.app.python or "python",
                posix=True,
            ),
        )

    def __enter__(self) -> Self:
        docker = shutil.which("docker")
        if docker is None:
            raise AppError("docker was not found; install it, or remove `docker:` from the config")
        self._docker = docker
        self._check_recorder()
        self._image_env = self._fetch_image()
        self._folder = Path(tempfile.mkdtemp(prefix="regressa-docker-"))
        needs_project = "{project}" in (self._project.config.app.run or "")
        sources = {"project": self._project.root} if needs_project else {}
        pack(self._bundle, {"version": self._ready.checkout, **sources})
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self._processes.close()
        if self._folder:
            remove_tree(self._folder)

    @property
    def _bundle(self) -> Path:
        assert self._folder, "call it inside `with`"
        return self._folder / "bundle.tar"

    def call(self, request: AppRequest) -> AppReply:
        name = f"regressa-{uuid.uuid4().hex[:12]}"
        try:
            self._run(self.create_command(name, request), env=self.secrets(request))
            self._copy_in(name, self._bundle)
            if request.workspace:
                with scratch_folder() as folder:
                    pack(folder / "in.tar", {"workspace": request.workspace}, leave_out=False)
                    self._copy_in(name, folder / "in.tar")
            done = self._docker_run(
                ("start", "--attach", "--interactive", name),
                stdin=encode_input(request.input),
                seconds=request.seconds,
            )
            if done.code is None:  # Only our end was stopped so far.
                self._docker_run(("kill", name))
            return self._collect(name, request, to_reply(done, self._clean))
        finally:
            # Not through `_processes`, which refuses new work once the app is closed.
            subprocess.run(
                [self._docker, "rm", "--force", "--volumes", name], capture_output=True, check=False
            )

    def create_command(self, name: str, request: AppRequest) -> tuple[str, ...]:
        box = self._project.config.docker
        assert box
        network = ("--add-host", f"{HOST}:host-gateway") if box.network else ("--network", "none")
        return (
            "create", "--interactive", "--init", "--name", name, "--user", f"{UID}:{UID}",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--memory", f"{box.memory_mb}m", "--memory-swap", f"{box.memory_mb}m",
            "--cpus", str(box.cpus), "--pids-limit", str(box.pids),
            *network, "--workdir", self._inside(self._ready.cwd), *self._env_options(request),
            box.image, "sh", "-c", self._command,
        )  # fmt: skip

    def _env_options(self, request: AppRequest) -> tuple[str, ...]:
        secret = self.secrets(request)
        plain = {
            "HOME": "/tmp",  # The user has no home folder, and `/` cannot be written to.
            **{name: value for name, value in self._variables().items() if name not in secret},
            TRACE_ENV: str(TRACE),
            **({WORKSPACE_ENV: str(ROOT / "workspace")} if request.workspace else {}),
        }
        entries = (*(f"{name}={value}" for name, value in plain.items()), *secret)
        return tuple(part for entry in entries for part in ("--env", entry))

    def _variables(self) -> dict[str, str]:
        wanted = merge(self._image_env, app_env(self._project, self._ready.info.env))
        return own_code_first(wanted, map(self._inside, code_folders(self._ready)), ":")

    def _inside(self, folder: Path) -> str:
        """Where the container has a folder of this version."""
        return str(ROOT / "version" / folder.relative_to(self._ready.checkout).as_posix())

    def secrets(self, request: AppRequest) -> dict[str, str]:
        """Given to the `docker` program itself, which passes them on by name. A command line
        would show them to every user of this machine."""
        listed = self._variables()
        fixed = {**self._project.config.app.set, **self._ready.info.env}
        passed = {name: listed[name] for name in self._project.config.app.env if name in listed}
        # The recorder listens on this machine, which has another name inside a container.
        recorder = {name: _THIS_MACHINE.sub(HOST, value) for name, value in request.env.items()}
        return {**{k: v for k, v in passed.items() if k not in fixed}, **recorder}

    def _collect(self, name: str, request: AppRequest, reply: AppReply) -> AppReply:
        """Fetches the trace and the workspace, also after a failure."""
        with scratch_folder() as folder:
            try:
                if self._copy_out(name, TRACE.parent, folder / "trial.tar", MAX_TRACE_BYTES):
                    unpack(folder / "trial.tar", folder / "trial", limit=MAX_TRACE_BYTES)
                    if (folder / "trial" / TRACE.name).is_file():
                        shutil.copyfile(folder / "trial" / TRACE.name, request.trace_path)
                if request.workspace:
                    fetched = self._copy_out(name, ROOT / "workspace", folder / "w.tar", MAX_WORKSPACE_BYTES)
                    remove_tree(request.workspace)
                    request.workspace.mkdir(exist_ok=True)
                    if fetched:
                        unpack(folder / "w.tar", request.workspace, limit=MAX_WORKSPACE_BYTES)
            except (ValueError, OSError, tarfile.TarError) as err:
                error = f"could not read the files the app left: {err}"
                return reply.model_copy(update={"status": "failed", "error": reply.error or error})
        return reply

    def _copy_in(self, name: str, archive: Path) -> None:
        self._run(("cp", "-", f"{name}:/"), stdin=archive)

    def _copy_out(self, name: str, path: PurePosixPath, archive: Path, limit: int) -> bool:
        """False when the container has no such file."""
        done = self._docker_run(("cp", f"{name}:{path}", "-"), save_to=archive, max_output=limit)
        if done.problem:
            raise ValueError(f"{path.name} is too large or slow to copy: docker {done.problem}")
        return done.code == 0

    def _check_recorder(self) -> None:
        """The recorder listens on 127.0.0.1 only. Docker Desktop leads containers there; the
        plain Linux engine does not, and listening more widely would share the real key's budget."""
        config = self._project.config
        if (
            not config.record
            or not config.docker
            or not config.docker.network
            or platform.system() != "Linux"
        ):
            return
        engine = self._docker_run(("info", "--format", "{{.OperatingSystem}}"))
        if b"Docker Desktop" not in engine.stdout:
            raise ConfigError(
                "recording inside Docker needs Docker Desktop for now; "
                "remove `record:` or `docker:` from the config"
            )

    def _fetch_image(self) -> dict[str, str]:
        """Returns the image's own PYTHONPATH, which ours would replace."""
        image = self._project.config.docker.image if self._project.config.docker else ""
        inspect = ("image", "inspect", "--format", "{{json .Config.Env}}", image)
        found = self._docker_run(inspect)
        if found.code != 0:
            self._run(("pull", "--quiet", image))
            found = self._docker_run(inspect)
        entries = parse_output(decode(found.stdout))
        pairs = [str(entry).partition("=") for entry in entries] if isinstance(entries, list) else []
        return {name: value for name, _, value in pairs if name == PYTHON_PATH}

    def _run(
        self, args: tuple[str, ...], *, env: Mapping[str, str] | None = None, stdin: bytes | Path = b""
    ) -> None:
        done = self._docker_run(args, env=env, stdin=stdin)
        if done.code != 0:
            raise AppError(f"docker {args[0]} failed: {done.stderr or done.problem}")

    def _docker_run(
        self,
        args: tuple[str, ...],
        *,
        env: Mapping[str, str] | None = None,
        stdin: bytes | Path = b"",
        seconds: float = DOCKER_SECONDS,
        save_to: Path | None = None,
        max_output: int = 5_000_000,
    ) -> Finished:
        return self._processes.run(
            (self._docker, *args),
            cwd=Path(tempfile.gettempdir()),
            env={**os.environ, **(env or {})},
            stdin=stdin,
            seconds=seconds,
            save_to=save_to,
            max_output=max_output,
        )
