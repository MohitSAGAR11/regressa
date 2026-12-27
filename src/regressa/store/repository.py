"""Runs on disk, in one SQLite file. Use from one thread."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from pydantic import TypeAdapter

from regressa.config.models import Case, Config
from regressa.errors import RegressaError
from regressa.model import Frozen
from regressa.records import CheckResult, Run, Trial, TrialKey, VersionInfo
from regressa.trace.events import EVENTS

_CASES: TypeAdapter[tuple[Case, ...]] = TypeAdapter(tuple[Case, ...])


class Label(Frozen):
    key: TrialKey
    check_index: int
    passed: bool


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


class Store:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys = ON")
        # Otherwise every trial waits for the disk several times, up to half a second in all.
        # A power cut can lose the last few trials, which `--resume` then runs again.
        self._db.execute("PRAGMA journal_mode = WAL")
        self._db.execute("PRAGMA synchronous = NORMAL")
        schema = files("regressa.store").joinpath("schema.sql").read_text("utf-8")
        self._db.executescript(f"BEGIN; {schema} COMMIT;")

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self._db.close()

    def create_run(self, run: Run) -> None:
        """With its trials, if it has any already. All of it is saved, or nothing."""
        with self._db:
            self._db.execute(
                "INSERT INTO runs VALUES (?, ?, ?, ?)",
                (run.id, run.created_at, run.config.model_dump_json(), _CASES.dump_json(run.cases).decode()),
            )
            self._db.executemany(
                "INSERT INTO versions VALUES (?, ?, ?, ?, ?, ?)",
                [(run.id, v.side, v.label, v.commit, v.dirty, _dump(v.env)) for v in run.versions],
            )
            for trial in run.trials:
                self._write(run.id, trial)

    def save_trial(self, run_id: str, trial: Trial) -> None:
        """Replaces an earlier attempt at the same trial, as when resuming."""
        with self._db:
            self._write(run_id, trial)

    def _write(self, run_id: str, trial: Trial) -> None:
        key = trial.key
        self._db.execute(
            "DELETE FROM trials WHERE run_id = ? AND side = ? AND case_id = ? AND trial = ?",
            (run_id, key.side, key.case_id, key.trial),
        )
        row_id = self._db.execute(
            "INSERT INTO trials (run_id, side, case_id, trial, status, output, error, duration_ms, usage)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                run_id, key.side, key.case_id, key.trial, trial.status, _dump(trial.output),
                trial.error, trial.duration_ms, trial.usage.model_dump_json(),
            ),
        ).lastrowid  # fmt: skip
        self._db.executemany(
            "INSERT INTO events VALUES (?, ?, ?, ?)",
            [(row_id, seq, e.kind, e.model_dump_json()) for seq, e in enumerate(trial.events)],
        )
        self._db.executemany(
            "INSERT INTO check_results VALUES (?, ?, ?, ?, ?)",
            [(row_id, c.index, c.step, c.status, c.model_dump_json()) for c in trial.checks],
        )

    def load_run(self, run_id: str) -> Run:
        row = self._db.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            raise RegressaError(f"no run named {run_id}")
        versions = self._db.execute(
            "SELECT * FROM versions WHERE run_id = ? ORDER BY side", (run_id,)
        ).fetchall()
        trials = self._db.execute(
            "SELECT * FROM trials WHERE run_id = ? ORDER BY case_id, trial, side", (run_id,)
        ).fetchall()
        return Run(
            id=row["id"],
            created_at=row["created_at"],
            config=Config.model_validate_json(row["config"]),
            cases=_CASES.validate_json(row["cases"]),
            versions=tuple(self._version(v) for v in versions),
            trials=tuple(self._trial(t) for t in trials),
        )

    def latest_run_id(self) -> str:
        row = self._db.execute("SELECT id FROM runs ORDER BY created_at DESC, rowid DESC LIMIT 1").fetchone()
        if row is None:
            raise RegressaError("no runs yet; start with `regressa run`")
        return str(row["id"])

    def run_ids(self) -> tuple[str, ...]:
        rows = self._db.execute("SELECT id FROM runs ORDER BY created_at DESC, rowid DESC")
        return tuple(str(row["id"]) for row in rows)

    def save_label(self, run_id: str, label: Label) -> None:
        key = label.key
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO labels VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id, key.side, key.case_id, key.trial, label.check_index, label.passed,
                    datetime.now(UTC).isoformat(timespec="seconds"),
                ),
            )  # fmt: skip

    def labels(self, run_ids: Iterable[str]) -> dict[str, tuple[Label, ...]]:
        return {run_id: self._labels(run_id) for run_id in run_ids}

    def _labels(self, run_id: str) -> tuple[Label, ...]:
        rows = self._db.execute("SELECT * FROM labels WHERE run_id = ? ORDER BY created_at", (run_id,))
        return tuple(Label(key=_key(row), check_index=row["idx"], passed=bool(row["passed"])) for row in rows)

    def _version(self, row: sqlite3.Row) -> VersionInfo:
        return VersionInfo(
            side=row["side"],
            label=row["label"],
            commit=row["commit"],
            dirty=bool(row["dirty"]),
            env=json.loads(row["env"]),
        )

    def _trial(self, row: sqlite3.Row) -> Trial:
        events = self._db.execute("SELECT body FROM events WHERE trial_id = ? ORDER BY seq", (row["id"],))
        checks = self._db.execute(
            "SELECT body FROM check_results WHERE trial_id = ? ORDER BY idx", (row["id"],)
        )
        return Trial(
            key=_key(row),
            status=row["status"],
            output=json.loads(row["output"]),
            events=EVENTS.validate_python([json.loads(e["body"]) for e in events]),
            checks=tuple(CheckResult.model_validate_json(c["body"]) for c in checks),
            error=row["error"],
            duration_ms=row["duration_ms"],
            usage=json.loads(row["usage"]),
        )


def _key(row: sqlite3.Row) -> TrialKey:
    return TrialKey(side=row["side"], case_id=row["case_id"], trial=row["trial"])
