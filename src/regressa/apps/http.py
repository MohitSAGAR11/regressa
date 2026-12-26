"""Apps that answer over HTTP, usually a server we start and stop."""

from __future__ import annotations

import asyncio
import itertools
import json
import socket
import ssl
import subprocess
import tempfile
import threading
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import Self

import httpx

from regressa.apps.base import TRACE_HEADER, WORKSPACE_HEADER, AppReply, AppRequest
from regressa.apps.command import parse_output
from regressa.apps.environment import build_env, redactor
from regressa.apps.placeholders import fill, host_places
from regressa.apps.process import MAX_OUTPUT_BYTES, TAIL_CHARS, Processes, decode, remove_tree, tail
from regressa.config.models import Project
from regressa.errors import AppError
from regressa.versions.base import ReadyVersion

START_SECONDS = 60
CONNECT_SECONDS = 0.25
CRASH_NOTICE_SECONDS = 1
RETRYABLE_STATUS = frozenset({429, 502, 503, 504})
LOOPBACK = frozenset({"localhost", "127.0.0.1", "::1"})


@dataclass(frozen=True)
class _Target:
    url: httpx.URL
    headers: Mapping[bytes, bytes]


@dataclass(frozen=True)
class _Server:
    process: subprocess.Popen[bytes]
    target: _Target
    log: Path


class _TooLong(Exception):
    pass


