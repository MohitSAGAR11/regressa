"""Attribution, limits and outages, without a server."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest

from regressa.config.models import Limits
from regressa.errors import LimitReached
from regressa.proxy import ledger as ledger_module
from regressa.proxy.calls import APP_LEFT, ApiRequest, FinishedCall, Reply, describe, summarize
from regressa.proxy.ledger import Ledger, OpenCall
from regressa.records import TrialKey
from regressa.trace.redact import Redactor

KEY = TrialKey(side="candidate", case_id="one", trial=0)


def request(text: str = "hi", **body: Any) -> ApiRequest:
    return ApiRequest(method="POST", path="/v1/chat/completions", body={"model": "m", "q": text, **body})


def call(
    ask: ApiRequest, started: float, ended: float, *, status: int = 200, content: bytes = b"{}"
) -> FinishedCall:
    reply = Reply(status=status, content=content)
    return describe(ask, reply, redactor=Redactor([]), started=started, ended=ended, sent=True)


def opened(ledger: Ledger, token: str, ask: ApiRequest) -> OpenCall:
    found = ledger.open(token, ask)
    assert found is not None
    return found


def close(ledger: Ledger, open_call: OpenCall, status: int = 200) -> None:
    now = time.perf_counter()
    ledger.close(open_call, call(open_call.request, open_call.started, now, status=status))


def test_numbers_repeats_and_reuses_the_number_of_a_failed_call() -> None:
    ledger = Ledger(Limits())
    ledger.begin(KEY)
    token = ledger.trial_token(KEY)
    first, second = opened(ledger, token, request()), opened(ledger, token, request())
    other = opened(ledger, token, request("other"))
    assert [c.slot.repeat for c in (first, second, other)] == [0, 1, 0]
    close(ledger, first, status=429)
    close(ledger, second)
    assert [opened(ledger, token, request()).slot.repeat for _ in range(2)] == [0, 2]


def test_a_token_ends_with_its_trial() -> None:
    ledger = Ledger(Limits())
    ledger.begin(KEY)
    token = ledger.trial_token(KEY)
    assert token == ledger.trial_token(KEY) and ledger.knows(token)
    ledger.finish(KEY)
    assert not ledger.knows(token) and ledger.open(token, request()) is None
    assert ledger.trial_token(KEY) != token


def test_finish_without_begin_is_empty() -> None:
    assert Ledger(Limits()).finish(KEY).calls == ()


def test_finish_waits_for_an_open_call() -> None:
    ledger = Ledger(Limits())
    ledger.begin(KEY)
    open_call = opened(ledger, ledger.trial_token(KEY), request())
    timer = threading.Timer(0.05, close, (ledger, open_call))
    timer.start()
    assert len(ledger.finish(KEY).calls) == 1


def test_finish_gives_up_on_a_stuck_call(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ledger_module, "SETTLE_SECONDS", 0.05)
    ledger = Ledger(Limits())
    ledger.begin(KEY)
    open_call = opened(ledger, ledger.trial_token(KEY), request())
    assert ledger.finish(KEY).calls == ()
    ledger.begin(KEY)
    close(ledger, open_call)
    assert ledger.finish(KEY).calls == ()


def test_closing_twice_counts_once() -> None:
    ledger = Ledger(Limits())
    ledger.begin(KEY)
    open_call = opened(ledger, ledger.trial_token(KEY), request())
    close(ledger, open_call)
    close(ledger, open_call, status=500)
    traffic = ledger.finish(KEY)
    assert len(traffic.calls) == 1 and traffic.outage is None


def test_request_limit_holds_under_parallel_load() -> None:
    ledger = Ledger(Limits(max_requests=50))
    with ThreadPoolExecutor(16) as pool:
        reasons = list(pool.map(lambda _: ledger.reserve(), range(400)))
    assert reasons.count(None) == 50
    with pytest.raises(LimitReached, match=r"limits\.max_requests \(50\)"):
        ledger.check()


def test_spending_limit() -> None:
    ledger = Ledger(Limits(max_usd=0.5))
    cheap = call(request(), 0, 1, content=b'{"usage": {"cost": 0.3}}')
    ledger.charge(cheap)
    ledger.check()
    assert ledger.reserve() is None
    ledger.charge(cheap)
    assert ledger.reserve() == "reached limits.max_usd ($0.5)"
    with pytest.raises(LimitReached, match="max_usd"):
        ledger.check()


def test_says_once_when_the_cost_is_unknown(caplog: pytest.LogCaptureFixture) -> None:
    unknown = call(request(), 0, 1)
    Ledger(Limits()).charge(unknown)
    assert not caplog.records
    ledger = Ledger(Limits(max_usd=1))
    ledger.charge(call(request(), 0, 1, status=400))
    assert not caplog.records
    ledger.charge(unknown)
    ledger.charge(unknown)
    (record,) = caplog.records
    assert "max_usd cannot be enforced" in record.message


@pytest.mark.parametrize("status", [401, 402, 408, 429, 500, 503])
def test_an_unanswered_request_is_an_outage(status: int) -> None:
    failed = call(request(), 0, 1, status=status, content=b'{"error": {"message": "slow down"}}')
    assert summarize([failed]).outage == f"the model API answered {status}: slow down"
    assert summarize([failed, call(request("other"), 2, 3)]).outage is not None
    assert summarize([failed, call(request(), 2, 3)]).outage is None


@pytest.mark.parametrize("status", [200, 400, 403, 404, 422, APP_LEFT])
def test_other_answers_are_not_outages(status: int) -> None:
    assert summarize([call(request(), 0, 1, status=status)]).outage is None


def test_a_parallel_success_does_not_hide_a_failure() -> None:
    failed = call(request(), 0.0, 1.0, status=500)
    assert summarize([call(request(), 0.5, 2.0), failed]).outage is not None


def test_a_retry_the_app_gave_up_on_is_not_a_success() -> None:
    assert summarize([call(request(), 0, 1, status=500), call(request(), 2, 3, status=APP_LEFT)]).outage


def test_an_error_inside_a_200_answer_is_an_outage() -> None:
    content = b'{"error": {"code": 502, "message": "Provider returned error", "metadata": {"raw": "busy"}}}'
    traffic = summarize([call(request(), 0, 1, content=content)])
    assert traffic.calls[0].status == 502
    assert traffic.outage == "the model API answered 502: Provider returned error; busy"


def asking(call_id: str) -> bytes:
    tool = f'{{"id": "{call_id}", "function": {{"name": "f", "arguments": "{{}}"}}}}'
    return f'{{"choices": [{{"message": {{"tool_calls": [{tool}]}}}}]}}'.encode()


def answering(*results: str) -> ApiRequest:
    messages = [{"role": "tool", "tool_call_id": "a", "content": result} for result in results]
    return request(messages=messages)


def test_matches_results_even_when_ids_repeat() -> None:
    calls = [
        call(answering("one", "two"), 4, 5),
        call(answering(), 0, 1, content=asking("a")),
        call(answering("one"), 2, 3, content=asking("a")),
    ]
    assert [tool.result for tool in summarize(calls).tools] == ["one", "two"]


def test_a_tool_without_a_result_has_none() -> None:
    (tool,) = summarize([call(answering("early"), 0, 1, content=asking("a"))]).tools
    assert (tool.tool, tool.args, tool.result) == ("f", {}, None)


def test_describes_a_call() -> None:
    content = b'{"model": "m-exact", "usage": {"prompt_tokens": 1, "cost": 0.1}}'
    event = call(request(), 1.0, 1.5, content=content).event
    assert event is not None
    assert (event.model, event.duration_ms, event.usage.requests, event.usage.usd) == ("m-exact", 500, 1, 0.1)
    assert event.request == request().body


def test_listing_models_is_not_a_model_call() -> None:
    models = call(ApiRequest(method="GET", path="/v1/models"), 0, 1, status=503)
    traffic = summarize([models])
    assert traffic.calls == () and traffic.outage is not None
