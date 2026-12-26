"""python: a user's function decides."""

import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from checks_support import load_error, run_check

GRADERS = """
from __future__ import annotations
import dataclasses
import wordlist_{unique}

@dataclasses.dataclass
class Rule:
    word: str

def boolean(output, case_input): return output == case_input
def reason(output, case_input): return "" if output == "ok" else f"got {output}"
def pair(output, case_input): return output == "ok", "looked at it"
def polite(output, case_input): return Rule(wordlist_{unique}.WORD).word in output
def nothing(output, case_input): pass
def broken(output, case_input): raise KeyError("no such field")
def quits(output, case_input): raise SystemExit(2)
def changes(output, case_input):
    output.append(1)
    return True
constant = 3
"""


@pytest.fixture
def project(tmp_path: Path, request: pytest.FixtureRequest) -> tuple[Path, str]:
    """A project whose module names no other test uses, because imports are kept for the whole process."""
    unique = f"m{abs(hash(request.node.nodeid))}"
    package = tmp_path / f"pkg_{unique}"
    package.mkdir()
    (package / "graders.py").write_text(GRADERS.replace("{unique}", unique), encoding="utf-8")
    (tmp_path / f"wordlist_{unique}.py").write_text("WORD = 'please'\n", encoding="utf-8")
    return tmp_path, package.name


@pytest.mark.parametrize("style", ["{0}.graders:{1}", "{0}/graders.py:{1}"])
@pytest.mark.parametrize(
    ("function", "output", "status", "detail"),
    [
        ("boolean", "in", "passed", ""),
        ("boolean", "x", "failed", "returned False"),
        ("reason", "ok", "passed", ""),
        ("reason", "x", "failed", "got x"),
        ("pair", "ok", "passed", "looked at it"),
        ("pair", "x", "failed", "looked at it"),
        ("polite", "yes please", "passed", ""),
        ("nothing", "x", "errored", "returned None; return True or False, a reason, or both"),
        ("broken", "x", "errored", "KeyError: 'no such field'"),
        ("quits", "x", "errored", "SystemExit: 2"),
        ("constant", "x", "errored", "has no function `constant`"),
        ("gone", "x", "errored", "has no function `gone`"),
    ],
)
def test_runs_the_function(
    project: tuple[Path, str], *, style: str, function: str, output: str, status: str, detail: str
) -> None:
    root, package = project
    before = list(sys.path)
    outcome = run_check("python", style.format(package, function), output, root=root, case_input="in")
    assert outcome.status == status and detail in outcome.detail
    assert sys.path == before


def test_the_function_cannot_change_the_output(project: tuple[Path, str]) -> None:
    root, package = project
    output: list[Any] = []
    assert run_check("python", f"{package}.graders:changes", output, root=root).status == "passed"
    assert output == []


@pytest.mark.parametrize(
    ("body", "detail"),
    [("def f(:", "SyntaxError"), ("import nope_zz", "nope_zz"), ("raise SystemExit(1)", "SystemExit: 1")],
)
def test_a_file_that_cannot_be_imported_is_an_error(tmp_path: Path, body: str, detail: str) -> None:
    (tmp_path / "bad.py").write_text(body, encoding="utf-8")
    before = list(sys.path)
    for _ in range(2):
        outcome = run_check("python", "bad.py:f", root=tmp_path)
        assert outcome.status == "errored" and detail in outcome.detail
    assert sys.path == before and not any("bad" in name and "regressa" in name for name in sys.modules)


@pytest.mark.parametrize("target", ["missing.py:f", "missing_module_zz:f"])
def test_a_missing_file_or_module_is_an_error(tmp_path: Path, target: str) -> None:
    outcome = run_check("python", target, root=tmp_path)
    assert outcome.status == "errored" and "missing" in outcome.detail


def test_a_module_that_changes_the_search_path_leaves_no_trace(tmp_path: Path) -> None:
    (tmp_path / "pushy.py").write_text("import sys\nsys.path.insert(0, 'x')\ndef f(o, i): return True\n")
    before = list(sys.path)
    assert run_check("python", "pushy.py:f", root=tmp_path).status == "passed"
    assert sys.path == before


def test_threads_import_a_file_only_once(tmp_path: Path) -> None:
    body = "import pathlib, time\nwith open(__file__ + '.log', 'a') as f: f.write('x')\ntime.sleep(0.05)\n"
    (tmp_path / "once.py").write_text(body + "def f(o, i): return True\n")
    barrier = threading.Barrier(6)

    def grade(_: int) -> str:
        barrier.wait()
        return run_check("python", "once.py:f", root=tmp_path).status

    with ThreadPoolExecutor(6) as pool:
        assert set(pool.map(grade, range(6))) == {"passed"}
    assert (tmp_path / "once.py.log").read_text() == "x"


@pytest.mark.parametrize(
    ("arg", "message"),
    [
        ("graders", "package.module:function or file.py:function"),
        ("graders:", "package.module:function"),
        (":f", "package.module:function"),
        ("a b:f", "package.module:function"),
        ("graders.py:not a name", "package.module:function"),
        (3, "needs text, not 3"),
    ],
)
def test_rejects_bad_arguments(arg: object, message: str) -> None:
    assert message in load_error("python", arg)
