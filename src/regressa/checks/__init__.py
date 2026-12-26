"""Every kind of check. Importing this package registers them all."""

from regressa.checks import text  # noqa: F401  (registers its kinds)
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
