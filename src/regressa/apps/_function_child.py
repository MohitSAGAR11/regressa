"""Calls one function for Regressa: `python _function_child.py package.module:function`.

Two more arguments, the user's repository and the checkout being tested, make it refuse to
answer when code came from the first instead of the second.

Runs on the app's own Python, which may be old and has no Regressa installed,
so it uses nothing but the standard library. It starts once per trial, so it
loads slow modules, such as asyncio, only when it needs them.
"""

from __future__ import annotations

import os
import sys

# Python puts this folder first, where http.py would hide the standard module.
if sys.path and os.path.abspath(sys.path[0]) == os.path.dirname(os.path.abspath(__file__)):  # noqa: PTH100, PTH120
    del sys.path[0]

import importlib
import json

WRONG_CODE = 76
"""Exit code for that refusal. The answer is then (module, file)."""

TYPE_CHECKING = False
if TYPE_CHECKING:
    from typing import Any


def _plain(value: Any) -> Any:
    if hasattr(type(value), "__dataclass_fields__"):
        import dataclasses

        return dataclasses.asdict(value)
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    raise TypeError(f"returned {type(value).__name__}, which is not JSON")


def _wait_for(awaitable: Any) -> Any:
    import asyncio

    async def finish() -> Any:
        return await awaitable

    return asyncio.run(finish())


def _find(target: str) -> Any:
    module, _, path = target.partition(":")
    function: Any = importlib.import_module(module)
    for name in path.split("."):
        function = getattr(function, name)
    return function


def _call(function: Any, value: Any) -> Any:
    result = function(value)
    return _wait_for(result) if hasattr(type(result), "__await__") else result


def _wrongly_loaded(repository: str, checkout: str) -> tuple[str, str] | None:
    """The first module that came from the user's current code: (name, file)."""
    folders: dict[str, tuple[str, str]] = {}
    for name, module in tuple(sys.modules.items()):
        file = _file(module)
        if file and name != "__main__":
            folders.setdefault(os.path.dirname(file), (name, file))  # noqa: PTH120
    repository, checkout = os.path.realpath(repository), os.path.realpath(checkout)
    environment = os.path.realpath(sys.prefix)
    # An environment often lives inside the project. One that holds the project says nothing.
    installed = environment if _is_in(environment, repository) and environment != repository else None
    for folder, found in folders.items():
        real = os.path.realpath(folder)
        if not _is_in(real, repository) or _is_in(real, checkout):
            continue
        if (installed and _is_in(real, installed)) or f"{os.sep}site-packages{os.sep}" in real + os.sep:
            continue
        return found
    return None


def _file(module: Any) -> str | None:
    try:
        # Plain attribute access would load a module that is waiting to be loaded lazily.
        file = object.__getattribute__(module, "__dict__").get("__file__")
    except AttributeError:
        return None
    return file if isinstance(file, str) else None


def _is_in(path: str, folder: str) -> bool:
    inner, outer = (os.path.normcase(p).rstrip(os.sep) + os.sep for p in (path, folder))
    return inner.startswith(outer)


def _answer(target: str, value: Any, places: list[str]) -> str:
    function = _find(target)
    if places and _wrongly_loaded(*places):  # Do not even start a call that may be slow or costly.
        return ""
    return json.dumps(_call(function, value), default=_plain, allow_nan=False)


def main() -> int:
    answer = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)  # What the app prints joins its log, away from the answer.
    value = json.loads(sys.stdin.read())
    target, *places = sys.argv[1:]
    text, code = "", 0
    left: SystemExit | None = None
    try:
        text = _answer(target, value, places)
    except SystemExit as err:
        left = err
    except Exception:
        import traceback

        traceback.print_exc()
        code = 1
    # Again, because functions import too, and mixed code is a likely reason for an error.
    wrong = _wrongly_loaded(*places) if places else None
    if wrong:
        text, code, left = json.dumps(wrong), WRONG_CODE, None
    with answer:
        answer.write(text)
    if left:
        raise left
    return code


if __name__ == "__main__":
    sys.exit(main())
