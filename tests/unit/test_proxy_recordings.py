"""Recording files: same bytes back, stable names, safe on every system."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from regressa.errors import RegressaError
from regressa.proxy.calls import STREAM_TYPE, ApiRequest, Reply
from regressa.proxy.recordings import RecordingFolder, Slot
from regressa.records import TrialKey

REQUEST = ApiRequest(method="POST", path="/v1/chat/completions", body={"model": "m", "user": "u1"})


def slot(case_id: str = "one", *, trial: int = 0, repeat: int = 0) -> Slot:
    key = TrialKey(side="base", case_id=case_id, trial=trial)
    return Slot(side="base", trial=key, fingerprint=REQUEST.fingerprint(), repeat=repeat)


@pytest.mark.parametrize(
    ("content_type", "content"),
    [
        ("application/json", b'{"a":[1,0.5,"\xc3\xa9"],"b":null}'),
        ("application/json", b'{\n  "a": 1\n}\n'),
        ("application/json", b'\n   \n{"a": 1.10}'),
        ("application/json", b'{"a":"\\ud83d"}'),
        ("application/json", b"null"),
        ("application/json", b""),
        ("text/html", b"<b>bad gateway</b>\r\n"),
        (STREAM_TYPE, b': ping\n\ndata: {"a": "\xe2\x80\xa8"}\r\n\r\ndata: [DONE]\n\n'),
    ],
)
def test_gives_back_the_same_bytes(tmp_path: Path, content_type: str, content: bytes) -> None:
    folder = RecordingFolder(tmp_path)
    reply = Reply(status=200, content_type=content_type, content=content, partial=content == b"")
    folder.save(slot(), REQUEST, reply)
    loaded = folder.load(slot(), REQUEST)
    assert loaded is not None and loaded.reply() == reply and loaded.request == REQUEST


def test_file_is_readable_and_stable(tmp_path: Path) -> None:
    folder = RecordingFolder(tmp_path)
    content = '{"text":"é"}'.encode()
    for _ in range(2):
        folder.save(slot(trial=2, repeat=1), REQUEST, Reply(status=200, content=content))
    (path,) = (p for p in tmp_path.rglob("*") if p.is_file())
    name = f"chat-completions-{REQUEST.fingerprint()[:16]}-1.json"
    assert path.relative_to(tmp_path).as_posix() == f"base/one/trial-2/{name}"
    text = path.read_text(encoding="utf-8")
    assert '"text": "é"' in text and "\r" not in text and text.endswith("}\n")
    assert json.loads(text) == {
        "request": {"method": "POST", "path": "/v1/chat/completions", "body": {"model": "m", "user": "u1"}},
        "status": 200,
        "content_type": "application/json",
        "answer": {"text": "é"},
    }


def test_calls_before_the_first_trial_have_their_own_folder(tmp_path: Path) -> None:
    folder = RecordingFolder(tmp_path)
    startup = Slot(side="base", trial=None, fingerprint="f" * 64, repeat=0)
    folder.save(startup, REQUEST, Reply(status=200))
    assert (tmp_path / "base" / "~startup").is_dir()
    assert folder.load(startup, REQUEST) is not None and folder.load(slot(), REQUEST) is None


def test_case_ids_never_share_a_folder(tmp_path: Path) -> None:
    folder = RecordingFolder(tmp_path)
    ids = ["refund", "Refund", "REFUND", "con", "nul.txt", "a.", "a"]
    for number, case_id in enumerate(ids):
        folder.save(slot(case_id), REQUEST, Reply(status=200 + number))
    loaded = [folder.load(slot(case_id), REQUEST) for case_id in ids]
    assert [recording.status for recording in loaded if recording] == [200 + n for n in range(len(ids))]


@pytest.mark.parametrize("text", ["<<<<<<< HEAD", "{}", '{"status": 200, "surprise": 1}'])
def test_a_damaged_file_is_named(tmp_path: Path, text: str) -> None:
    folder = RecordingFolder(tmp_path)
    folder.save(slot(), REQUEST, Reply(status=200))
    (path,) = tmp_path.rglob("*.json")
    path.write_text(text, encoding="utf-8")
    with pytest.raises(RegressaError, match=path.name):
        folder.load(slot(), REQUEST)


def test_parallel_writes_leave_one_whole_file(tmp_path: Path) -> None:
    folder = RecordingFolder(tmp_path)
    replies = [
        Reply(status=200, content=json.dumps({"n": n, "pad": "x" * 5_000}).encode()) for n in range(20)
    ]
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda reply: folder.save(slot(), REQUEST, reply), replies))
    loaded = folder.load(slot(), REQUEST)
    assert loaded is not None and loaded.reply() in replies
    assert [path.suffix for path in tmp_path.rglob("*") if path.is_file()] == [".json"]


def test_a_failed_write_leaves_nothing_behind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def busy(self: Path, target: Path) -> None:
        raise PermissionError

    monkeypatch.setattr(Path, "replace", busy)
    with pytest.raises(PermissionError):
        RecordingFolder(tmp_path).save(slot(), REQUEST, Reply(status=200))
    assert not [path for path in tmp_path.rglob("*") if path.is_file()]


def test_fingerprint_ignores_spacing_order_and_labels() -> None:
    def fingerprint(**body: str) -> str:
        return ApiRequest(method="POST", path="/v1/responses", body=dict(body)).fingerprint()

    assert fingerprint(model="m", input="a", user="x") == fingerprint(input="a", model="m", user="y")
    assert fingerprint(model="m", input="a") != fingerprint(model="m", input="b")
    assert fingerprint(model="m") != REQUEST.model_copy(update={"body": {"model": "m"}}).fingerprint()
