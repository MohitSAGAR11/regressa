"""What a check is, and the table of all kinds.

A module adds a kind with `register("contains", ContainsArg, run_contains)`,
where the second value validates what the user wrote after the colon.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from pydantic import JsonValue, TypeAdapter, ValidationError

from regressa.config.models import Case, CheckSpec
from regressa.model import Frozen
from regressa.records import CheckStatus, Counts
from regressa.trace.events import Event


class Outcome(Frozen):
    status: CheckStatus
    detail: str = ""
    """Why it did not pass, in one or two sentences a person can act on."""
    counts: Counts | None = None


def passed(detail: str = "", counts: Counts | None = None) -> Outcome:
    return Outcome(status="passed", detail=detail, counts=counts)


def failed(detail: str, counts: Counts | None = None) -> Outcome:
    return Outcome(status="failed", detail=detail, counts=counts)


def errored(detail: str) -> Outcome:
    """The check itself could not run, so nothing is known about the app."""
    return Outcome(status="errored", detail=detail)


class JudgeAnswer(Frozen):
    reason: str
    passed: bool


class Judge(Protocol):
    def ask(self, question: str, output: str, context: str) -> JudgeAnswer:
        """Raises RegressaError when the judge cannot answer."""
        ...


@dataclass(frozen=True)
class CheckContext:
    case: Case
    output: JsonValue
    """The step's output, after `path` was applied."""
    events: tuple[Event, ...]
    project_root: Path
    workspace: Path | None
    """The trial's own copy, as the app left it. None when re-scoring a stored run."""
    judge: Judge | None
    python: str = sys.executable
    """For `{python}` in a check's command."""

    @property
    def text(self) -> str:
        return as_text(self.output)


CheckRunner = Callable[[Any, CheckContext], Outcome]


@dataclass(frozen=True)
class CheckKind:
    arg: TypeAdapter[Any]
    run: CheckRunner
    needs_workspace: bool = False


KINDS: dict[str, CheckKind] = {}


def register(name: str, arg_type: Any, run: CheckRunner, *, needs_workspace: bool = False) -> None:
    if name in KINDS:
        raise ValueError(f"check kind registered twice: {name}")
    KINDS[name] = CheckKind(TypeAdapter(arg_type), run, needs_workspace)


def parse_arg(spec: CheckSpec) -> Any:
    """The validated argument. Raises ValueError with a message for the case's author."""
    kind = KINDS.get(spec.kind)
    if kind is None:
        raise ValueError(f"unknown check `{spec.kind}`; known: {', '.join(sorted(KINDS))}")
    try:
        return kind.arg.validate_python(spec.arg)
    except ValidationError as err:
        first = err.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        raise ValueError(f"`{spec.kind}`{f' at {where}' if where else ''}: {first['msg']}") from err


def as_text(value: JsonValue) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
