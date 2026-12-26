"""Runs child processes with limits, and leaves none of their children behind."""

from __future__ import annotations

import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

import psutil

from regressa.errors import AppError
from regressa.trace.redact import Redactor

MAX_OUTPUT_BYTES = 5_000_000
MAX_LOG_BYTES = 200_000_000
TAIL_CHARS = 2000
OVERLAP_BYTES = 300_000
"""More than an environment variable can hold, so a secret is never read in half."""
POLL_SECONDS = 0.25
KILL_SECONDS = 5
# Ctrl+C reaches the whole terminal group. The app must not see it, or a trial
# the user interrupted would look like a crash. We stop the app ourselves.
_WINDOWS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)


@dataclass(frozen=True)
class Finished:
    code: int | None
    """None when it was stopped; `problem` says why."""
    stdout: bytes
    stderr: str
    """Only the end of it, without the secrets that `Processes` knows."""
    problem: str | None
    duration_ms: int


class Processes:
    """The running children of one app, so that closing the app can stop them all."""

    def __init__(self, clean: Redactor | None = None) -> None:
        self._clean = clean or Redactor(())
        self._live: set[subprocess.Popen[bytes]] = set()
        self._closed = False
        self._lock = threading.Lock()

    def run(
        self,
        args: str | tuple[str, ...],
        *,
        cwd: Path,
        env: Mapping[str, str],
        stdin: bytes | Path = b"",
        seconds: float,
        max_output: int = MAX_OUTPUT_BYTES,
        save_to: Path | None = None,
    ) -> Finished:
        """Text `args` go through the shell. With `save_to`, stdout stays in that file."""
        with scratch_folder() as folder:
            source = stdin if isinstance(stdin, Path) else folder / "in"
            if isinstance(stdin, bytes):
                source.write_bytes(stdin)
            # Files, not pipes: a full pipe can block the app, and a background
            # process that keeps a pipe open would block us.
            out, log = save_to or folder / "out", folder / "log"
            started = time.perf_counter()
            with source.open("rb") as i, out.open("wb") as o, log.open("wb") as e:
                process = self.start(args, cwd=cwd, env=env, stdin=i, stdout=o, stderr=e)
            try:
                problem = _wait(process, seconds, {out: max_output, log: MAX_LOG_BYTES})
            finally:
                self.stop(process)
            return Finished(
                code=None if problem else process.returncode,
                stdout=b"" if save_to else _whole(out, max_output),
                stderr=tail(log, self._clean),
                problem=problem,
                duration_ms=round((time.perf_counter() - started) * 1000),
            )

    def start(
        self,
        args: str | tuple[str, ...],
        *,
        cwd: Path,
        env: Mapping[str, str],
        stdin: IO[bytes] | int,
        stdout: IO[bytes],
        stderr: IO[bytes],
    ) -> subprocess.Popen[bytes]:
        try:
            process = subprocess.Popen(
                args,
                shell=isinstance(args, str),
                cwd=cwd,
                env=dict(env),
                stdin=stdin,
                stdout=stdout,
                stderr=stderr,
                start_new_session=os.name == "posix",
                creationflags=_WINDOWS_GROUP,
            )
        except OSError as err:
            name = args if isinstance(args, str) else args[0]
            raise AppError(f"could not start {name} in {cwd}: {err.strerror or err}") from err
        with self._lock:
            self._live.add(process)
            closed = self._closed
        if closed:
            self.stop(process)
            raise AppError("the app was stopped")
        return process

    def stop(self, process: subprocess.Popen[bytes]) -> None:
        kill_tree(process)
        with self._lock:
            self._live.discard(process)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            live = tuple(self._live)
        for process in live:
            self.stop(process)


def kill_tree(process: subprocess.Popen[bytes]) -> None:
    family: list[psutil.Process] = []
    if process.poll() is None:
        with suppress(psutil.Error):
            family = psutil.Process(process.pid).children(recursive=True)
        process.kill()
    for child in family:
        with suppress(psutil.Error):
            child.kill()
    if sys.platform != "win32":  # Also reaches children whose own parent has gone.
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)
    psutil.wait_procs(family, timeout=KILL_SECONDS)
    with suppress(subprocess.TimeoutExpired):
        process.wait(timeout=KILL_SECONDS)


def _wait(process: subprocess.Popen[bytes], seconds: float, limits: Mapping[Path, int]) -> str | None:
    deadline = time.monotonic() + seconds
    while True:
        left = deadline - time.monotonic()
        with suppress(subprocess.TimeoutExpired):
            process.wait(timeout=max(0.0, min(POLL_SECONDS, left)))
        exited = process.poll() is not None
        for path, limit in limits.items():
            if path.stat().st_size > limit:
                return f"printed more than {limit // 1_000_000} MB"
        if exited:
            return None
        if left <= 0:
            return f"gave no answer within {seconds:g} seconds"


def _whole(path: Path, limit: int) -> bytes:
    """Nothing when it is over the limit: half an answer is no answer, and may end in half a secret."""
    return path.read_bytes() if path.stat().st_size <= limit else b""


def tail(path: Path, clean: Redactor) -> str:
    """The end of a log. Secrets go first, because half of one would no longer be recognised."""
    with path.open("rb") as file:
        file.seek(max(0, path.stat().st_size - TAIL_CHARS - OVERLAP_BYTES))
        return clean.text(decode(file.read())).strip()[-TAIL_CHARS:]


def decode(raw: bytes) -> str:
    return raw.decode("utf-8-sig", errors="replace")


@contextmanager
def scratch_folder() -> Iterator[Path]:
    folder = Path(tempfile.mkdtemp(prefix="regressa-")).resolve()
    try:
        yield folder
    finally:
        remove_tree(folder)


def remove_tree(root: Path) -> None:
    """Best effort. Windows holds on to files for a moment after their process has gone."""

    def make_writable(retry: Callable[..., Any], name: str, _: BaseException) -> None:
        path = Path(name)
        with suppress(OSError):
            for target in (path,) if path == root else (path.parent, path):
                if not target.is_symlink():
                    target.chmod(stat.S_IRWXU)
            retry(name)

    for pause in (0, 0.1, 0.4, 1.5):
        time.sleep(pause)
        shutil.rmtree(root, onexc=make_writable)
        if not root.exists():
            return
