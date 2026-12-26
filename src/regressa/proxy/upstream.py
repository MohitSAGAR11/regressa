"""Sends requests on to the real model API."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from typing import NamedTuple

import httpx
from starlette.concurrency import run_in_threadpool

from regressa.trace.redact import MASK, MIN_SECRET_LENGTH, Redactor

CONNECT_SECONDS = 15.0

_HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "proxy-connection",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
}
_CREDENTIALS = {"api-key", "authorization", "cookie", "x-api-key"}
_NOT_SENT = _HOP_BY_HOP | _CREDENTIALS | {"accept-encoding", "content-length", "expect", "host"}
_NOT_RETURNED = _HOP_BY_HOP | {"content-encoding", "content-length", "location", "set-cookie"}


class UpstreamError(Exception):
    """No usable answer arrived. The message is shown to the user, so it never includes details
    that could hold a secret."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class Answer(NamedTuple):
    status: int
    headers: dict[str, str]
    content: bytes | None
    """None for a stream, which is still to be read from `response`."""
    response: httpx.Response


class Upstream:
    def __init__(
        self,
        base_url: str,
        key: str,
        *,
        read_seconds: float,
        transport: httpx.BaseTransport | httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._key = key
        self._redactor = Redactor([key])
        if transport is not None and not isinstance(transport, httpx.AsyncBaseTransport):
            transport = _InThreads(transport)
        self._client = httpx.AsyncClient(
            transport=transport,
            timeout=httpx.Timeout(read_seconds, connect=CONNECT_SECONDS),
            follow_redirects=False,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def fetch(self, method: str, path: str, headers: Mapping[str, str], body: bytes) -> Answer:
        """`path` comes after the base URL. Reads the whole answer unless it is a stream."""
        dropped = _NOT_SENT | _listed_in_connection(headers)
        sent = {name: value for name, value in headers.items() if name.lower() not in dropped}
        sent |= {"authorization": f"Bearer {self._key}", "accept-encoding": "identity"}
        url = f"{self._base_url}{path}"
        try:
            request = self._client.build_request(method, url, headers=sent, content=body or None)
            response = await self._client.send(request, stream=True)
        except httpx.HTTPError as err:
            raise _unreachable(err) from err
        try:
            return await self._read(response)
        except BaseException:
            await response.aclose()
            raise

    async def _read(self, response: httpx.Response) -> Answer:
        if response.has_redirect_location:
            raise UpstreamError(502, "the model API redirects; set record.upstream to its final address")
        dropped = _NOT_RETURNED | _listed_in_connection(response.headers)
        headers = {
            name: self._redactor.text(value)
            for name, value in response.headers.items()
            if name.lower() not in dropped
        }
        if response.headers.get("content-type", "").lower().startswith("text/event-stream"):
            return Answer(response.status_code, headers, None, response)
        content = b"".join([chunk async for chunk in self.chunks(response)])
        return Answer(response.status_code, headers, content, response)

    async def chunks(self, response: httpx.Response) -> AsyncIterator[bytes]:
        """The body without the key, even if the key is split between two chunks."""
        secret = self._key.encode() if len(self._key) >= MIN_SECRET_LENGTH else b""
        held = b""
        try:
            async for chunk in response.aiter_bytes():
                data = (held + chunk).replace(secret, MASK.encode()) if secret else chunk
                ready = len(data) - _overlap(data, secret)
                held = data[ready:]
                if ready:
                    yield data[:ready]
        except httpx.HTTPError as err:
            raise _unreachable(err) from err
        finally:
            await response.aclose()
        if held:
            yield held


def _overlap(data: bytes, secret: bytes) -> int:
    """Length of the longest end of `data` that could be the start of `secret`."""
    longest = min(len(data), len(secret) - 1)
    return next((n for n in range(longest, 0, -1) if data.endswith(secret[:n])), 0)


def _listed_in_connection(headers: Mapping[str, str]) -> set[str]:
    return {name.strip().lower() for name in headers.get("connection", "").split(",")}


def _unreachable(err: httpx.HTTPError) -> UpstreamError:
    kind = type(err).__name__
    if isinstance(err, httpx.TimeoutException):
        return UpstreamError(504, f"the model API did not answer in time ({kind})")
    return UpstreamError(502, f"the connection to the model API failed ({kind})")


class _InThreads(httpx.AsyncBaseTransport):
    """Runs a transport that only has a blocking interface."""

    def __init__(self, transport: httpx.BaseTransport) -> None:
        self._transport = transport

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        await request.aread()
        response = await run_in_threadpool(self._transport.handle_request, request)
        stream = response.stream
        if isinstance(stream, httpx.AsyncByteStream):
            return response
        return httpx.Response(
            response.status_code, headers=response.headers, stream=_ThreadStream(stream), request=request
        )

    async def aclose(self) -> None:
        await run_in_threadpool(self._transport.close)


class _ThreadStream(httpx.AsyncByteStream):
    def __init__(self, stream: httpx.SyncByteStream) -> None:
        self._stream = stream

    async def __aiter__(self) -> AsyncIterator[bytes]:
        chunks = iter(self._stream)
        while (chunk := await run_in_threadpool(next, chunks, None)) is not None:
            yield chunk

    async def aclose(self) -> None:
        await run_in_threadpool(self._stream.close)