class HttpApp:
    def __init__(
        self,
        ready: ReadyVersion,
        project: Project,
        server_env: Mapping[str, str],
        *,
        start_seconds: float = START_SECONDS,
    ) -> None:
        self._ready = ready
        self._project = project
        self._server_env = dict(server_env)
        self._start_seconds = start_seconds
        self._clean = redactor(project.config)
        self._processes = Processes(self._clean)
        self._server: _Server | None = None
        self._target: _Target | None = None
        self._changed = threading.Condition()
        self._users = 0
        self._timed_out = False
        self._starts = itertools.count(1)
        self._logs: Path | None = None
        self._tls: ssl.SSLContext | None = None

    def __enter__(self) -> Self:
        app = self._project.config.app
        address = _parse(app.url or "")
        if address.scheme == "https":
            self._tls = httpx.create_ssl_context()
        if app.start is None:
            if "{port}" in (app.url or ""):
                raise AppError("app.url has {port}, which needs app.start; write the server's real port")
            self._target = _pin(address, _connect(address))
            return self
        self._logs = Path(tempfile.mkdtemp(prefix="regressa-server-"))
        try:
            self._server = self._start()
        except BaseException:
            self._close()
            raise
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self._close()

    def _close(self) -> None:
        self._processes.close()
        if self._logs:
            remove_tree(self._logs)

    def call(self, request: AppRequest) -> AppReply:
        with self._borrowed() as server:
            started = time.perf_counter()
            reply = self._ask(server, request)
            return reply.model_copy(update={"duration_ms": round((time.perf_counter() - started) * 1000)})

    def _ask(self, server: _Server | None, request: AppRequest) -> AppReply:
        target = server.target if server else self._target
        assert target, "call it inside `with`"
        try:
            # Windows' default loop logs an error of its own whenever a server resets a connection.
            status, body = asyncio.run(self._post(target, request), loop_factory=asyncio.SelectorEventLoop)
            return self._to_reply(status, body, server)
        except TimeoutError:
            self._timed_out = server is not None
            return AppReply(
                status="failed", error=f"the app gave no answer within {request.seconds:g} seconds"
            )
        except _TooLong:
            error = f"the app answered with more than {MAX_OUTPUT_BYTES // 1_000_000} MB"
            return AppReply(status="failed", error=error)
        except httpx.HTTPError as err:
            return self._unreachable(server, err)

    async def _post(self, target: _Target, request: AppRequest) -> tuple[int, bytes]:
        local = target.url.host in LOOPBACK
        body = b""
        async with (
            asyncio.timeout(request.seconds),
            httpx.AsyncClient(timeout=None, verify=self._tls or False, trust_env=not local) as client,
            client.stream(
                "POST",
                target.url,
                content=json.dumps(request.input),
                headers={**target.headers, **_trial_headers(request)},
            ) as response,
        ):
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) > MAX_OUTPUT_BYTES:
                    raise _TooLong
            return response.status_code, body

    @contextmanager
    def _borrowed(self) -> Iterator[_Server | None]:
        """The server, for one trial.

        One that crashed or ran out of time is replaced as soon as no other trial uses it, and
        new trials wait for that. It could still be busy with the old trial, and the recorder
        would count its model calls for the next one.
        """
        with self._changed:
            self._changed.wait_for(lambda: self._users == 0 or not self._is_spent())
            if self._is_spent():
                self._replace()
            self._users += 1
            server = self._server
        try:
            yield server
        finally:
            with self._changed:
                self._users -= 1
                if self._users == 0 and self._is_spent():
                    with suppress(AppError, OSError):  # The next trial tries again, and reports it.
                        self._replace()
                self._changed.notify_all()

    def _is_spent(self) -> bool:
        return self._server is not None and (self._timed_out or self._server.process.poll() is not None)

    def _replace(self) -> None:
        if self._server:
            self._processes.stop(self._server.process)
        self._server = self._start()
        self._timed_out = False

    def _start(self) -> _Server:
        app = self._project.config.app
        assert app.start and app.url and self._logs
        port = free_port() if "{port}" in app.start + app.url else None
        places = host_places(self._ready, self._project, port)
        url = _parse(fill(app.url, places))
        if "{port}" not in app.url and _connect(url):
            raise AppError(f"port {url.port} is already in use; write {{port}} in app.start and app.url")
        # Many servers read PORT instead of an argument, such as those behind `npm start`.
        env = build_env(self._ready, self._project, self._server_env)
        env = env if port is None else {"PORT": str(port), **env}
        log = self._logs / f"server-{next(self._starts)}.log"
        with log.open("wb") as output:
            process = self._processes.start(
                fill(app.start, places),
                cwd=self._ready.cwd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=output,
            )
        address = self._wait_until_ready(process, url, log)
        return _Server(process, _pin(url, address), log)

    def _wait_until_ready(self, process: subprocess.Popen[bytes], url: httpx.URL, log: Path) -> str:
        deadline = time.monotonic() + self._start_seconds
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise AppError(self._stopped(process, log))
            if address := _connect(url):
                return address
            time.sleep(0.05)
        self._processes.stop(process)
        late = f"the server did not open port {_port(url)} within {self._start_seconds:g} seconds"
        raise AppError(late + self._said(log))

    def _to_reply(self, status: int, body: bytes, server: _Server | None) -> AppReply:
        text = decode(body)
        if 200 <= status < 300:
            return AppReply(status="ok", output=parse_output(text))
        said = self._clean.text(text).strip()[:TAIL_CHARS]
        error = f"HTTP {status}: {said}" if said else f"HTTP {status}"
        if status in RETRYABLE_STATUS:
            return AppReply(status="errored", error=error)
        # The answer to a crash rarely says more than "Internal Server Error". The log does.
        log = tail(server.log, self._clean) if server and status >= 500 else ""
        return AppReply(status="failed", error=f"{error}\nserver log: {log}" if log else error)

    def _unreachable(self, server: _Server | None, err: httpx.HTTPError) -> AppReply:
        if server and _has_stopped(server):
            return AppReply(status="failed", error=self._stopped(server.process, server.log))
        return AppReply(status="errored", error=f"could not reach the app: {str(err) or type(err).__name__}")

    def _stopped(self, process: subprocess.Popen[bytes], log: Path) -> str:
        return f"the server stopped with exit code {process.returncode}{self._said(log)}"

    def _said(self, log: Path) -> str:
        said = tail(log, self._clean)
        return f": {said}" if said else ""


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _parse(url: str) -> httpx.URL:
    try:
        parsed = httpx.URL(url.replace("{port}", "1"))
    except httpx.InvalidURL as err:
        raise AppError(f"app.url {url} is not valid: {err}") from err
    if parsed.scheme not in ("http", "https") or not parsed.host:
        raise AppError(f"app.url must start with http:// or https://, not {url}")
    return parsed


def _port(url: httpx.URL) -> int:
    return url.port or (443 if url.scheme == "https" else 80)


def _connect(url: httpx.URL) -> str | None:
    """The address that accepted a connection."""
    try:
        with socket.create_connection((url.host, _port(url)), timeout=CONNECT_SECONDS) as connection:
            return str(connection.getpeername()[0])
    except OSError:
        return None


def _pin(url: httpx.URL, address: str | None) -> _Target:
    """`localhost` tries IPv6 first, which delays every request to a server that has only IPv4."""
    if url.host != "localhost" or url.scheme != "http" or address is None:
        return _Target(url, {})
    return _Target(url.copy_with(host=address), {b"Host": url.netloc})


def _trial_headers(request: AppRequest) -> dict[bytes, bytes]:
    paths = {TRACE_HEADER: request.trace_path, WORKSPACE_HEADER: request.workspace}
    headers = {name.encode(): str(path).encode() for name, path in paths.items() if path}
    return {b"Content-Type": b"application/json", **headers}


def _has_stopped(server: _Server) -> bool:
    try:
        server.process.wait(timeout=CRASH_NOTICE_SECONDS)
    except subprocess.TimeoutExpired:
        return False
    return True
