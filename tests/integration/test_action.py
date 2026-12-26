"""The GitHub Action's script, run by a real shell with a stand-in for `uvx`."""

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ACTION = yaml.safe_load((Path(__file__).parents[2] / "action.yml").read_text("utf-8"))
COMPARE: dict[str, Any] = next(step for step in ACTION["runs"]["steps"] if step.get("id") == "compare")

UVX = """\
#!/bin/sh
printf '%s\\n' "$@" > "$RUNNER_TEMP/args"
printf '## Regressa said so\\n' > "$RUNNER_TEMP/regressa.md"
exit "$FAKE_EXIT"
"""


def git(folder: Path, *args: str) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    done = subprocess.run(["git", *identity, *args], cwd=folder, capture_output=True, text=True, check=True)
    return done.stdout.strip()


def bash() -> str:
    if sys.platform != "win32":
        return "bash"
    # Plain `bash` on Windows may be WSL. Git brings its own.
    return str(Path(git(Path(), "--exec-path")).parents[2] / "bin" / "bash.exe")


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    """A shallow clone of a branch, like actions/checkout makes."""
    origin = tmp_path / "origin"
    origin.mkdir()
    git(origin, "init", "-q", "-b", "main")
    git(origin, "commit", "-q", "--allow-empty", "-m", "old")
    git(origin, "checkout", "-q", "-b", "change")
    git(origin, "commit", "-q", "--allow-empty", "-m", "new")
    git(tmp_path, "clone", "-q", "--depth=1", "-b", "change", origin.as_uri(), "clone")
    (tmp_path / "bin").mkdir()
    fake = tmp_path / "bin" / "uvx"
    fake.write_text(UVX, encoding="utf-8", newline="\n")
    fake.chmod(0o755)
    return tmp_path / "clone"


def act(checkout: Path, exit_code: int = 0, **env: str) -> tuple[int, list[str], str, str]:
    temp = checkout.parent
    given = {
        "AGAINST": "main",
        "CONFIG": ".",
        "ARGS": "",
        "REPLAY": "auto",
        "VERSION": "",
        "ACTION_PATH": "/action",
        "FROM_FORK": "false",
        "FAKE_EXIT": str(exit_code),
        "RUNNER_TEMP": temp.as_posix(),
        "GITHUB_OUTPUT": (temp / "output").as_posix(),
        "GITHUB_STEP_SUMMARY": (temp / "summary").as_posix(),
        "PATH": f"{temp / 'bin'}{os.pathsep}{os.environ['PATH']}",
        **env,
    }
    # The options GitHub uses for `shell: bash`.
    command = [bash(), "--noprofile", "--norc", "-eo", "pipefail", "-c", COMPARE["run"]]
    done = subprocess.run(
        command, cwd=checkout, env={**os.environ, **given}, capture_output=True, text=True, check=False
    )
    args = temp / "args"
    assert args.exists(), done.stderr
    output, summary = ((temp / name).read_text("utf-8") for name in ("output", "summary"))
    return done.returncode, args.read_text("utf-8").splitlines(), output, summary


def test_compares_with_the_base_branch_of_a_shallow_clone(checkout: Path) -> None:
    base = git(checkout.parent / "origin", "rev-parse", "main")
    code, args, output, summary = act(checkout)
    assert (code, output) == (0, "verdict=pass\n")
    assert args[:7] == ["--from", "/action", "regressa", "compare", base, "--config", "."]
    assert "--setup" in args and "--replay" not in args
    assert "Regressa said so" in summary


@pytest.mark.parametrize(("code", "verdict"), [(1, "fail"), (2, "invalid"), (3, "error")])
def test_a_bad_result_fails_the_job_but_still_shows_the_summary(
    checkout: Path, code: int, verdict: str
) -> None:
    exit_code, _, output, summary = act(checkout, code)
    assert (exit_code, output) == (code, f"verdict={verdict}\n")
    assert "Regressa said so" in summary


@pytest.mark.parametrize(
    ("replay", "fork", "config", "expected"),
    [
        ("auto", "true", "record: {}", True),
        ("auto", "true", "# record: {}", False),
        ("auto", "false", "record: {}", False),
        ("true", "false", "", True),
        ("false", "true", "record: {}", False),
    ],
)
def test_forks_use_recordings(checkout: Path, replay: str, fork: str, config: str, expected: bool) -> None:
    (checkout / "regressa.yaml").write_text(f"app: {{ run: x }}\n{config}\n", encoding="utf-8")
    _, args, _, _ = act(checkout, REPLAY=replay, FROM_FORK=fork)
    assert ("--replay" in args) == expected


def test_inputs_are_arguments_and_never_code(checkout: Path) -> None:
    _, args, _, _ = act(
        checkout, ARGS="--tag smoke --trials 2", CONFIG="$(touch pwned); x", VERSION="==1.2.3"
    )
    assert args[1] == "regressa==1.2.3"
    assert args[args.index("--config") + 1] == "$(touch pwned); x"
    assert args[-4:] == ["--tag", "smoke", "--trials", "2"]
    assert not (checkout / "pwned").exists()


def test_every_input_reaches_the_script_through_a_variable() -> None:
    assert "${{" not in COMPARE["run"]
    used = " ".join(str(value) for value in COMPARE["env"].values())
    assert all(f"inputs.{name}" in used for name in ACTION["inputs"])
