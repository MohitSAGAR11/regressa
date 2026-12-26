"""`{project}`, `{version}`, `{python}` and `{port}` in the config's commands."""

from __future__ import annotations

import os
import re
import shlex
import sys
from pathlib import Path

from regressa.config.models import Project
from regressa.model import Frozen
from regressa.versions.base import ReadyVersion

# `${version}` is a shell variable, not a placeholder.
_PLACEHOLDER = re.compile(r"(?<!\$)\{(project|version|python|port|workspace)\}")


class Places(Frozen):
    project: str
    """The config's folder in the current checkout, for both versions."""
    version: str
    """Root of the checked-out version."""
    python: str
    port: int | None = None
    workspace: str | None = None
    """Only in checks. An app finds its own in `$REGRESSA_WORKSPACE`."""
    posix: bool = os.name == "posix"


def host_places(ready: ReadyVersion, project: Project, port: int | None = None) -> Places:
    bare = Places(project=str(project.root), version=str(ready.checkout), python=sys.executable, port=port)
    wanted = project.config.app.python
    if wanted is None:
        return bare
    python = fill(wanted, bare, quote=False)
    if "/" in python or "\\" in python:
        python = str(ready.cwd / Path(python))
    return bare.model_copy(update={"python": python})


def fill(command: str, places: Places, *, quote: bool = True) -> str:
    def replace(match: re.Match[str]) -> str:
        value = getattr(places, match[1])
        if value is None:
            return match[0]
        if match[1] == "port" or not quote or _in_quotes(command[: match.start()], places.posix):
            return str(value)
        return shlex.quote(value) if places.posix else f'"{value}"'

    return _PLACEHOLDER.sub(replace, command)


def _in_quotes(before: str, posix: bool) -> bool:
    return before.count('"') % 2 == 1 or (posix and before.count("'") % 2 == 1)
