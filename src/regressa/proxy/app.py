"""The web app that an app under test talks to instead of the model API.

Requests are passed on as the app wrote them. In particular, `stream_options` is
not added to ask for usage: OpenRouter always sends it, and other APIs would add
a chunk without choices that the app may not expect, or refuse the request.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import AsyncIterator, Coroutine
from contextlib import asynccontextmanager
from functools import partial
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.requests import ClientDisconnect

from regressa.config.models import RecordConfig
from regressa.errors import RegressaError
from regressa.proxy.calls import APP_LEFT, JSON_TYPE, ApiRequest, FinishedCall, Reply, describe, read_answer
from regressa.proxy.ledger import Ledger, OpenCall
from regressa.proxy.openai_format import parse_json
from regressa.proxy.recordings import RecordingFolder
from regressa.proxy.relay import BrokenStream, Relay, RelayResponse, StreamEnd
from regressa.proxy.upstream import Answer, Upstream, UpstreamError
from regressa.trace.redact import Redactor

ALLOWED = (
    ("POST", "/v1/chat/completions"),
    ("POST", "/v1/completions"),
    ("POST", "/v1/embeddings"),
    ("POST", "/v1/responses"),
    ("GET", "/v1/models"),
)
MAX_REQUEST_BYTES = 32 * 1024 * 1024

_STREAM_PART = re.compile(rb"(?<=\n\n)|(?<=\n\r\n)")
_log = logging.getLogger(__name__)


class _AppLeft(Exception):
    pass


class _BadRequest(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class RecordingApp:
    def __init__(
        self,
        config: RecordConfig,
        ledger: Ledger,
        recordings: RecordingFolder,
        upstream: Upstream | None,
        secrets: tuple[str, ...],
    ) -> None:
        self._config = config
        self._ledger = ledger
        self._recordings = recordings
        self._upstream = upstream
        self._secrets = secrets
        self._redactor = Redactor(secrets)
        self._relays: set[asyncio.Task[None]] = set()
        self._saves: set[asyncio.Task[None]] = set()

    async def aclose(self) -> None:
        for task in self._relays:
            task.cancel()
        await asyncio.gather(*self._relays, return_exceptions=True)
        await asyncio.gather(*self._saves, return_exceptions=True)
        if self._upstream is not None:
            await self._upstream.aclose()

    async def handle(self, http: Request) -> Response:
        try:
            call, body = await self._open(http)
        except _BadRequest as err:
            return _problem(err.status, str(err))
        except ClientDisconnect:
            return Response(status_code=APP_LEFT)
        try:
            return await self._answer(call, http, body)
        except RegressaError as err:
            return self._refuse(call, 500, str(err))
        except Exception as err:
            return self._fail(call, err)

    async def _open(self, http: Request) -> tuple[OpenCall, bytes]:
        token = _bearer(http)
        if not self._ledger.knows(token):
            raise _BadRequest(401, "unknown token; use the API key that Regressa set for this trial")
        body = await _read_body(http)
        try:
            request = self._parse(http, token, body)
        except (ValueError, RecursionError) as err:
            raise _BadRequest(400, "the request body is not valid JSON") from err
        call = self._ledger.open(token, request)
        if call is None:
            raise _BadRequest(401, "this trial is over")
        return call, body

    def _parse(self, http: Request, token: str, body: bytes) -> ApiRequest:
        redactor = Redactor([*self._secrets, token])
        parsed = parse_json(body) if body or http.method == "POST" else None
        # Not `http.url`, which is built from the Host header and so is up to the app.
        query = http.scope["query_string"].decode("latin-1")
        path = redactor.text(http.scope["path"] + (f"?{query}" if query else ""))
        return ApiRequest(method=http.method, path=path, body=redactor.json(parsed))

    async def _answer(self, call: OpenCall, http: Request, body: bytes) -> Response:
        if self._config.mode != "live":
            recording = await asyncio.to_thread(self._recordings.load, call.slot, call.request)
            if recording is not None:
                return self._replay(call, recording.reply())
        if self._upstream is None:
            return self._refuse(call, 503, self._no_recording(call))
        refusal = self._ledger.reserve()
        if refusal is not None:
            return self._refuse(call, 429, refusal)
        return await self._forward(self._upstream, call, http, body)

    async def _forward(self, upstream: Upstream, call: OpenCall, http: Request, body: bytes) -> Response:
        # The recorded path, so that a secret in the query string ends up in no log.
        path = call.request.path.removeprefix("/v1")
        try:
            answer = await _unless_app_leaves(http, upstream.fetch(http.method, path, http.headers, body))
        except _AppLeft:
            self._settle(call, Reply(status=APP_LEFT), time.perf_counter())
            return Response(status_code=APP_LEFT)
        except UpstreamError as err:
            self._settle(call, Reply(status=err.status, failure=str(err)), time.perf_counter())
            return _problem(err.status, str(err), may_retry=True)
        if answer.content is None:
            return self._relay(upstream, call, answer)
        self._settle(call, _reply(answer, answer.content), time.perf_counter())
        return Response(answer.content, status_code=answer.status, headers=answer.headers)

    def _relay(self, upstream: Upstream, call: OpenCall, answer: Answer) -> Response:
        relay = Relay(upstream.chunks(answer.response), partial(self._settle_stream, call, answer))
        self._relays.add(relay.task)
        relay.task.add_done_callback(self._relays.discard)
        return RelayResponse(relay, answer.status, answer.headers)

    def _settle_stream(self, call: OpenCall, answer: Answer, end: StreamEnd) -> None:
        try:
            reply = _reply(answer, end.content, partial=end.partial)
            if end.error is not None:
                failure = f"{end.error}, in the middle of an answer"
                reply = reply.model_copy(update={"status": end.error.status, "failure": failure})
            self._settle(call, reply, end.ended)
        except Exception as err:
            self._fail(call, err)

    def _settle(self, call: OpenCall, reply: Reply, ended: float) -> None:
        """Books a call that was sent to the model API. The app sees the end of it only after this."""
        finished = self._describe(call, reply, ended=ended, sent=True)
        if not reply.partial:
            self._ledger.charge(finished)
        self._ledger.close(call, finished)
        if finished.answered:
            # In the background, so that a slow disk does not make the app look slow.
            task = asyncio.create_task(self._save(call, reply))
            self._saves.add(task)
            task.add_done_callback(self._saves.discard)

    async def _save(self, call: OpenCall, reply: Reply) -> None:
        try:
            await asyncio.to_thread(self._save_clean, call, reply)
        except Exception as err:
            _log.warning("could not save a recording: %s", err)

    def _save_clean(self, call: OpenCall, reply: Reply) -> None:
        """Recordings get committed. The app has already received the answer as it was."""
        text = reply.content.decode("utf-8", "replace")
        if (cleaned := self._redactor.text(text)) != text:
            reply = reply.model_copy(update={"content": cleaned.encode()})
        if reply.streamed and self._redactor.finds(read_answer(reply)):
            _log.warning("an answer was not recorded: it contains a secret, spread over parts of a stream")
            return
        self._recordings.save(call.slot, call.request, reply)

    def _replay(self, call: OpenCall, reply: Reply) -> Response:
        self._close(call, reply, sent=True)
        headers = {"content-type": reply.content_type}
        if reply.streamed:
            return StreamingResponse(_parts(reply), status_code=reply.status, headers=headers)
        return Response(reply.content, status_code=reply.status, headers=headers)

    def _fail(self, call: OpenCall, err: Exception) -> Response:
        """A bug here must not count against the app."""
        _log.error("the recording proxy failed", exc_info=err)
        return self._refuse(call, 500, f"the recording proxy failed ({type(err).__name__})")

    def _refuse(self, call: OpenCall, status: int, message: str) -> Response:
        """Answers in place of the model API, which never saw the request."""
        self._close(call, Reply(status=status, failure=message), sent=False)
        return _problem(status, message)

    def _close(self, call: OpenCall, reply: Reply, *, sent: bool) -> None:
        self._ledger.close(call, self._describe(call, reply, ended=time.perf_counter(), sent=sent))

    def _describe(self, call: OpenCall, reply: Reply, *, ended: float, sent: bool) -> FinishedCall:
        return describe(
            call.request, reply, redactor=self._redactor, started=call.started, ended=ended, sent=sent
        )

    def _no_recording(self, call: OpenCall) -> str:
        trial = call.slot.trial
        where = f"case {trial.case_id}, trial {trial.trial}" if trial else "a call before the first trial"
        model = f" to {call.request.model}" if call.request.model else ""
        message = (
            f"no recording for {call.request.method} {call.request.path}{model} ({call.slot.side}, {where}); "
            "the prompt or model changed, so run live"
        )
        return message if self._config.mode == "replay" else f"{message} with {self._config.key_env} set"


def create_app(recorder: RecordingApp) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await recorder.aclose()

    async def not_allowed(http: Request, _: Exception) -> Response:
        known = ", ".join(f"{method} {path}" for method, path in ALLOWED)
        return _problem(404, f"Regressa does not record {http.method} {http.url.path}; it records {known}")

    app = FastAPI(
        lifespan=lifespan,
        openapi_url=None,
        redirect_slashes=False,
        exception_handlers={404: not_allowed, 405: not_allowed},
    )
    for method, path in ALLOWED:
        app.add_api_route(path, recorder.handle, methods=[method], response_model=None)
    return app


def _problem(status: int, message: str, *, may_retry: bool = False) -> JSONResponse:
    # OpenAI's SDKs would otherwise repeat a request that cannot succeed.
    headers = {} if may_retry else {"x-should-retry": "false"}
    error = {"message": message, "type": "regressa_proxy", "code": status}
    return JSONResponse({"error": error}, status_code=status, headers=headers)


def _bearer(http: Request) -> str:
    scheme, _, token = http.headers.get("authorization", "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


def _reply(answer: Answer, content: bytes, *, partial: bool = False) -> Reply:
    content_type = answer.headers.get("content-type", JSON_TYPE)
    return Reply(status=answer.status, content_type=content_type, content=content, partial=partial)


async def _read_body(http: Request) -> bytes:
    parts, size = [], 0
    async for part in http.stream():
        size += len(part)
        if size > MAX_REQUEST_BYTES:
            raise _BadRequest(413, f"the request is over {MAX_REQUEST_BYTES} bytes")
        parts.append(part)
    return b"".join(parts)


async def _unless_app_leaves[T](http: Request, work: Coroutine[Any, Any, T]) -> T:
    """Stops a request whose answer nobody is waiting for any more."""
    answer = asyncio.create_task(work)
    leaving = asyncio.create_task(_app_leaves(http))
    try:
        await asyncio.wait({answer, leaving}, return_when=asyncio.FIRST_COMPLETED)
        if not answer.done():
            raise _AppLeft
        return answer.result()
    finally:
        answer.cancel()
        leaving.cancel()
        await asyncio.gather(answer, leaving, return_exceptions=True)


async def _app_leaves(http: Request) -> None:
    while (await http.receive())["type"] != "http.disconnect":
        pass


async def _parts(reply: Reply) -> AsyncIterator[bytes]:
    for part in _STREAM_PART.split(reply.content):
        yield part
    if reply.partial:
        raise BrokenStream
