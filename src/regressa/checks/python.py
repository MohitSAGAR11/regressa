"""python: a function of the user's decides.

- python: checks.graders:is_polite       # a module, found from the project folder
- python: checks/graders.py:is_polite    # or a file

It is called as `is_polite(output, case_input)` and returns True or False, a reason
for failing ("" passes), or both as (bool, reason). An exception means that the check
is broken, not the app. Calls can come from several threads at once. Imports belong at
the top of the file, because the project folder is only importable while it loads.
"""

from __future__ import annotations

import copy
import importlib
import importlib.util
import re
import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import Annotated, Any

from pydantic import AfterValidator

from regressa.checks.base import CheckContext, Outcome, errored, failed, passed, register
from regressa.checks.values import Text, bad_argument

_TARGET = re.compile(r"(?:.+\.py|[^\W\d]\w*(?:\.[^\W\d]\w*)*):[^\W\d]\w*")
_import_lock = threading.RLock()
_files: dict[Path, ModuleType] = {}


def _target(value: str) -> str:
    if not _TARGET.fullmatch(value):
        raise bad_argument(f"must look like package.module:function or file.py:function, not {value}")
    return value


def _python(target: str, ctx: CheckContext) -> Outcome:
    try:
        function = _load(target, ctx.project_root)
        # Copies, so that one check cannot change what the next one sees.
        result = function(copy.deepcopy(ctx.output), copy.deepcopy(ctx.case.input))
    except (Exception, SystemExit) as err:
        return errored(f"{target} raised {type(err).__name__}: {err}")
    return _outcome(target, result)


def _outcome(target: str, result: object) -> Outcome:
    match result:
        case bool():
            return passed() if result else failed(f"{target} returned False")
        case str():
            return failed(result) if result else passed()
        case (bool() as good, str() as reason):
            return passed(reason) if good else failed(reason or f"{target} returned False")
    return errored(f"{target} returned {result!r:.100}; return True or False, a reason, or both")


def _load(target: str, root: Path) -> Callable[..., Any]:
    place, _, name = target.rpartition(":")
    with _import_lock:
        module = _load_file(root / place, root) if place.endswith(".py") else _load_module(place, root)
    function = getattr(module, name, None)
    if not callable(function):
        raise AttributeError(f"{place} has no function `{name}`")
    return function  # type: ignore[no-any-return]


def _load_module(name: str, root: Path) -> ModuleType:
    with _search_path(root):
        return importlib.import_module(name)


def _load_file(path: Path, root: Path) -> ModuleType:
    path = path.resolve()
    if path in _files:
        return _files[path]
    if not path.is_file():
        raise FileNotFoundError(f"{path} does not exist")
    # Numbered, because two folders can hold a file of the same name.
    name = f"_regressa_check_{len(_files)}_{path.stem}"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None  # always so for a .py file
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses look their module up here while it loads
    try:
        with _search_path(path.parent, root):
            spec.loader.exec_module(module)
    except BaseException:
        del sys.modules[name]
        raise
    _files[path] = module
    return module


@contextmanager
def _search_path(*folders: Path) -> Iterator[None]:
    before = list(sys.path)
    sys.path[:0] = [str(folder) for folder in folders]
    try:
        yield
    finally:
        sys.path[:] = before


register("python", Annotated[Text, AfterValidator(_target)], _python)
