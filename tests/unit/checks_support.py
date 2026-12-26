"""Runs one check the way the tool does: load what the user wrote, then run it."""

from pathlib import Path
from typing import Any

import pytest

from regressa.checks import KINDS, CheckContext, Judge, Outcome, parse_arg
from regressa.config.models import Case, CheckSpec
from regressa.trace.events import Event


def run_check(
    kind: str,
    arg: Any,
    output: Any = None,
    *,
    events: tuple[Event, ...] = (),
    root: Path = Path(),
    workspace: Path | None = None,
    case_input: Any = None,
    judge: Judge | None = None,
) -> Outcome:
    spec = CheckSpec(kind=kind, arg=arg)
    case = Case(id="c", input=case_input, checks=(spec,))
    ctx = CheckContext(
        case=case, output=output, events=events, project_root=root.resolve(), workspace=workspace, judge=judge
    )
    return KINDS[kind].run(parse_arg(spec), ctx)


def load_error(kind: str, arg: Any) -> str:
    with pytest.raises(ValueError) as caught:
        parse_arg(CheckSpec(kind=kind, arg=arg))
    return str(caught.value)
