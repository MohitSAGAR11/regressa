"""Who made which call, and how much of the limits is used. The proxy's only shared state."""

from __future__ import annotations

import itertools
import logging
import secrets
import threading
import time
from dataclasses import dataclass, field

from regressa.config.models import Limits
from regressa.errors import LimitReached
from regressa.proxy.base import Traffic
from regressa.proxy.calls import ApiRequest, FinishedCall, summarize
from regressa.proxy.recordings import Slot
from regressa.records import Side, TrialKey

SETTLE_SECONDS = 3.0
"""How long `finish` waits for calls that are still open, such as those of a killed app."""

_log = logging.getLogger(__name__)


@dataclass(eq=False, slots=True)
class _Trial:
    side: Side
    key: TrialKey | None
    finished: list[FinishedCall] = field(default_factory=list)
    open: set[int] = field(default_factory=set)
    slots: dict[str, set[int]] = field(default_factory=dict)
    """By fingerprint, the numbers taken by calls that were answered or are open."""


@dataclass(frozen=True, slots=True)
class OpenCall:
    id: int
    trial: _Trial
    request: ApiRequest
    slot: Slot
    started: float


def _new_token() -> str:
    """Looks like a real key, because some apps check that."""
    return f"sk-regressa-{secrets.token_urlsafe(32)}"


class Ledger:
    """Used from the proxy's thread and from every runner thread."""

    def __init__(self, limits: Limits) -> None:
        self._limits = limits
        self._changed = threading.Condition()
        self._ids = itertools.count()
        self._tokens: dict[TrialKey | Side, str] = {}
        self._trials: dict[TrialKey, _Trial] = {}
        self._latest: dict[Side, _Trial] = {}
        self._requests = 0
        self._usd = 0.0
        self._warned = False

    def trial_token(self, key: TrialKey) -> str:
        with self._changed:
            return self._tokens.setdefault(key, _new_token())

    def server_token(self, side: Side) -> str:
        """Also marks the start of a server, whose calls belong to no trial yet."""
        with self._changed:
            self._latest[side] = _Trial(side, None)
            return self._tokens.setdefault(side, _new_token())

    def begin(self, key: TrialKey) -> None:
        with self._changed:
            self._trials[key] = self._latest[key.side] = _Trial(key.side, key)

    def finish(self, key: TrialKey) -> Traffic:
        with self._changed:
            self._tokens.pop(key, None)
            trial = self._trials.pop(key, None)
            if trial is None:
                return Traffic()
            self._changed.wait_for(lambda: not trial.open, timeout=SETTLE_SECONDS)
            return summarize(trial.finished)

    def knows(self, token: str) -> bool:
        with self._changed:
            return self._owner(token) is not None

    def open(self, token: str, request: ApiRequest) -> OpenCall | None:
        """None when the token is unknown or its trial is over."""
        fingerprint = request.fingerprint()
        with self._changed:
            owner = self._owner(token)
            if owner is None:
                return None
            trial = self._trial_of(owner)
            taken = trial.slots.setdefault(fingerprint, set())
            repeat = next(number for number in itertools.count() if number not in taken)
            taken.add(repeat)
            slot = Slot(side=trial.side, trial=trial.key, fingerprint=fingerprint, repeat=repeat)
            call = OpenCall(next(self._ids), trial, request, slot, time.perf_counter())
            trial.open.add(call.id)
            return call

    def close(self, call: OpenCall, finished: FinishedCall) -> None:
        """An unanswered call gives its number back, so that a retry is recorded in its place."""
        with self._changed:
            if call.id not in call.trial.open:
                return
            call.trial.open.discard(call.id)
            call.trial.finished.append(finished)
            if not finished.answered:
                call.trial.slots[call.slot.fingerprint].discard(call.slot.repeat)
            self._changed.notify_all()

    def reserve(self) -> str | None:
        """Counts one request to the model API, or says why it may not be sent."""
        with self._changed:
            reason = self._used_up()
            if reason is None:
                self._requests += 1
            return reason

    def charge(self, finished: FinishedCall) -> None:
        """For complete answers from the model API, not for replayed ones."""
        succeeded = finished.event is not None and finished.event.status < 400
        with self._changed:
            self._usd += finished.cost or 0
            if finished.cost is not None or not succeeded or self._limits.max_usd is None or self._warned:
                return
            self._warned = True
        _log.warning(
            "max_usd cannot be enforced: the model API did not report the cost of a call. "
            "max_requests still applies."
        )

    def check(self) -> None:
        with self._changed:
            reason = self._used_up()
        if reason is not None:
            raise LimitReached(reason)

    def _used_up(self) -> str | None:
        if self._requests >= self._limits.max_requests:
            return f"reached limits.max_requests ({self._limits.max_requests})"
        if self._limits.max_usd is not None and self._usd >= self._limits.max_usd:
            return f"reached limits.max_usd (${self._limits.max_usd:g})"
        return None

    def _owner(self, token: str) -> TrialKey | Side | None:
        return next((owner for owner, known in self._tokens.items() if known == token), None)

    def _trial_of(self, owner: TrialKey | Side) -> _Trial:
        if isinstance(owner, TrialKey):
            return self._trials.setdefault(owner, _Trial(owner.side, owner))
        return self._latest[owner]
