"""A version of the app that is ready to run."""

from __future__ import annotations

from pathlib import Path

from regressa.model import Frozen
from regressa.records import VersionInfo


class ReadyVersion(Frozen):
    info: VersionInfo
    checkout: Path
    """Root of the repository at this version. The working copy itself for the current code."""
    cwd: Path
    """Where the app's commands run: `checkout` + the config's folder + `app.cwd`."""
