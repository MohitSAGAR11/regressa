"""The shared models: what a user writes, and what is stored, survives a round trip."""

import json
from pathlib import Path

import pytest

from regressa.config.loader import load_project
from regressa.config.models import AppConfig, Case, CheckSpec, Config
from regressa.errors import ConfigError, RegressaError
from regressa.records import CheckResult, Run, Trial, TrialKey, VersionInfo
from regressa.store.repository import Label, Store
from regressa.trace.events import (
    ErrorEvent,
    ModelCallEvent,
    StepEvent,
    ToolEvent,
    Usage,
    UsageEvent,
    parse_line,
    read_trace,
    total_usage,
)
from regressa.trace.redact import Redactor


def write(root: Path, config: str, cases: str) -> Path:
    (root / "cases").mkdir()
    (root / "cases" / "a.yaml").write_text(cases, encoding="utf-8")
    path = root / "regressa.yaml"
    path.write_text(config, encoding="utf-8")
    return path


GOOD_CONFIG = "app: {run: python app.py}\nsteps: [retrieve, answer]\n"
GOOD_CASE = (
    "- id: one\n  input: {q: hi}\n  checks:\n    - {at: retrieve, contains: hello}\n    - contains: bye\n"
)


def test_loads_a_project(tmp_path: Path) -> None:
    project = load_project(write(tmp_path, GOOD_CONFIG, GOOD_CASE))
    assert project.config.final_step == "answer"
    assert project.cases[0].checks[0] == CheckSpec(kind="contains", arg="hello", at="retrieve")
    assert project.cases[0].checks[1].at is None


@pytest.mark.parametrize(
    ("config", "cases", "message"),
    [
        ("app: {}\n", GOOD_CASE, "exactly one of: run, url, function"),
        ("app: {run: x, url: y}\n", GOOD_CASE, "exactly one of"),
        ("app: {run: x}\ntrails: 3\n", GOOD_CASE, "trails"),
        (GOOD_CONFIG, GOOD_CASE + GOOD_CASE, "more than once: one"),
        (GOOD_CONFIG, GOOD_CASE.replace("at: retrieve", "at: retreive"), "step `retreive` is not in steps"),
        (GOOD_CONFIG, GOOD_CASE.replace("- contains: bye", "- contians: bye"), "unknown check `contians`"),
        (GOOD_CONFIG, GOOD_CASE.replace("- contains: bye", "- {contains: a, regex: b}"), "exactly one kind"),
        (GOOD_CONFIG, GOOD_CASE.replace("- contains: bye", "- judge: Is it polite?"), "needs `judge:"),
        (GOOD_CONFIG + "score: f1\n", GOOD_CASE, "needs an `items` check"),
        (GOOD_CONFIG, GOOD_CASE + "  workspace: ../..\n", "is not a folder inside"),
        (GOOD_CONFIG, "- id: [\n", "not valid YAML"),
    ],
)
def test_explains_what_is_wrong(tmp_path: Path, config: str, cases: str, message: str) -> None:
    with pytest.raises(ConfigError, match=message.replace("(", r"\(")):
        load_project(write(tmp_path, config, cases))


def test_missing_config_points_to_init(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="regressa init"):
        load_project(tmp_path)


def test_parses_each_trace_line() -> None:
    assert parse_line('{"step": "a", "output": [1]}') == StepEvent(step="a", output=[1])
    assert parse_line('{"tool": "t", "args": {"x": 1}}') == ToolEvent(tool="t", args={"x": 1})
    assert parse_line('{"error": "slow", "retryable": true}') == ErrorEvent(error="slow", retryable=True)
    assert parse_line('{"usage": {"usd": 0.5}}') == UsageEvent(usage=Usage(usd=0.5))


@pytest.mark.parametrize("line", ["nope", "[1]", "{}", '{"step": 3}', '{"model_call": 1}'])
def test_rejects_a_bad_trace_line(line: str) -> None:
    with pytest.raises(ValueError, match="trace line"):
        parse_line(line)


