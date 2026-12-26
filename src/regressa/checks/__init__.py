"""Every kind of check. Importing this package registers them all."""

from regressa.checks import command, items, judge, python, schema, text, tools  # noqa: F401  (registers the kinds)
from regressa.checks.base import (
    KINDS,
    CheckContext,
    Judge,
    JudgeAnswer,
    Outcome,
    as_text,
    errored,
    failed,
    parse_arg,
    passed,
    register,
)

__all__ = [
    "KINDS",
    "CheckContext",
    "Judge",
    "JudgeAnswer",
    "Outcome",
    "as_text",
    "errored",
    "failed",
    "parse_arg",
    "passed",
    "register",
]
