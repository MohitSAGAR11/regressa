"""What is on disk after a crash, and how long saving takes."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from regressa.config.models import AppConfig, Case, CheckSpec, Config
from regressa.errors import RegressaError
from regressa.records import Run, Trial, TrialKey, VersionInfo
from regressa.store.repository import Store

CASE = Case(id="one", input=1, checks=(CheckSpec(kind="contains", arg="x"),))
HALF_A_CHARACTER = "\ud800"
"""Python strings may hold it, but a database cannot."""


def scored(*outputs: str) -> Run:
    return Run(
        id="r1",
        created_at="2026-12-27T00:00:00+00:00",
        config=Config(app=AppConfig(run="x"), trials=len(outputs)),
        cases=(CASE,),
        versions=(VersionInfo(side="candidate", label="working copy"),),
        trials=tuple(
            Trial(
                key=TrialKey(side="candidate", case_id="one", trial=n),
                status="ok",
                output=text,
                duration_ms=1,
            )
            for n, text in enumerate(outputs)
        ),
    )


def test_a_run_is_saved_whole_or_not_at_all(tmp_path: Path) -> None:
    with Store(tmp_path / "runs.db") as store:
        with pytest.raises(UnicodeEncodeError):
            store.create_run(scored("fine", HALF_A_CHARACTER))
        with pytest.raises(RegressaError, match="no run named r1"):
            store.load_run("r1")
        store.create_run(scored("fine", "fine too"))
        assert [trial.output for trial in store.load_run("r1").trials] == ["fine", "fine too"]


def test_saving_does_not_wait_for_the_disk(tmp_path: Path) -> None:
    Store(tmp_path / "runs.db").__exit__(None, None, None)
    with closing(sqlite3.connect(tmp_path / "runs.db")) as db:
        assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
