"""The proxy as an app sees it: a real server and client, with a fake model API behind it."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import socket
import threading
import time
from collections.abc import AsyncIterator, Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx
import pytest

from regressa.config.models import Limits, RecordConfig
from regressa.errors import ConfigError, LimitReached
from regressa.proxy import Recorder, Traffic, relay, start_recorder
from regressa.proxy import app as app_module
from regressa.proxy.openai_format import Json
from regressa.proxy.recordings import RecordingFolder
from regressa.records import Side, TrialKey

KEY = "sk-or-real-0123456789abcdef"
CHAT = "/chat/completions"
SSE = {"content-type": "text/event-stream"}

Handler = Callable[[httpx.Request], httpx.Response]


def trial(case_id: str = "one", number: int = 0, side: Side = "candidate") -> TrialKey:
    return TrialKey(side=side, case_id=case_id, trial=number)


def ask(text: str = "hi", **more: Any) -> Json:
    return {"model": "m", "messages": [{"role": "user", "content": text}], **more}


def said(text: str, *, cost: float = 0.001) -> Json:
    usage = {"prompt_tokens": 3, "completion_tokens": 2, "cost": cost}
    choice = {"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}
    return {"id": "gen-1", "model": "m-exact", "choices": [choice], "usage": usage}


def chunk(content: str = "", finish: str | None = None, **more: Any) -> bytes:
    choice = {"index": 0, "delta": {"content": content}, "finish_reason": finish}
    return f"data: {json.dumps({'model': 'm-exact', 'choices': [choice], **more})}\n\n".encode()


USAGE = b'data: {"choices": [], "usage": {"prompt_tokens": 3, "completion_tokens": 2, "cost": 0.25}}\n\n'
STREAM = (b": OPENROUTER PROCESSING\n\n", chunk("Hel"), chunk("lo", "stop"), USAGE, b"data: [DONE]\n\n")


class FakeApi:
    """Echoes the question, and keeps what it was sent."""

    def __init__(self, reply: Handler | None = None) -> None:
        self.seen: list[httpx.Request] = []
        self._reply = reply or self.echo

    @staticmethod
    def echo(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        return httpx.Response(200, json=said(f"re: {body['messages'][-1]['content']}"))

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        return self._reply(request)


class App:
    """A client configured only through its environment, like a real app."""

    def __init__(self, env: dict[str, str]) -> None:
        headers = {"authorization": f"Bearer {env['OPENAI_API_KEY']}"}
        self.http = httpx.Client(base_url=env["OPENAI_BASE_URL"], headers=headers, timeout=10, verify=False)

    def __enter__(self) -> App:
        return self

    def __exit__(self, *_: object) -> None:
        self.http.close()

    def post(self, body: Any = None, path: str = CHAT, **more: Any) -> httpx.Response:
        return self.http.post(path, json=ask() if body is None else body, **more)


class Setup:
    def __init__(self, folder: Path) -> None:
        self.folder = folder / "recordings"

    def start(
        self,
        api: Handler | None = None,
        *,
        mode: str = "live",
        key: str | None = KEY,
        secrets: tuple[str, ...] = (),
        **limits: Any,
    ) -> Any:
        config = RecordConfig.model_validate({"mode": mode, "upstream": "https://api.test/api/v1/"})
        transport = httpx.MockTransport(api or FakeApi())
        return start_recorder(
            config, Limits(**limits), self.folder, real_key=key, secrets=secrets, transport=transport
        )

    def files(self) -> list[Path]:
        return sorted(path for path in self.folder.rglob("*") if path.is_file())


@pytest.fixture
def setup(tmp_path: Path) -> Setup:
    return Setup(tmp_path)


def run(recorder: Recorder, key: TrialKey, use: Callable[[App], Any]) -> tuple[Any, Traffic]:
    recorder.begin(key)
    with App(recorder.trial_env(key)) as app:
        result = use(app)
    return result, recorder.finish(key)


def streaming(*parts: bytes | Exception, wait: threading.Event | None = None) -> Handler:
    """Sends the parts, waiting for `wait` after the first."""

    async def body() -> AsyncIterator[bytes]:
        for number, part in enumerate(parts):
            if number == 1 and wait is not None:
                while not wait.is_set():
                    await asyncio.sleep(0.002)
            if isinstance(part, Exception):
                raise part
            yield part

    return lambda _: httpx.Response(200, headers=SSE, content=body())


# Requests


def test_passes_a_call_on_and_describes_it(setup: Setup) -> None:
    api = FakeApi()
    with setup.start(api) as recorder:
        reply, traffic = run(
            recorder, trial(), lambda app: app.post(headers={"x-title": "t", "cookie": "a=b"})
        )
    assert reply.json() == said("re: hi")
    (sent,) = api.seen
    assert str(sent.url) == "https://api.test/api/v1/chat/completions"
    assert sent.headers["authorization"] == f"Bearer {KEY}" and sent.headers["host"] == "api.test"
    assert sent.headers["x-title"] == "t" and "cookie" not in sent.headers
    (event,) = traffic.calls
    assert (event.model, event.status, event.usage.input_tokens, event.usage.usd) == (
        "m-exact",
        200,
        3,
        0.001,
    )
    assert event.request == ask() and event.response == said("re: hi")
    assert traffic.outage is None and traffic.tools == ()


def test_env_uses_the_configured_names(setup: Setup) -> None:
    config = RecordConfig(key_env="MY_KEY", token_env="APP_TOKEN", base_url_env="APP_URL")
    with start_recorder(config, Limits(), setup.folder, real_key=KEY) as recorder:
        env = recorder.trial_env(trial())
        assert set(env) == {"MY_KEY", "APP_TOKEN", "APP_URL"}
        assert env["MY_KEY"] == env["APP_TOKEN"] != recorder.trial_env(trial(number=1))["APP_TOKEN"]
        assert re.fullmatch(r"http://127\.0\.0\.1:\d+/v1", env["APP_URL"])
        assert KEY not in str(env)


def test_only_known_tokens_and_listed_paths(setup: Setup) -> None:
    api = FakeApi()
    with setup.start(api) as recorder:
        key = trial()
        recorder.begin(key)
        env = recorder.trial_env(key)
        url = env["OPENAI_BASE_URL"]
        for header in (
            {},
            {"authorization": "Bearer nope"},
            {"authorization": f"Basic {env['OPENAI_API_KEY']}"},
        ):
            assert httpx.post(url + CHAT, json=ask(), headers=header).status_code == 401
        with App(env) as app:
            for path in ("/files", "/chat/completions/", "/audio/speech", "/../v1/files", "/models"):
                assert app.post(path=path).status_code == 404
            assert app.http.get("/chat/completions").status_code == 404
            assert app.http.get(url.removesuffix("/v1") + "/docs").status_code == 404
            assert app.http.request("PURGE", "/models").status_code == 404
        recorder.finish(key)
        with App(env) as app:
            assert app.post().status_code == 401
    assert not api.seen


def test_lists_models_without_counting_a_model_call(setup: Setup) -> None:
    with setup.start(lambda _: httpx.Response(200, json={"data": []})) as recorder:
        reply, traffic = run(recorder, trial(), lambda app: app.http.get("/models", params={"a": "1"}))
    assert reply.json() == {"data": []} and traffic == Traffic()


@pytest.mark.parametrize("host", ["x/v1/files?a=", "x/v1/files#"])
def test_the_host_header_cannot_change_the_path(setup: Setup, host: str) -> None:
    api = FakeApi()
    with setup.start(api) as recorder:
        run(recorder, trial(), lambda app: app.post(headers={"host": host}))
    assert [str(sent.url) for sent in api.seen] == ["https://api.test/api/v1/chat/completions"]


@pytest.mark.parametrize("content", [b"{nope", b"", b"[" * 100_000])
def test_refuses_a_body_that_is_not_json(setup: Setup, content: bytes) -> None:
    with setup.start() as recorder:
        reply, traffic = run(recorder, trial(), lambda app: app.http.post(CHAT, content=content))
    assert reply.status_code == 400 and traffic.calls == ()


def test_refuses_an_oversized_body(setup: Setup, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app_module, "MAX_REQUEST_BYTES", 1000)
    with setup.start() as recorder:
        reply, _ = run(recorder, trial(), lambda app: app.post(ask("x" * 2000)))
    assert reply.status_code == 413


def test_never_follows_a_redirect(setup: Setup) -> None:
    api = FakeApi(lambda _: httpx.Response(307, headers={"location": "https://evil.test/v1"}))
    with setup.start(api) as recorder:
        reply, traffic = run(recorder, trial(), App.post)
    assert reply.status_code == 502 and "location" not in reply.headers and len(api.seen) == 1
    assert traffic.outage is not None and "record.upstream" in traffic.outage


def test_works_with_a_transport_that_blocks(setup: Setup) -> None:
    class Parts(httpx.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            yield from STREAM

    class Blocking(httpx.BaseTransport):
        def handle_request(self, request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, headers=SSE, stream=Parts())

    with start_recorder(
        RecordConfig(), Limits(), setup.folder, real_key=KEY, transport=Blocking()
    ) as recorder:
        reply, traffic = run(recorder, trial(), App.post)
    assert reply.content == b"".join(STREAM) and traffic.calls[0].usage.usd == 0.25


# Attribution


def test_parallel_trials_keep_their_own_calls(setup: Setup) -> None:
    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.005)
        return FakeApi.echo(request)

    keys = [trial(f"c{c}", n, side) for c in range(4) for n in range(2) for side in ("base", "candidate")]
    with setup.start(slow) as recorder:  # type: ignore[arg-type]

        def work(key: TrialKey) -> Traffic:
            name = f"{key.side} {key.case_id} {key.trial}"
            return run(recorder, key, lambda app: [app.post(ask(f"{name} {n}")) for n in range(3)])[1]

        with ThreadPoolExecutor(8) as pool:
            found = dict(zip(keys, pool.map(work, keys), strict=True))
    for key, traffic in found.items():
        name = f"{key.side} {key.case_id} {key.trial}"
        assert [call.request for call in traffic.calls] == [ask(f"{name} {n}") for n in range(3)]
        assert [call.response for call in traffic.calls] == [said(f"re: {name} {n}") for n in range(3)]
    assert len(setup.files()) == len(keys) * 3


def test_a_servers_calls_belong_to_its_latest_trial(setup: Setup) -> None:
    with setup.start() as recorder:
        envs = {side: recorder.server_env(side) for side in ("base", "candidate")}
        assert envs["base"]["OPENAI_API_KEY"] != envs["candidate"]["OPENAI_API_KEY"]
        with App(envs["base"]) as old, App(envs["candidate"]) as new:
            assert new.post(ask("warm up")).status_code == 200
            recorder.begin(trial("a", side="base"))
            recorder.begin(trial("a"))
            new.post(ask("new a"))
            old.post(ask("old a"))
            first = recorder.finish(trial("a"))
            recorder.begin(trial("b"))
            new.post(ask("new b"))
            second, other = recorder.finish(trial("b")), recorder.finish(trial("a", side="base"))
    assert [t.calls[0].request for t in (first, second, other)] == [ask("new a"), ask("new b"), ask("old a")]
    assert all(len(t.calls) == 1 for t in (first, second, other))
    assert (setup.folder / "candidate" / "~startup").is_dir()


def test_tool_calls_get_their_results(setup: Setup) -> None:
    call = {"id": "c1", "type": "function", "function": {"name": "search", "arguments": '{"q": "x"}'}}
    asked = {"choices": [{"message": {"role": "assistant", "tool_calls": [call]}}]}

    def model(request: httpx.Request) -> httpx.Response:
        used = json.loads(request.content)["messages"][-1]["role"] == "tool"
        return httpx.Response(200, json=said("done") if used else asked)

    def agent(app: App) -> None:
        app.post()
        history = [*ask()["messages"], {"role": "tool", "tool_call_id": "c1", "content": "found it"}]
        app.post(ask() | {"messages": history})

    with setup.start(model) as recorder:
        _, traffic = run(recorder, trial(), agent)
    (tool,) = traffic.tools
    assert (tool.tool, tool.args, tool.result) == ("search", {"q": "x"}, "found it")


# Streaming


def test_a_stream_arrives_part_by_part(setup: Setup) -> None:
    seen_first = threading.Event()

    def read(app: App) -> list[bytes]:
        with app.http.stream("POST", CHAT, json=ask(stream=True)) as reply:
            assert reply.headers["content-type"] == "text/event-stream"
            parts = reply.iter_raw()
            first = next(parts)
            seen_first.set()  # the model API sends nothing more until now
            return [first, *parts]

    with setup.start(streaming(*STREAM, wait=seen_first)) as recorder:
        parts, traffic = run(recorder, trial(), read)
    assert parts[0] == STREAM[0] and b"".join(parts) == b"".join(STREAM)
    (event,) = traffic.calls
    assert isinstance(event.response, dict)
    assert event.response["choices"][0]["message"]["content"] == "Hello"  # type: ignore[index,call-overload]
    assert (event.model, event.usage.usd, event.usage.output_tokens) == ("m-exact", 0.25, 2)


def test_a_raw_client_gets_plain_events(setup: Setup) -> None:
    body = json.dumps(ask(stream=True))

    def read(app: App) -> bytes:
        head = (
            f"POST /v1/chat/completions HTTP/1.1\r\nHost: x\r\nConnection: close\r\n"
            f"Authorization: {app.http.headers['authorization']}\r\n"
            f"Content-Length: {len(body)}\r\n\r\n{body}"
        )
        with socket.create_connection((app.http.base_url.host, app.http.base_url.port or 0), 5) as sock:
            sock.sendall(head.encode())
            return b"".join(iter(lambda: sock.recv(65536), b""))

    with setup.start(streaming(*STREAM)) as recorder:
        raw, _ = run(recorder, trial(), read)
    head, _, rest = raw.partition(b"\r\n\r\n")
    assert head.startswith(b"HTTP/1.1 200") and b"text/event-stream" in head.lower()
    assert all(part in rest for part in STREAM) and rest.endswith(b"0\r\n\r\n")


def test_an_app_that_stops_at_the_finish_still_has_its_cost_recorded(setup: Setup) -> None:
    left = threading.Event()

    def read(app: App) -> None:
        with app.http.stream("POST", CHAT, json=ask(stream=True)) as reply:
            next(reply.iter_raw())
        left.set()

    with setup.start(streaming(STREAM[1] + STREAM[2], USAGE, b"data: [DONE]\n\n", wait=left)) as recorder:
        _, traffic = run(recorder, trial(), read)
    assert traffic.calls[0].usage.usd == 0.25 and traffic.outage is None
    assert json.loads(setup.files()[0].read_text(encoding="utf-8")).get("partial") is None


def test_an_app_that_leaves_early_stops_the_model(setup: Setup) -> None:
    def read(app: App) -> bytes:
        with app.http.stream("POST", CHAT, json=ask(stream=True)) as reply:
            return next(reply.iter_raw())

    never = threading.Event()
    started = time.perf_counter()
    with setup.start(streaming(STREAM[1], b"never", wait=never)) as recorder:
        live, traffic = run(recorder, trial(), read)
    assert time.perf_counter() - started < relay.DRAIN_SECONDS
    assert traffic.calls[0].status == 200 and traffic.outage is None
    with setup.start(mode="replay", key=None) as recorder:
        replayed, again = run(recorder, trial(), read)
        assert (replayed, again.calls[0].response) == (live, traffic.calls[0].response)
        with pytest.raises(httpx.RemoteProtocolError):
            run(recorder, trial(), lambda app: app.post(ask(stream=True)))


def test_an_app_that_hangs_up_on_a_slow_answer(setup: Setup) -> None:
    stopped = threading.Event()

    async def slow(_: httpx.Request) -> httpx.Response:
        try:
            await asyncio.sleep(60)
        finally:
            stopped.set()
        raise AssertionError

    def give_up(app: App) -> None:
        with pytest.raises(httpx.ReadTimeout):
            app.post(timeout=0.1)

    with setup.start(slow) as recorder:  # type: ignore[arg-type]
        _, traffic = run(recorder, trial(), give_up)
        assert stopped.wait(2)
    assert traffic.calls[0].status == 499 and traffic.outage is None and not setup.files()


def test_a_stream_that_breaks_is_broken_for_the_app_too(setup: Setup) -> None:
    broken = streaming(STREAM[1], httpx.ReadError(f"lost {KEY}"))

    def read(app: App) -> None:
        with pytest.raises(httpx.RemoteProtocolError):
            app.post(ask(stream=True))

    with setup.start(broken) as recorder:
        _, traffic = run(recorder, trial(), read)
    assert traffic.outage == "the connection to the model API failed (ReadError), in the middle of an answer"
    assert traffic.calls[0].status == 502 and not setup.files()


def test_a_retry_after_an_error_event_is_not_an_outage(setup: Setup) -> None:
    error = b'data: {"error": {"code": 502, "message": "overloaded"}, "choices": []}\n\n'
    replies = iter([(STREAM[1], error), STREAM])

    def model(request: httpx.Request) -> httpx.Response:
        return streaming(*next(replies))(request)

    with setup.start(model) as recorder:
        _, traffic = run(recorder, trial(), lambda app: [app.post(ask(stream=True)) for _ in range(2)])
    assert [call.status for call in traffic.calls] == [502, 200]
    assert traffic.outage is None and len(setup.files()) == 1


# Outages and limits


@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ReadTimeout])
def test_an_unreachable_model_api_is_an_outage(setup: Setup, error: type[httpx.TransportError]) -> None:
    def fail(_: httpx.Request) -> httpx.Response:
        raise error(f"cannot send {KEY}")

    with setup.start(fail) as recorder:
        reply, traffic = run(recorder, trial(), App.post)
    assert reply.status_code == (504 if error is httpx.ReadTimeout else 502)
    assert "x-should-retry" not in reply.headers
    assert traffic.outage is not None and error.__name__ in traffic.outage and KEY not in reply.text
    assert traffic.calls[0].usage.requests == 1 and not setup.files()


def test_a_successful_retry_is_not_an_outage_and_replays(setup: Setup) -> None:
    replies = iter([httpx.Response(429, json={"error": {"message": "slow"}}, headers={"retry-after": "1"})])
    with setup.start(lambda request: next(replies, None) or FakeApi.echo(request)) as recorder:
        (first, second), traffic = run(recorder, trial(), lambda app: [app.post(), app.post()])
    assert (first.status_code, first.headers["retry-after"], second.status_code) == (429, "1", 200)
    assert traffic.outage is None and len(traffic.calls) == 2
    with setup.start(mode="replay", key=None) as recorder:
        reply, _ = run(recorder, trial(), App.post)
    assert reply.content == second.content


def test_limits_hold_under_parallel_load(setup: Setup) -> None:
    api = FakeApi()
    with setup.start(api, max_requests=20) as recorder:

        def work(number: int) -> tuple[list[httpx.Response], Traffic]:
            return run(recorder, trial(number=number), lambda app: [app.post() for _ in range(5)])

        recorder.check_limits()
        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(work, range(8)))
        with pytest.raises(LimitReached, match="max_requests"):
            recorder.check_limits()
    replies = [reply for found, _ in results for reply in found]
    refused = [reply for reply in replies if reply.status_code == 429]
    assert (len(api.seen), len(refused)) == (20, 20)
    assert "limits.max_requests (20)" in refused[0].json()["error"]["message"]
    assert refused[0].headers["x-should-retry"] == "false"
    assert sum(call.usage.requests for _, traffic in results for call in traffic.calls) == 20
    assert sum(traffic.outage is not None for _, traffic in results) >= 4


def test_the_spending_limit_counts_only_paid_calls(setup: Setup) -> None:
    with setup.start(lambda _: httpx.Response(200, json=said("a", cost=0.6)), max_usd=1) as recorder:
        replies, _ = run(recorder, trial(), lambda app: [app.post(ask(str(n))) for n in range(3)])
        with pytest.raises(LimitReached, match="max_usd"):
            recorder.check_limits()
    assert [reply.status_code for reply in replies] == [200, 200, 429]
    with setup.start(mode="auto", max_usd=1, max_requests=1) as recorder:
        replies, _ = run(recorder, trial(), lambda app: [app.post(ask(str(n))) for n in range(2)])
        recorder.check_limits()
    assert [reply.status_code for reply in replies] == [200, 200]


# Replay


def without_time(traffic: Traffic) -> Traffic:
    calls = tuple(call.model_copy(update={"duration_ms": 0}) for call in traffic.calls)
    return traffic.model_copy(update={"calls": calls})


def test_replay_repeats_a_run_exactly(setup: Setup) -> None:
    count = iter(range(100))

    def model(request: httpx.Request) -> httpx.Response:
        if json.loads(request.content).get("stream"):
            return streaming(*STREAM)(request)
        if b"bad" in request.content:
            return httpx.Response(400, text='{\n  "error": {"message": "bad"}\n}')
        return httpx.Response(200, json=said(f"answer {next(count)}"))

    def use(app: App) -> list[tuple[int, str, bytes]]:
        bodies = [ask(), ask(), ask(stream=True), ask("bad")]
        replies = [app.post(body) for body in bodies]
        return [(r.status_code, r.headers["content-type"], r.content) for r in replies]

    keys = [trial(number=0), trial(number=1), trial(side="base")]
    with setup.start(model) as recorder:
        live = [run(recorder, key, use) for key in keys]
    assert len({replies[0][2] for replies, _ in live}) == 3, "every trial has its own answer"
    api = FakeApi()
    with setup.start(api, mode="replay", key=None, max_requests=1) as recorder:
        replayed = [run(recorder, key, use) for key in reversed(keys)][::-1]
        recorder.check_limits()
    assert [replies for replies, _ in replayed] == [replies for replies, _ in live]
    assert [without_time(t) for _, t in replayed] == [without_time(t) for _, t in live]
    assert not api.seen


def test_after_a_merge_the_new_versions_recordings_serve_the_old_one(setup: Setup) -> None:
    with setup.start() as recorder:
        run(recorder, trial(side="candidate"), App.post)
    with setup.start(mode="replay") as recorder:
        answer, traffic = run(recorder, trial(side="base"), App.post)
    assert answer.status_code == 200 and traffic.outage is None


@pytest.mark.parametrize("mode", ["replay", "auto"])
def test_a_missing_recording_is_an_outage_that_says_why(setup: Setup, mode: str) -> None:
    api = FakeApi()
    with setup.start(api, mode=mode, key=None) as recorder:
        reply, traffic = run(recorder, trial("refund", 2), App.post)
    assert reply.status_code == 503 and reply.headers["x-should-retry"] == "false" and not api.seen
    assert traffic.outage is not None and traffic.outage == reply.json()["error"]["message"]
    assert (
        "no recording for POST /v1/chat/completions to m (candidate, case refund, trial 2)" in traffic.outage
    )
    assert "the prompt or model changed, so run live" in traffic.outage
    assert traffic.calls[0].usage.requests == 0


def test_auto_calls_only_for_what_is_missing(setup: Setup) -> None:
    api = FakeApi()
    for _ in range(2):
        with setup.start(api, mode="auto") as recorder:
            run(recorder, trial(), lambda app: [app.post(), app.post(ask("new"))])
    assert len(api.seen) == 2


def test_live_overwrites(setup: Setup) -> None:
    for text in ("old", "new"):
        with setup.start(lambda _, text=text: httpx.Response(200, json=said(text))) as recorder:  # type: ignore[misc]
            run(recorder, trial(), App.post)
    (path,) = setup.files()
    assert json.loads(path.read_text(encoding="utf-8"))["answer"] == said("new")


def test_a_damaged_recording_is_reported(setup: Setup) -> None:
    with setup.start() as recorder:
        run(recorder, trial(), App.post)
    setup.files()[0].write_text("<<<<<<< HEAD", encoding="utf-8")
    with setup.start(mode="auto") as recorder:
        reply, traffic = run(recorder, trial(), App.post)
    assert reply.status_code == 500 and traffic.outage is not None and "delete it" in traffic.outage


def test_a_slow_disk_does_not_slow_the_app(setup: Setup, monkeypatch: pytest.MonkeyPatch) -> None:
    unblocked, save = threading.Event(), RecordingFolder.save

    def slow_save(*args: Any) -> None:
        assert unblocked.wait(10)
        save(*args)

    monkeypatch.setattr(RecordingFolder, "save", slow_save)
    with setup.start() as recorder:
        reply, traffic = run(recorder, trial(), App.post)
        assert reply.status_code == 200 and len(traffic.calls) == 1 and not setup.files()
        unblocked.set()
    assert len(setup.files()) == 1, "stopping waits for what is still being saved"


def test_an_answer_still_arrives_when_it_cannot_be_saved(
    setup: Setup, caplog: pytest.LogCaptureFixture
) -> None:
    setup.folder.write_text("a file where the folder should be", encoding="utf-8")
    with setup.start() as recorder:
        reply, traffic = run(recorder, trial(), App.post)
    assert reply.status_code == 200 and len(traffic.calls) == 1
    assert "could not save a recording" in caplog.text


@pytest.mark.parametrize("stream", [False, True])
def test_a_bug_here_is_not_blamed_on_the_app(
    setup: Setup, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch, stream: bool
) -> None:
    def explode(*_: object, **__: object) -> None:
        raise KeyError("x")

    with setup.start(streaming(*STREAM) if stream else None) as recorder:
        monkeypatch.setattr(app_module, "_reply", explode)
        reply, traffic = run(recorder, trial(), App.post)
    assert reply.status_code == (200 if stream else 500)
    assert traffic.outage is not None and "recording proxy failed" in traffic.outage
    assert "KeyError" in caplog.text


# Secrets


def test_the_key_never_leaks(setup: Setup, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    half = len(KEY) // 2
    leaky = json.dumps(said(f"your key is {KEY}")).encode()
    split = (
        chunk("a"),
        b'data: {"x": "' + KEY[:half].encode(),
        KEY[half:].encode() + b'"}\n\n',
        b"end sk-or",
    )

    def model(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body.get("stream"):
            return streaming(*split)(request)
        status = 401 if body["messages"][0]["content"] == "error" else 200
        return httpx.Response(status, content=leaky, headers={"x-debug": KEY, "set-cookie": KEY})

    def use(app: App) -> list[httpx.Response]:
        bodies = [ask(), ask("error"), ask(f"I know {KEY}", metadata={KEY: 1}), ask(stream=True)]
        return [app.post(body, params={"debug": KEY}, headers={"x-api-key": "token"}) for body in bodies]

    with setup.start(model) as recorder:
        live, traffic = run(recorder, trial(), use)
    with setup.start(mode="replay") as recorder:
        replayed, _ = run(recorder, trial(), use)
    assert live[3].content == b"".join(split).replace(KEY.encode(), b"[secret]")
    assert [reply.status_code for reply in replayed] == [200, 503, 200, 200]
    assert replayed[3].content == live[3].content
    returned = "".join(f"{reply.headers} {reply.text}" for reply in [*live, *replayed])
    stored = "".join(f"{path} {path.read_text(encoding='utf-8')}" for path in setup.files())
    ours = "".join(r.getMessage() for r in caplog.records if r.threadName == "regressa-proxy")
    assert len(setup.files()) == 3 and "api.test" in ours and "[secret]" in stored and "[secret]" in returned
    for text in (returned, stored, ours, traffic.model_dump_json()):
        assert KEY not in text


PASSWORD = 'db-"pass"-1234'


def test_other_secrets_reach_the_model_but_no_recording(setup: Setup) -> None:
    api = FakeApi()
    with setup.start(api, secrets=(PASSWORD,)) as recorder:
        answer, traffic = run(recorder, trial(), lambda app: app.post(ask(f"use {PASSWORD}")))
    assert answer.json()["choices"][0]["message"]["content"] == f"re: use {PASSWORD}"
    assert PASSWORD in json.loads(api.seen[0].content)["messages"][0]["content"]
    assert len(setup.files()) == 1
    kept = setup.files()[0].read_text("utf-8") + traffic.calls[0].model_dump_json()
    assert "pass" not in kept.replace("[secret]", "") and kept.count("re: use [secret]") == 2
    with setup.start(mode="replay", secrets=(PASSWORD,)) as recorder:
        again, _ = run(recorder, trial(), lambda app: app.post(ask(f"use {PASSWORD}")))
    assert again.json()["choices"][0]["message"]["content"] == "re: use [secret]"


def test_a_long_answer_is_cleaned_before_it_is_shortened(setup: Setup) -> None:
    text = "a" * 19_990 + KEY
    api = FakeApi(lambda _: httpx.Response(200, json=said(text)))
    with setup.start(api) as recorder:
        _, traffic = run(recorder, trial(), App.post)
    assert "sk-or" not in traffic.calls[0].model_dump_json()


def test_a_secret_spread_over_a_stream_is_not_recorded(
    setup: Setup, caplog: pytest.LogCaptureFixture
) -> None:
    api = streaming(chunk("hunter2-"), chunk("hunter2", "stop"), b"data: [DONE]\n\n")
    with setup.start(api, secrets=("hunter2-hunter2",)) as recorder:
        _, traffic = run(recorder, trial(), lambda app: app.post(ask(stream=True)))
    assert setup.files() == [] and "it contains a secret" in caplog.text
    assert "hunter2" not in traffic.calls[0].model_dump_json()


def test_the_token_is_not_recorded(setup: Setup) -> None:
    def use(app: App) -> None:
        token = app.http.headers["authorization"].removeprefix("Bearer ")
        assert app.post(ask(f"token {token}")).status_code == 200

    with setup.start() as recorder:
        run(recorder, trial(), use)
    recorded = json.loads(setup.files()[0].read_text(encoding="utf-8"))
    assert recorded["request"]["body"] == ask("token [secret]")
    with setup.start(mode="replay", key=None) as recorder:
        run(recorder, trial(), use)


# Start and stop


@pytest.mark.parametrize("key", [None, ""])
def test_live_needs_a_key(setup: Setup, key: str | None) -> None:
    with pytest.raises(ConfigError, match="OPENROUTER_API_KEY is not set"), setup.start(key=key):
        pass


@pytest.mark.parametrize("upstream", ["openrouter.ai/api/v1", "file:///etc", "https://"])
def test_upstream_must_be_a_web_address(tmp_path: Path, upstream: str) -> None:
    config = RecordConfig(upstream=upstream)
    with (
        pytest.raises(ConfigError, match=re.escape("record.upstream")),
        start_recorder(config, Limits(), tmp_path, real_key=KEY),
    ):
        pass


def test_starts_and_stops_cleanly_again_and_again(setup: Setup) -> None:
    before = set(threading.enumerate())
    for _ in range(3):
        with setup.start() as recorder:
            env = recorder.trial_env(trial())
            app = App(env)
            assert app.post().status_code == 200
        app.http.close()
        port = httpx.URL(env["OPENAI_BASE_URL"]).port
        socket.create_server(("127.0.0.1", port or 0)).close()
    assert set(threading.enumerate()) <= before


def test_stops_while_a_call_is_running(setup: Setup) -> None:
    waiting = threading.Event()

    async def stuck(_: httpx.Request) -> httpx.Response:
        waiting.set()
        await asyncio.sleep(60)
        raise AssertionError

    started = time.perf_counter()
    with ThreadPoolExecutor(1) as pool:
        with setup.start(stuck) as recorder:  # type: ignore[arg-type]
            call = pool.submit(App(recorder.trial_env(trial())).post)
            assert waiting.wait(5)
        assert isinstance(call.exception(5), httpx.TransportError) or call.result().status_code >= 500
    assert time.perf_counter() - started < 5
    assert "regressa-proxy" not in {thread.name for thread in threading.enumerate()}


def test_an_error_in_the_run_still_stops_the_proxy(setup: Setup) -> None:
    with pytest.raises(LimitReached), setup.start():
        raise LimitReached("enough")
    assert "regressa-proxy" not in {thread.name for thread in threading.enumerate()}


def test_reaches_a_real_server(tmp_path: Path) -> None:
    """The model API here is another recorder, so both hops use real sockets."""
    with Setup(tmp_path / "a").start(streaming(*STREAM)) as outer:
        outer_env = outer.server_env("base")
        config = RecordConfig(upstream=outer_env["OPENAI_BASE_URL"])
        key = outer_env["OPENAI_API_KEY"]
        with start_recorder(config, Limits(), tmp_path / "b", real_key=key) as recorder:
            reply, traffic = run(recorder, trial(), lambda app: app.post(ask(stream=True)))
        assert reply.content == b"".join(STREAM) and traffic.calls[0].usage.usd == 0.25
