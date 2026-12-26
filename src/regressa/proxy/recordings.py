"""Recorded model answers, one JSON file each, meant to be read and committed to git.

    recordings/candidate/refund-window/trial-0/chat-completions-3f2a9c0d1e4b5a67-0.json

The name holds a hash of the request and how many times the trial had already
made it. The trial is part of the path because every trial must get its own
answer: replaying one answer for all of them would hide how much it varies.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from pathlib import Path
from typing import Self

from pydantic import JsonValue, ValidationError

from regressa.errors import RegressaError
from regressa.model import Frozen
from regressa.proxy.calls import ApiRequest, Reply
from regressa.proxy.openai_format import parse_json
from regressa.records import Side, TrialKey

_WINDOWS_DEVICES = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)(\.|$)")
_REPLACE_ATTEMPTS = 5


class Slot(Frozen):
    """Which answer a recording is for."""

    side: Side
    trial: TrialKey | None
    """None for calls a server makes before its first trial."""
    fingerprint: str
    repeat: int


class Recording(Frozen):
    request: ApiRequest
    status: int
    content_type: str
    answer: JsonValue = None
    """The body, when writing it as compact JSON gives back the same bytes."""
    answer_lines: tuple[str, ...] | None = None
    """The body as text otherwise, such as a stream."""
    partial: bool = False

    @classmethod
    def of(cls, request: ApiRequest, reply: Reply) -> Self:
        answer = _exact_json(reply.content)
        text = reply.content.decode("utf-8", "replace")
        return cls(
            request=request,
            status=reply.status,
            content_type=reply.content_type,
            answer=answer,
            answer_lines=None if answer is not None else tuple(text.split("\n")),
            partial=reply.partial,
        )

    def reply(self) -> Reply:
        lines = self.answer_lines
        return Reply(
            status=self.status,
            content_type=self.content_type,
            content=_compact(self.answer) if lines is None else "\n".join(lines).encode(),
            partial=self.partial,
        )


def _compact(value: JsonValue) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def _exact_json(content: bytes) -> JsonValue:
    try:
        value = parse_json(content)
    except ValueError:
        return None
    return value if _compact(value) == content else None


class RecordingFolder:
    def __init__(self, root: Path) -> None:
        self._root = root

    def load(self, slot: Slot, request: ApiRequest) -> Recording | None:
        """The side's own answer, or else the other side's: once a change is merged, what was
        recorded for the new version is the old version of the next comparison."""
        other: Side = "candidate" if slot.side == "base" else "base"
        return self._read(self._path(slot, request)) or self._read(
            self._path(slot.model_copy(update={"side": other}), request)
        )

    @staticmethod
    def _read(path: Path) -> Recording | None:
        try:
            return Recording.model_validate_json(path.read_bytes())
        except FileNotFoundError:
            return None
        except (OSError, ValidationError) as err:
            raise RegressaError(f"cannot read the recording {path}; delete it and run live") from err

    def save(self, slot: Slot, request: ApiRequest, reply: Reply) -> None:
        path = self._path(slot, request)
        path.parent.mkdir(parents=True, exist_ok=True)
        data = Recording.of(request, reply).model_dump(mode="json", exclude_defaults=True)
        text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        draft = path.with_name(f"{uuid.uuid4().hex}.tmp")
        try:
            draft.write_bytes(text.encode())
            _replace(draft, path)
        finally:
            draft.unlink(missing_ok=True)

    def _path(self, slot: Slot, request: ApiRequest) -> Path:
        api = request.path.partition("?")[0].removeprefix("/v1/").replace("/", "-")
        name = f"{api}-{slot.fingerprint[:16]}-{slot.repeat}.json"
        if slot.trial is None:
            return self._root / slot.side / "~startup" / name
        return self._root / slot.side / _folder(slot.trial.case_id) / f"trial-{slot.trial.trial}" / name


def _folder(case_id: str) -> str:
    """Case ids that differ only in case, or that Windows cannot use, get a suffix.

    Ids cannot contain `~`, so the result never equals another case's folder.
    """
    plain = case_id == case_id.lower() and not case_id.endswith(".")
    if plain and not _WINDOWS_DEVICES.match(case_id):
        return case_id
    return f"{case_id.rstrip('.')}~{hashlib.sha256(case_id.encode()).hexdigest()[:6]}"


def _replace(source: Path, target: Path) -> None:
    """Windows refuses while a virus scanner or an editor has the file open."""
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            source.replace(target)
            return
        except PermissionError:
            if attempt == _REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(0.02 * (attempt + 1))
