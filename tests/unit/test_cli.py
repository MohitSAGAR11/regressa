"""Exit codes and messages of the command itself."""

import sys
from pathlib import Path

import pytest

from regressa import __version__, cli, demo


def call(monkeypatch: pytest.MonkeyPatch, *args: str) -> int:
    monkeypatch.setattr(sys, "argv", ["regressa", *args])
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    return int(stopped.value.code or 0)


def test_version(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    assert call(monkeypatch, "--version") == 0
    assert capsys.readouterr().out.strip() == __version__


def test_init_then_validate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert call(monkeypatch, "init", str(tmp_path), "--run", "python app.py") == 0
    assert call(monkeypatch, "validate", "--config", str(tmp_path)) == 0
    assert "3 cases with 3 checks" in capsys.readouterr().out


def test_clean_removes_checkouts_and_keeps_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    demo.create(demo.find("agent"), tmp_path)
    monkeypatch.chdir(tmp_path)
    assert call(monkeypatch, "compare", "before", "after", "--trials", "1", "--case", "status-a1") in (0, 1)
    assert call(monkeypatch, "clean") == 0
    assert "removed 2 checked-out versions" in capsys.readouterr().out
    assert call(monkeypatch, "report", "--no-open") == 0


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["run"], "regressa init"),
        (["demo", "nope"], "no demo named nope"),
        (["compare", "main", "--base-env", "MODEL"], "--base-env must look like NAME=value"),
        (["run", "--no-such-option"], "No such option"),
        (["init", "--url", "http://localhost:{port}/ask"], "needs --start"),
        (["init", "--run", "x", "--start", "y"], "--start is the command that starts the server"),
    ],
)
def test_mistakes_give_one_line_and_exit_code_3(
    args: list[str],
    message: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    assert call(monkeypatch, *args) == 3
    err = capsys.readouterr().err
    assert message in err and "Traceback" not in err


def test_a_crash_of_regressa_is_no_verdict(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def broken(_: object) -> None:
        raise ZeroDivisionError

    monkeypatch.setattr(cli, "load_project", broken)
    assert call(monkeypatch, "validate") == 3
    assert "ZeroDivisionError" in capsys.readouterr().err


def test_ctrl_c_says_how_to_continue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def interrupted(*_: object, **__: object) -> None:
        raise KeyboardInterrupt

    call(monkeypatch, "init", str(tmp_path), "--run", "x")
    monkeypatch.setattr(cli.session, "execute", interrupted)
    assert call(monkeypatch, "run", "--config", str(tmp_path)) == 130
    assert "--resume" in capsys.readouterr().err


def test_init_for_a_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    server = ("--url", "http://localhost:{port}/ask", "--start", "node server.js {port}")
    assert call(monkeypatch, "init", str(tmp_path), *server) == 0
    assert call(monkeypatch, "validate", "--config", str(tmp_path)) == 0


def test_the_package_knows_no_particular_app() -> None:
    package = Path(cli.__file__).parent
    texts = {p: p.read_text("utf-8").casefold() for p in package.rglob("*") if p.suffix in (".py", ".sql")}
    assert not [path.name for path, text in texts.items() if "prism" in text]
