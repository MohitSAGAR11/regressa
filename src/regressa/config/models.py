"""`regressa.yaml` and case files, as the user writes them."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal, Self

from pydantic import Field, JsonValue, field_validator, model_validator

from regressa.model import Frozen

ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$"
OUTPUT_STEP = "output"
"""Name of the only step when the config lists none."""

ScoreName = Literal["pass_rate", "f1", "precision", "recall"]


class AppConfig(Frozen):
    """How to run the app. Exactly one of `run`, `url` or `function`."""

    setup: str | None = None
    """Shell command run once in each checked-out version, such as `npm ci`."""
    run: str | None = None
    """Shell command per trial: case input as JSON on stdin, answer on stdout."""
    start: str | None = None
    """Shell command that starts a server. `{port}` is replaced with a free port."""
    url: str | None = None
    """Where to POST the case input. `{port}` is replaced as in `start`."""
    function: str | None = None
    """`package.module:function`, called with the case input."""
    python: str | None = None
    """Interpreter for `function`; the one running Regressa by default."""
    cwd: str = "."
    """Working folder, relative to the config file, inside each version."""
    env: tuple[str, ...] = ()
    """Variables passed on from the shell. Their values are removed from stored data."""
    set: dict[str, str] = Field(default_factory=dict)
    """Variables with fixed, non-secret values."""

    @model_validator(mode="after")
    def _one_kind(self) -> Self:
        kinds = [name for name in ("run", "url", "function") if getattr(self, name)]
        if len(kinds) != 1:
            raise ValueError("app needs exactly one of: run, url, function")
        if self.start and not self.url:
            raise ValueError("app.start needs app.url")
        if self.function and ":" not in self.function:
            raise ValueError("app.function must look like package.module:function")
        return self


class Limits(Frozen):
    seconds: float = Field(default=120, gt=0)
    """Per trial. A trial that runs out of time counts as failed."""
    parallel: int = Field(default=4, ge=1, le=64)
    max_requests: int = Field(default=1000, ge=1)
    """In one sitting: for the app's calls, and the same again for the judge's own.

    Exact with `record:`. An app that reports its own usage may go over by the runs in progress.
    """
    max_usd: float | None = Field(default=None, gt=0)
    """Needs an API or app that reports what a call cost."""


class RecordConfig(Frozen):
    """Send the app's model calls through a local proxy that records them."""

    upstream: str = "https://openrouter.ai/api/v1"
    key_env: str = "OPENROUTER_API_KEY"
    """Holds the real key. Only the proxy reads it."""
    base_url_env: str = "OPENAI_BASE_URL"
    """Set for the app to the proxy's address."""
    token_env: str = "OPENAI_API_KEY"
    """Set for the app to a throwaway token."""
    mode: Literal["live", "replay", "auto"] = "live"
    """`auto` replays what it has and calls the model for the rest."""


class JudgeConfig(Frozen):
    model: str
    base_url: str = "https://openrouter.ai/api/v1"
    key_env: str = "OPENROUTER_API_KEY"


class DockerConfig(Frozen):
    image: str
    memory_mb: int = Field(default=1024, ge=64)
    cpus: float = Field(default=1, gt=0)
    pids: int = Field(default=256, ge=16)
    network: bool = True
    """Off means no network at all, so the app cannot call a model."""


class Config(Frozen):
    app: AppConfig
    steps: tuple[str, ...] = ()
    """In the order the app runs them. The last one is the final answer."""
    cases: tuple[str, ...] = ("cases/*.yaml",)
    trials: int = Field(default=3, ge=1, le=100)
    score: ScoreName = "pass_rate"
    """The one number that decides. All but `pass_rate` need `items` checks."""
    allowed_drop: float = Field(default=0, ge=0, le=100)
    """In points: 5 allows a fall from 90 to 85."""
    limits: Limits = Limits()
    record: RecordConfig | None = None
    judge: JudgeConfig | None = None
    docker: DockerConfig | None = None

    @field_validator("cases", mode="before")
    @classmethod
    def _one_or_many(cls, value: Any) -> Any:
        return (value,) if isinstance(value, str) else value

    @field_validator("steps")
    @classmethod
    def _unique(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(set(value)) != len(value):
            raise ValueError("steps must be unique")
        return value

    @model_validator(mode="after")
    def _docker_runs_commands(self) -> Self:
        if self.docker and not self.app.run:
            raise ValueError("docker only works with app.run")
        return self

    @property
    def step_names(self) -> tuple[str, ...]:
        return self.steps or (OUTPUT_STEP,)

    @property
    def final_step(self) -> str:
        return self.step_names[-1]


class CheckSpec(Frozen):
    """One check, written as `{at: retrieve, contains: "30 days"}`."""

    kind: str
    arg: JsonValue
    at: str | None = None
    """Step whose output is checked; the final answer by default."""
    path: str | None = None
    """Dotted path into the output, such as `items.0.name`."""
    name: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _from_yaml(cls, value: Any) -> Any:
        if not isinstance(value, dict) or "kind" in value:
            return value
        common = {key: value[key] for key in ("at", "path", "name") if key in value}
        kinds = [key for key in value if key not in common]
        if len(kinds) != 1:
            found = ", ".join(map(str, kinds)) or "none"
            raise ValueError(f"a check needs exactly one kind, such as `contains`; found: {found}")
        return {**common, "kind": kinds[0], "arg": value[kinds[0]]}


class Case(Frozen):
    id: str = Field(pattern=ID_PATTERN)
    input: JsonValue
    checks: tuple[CheckSpec, ...] = Field(min_length=1)
    must_pass: bool = False
    tags: tuple[str, ...] = ()
    workspace: str | None = None
    """Folder copied fresh for every trial. The app finds it in `$REGRESSA_WORKSPACE`."""
    source: str | None = None
    """Where the case comes from, for attribution. Not used by the tool."""


class Project(Frozen):
    """Everything loaded from disk. Paths are absolute."""

    root: Path
    """Folder of the config file."""
    config: Config
    cases: tuple[Case, ...]

    @property
    def data_dir(self) -> Path:
        return self.root / ".regressa"
