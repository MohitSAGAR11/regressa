"""Where checked-out versions are kept."""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

from regressa.errors import ConfigError

CACHE_ENV = "REGRESSA_CACHE"


def cache_folder() -> Path:
    chosen = os.environ.get(CACHE_ENV)
    return Path(chosen).expanduser().resolve() if chosen else _users_cache().resolve() / "regressa"


def _users_cache() -> Path:
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        return Path(local) if local else Path.home() / "AppData" / "Local"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches"
    shared = os.environ.get("XDG_CACHE_HOME", "")
    return Path(shared) if Path(shared).is_absolute() else Path.home() / ".cache"


def checkouts_folder(root: Path, git_folder: Path) -> Path:
    """This repository's own folder in the cache. Short, because Windows limits path lengths."""
    cache = cache_folder()
    if cache.is_relative_to(root):
        raise ConfigError(
            f"old versions would be checked out in {cache}, which is inside your repository {root}, where "
            f"they would find its packages and settings; set {CACHE_ENV} to a folder outside it"
        )
    key = hashlib.sha256(os.path.normcase(git_folder).encode()).hexdigest()[:8]
    return cache / key
