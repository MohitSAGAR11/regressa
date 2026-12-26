"""One trial with a stand-in app: status, events, secrets and temporary folders."""

import json
from collections.abc import Callable
from pathlib import Path
from types import TracebackType
from typing import Any, Self

import pytest

from regressa.apps.base import AppReply, AppRequest
from regressa.config.models import AppConfig, Case, CheckSpec, Config, JudgeConfig, Project, RecordConfig
from regressa.errors import ConfigError, LimitReached
from regressa.proxy.base import Traffic
from regressa.records import Side, Trial, TrialKey
from regressa.runner import trial as trial_module
from regressa.runner.trial import TrialRunner
from regressa.trace.events import ModelCallEvent, StepEvent, ToolEvent, Usage

KEY = TrialKey(side="candidate", case_id="one", trial=0)
CASE = Case(id="one", input={"q": 1}, checks=(CheckSpec(kind="contains", arg="yes"),))
CALL = ModelCallEvent(model="m", status=200, usage=Usage(requests=1, input_tokens=5))
Script = Callable[[AppRequest], AppReply]


class FakeApp:
    def __init__(self, script: Script) -> None:
        self._script = script
        self.seen: list[AppRequest] = []

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None: ...

    def call(self, request: AppRequest) -> AppReply:
        self.seen.append(request)
        return self._script(request)


class FakeRecorder:
    def __init__(self, traffic: Traffic, limit: str | None = None) -> None:
        self.traffic = traffic
        self.limit = limit
        self.log: list[str] = []

    def trial_env(self, key: TrialKey) -> dict[str, str]:
        return {"OPENAI_API_KEY": f"token-{key.trial}"}

    def server_env(self, side: Side) -> dict[str, str]:
        return {}

    def begin(self, key: TrialKey) -> None:
        self.log.append("begin")

    def finish(self, key: TrialKey) -> Traffic:
        self.log.append("finish")
        return self.traffic

    def check_limits(self) -> None:
        if self.limit:
            raise LimitReached(self.limit)


def answers(output: Any = "yes", *lines: Any, **reply: Any) -> Script:
    """An app that reports `lines` and then answers."""

    def script(request: AppRequest) -> AppReply:
        text = "".join(line if isinstance(line, str) else json.dumps(line) + "\n" for line in lines)
        request.trace_path.write_text(text, encoding="utf-8")
        return AppReply(**{"status": "ok", "output": output, "duration_ms": 7, **reply})

    return script


def run(
    script: Script,
    *,
    case: Case = CASE,
    root: Path = Path(),
    recorder: FakeRecorder | None = None,
    app: AppConfig | None = None,
    **config: Any,
) -> Trial:
    full = Config(app=app or AppConfig(run="x"), steps=("find", "answer"), **config)
    project = Project(root=root, config=full, cases=(case,))
    return TrialRunner(project, {"candidate": FakeApp(script)}, None, recorder).run(KEY)


def test_a_good_trial() -> None:
    usage = {"usage": {"input_tokens": 3}}
    trial = run(answers("Yes!", {"step": "find", "output": [1]}, usage))
    assert trial.passed and trial.output == "Yes!" and trial.duration_ms == 7
    assert trial.events[0] == StepEvent(step="find", output=[1])
    assert trial.usage.input_tokens == 3


@pytest.mark.parametrize(
    ("script", "status", "error"),
    [
        (answers("yes", "not json\n"), "failed", "trace line is not JSON"),
        (answers("yes", "[" * 100_000), "failed", "nested too deeply"),
        (answers(None, "half a li", status="failed", error="exit code 1"), "failed", "exit code 1"),
        (answers("sorry", {"error": "overloaded", "retryable": True}), "errored", "overloaded"),
        (answers("yes", {"error": "one page was skipped"}), "ok", None),
        (answers(None, status="errored", error="HTTP 429"), "errored", "HTTP 429"),
    ],
)
def test_status(script: Script, status: str, error: str | None) -> None:
    trial = run(script)
    assert trial.status == status
    assert (error or "") in (trial.error or "")
    assert (trial.checks == ()) == (status == "errored")


def test_only_a_newline_ends_a_trace_line() -> None:
    """JavaScript writes these characters into JSON as they are."""
    text = "one\u2028two\u2029three\x85four"
    line = json.dumps({"step": "find", "output": text}, ensure_ascii=False)
    trial = run(answers("yes", line + "\r\n", "\r\n", line + "\n", line))
    assert trial.status == "ok", trial.error
    assert trial.events == (StepEvent(step="find", output=text),) * 3


def test_a_huge_trace_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(trial_module, "MAX_TRACE_BYTES", 10)
    trial = run(answers("yes", {"step": "find", "output": "long enough"}))
    assert trial.status == "failed" and "the trace is over" in (trial.error or "")


def test_recorded_calls_join_the_events() -> None:
    seen = ToolEvent(tool="search", args={"q": 1})
    recorder = FakeRecorder(Traffic(calls=(CALL,), tools=(seen,)))
    trial = run(answers("yes", {"step": "find"}), recorder=recorder)
    assert trial.events == (StepEvent(step="find"), CALL, seen)
    assert trial.usage.requests == 1 and recorder.log == ["begin", "finish"]
    trial = run(answers("yes", {"tool": "own"}), recorder=recorder)
    assert trial.events == (ToolEvent(tool="own"), CALL)


