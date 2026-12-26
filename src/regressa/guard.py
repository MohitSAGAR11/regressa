"""Stops a run that would only waste money or quota."""

from __future__ import annotations

from regressa.config.models import Config, Limits
from regressa.errors import LimitReached
from regressa.records import Trial
from regressa.trace.events import Usage

OUTAGES_IN_A_ROW = 8
"""More than a busy moment can cause, even with a few trials in parallel."""


class Guard:
    """Looks at each finished trial.

    With `record:` it leaves the limits to the proxy, which knows each call before
    it is sent, and which ones were replayed for free.
    """

    def __init__(self, config: Config) -> None:
        self._limits = config.limits if config.record is None else None
        self._used = Usage()
        self._outages = 0

    def check(self, trial: Trial) -> None:
        self._used += trial.usage
        self._outages = 0 if trial.usable else self._outages + 1
        if self._outages >= OUTAGES_IN_A_ROW:
            raise LimitReached(f"the last {self._outages} runs all hit an outage: {_reason(trial)}")
        if self._limits is not None:
            _check_usage(self._limits, self._used)


def _check_usage(limits: Limits, used: Usage) -> None:
    if used.requests >= limits.max_requests:
        made = f"the app has made {used.requests} requests"
        raise LimitReached(f"{made}, and max_requests is {limits.max_requests}")
    if limits.max_usd is not None and used.usd >= limits.max_usd:
        raise LimitReached(f"the app has spent ${used.usd:.2f}, and max_usd is {limits.max_usd:g}")


def _reason(trial: Trial) -> str:
    broken = next((check.detail for check in trial.checks if check.status == "errored"), None)
    return trial.error or broken or "no reason given"
