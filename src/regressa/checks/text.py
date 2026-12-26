"""Checks on text."""

from __future__ import annotations

from regressa.checks.base import CheckContext, Outcome, failed, passed, register


def _contains(arg: str, ctx: CheckContext) -> Outcome:
    return passed() if arg.casefold() in ctx.text.casefold() else failed(f"does not contain {arg!r}")


register("contains", str, _contains)
