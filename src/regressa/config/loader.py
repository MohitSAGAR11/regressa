"""Reads and checks `regressa.yaml` and the case files."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from regressa.checks import parse_arg
from regressa.config.models import Case, CheckSpec, Config, Project
from regressa.errors import ConfigError

CONFIG_NAME = "regressa.yaml"


def load_project(config_path: Path) -> Project:
    path = config_path.resolve()
    if path.is_dir():
        path = path / CONFIG_NAME
    if not path.is_file():
        raise ConfigError(f"{path} not found; create one with `regressa init`")
    config = _parse_config(path)
    root = path.parent
    cases = tuple(case for file in _case_files(root, config) for case in _load_cases(file, root, config))
    repeated = [case_id for case_id, count in Counter(c.id for c in cases).items() if count > 1]
    if repeated:
        raise ConfigError(f"case ids used more than once: {', '.join(repeated)}")
    if not cases:
        raise ConfigError(f"no cases found in {', '.join(config.cases)}")
    _need_items_checks(config, cases)
    return Project(root=root, config=config, cases=cases)


def _parse_config(path: Path) -> Config:
    raw = _read_yaml(path)
    if not isinstance(raw, dict):
        raise ConfigError(f"{path.name} must hold settings, such as `app:`")
    try:
        return Config.model_validate(raw)
    except ValidationError as err:
        raise ConfigError(f"{path.name}: {_first(err)}") from err


def _case_files(root: Path, config: Config) -> tuple[Path, ...]:
    found: dict[Path, None] = {}
    for pattern in config.cases:
        matches = sorted(p for p in root.glob(pattern) if p.is_file())
        if not matches:
            raise ConfigError(f"no case file matches {pattern}")
        found.update(dict.fromkeys(matches))
    return tuple(found)


def _load_cases(path: Path, root: Path, config: Config) -> tuple[Case, ...]:
    raw = _read_yaml(path)
    items = raw if isinstance(raw, list) else [raw]
    name = path.relative_to(root).as_posix()
    return tuple(
        _parse_case(item, f"{name}, case {n}", path, root, config) for n, item in enumerate(items, 1)
    )


def _parse_case(raw: Any, where: str, path: Path, root: Path, config: Config) -> Case:
    if isinstance(raw, dict) and raw.get("id"):
        where = f"{where} ({raw['id']})"
    try:
        case = Case.model_validate(raw)
    except ValidationError as err:
        raise ConfigError(f"{where}: {_first(err)}") from err
    for number, spec in enumerate(case.checks, 1):
        _validate_check(spec, f"{where}, check {number}", config)
    if case.workspace is None:
        return case
    folder = (path.parent / case.workspace).resolve()
    if not folder.is_dir() or not folder.is_relative_to(root):
        raise ConfigError(f"{where}: workspace {case.workspace} is not a folder inside {root}")
    return case.model_copy(update={"workspace": folder.relative_to(root).as_posix()})


def _validate_check(spec: CheckSpec, where: str, config: Config) -> None:
    if spec.at is not None and spec.at not in config.step_names:
        raise ConfigError(f"{where}: step `{spec.at}` is not in steps: {', '.join(config.step_names)}")
    if spec.kind == "judge" and config.judge is None:
        raise ConfigError(f"{where}: a judge check needs `judge: {{model: ...}}` in {CONFIG_NAME}")
    try:
        parse_arg(spec)
    except ValueError as err:
        raise ConfigError(f"{where}: {err}") from err


def _need_items_checks(config: Config, cases: tuple[Case, ...]) -> None:
    if config.score == "pass_rate":
        return
    final = config.final_step
    if not any(c.kind == "items" and (c.at or final) == final for case in cases for c in case.checks):
        raise ConfigError(f"score: {config.score} needs an `items` check on the final step, `{final}`")


def _read_yaml(path: Path) -> Any:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError) as err:
        raise ConfigError(f"{path.name} is not valid YAML: {err}") from err


def _first(err: ValidationError) -> str:
    first = err.errors()[0]
    where = ".".join(str(part) for part in first["loc"])
    message = first["msg"].removeprefix("Value error, ")
    return f"{where}: {message}" if where else message
