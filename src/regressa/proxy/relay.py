"""Passes a streamed answer to the app as it arrives, while keeping a copy."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from typing import NamedTuple

from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from regressa.proxy.openai_format import stream_finished
from regressa.proxy.upstream import UpstreamError

DRAIN_SECONDS = 2.0
"""How long to wait for the usage, which comes last, once the app has what it wanted."""


class BrokenStream(Exception):
    """Ends the app's connection the way the model API ended ours: without a proper close."""


class StreamEnd(NamedTuple):
    content: bytes
    ended: float
    """When the last part was passed on, so before the app can react to it."""
    partial: bool
    error: UpstreamError | None


class Relay:
    """Reads the model API in its own task. Many apps stop at `finish_reason` and
    hang up, and the cost would be lost if reading ended with them."""

    def __init__(self, chunks: AsyncIterator[bytes], settle: Callable[[StreamEnd], None]) -> None:
        self._chunks = chunks
        self._settle = settle
        self._queue: asyncio.Queue[bytes | None] = asyncio.Queue()
        self._kept: list[bytes] = []
        self._ended = time.perf_counter()
        self._broken = False
        self.task = asyncio.create_task(self._run())

    async def _run(self) -> None:
        try:
            end = await self._read()
            self._broken = end.error is not None
            self._settle(end)
        finally:
            self._queue.put_nowait(None)

    async def _read(self) -> StreamEnd:
        cancelled, error = False, None
        try:
            async for chunk in self._chunks:
                self._ended = time.perf_counter()
                self._kept.append(chunk)
                self._queue.put_nowait(chunk)
        except asyncio.CancelledError:
            cancelled = True
        except UpstreamError as err:
            error = err
        content = b"".join(self._kept)
        return StreamEnd(content, self._ended, cancelled and not _finished(content), error)

    async def passed_on(self) -> AsyncIterator[bytes]:
        while (chunk := await self._queue.get()) is not None:
            yield chunk
        if self._broken:
            raise BrokenStream

    def app_left(self) -> None:
        if self.task.done():
            return
        delay = DRAIN_SECONDS if _finished(b"".join(self._kept)) else 0
        asyncio.get_running_loop().call_later(delay, self.task.cancel)


def _finished(content: bytes) -> bool:
    return stream_finished(content.decode("utf-8", "replace"))


class RelayResponse(StreamingResponse):
    def __init__(self, relay: Relay, status_code: int, headers: dict[str, str]) -> None:
        super().__init__(relay.passed_on(), status_code=status_code, headers=headers)
        self._relay = relay

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._relay.app_left()
