"""How the runner uses the recording proxy."""

from __future__ import annotations

from typing import Protocol

from regressa.model import Frozen
from regressa.records import Side, TrialKey
from regressa.trace.events import ModelCallEvent, ToolEvent


class Traffic(Frozen):
    """Model calls one trial made, oldest first, and the tool calls the model asked for."""

    calls: tuple[ModelCallEvent, ...] = ()
    tools: tuple[ToolEvent, ...] = ()
    outage: str | None = None
    """Set when the model API was rate limited or down, so the trial is `errored`."""


class Recorder(Protocol):
    def trial_env(self, key: TrialKey) -> dict[str, str]:
        """Variables for an app started once per trial. Its token identifies the trial."""
        ...

    def server_env(self, side: Side) -> dict[str, str]:
        """Variables for a server that handles many trials.

        Calls belong to the trial begun last on that side, so the runner runs
        these one at a time per side.
        """
        ...

    def begin(self, key: TrialKey) -> None: ...

    def finish(self, key: TrialKey) -> Traffic: ...

    def check_limits(self) -> None:
        """Raises LimitReached once the request or spending limit is used up."""
        ...
