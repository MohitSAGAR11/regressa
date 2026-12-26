"""The variables an app may see. Everything else in the user's shell stays out."""

from __future__ import annotations

import os
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path

from regressa.config.models import Config, Project
from regressa.trace.redact import Redactor
from regressa.versions.base import ReadyVersion

BASE_ENV = (
    # Any system
    "PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LANGUAGE", "LC_ALL", "LC_CTYPE", "TZ",
    "TMPDIR", "TMP", "TEMP", "LD_LIBRARY_PATH", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME",
    # Windows
    "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "OS", "USERPROFILE", "HOMEDRIVE",
    "HOMEPATH", "USERNAME", "USERDOMAIN", "COMPUTERNAME", "PUBLIC", "APPDATA", "LOCALAPPDATA",
    "PROGRAMDATA", "ALLUSERSPROFILE", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432",
    "COMMONPROGRAMFILES", "COMMONPROGRAMFILES(X86)", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
    # Where runtimes and certificates are installed
    "PYENV_ROOT", "PYENV_VERSION", "CONDA_PREFIX", "UV_CACHE_DIR", "NVM_DIR", "NVM_HOME", "NVM_SYMLINK",
    "VOLTA_HOME", "FNM_DIR", "ASDF_DATA_DIR", "MISE_DATA_DIR", "JAVA_HOME", "GOPATH", "GOROOT",
    "CARGO_HOME", "RUSTUP_HOME", "DOTNET_ROOT", "SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS",
    "REQUESTS_CA_BUNDLE",
)  # fmt: skip
PYTHON_PATH = "PYTHONPATH"
# Python on Windows writes to a file in the old local code page unless told otherwise.
_DEFAULTS = {"PYTHONIOENCODING": "utf-8"}


def build_env(ready: ReadyVersion, project: Project, extra: Mapping[str, str]) -> dict[str, str]:
    base = {name: os.environ[name] for name in BASE_ENV if name in os.environ}
    env = merge(_DEFAULTS, base, app_env(project, ready.info.env), extra)
    return own_code_first(env, map(str, code_folders(ready)), os.pathsep)


def code_folders(ready: ReadyVersion) -> tuple[Path, ...]:
    """Where a version keeps its Python packages, in both common layouts."""
    likely = (*_src(ready.cwd), ready.cwd, *_src(ready.checkout), ready.checkout)
    return tuple(dict.fromkeys(likely))


def _src(folder: Path) -> tuple[Path, ...]:
    """Not when it would hide the standard library, as a `src/logging.py` that the project
    imports as `src.logging` does."""
    src = folder / "src"
    names = (file.stem for file in (*src.glob("*.py"), *(init.parent for init in src.glob("*/__init__.py"))))
    return () if not src.is_dir() or any(name in sys.stdlib_module_names for name in names) else (src,)


def own_code_first(env: Mapping[str, str], folders: Iterable[str], separator: str) -> dict[str, str]:
    """An editable install names the working copy, so without this an old version would import
    the current code. The working copy gets it too, so that both run under the same rules."""
    users = next((value for name, value in env.items() if _same(name) == PYTHON_PATH), "")
    path = separator.join((*folders, *([users] if users else [])))
    return merge(env, {PYTHON_PATH: path})


def app_env(project: Project, version_env: Mapping[str, str]) -> dict[str, str]:
    """What the config and this version ask for, without the key only the recorder may use."""
    app, record = project.config.app, project.config.record
    passed = {name: os.environ[name] for name in app.env if name in os.environ}
    wanted = merge(passed, app.set, version_env)
    real_key = os.environ.get(record.key_env) if record else None
    # Compared by value, so a copy of the key under another name is held back too.
    return {name: value for name, value in wanted.items() if not real_key or value != real_key}


def redactor(config: Config) -> Redactor:
    """Knows the value of every secret the config names."""
    keys = (section.key_env for section in (config.record, config.judge) if section)
    return Redactor.from_env((*config.app.env, *keys), os.environ)


def merge(*layers: Mapping[str, str]) -> dict[str, str]:
    """Later layers win."""
    chosen: dict[str, tuple[str, str]] = {}
    for layer in layers:
        for name, value in layer.items():
            chosen[_same(name)] = (name, value)
    return dict(chosen.values())


def _same(name: str) -> str:
    """On Windows, `Path` and `PATH` are the same variable."""
    return name.upper() if sys.platform == "win32" else name
