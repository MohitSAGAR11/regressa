"""Records an app's model calls through a local proxy, and replays them for free."""

from __future__ import annotations

from collections.abc import Iterable
from contextlib import AbstractContextManager
from pathlib import Path
from typing import TYPE_CHECKING

from regressa.config.models import Limits, RecordConfig
from regressa.proxy.base import Recorder, Traffic

if TYPE_CHECKING:
    import httpx

__all__ = ["Recorder", "Traffic", "start_recorder"]


def start_recorder(
    config: RecordConfig,
    limits: Limits,
    recordings: Path,
    *,
    real_key: str | None,
    secrets: Iterable[str] = (),
    transport: httpx.BaseTransport | httpx.AsyncBaseTransport | None = None,
) -> AbstractContextManager[Recorder]:
    """`secrets` are kept out of recordings, like the key. `transport` replaces the network, for tests.

    The server is loaded on first use, because every command imports this
    package and most of them record nothing.
    """
    from regressa.proxy.server import serve_recorder

    return serve_recorder(config, limits, recordings, real_key=real_key, secrets=secrets, transport=transport)
