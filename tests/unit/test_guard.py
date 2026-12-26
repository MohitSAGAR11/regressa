"""A run stops when going on would only cost money or quota."""

import pytest

from regressa.config.models import AppConfig, Config, Limits, RecordConfig
from regressa.errors import LimitReached
from regressa.guard import OUTAGES_IN_A_ROW, Guard
from regressa.records import Trial, TrialKey, TrialStatus
from regressa.trace.events import Usage


def trial(status: TrialStatus = "ok", *, requests: int = 0, usd: float = 0) -> Trial:
    key = TrialKey(side="candidate", case_id="one", trial=0)
    error = "wrong API key" if status == "errored" else None
    return Trial(key=key, status=status, error=error, usage=Usage(requests=requests, usd=usd))


def config(*, record: RecordConfig | None = None, **limits: float) -> Config:
    return Config(app=AppConfig(run="x"), limits=Limits.model_validate(limits), record=record)


def test_stops_after_many_outages_in_a_row_and_says_why() -> None:
    guard = Guard(config())
    for _ in range(OUTAGES_IN_A_ROW - 1):
        guard.check(trial("errored"))
    guard.check(trial())
    for _ in range(OUTAGES_IN_A_ROW - 1):
        guard.check(trial("errored"))
    with pytest.raises(LimitReached, match="wrong API key"):
        guard.check(trial("errored"))


def test_wrong_answers_are_not_outages() -> None:
    guard = Guard(config())
    for _ in range(3 * OUTAGES_IN_A_ROW):
        guard.check(trial("failed"))


def test_limits_apply_to_usage_that_the_app_reports() -> None:
    guard = Guard(config(max_requests=10))
    guard.check(trial(requests=9))
    with pytest.raises(LimitReached, match="made 11 requests, and max_requests is 10"):
        guard.check(trial(requests=2))
    with pytest.raises(LimitReached, match=r"spent \$0.60, and max_usd is 0.5"):
        Guard(config(max_usd=0.5)).check(trial(usd=0.6))


def test_the_proxy_counts_recorded_calls_because_replayed_ones_are_free() -> None:
    Guard(config(max_requests=1, record=RecordConfig())).check(trial(requests=50))
