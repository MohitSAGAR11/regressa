"""Runs the recording proxy next to the runner, on this computer only."""

from __future__ import annotations

import asyncio
import logging
import socket
import sys
import threading
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI

from regressa.config.models import Limits, RecordConfig
from regressa.errors import ConfigError, RegressaError
from regressa.proxy.app import RecordingApp, create_app
from regressa.proxy.base import Recorder, Traffic
from regressa.proxy.ledger import Ledger
from regressa.proxy.recordings import RecordingFolder
from regressa.proxy.upstream import Upstream
from regressa.records import Side, TrialKey

HOST = "127.0.0.1"
START_SECONDS = 60.0
STOP_SECONDS = 60.0
"""Only a stuck computer needs this long. Stopping waits for recordings still being saved."""
KEEP_ALIVE_SECONDS = 3600
"""Longer than any run. A shorter one closes a connection just as an app reuses it."""
WINDOWS_CONNECTIONS = 400
"""Windows allows a selector 512 sockets, of which up to 100 go to the model API."""

_log = logging.getLogger(__name__)


class ProxyRecorder:
    """Implements `Recorder`."""

    def __init__(self, config: RecordConfig, ledger: Ledger, base_url: str) -> None:
        self._config = config
        self._ledger = ledger
        self._base_url = base_url

    def trial_env(self, key: TrialKey) -> dict[str, str]:
        return self._env(self._ledger.trial_token(key))

    def server_env(self, side: Side) -> dict[str, str]:
        return self._env(self._ledger.server_token(side))

    def begin(self, key: TrialKey) -> None:
        self._ledger.begin(key)

    def finish(self, key: TrialKey) -> Traffic:
        return self._ledger.finish(key)

    def check_limits(self) -> None:
        self._ledger.check()

    def _env(self, token: str) -> dict[str, str]:
        config = self._config
        return {config.key_env: token, config.token_env: token, config.base_url_env: self._base_url}


@contextmanager
def serve_recorder(
    config: RecordConfig,
    limits: Limits,
    recordings: Path,
    *,
    real_key: str | None,
    secrets: Iterable[str] = (),
    transport: httpx.BaseTransport | httpx.AsyncBaseTransport | None = None,
) -> Iterator[Recorder]:
    """See `regressa.proxy.start_recorder`."""
    ledger = Ledger(limits)
    upstream = _upstream(config, limits, real_key, transport)
    recorder = RecordingApp(config, ledger, RecordingFolder(recordings), upstream, (real_key or "", *secrets))
    with _serve(create_app(recorder)) as port:
        yield ProxyRecorder(config, ledger, f"http://{HOST}:{port}/v1")


def _upstream(
    config: RecordConfig,
    limits: Limits,
    key: str | None,
    transport: httpx.BaseTransport | httpx.AsyncBaseTransport | None,
) -> Upstream | None:
    """None when no request may be sent."""
    if config.mode == "replay" or (config.mode == "auto" and not key):
        return None
    if not key:
        raise ConfigError(
            f"{config.key_env} is not set. Recording needs the model API's key there; "
            "if the API needs no key, set it to any text"
        )
    url = httpx.URL(config.upstream) if config.upstream.startswith(("http://", "https://")) else None
    if url is None or not url.host:
        raise ConfigError("record.upstream must be a full address, such as https://openrouter.ai/api/v1")
    return Upstream(config.upstream, key, read_seconds=limits.seconds, transport=transport)


@contextmanager
def _serve(app: FastAPI) -> Iterator[int]:
    listener = socket.create_server((HOST, 0))
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            log_config=None,
            log_level="critical",
            access_log=False,
            server_header=False,
            date_header=False,
            lifespan="on",
            ws="none",
            timeout_keep_alive=KEEP_ALIVE_SECONDS,
            timeout_graceful_shutdown=1,
            limit_concurrency=WINDOWS_CONNECTIONS if sys.platform == "win32" else None,
        )
    )
    thread = threading.Thread(target=_run, args=(server, listener), name="regressa-proxy", daemon=True)
    thread.start()
    try:
        _wait_until_started(server, thread)
        yield listener.getsockname()[1]
    finally:
        server.should_exit = True
        thread.join(STOP_SECONDS)
        listener.close()
        if thread.is_alive():
            _log.warning(
                "the recording proxy did not stop in %g seconds; some recordings may be missing", STOP_SECONDS
            )


def _run(server: uvicorn.Server, listener: socket.socket) -> None:
    # On Windows, the default loop stops accepting for good when a client is killed while
    # connecting (python/cpython#93821), and killing apps is normal here.
    asyncio.run(server.serve(sockets=[listener]), loop_factory=asyncio.SelectorEventLoop)


def _wait_until_started(server: uvicorn.Server, thread: threading.Thread) -> None:
    deadline = time.monotonic() + START_SECONDS
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            raise RegressaError("the recording proxy did not start")
        time.sleep(0.005)
