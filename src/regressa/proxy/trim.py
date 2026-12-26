"""Shortens JSON for the trace. Recordings keep everything."""

from __future__ import annotations

import json
from typing import Any

MAX_CHARS = 200_000
"""For one request or answer."""

_LEVELS = ((20_000, 200), (2_000, 50), (200, 10))
"""Longest text and list to keep, tried in turn until the whole fits."""


def trim(value: Any) -> Any:
    for text, items in _LEVELS:
        shorter = _cut(value, text, items)
        size = len(json.dumps(shorter, ensure_ascii=False))
        if size <= MAX_CHARS:
            return shorter
    return f"[cut {size} characters]"


def _cut(value: Any, text: int, items: int) -> Any:
    if isinstance(value, str) and len(value) > text:
        return f"{value[:text]} [cut {len(value) - text} characters]"
    if isinstance(value, dict):
        return {key: _cut(item, text, items) for key, item in value.items()}
    if isinstance(value, list):
        kept = [_cut(item, text, items) for item in value[:items]]
        return [*kept, f"[cut {len(value) - items} items]"] if len(value) > items else kept
    return value
