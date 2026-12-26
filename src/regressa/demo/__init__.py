"""Three small apps, each with a change that quietly breaks one step.

`before/` is a whole project; `after/` holds only the files the change touches.
"""

from __future__ import annotations

import shutil
import subprocess
from importlib.resources import as_file, files
from pathlib import Path

from regressa.errors import RegressaError
from regressa.model import Frozen


class Demo(Frozen):
    name: str
    summary: str
    broken_step: str
    needs: str | None = None


DEMOS = (
    Demo(name="shop", summary="answers from policy pages (Python function)", broken_step="rerank"),
    Demo(name="support", summary="sorts support messages (Node server)", broken_step="extract", needs="node"),
    Demo(name="agent", summary="looks after orders with tools (command)", broken_step="act"),
)


def find(name: str) -> Demo:
    demo = next((d for d in DEMOS if d.name == name), None)
    if demo is None:
        raise RegressaError(f"no demo named {name}; try {', '.join(d.name for d in DEMOS)}")
    if demo.needs and shutil.which(demo.needs) is None:
        raise RegressaError(f"the {name} demo needs {demo.needs} installed; try `regressa demo shop`")
    return demo


def create(demo: Demo, folder: Path) -> None:
    """A git repository in `folder` with two commits, tagged `before` and `after`."""
    with as_file(files("regressa.demo").joinpath(demo.name)) as source:
        for version in ("before", "after"):
            shutil.copytree(source / version, folder, dirs_exist_ok=True, ignore=_caches)
            if version == "before":
                (folder / ".gitignore").write_text(".regressa/\n__pycache__/\n", encoding="utf-8")
                _git(folder, "init", "--quiet")
            _git(folder, "add", "--all")
            _git(folder, "commit", "--quiet", "--no-verify", "--message", version)
            _git(folder, "tag", version)


_caches = shutil.ignore_patterns("__pycache__", "*.pyc")


def _git(folder: Path, *args: str) -> None:
    identity = ("-c", "user.name=Regressa demo", "-c", "user.email=demo@example.invalid")
    settings = ("-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", "-c", "core.autocrlf=false")
    done = subprocess.run(
        ["git", *identity, *settings, *args], cwd=folder, capture_output=True, text=True, check=False
    )
    if done.returncode != 0:
        raise RegressaError(f"git {args[0]} failed: {done.stderr.strip()}")