def test_missing_trace_file_is_empty(tmp_path: Path) -> None:
    assert read_trace(tmp_path / "none") == ()


def test_usage_is_not_counted_twice() -> None:
    seen = ModelCallEvent(model="m", status=200, usage=Usage(requests=1, usd=0.1))
    reported = UsageEvent(usage=Usage(requests=2, usd=0.2))
    assert total_usage([seen, seen]).requests == 2
    assert total_usage([seen, seen, reported]).usd == 0.2


def test_redacts_nested_values_longest_first() -> None:
    lines = Redactor(['line one\nline "two"'])
    assert lines.text(json.dumps({"key": 'x line one\nline "two"'})) == '{"key": "x [secret]"}'
    redactor = Redactor.from_env(["KEY", "LONG", "GONE"], {"KEY": "sk-abc", "LONG": "sk-abc-def", "X": "1"})
    assert redactor.json({"sk-abc": ["a sk-abc-def b", 3]}) == {"[secret]": ["a [secret] b", 3]}


def trial(side: str = "candidate", status: str = "ok", check: str = "passed") -> Trial:
    return Trial(
        key=TrialKey(side=side, case_id="one", trial=0),  # type: ignore[arg-type]
        status=status,  # type: ignore[arg-type]
        output={"text": "é"},
        events=(StepEvent(step="retrieve", output="a"), StepEvent(step="retrieve", output="b")),
        checks=(CheckResult(index=0, step="answer", kind="contains", name="c", status=check),),  # type: ignore[arg-type]
        usage=Usage(requests=1),
    )


def test_trial_states() -> None:
    assert trial().passed
    assert not trial(check="failed").passed and trial(check="failed").usable
    assert not trial(status="failed").passed and trial(status="failed").usable
    assert not trial(status="errored").usable and not trial(check="errored").usable


def test_step_output_uses_the_last_report_and_the_final_answer() -> None:
    assert trial().step_output("retrieve", final="answer") == (True, "b")
    assert trial().step_output("answer", final="answer") == (True, {"text": "é"})
    assert trial().step_output("rerank", final="answer") == (False, None)
    assert trial(status="failed").step_output("answer", final="answer") == (False, None)


def make_run(*trials: Trial) -> Run:
    return Run(
        id="r1",
        created_at="2026-01-01T00:00:00+00:00",
        config=Config(app=AppConfig(run="x"), steps=("retrieve", "answer")),
        cases=(Case(id="one", input=1, checks=(CheckSpec(kind="contains", arg="x"),)),),
        versions=(
            VersionInfo(side="base", label="main", commit="abc"),
            VersionInfo(side="candidate", label="working copy", dirty=True, env={"MODEL": "m"}),
        ),
        trials=trials,
    )


def test_store_round_trip(tmp_path: Path) -> None:
    run = make_run(trial("base"), trial("candidate"))
    with Store(tmp_path / "x" / "r.db") as store:
        store.create_run(run)
        assert store.load_run("r1") == run
        assert store.latest_run_id() == "r1"
        store.save_trial("r1", trial("candidate", check="failed"))
        reloaded = store.load_run("r1")
        assert len(reloaded.trials) == 2 and not reloaded.side("candidate")[0].passed
        label = Label(key=trial().key, check_index=0, passed=True)
        store.save_label("r1", label)
        store.save_label("r1", label.model_copy(update={"passed": False}))
        assert [x.passed for x in store.labels(["r1"])["r1"]] == [False]


def test_store_reports_missing_runs(tmp_path: Path) -> None:
    with Store(tmp_path / "r.db") as store:
        with pytest.raises(RegressaError, match="no runs yet"):
            store.latest_run_id()
        with pytest.raises(RegressaError, match="no run named x"):
            store.load_run("x")
