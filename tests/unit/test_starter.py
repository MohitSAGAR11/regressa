"""`regressa init` writes files that load as they are."""

from pathlib import Path

import pytest

from regressa.config.loader import load_project
from regressa.errors import RegressaError
from regressa.starter import Choice, choose, write


@pytest.mark.parametrize(
    "choice",
    [
        Choice(kind="run", value='node "src/my app.js" --flag=\'x\' # not a comment: "{}"'),
        Choice(kind="url", value="http://localhost:{port}/ask", start="npm start -- --port {port}"),
        Choice(kind="function", value="myapp.main:ask"),
    ],
)
def test_written_config_loads(tmp_path: Path, choice: Choice) -> None:
    write(tmp_path, choice)
    project = load_project(tmp_path)
    assert getattr(project.config.app, choice.kind) == choice.value
    assert project.config.app.start == choice.start
    assert [case.id for case in project.cases] == ["greeting", "known-fact", "number"]


def test_never_overwrites(tmp_path: Path) -> None:
    write(tmp_path, Choice(kind="run", value="x"))
    before = (tmp_path / "regressa.yaml").read_text("utf-8")
    with pytest.raises(RegressaError, match="already exists"):
        write(tmp_path, Choice(kind="run", value="y"))
    assert (tmp_path / "regressa.yaml").read_text("utf-8") == before


def test_choose_needs_exactly_one_answer() -> None:
    assert choose(run="x", url=None, function=None, ask=False) == Choice(kind="run", value="x")
    with pytest.raises(RegressaError, match="only one"):
        choose(run="x", url="y", function=None, ask=False)
    with pytest.raises(RegressaError, match="--run, --url or --function"):
        choose(run=None, url=None, function=None, ask=False)
