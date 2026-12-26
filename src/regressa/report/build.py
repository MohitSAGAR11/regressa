"""Puts a run into the HTML page built by `report-ui`, as one file that needs nothing else.

Everything an app or a model wrote is untrusted. It is only ever embedded as JSON
in which no character can end the script tag, and the page shows it as plain text.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

from pydantic import JsonValue

from regressa.analysis.models import ReportData
from regressa.errors import RegressaError

TEMPLATE = Path(__file__).with_name("template.html")
PLACEHOLDER = "__REGRESSA_DATA__"

STRING_CAPS = (20_000, 5_000, 1_000, 200)
"""Characters kept per string. The first that keeps the data under MAX_CHARS is used."""
MAX_CHARS = 30_000_000
MAX_SAFE_INT = 2**53 - 1
"""Browsers round larger integers, so they are shown as text."""

_UNSAFE = re.compile("[<>&\u2028\u2029\ud800-\udfff]")
"""Could end the script tag, end a line of JavaScript, or not be valid UTF-8 (lone surrogates)."""


def _escape(match: re.Match[str]) -> str:
    return f"\\u{ord(match[0]):04x}"


def _cut(text: str, cap: int) -> str:
    if len(text) <= cap:
        return text
    return f"{text[:cap]}\n[cut, {len(text) - cap:,} more characters]"


def _shown(value: JsonValue, cap: int) -> JsonValue:
    """The same value with long strings cut and numbers a browser would change turned into text."""
    if isinstance(value, str):
        return _cut(value, cap)
    if isinstance(value, dict):
        return {_cut(key, cap): _shown(item, cap) for key, item in value.items()}
    if isinstance(value, list):
        return [_shown(item, cap) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, int) and abs(value) > MAX_SAFE_INT:
        return str(value)
    return value


def _embeddable_json(data: ReportData) -> str:
    raw = data.model_dump(mode="json")
    encoded = ""
    for cap in STRING_CAPS:
        encoded = json.dumps(_shown(raw, cap), ensure_ascii=False, separators=(",", ":"))
        if len(encoded) <= MAX_CHARS:
            break
    return _UNSAFE.sub(_escape, encoded)


def render(data: ReportData) -> str:
    """The whole report as HTML."""
    if not TEMPLATE.is_file():
        raise RegressaError("the report page is missing; run `npm run build` in report-ui")
    before, found, after = TEMPLATE.read_text(encoding="utf-8").partition(PLACEHOLDER)
    if not found:
        raise RegressaError(f"{TEMPLATE.name} has no {PLACEHOLDER}; run `npm run build` in report-ui")
    return before + _embeddable_json(data) + after


def write(data: ReportData, path: Path) -> Path:
    """Writes the report and returns where it is."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(data), encoding="utf-8", newline="\n")
    return path