def test_an_outage_seen_by_the_recorder_excuses_the_app() -> None:
    recorder = FakeRecorder(Traffic(outage="HTTP 503 from the model API"))
    trial = run(answers(None, status="failed", error="exit code 1"), recorder=recorder)
    assert (trial.status, trial.error, trial.checks) == ("errored", "HTTP 503 from the model API", ())


def test_the_recorder_is_told_even_when_the_app_cannot_run() -> None:
    def breaks(request: AppRequest) -> AppReply:
        raise OSError("gone")

    recorder = FakeRecorder(Traffic())
    with pytest.raises(OSError, match="gone"):
        run(breaks, recorder=recorder)
    assert recorder.log == ["begin", "finish"]


def test_limits_are_checked_before_the_app_runs() -> None:
    recorder = FakeRecorder(Traffic(), limit="used up")
    with pytest.raises(LimitReached):
        run(answers(), recorder=recorder)
    assert recorder.log == []


def test_only_apps_started_per_trial_get_the_trials_token() -> None:
    seen: list[dict[str, str]] = []

    def script(request: AppRequest) -> AppReply:
        seen.append(request.env)
        return AppReply(status="ok", output="yes")

    run(script, recorder=FakeRecorder(Traffic()))
    run(script, recorder=FakeRecorder(Traffic()), app=AppConfig(url="http://x"))
    run(script)
    assert seen == [{"OPENAI_API_KEY": "token-0"}, {}, {}]


def test_secrets_are_removed_everywhere(monkeypatch: pytest.MonkeyPatch) -> None:
    secrets = {"LISTED": "listed-secret", "MODEL_KEY": "model-secret", "JUDGE_KEY": "judge-secret"}
    for name, value in secrets.items():
        monkeypatch.setenv(name, value)
    everything = " ".join(secrets.values())
    recorder = FakeRecorder(Traffic(calls=(CALL.model_copy(update={"request": {"key": everything}}),)))
    trial = run(
        answers(
            {"text": everything},
            {"step": "find", "output": [everything]},
            {"tool": "t", "args": {everything: everything}, "result": everything},
            {"error": everything},
            status="failed",
            error=f"crashed with {everything}",
        ),
        recorder=recorder,
        app=AppConfig(run="x", env=("LISTED",)),
        record=RecordConfig(key_env="MODEL_KEY"),
        judge=JudgeConfig(model="m", key_env="JUDGE_KEY"),
        case=CASE.model_copy(update={"checks": (CheckSpec(kind="contains", arg=everything),)}),
    )
    stored = trial.model_dump_json()
    assert not any(value in stored for value in secrets.values())
    assert stored.count("[secret]") > 10


@pytest.mark.parametrize("line", ["{}", '["{}"]', '{{"other": "{}"}}'])
def test_a_bad_trace_line_does_not_show_half_a_secret(monkeypatch: pytest.MonkeyPatch, line: str) -> None:
    secret = "sk-0123456789abcdefghijklmnopqrstuvwxyz"
    monkeypatch.setenv("LISTED", secret)
    app = AppConfig(run="x", env=("LISTED",))
    trial = run(answers("yes", line.format("." * 50 + secret) + "\n"), app=app)
    assert trial.status == "failed" and "trace line" in (trial.error or "")
    assert "sk-0123" not in (trial.error or "") and "....." in (trial.error or "")


def test_an_ordinary_listed_value_does_not_hide_a_step(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("START_AT", "answer")
    app = AppConfig(run="x", env=("START_AT",))
    trial = run(answers("x", {"step": "answer", "output": "yes"}, {"step": "answers"}), app=app)
    assert trial.passed
    assert [e.step for e in trial.events if isinstance(e, StepEvent)] == ["answer", "[secret]s"]


def test_half_an_emoji_can_be_stored() -> None:
    trial = run(answers("yes \ud83d", {"step": "find", "output": "\ud83d"}))
    assert trial.passed and trial.output == "yes ?"
    trial.model_dump_json().encode()


def test_each_trial_gets_its_own_workspace(tmp_path: Path) -> None:
    (tmp_path / "files" / "deep").mkdir(parents=True)
    (tmp_path / "files" / "deep" / "a.txt").write_text("original")
    case = CASE.model_copy(update={"workspace": "files"})
    folders: list[Path] = []

    def script(request: AppRequest) -> AppReply:
        assert request.workspace
        file = request.workspace / "deep" / "a.txt"
        folders.append(request.workspace)
        text = file.read_text()
        file.write_text("changed")
        return AppReply(status="ok", output=f"yes {text}")

    assert [run(script, case=case, root=tmp_path).output for _ in range(2)] == ["yes original"] * 2
    assert (tmp_path / "files" / "deep" / "a.txt").read_text() == "original"
    assert folders[0] != folders[1] and not any(f.parent.exists() for f in folders)
    with pytest.raises(ConfigError, match="could not copy workspace gone"):
        run(script, case=CASE.model_copy(update={"workspace": "gone"}), root=tmp_path)
