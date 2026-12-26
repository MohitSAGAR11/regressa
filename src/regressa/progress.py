"""One updating line in a terminal, a few plain lines in a CI log."""

from __future__ import annotations

import sys
from collections.abc import Callable

from regressa.records import Trial

LOG_LINES = 10


class Progress:
    def __init__(self, total: int, say: Callable[[str], None], *, live: bool | None = None) -> None:
        self._total = total
        self._say = say
        self._live = sys.stderr.isatty() if live is None else live
        self._done = 0
        self._outages = 0

    @property
    def complete(self) -> bool:
        return self._done >= self._total

    def add(self, trial: Trial) -> None:
        self._done += 1
        self._outages += not trial.usable
        if self._live:
            sys.stderr.write(f"\r{self._text()}\x1b[K")
            sys.stderr.flush()
        elif self._done * LOG_LINES // self._total > (self._done - 1) * LOG_LINES // self._total:
            self._say(self._text())

    def close(self) -> None:
        if self._live and self._done:
            sys.stderr.write("\n")

    def _text(self) -> str:
        outages = f", {self._outages} hit an outage" if self._outages else ""
        return f"{self._done} of {self._total} runs done{outages}"
