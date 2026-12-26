"""Removes secret values from anything about to be stored or shown."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

MASK = "[secret]"
MIN_SECRET_LENGTH = 6
"""Shorter values, such as `1` or `true`, would blank out ordinary text."""


class Redactor:
    def __init__(self, secrets: Iterable[str]) -> None:
        usable = {s for s in secrets if len(s) >= MIN_SECRET_LENGTH}
        # Longest first, so a secret containing another one is removed whole.
        self._secrets = tuple(sorted(usable, key=len, reverse=True))

    @classmethod
    def from_env(cls, names: Iterable[str], env: Mapping[str, str]) -> Redactor:
        return cls(env[name] for name in names if name in env)

    def text(self, value: str) -> str:
        for secret in self._secrets:
            value = value.replace(secret, MASK)
        return value

    def json(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, Mapping):
            return {self.text(str(k)): self.json(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.json(v) for v in value]
        return value
