"""command: a script of the user's decides. Exit code 0 passes, any other fails.

- command: node checks/grade.js
- command: { run: "{python} -m pytest hidden-tests -o pythonpath={workspace}", seconds: 120 }

The output arrives as JSON on stdin. The script runs in the project folder. The
files the app worked on are in `{workspace}`, also as `$REGRESSA_WORKSPACE`; it is
the project folder when the case has none. `{python}` is `app.python`, or the
Python running Regressa. The script gets basic system variables only, no keys.

It never runs inside the workspace, because a model may have written the files
there: a `pytest.py` or `node.cmd` among them would run in place of the real one
and pass its own test.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from typing import Any

from pydantic import Field, field_validator, model_validator

from regressa.apps.base import WORKSPACE_ENV
from regressa.apps.environment import BASE_ENV
from regressa.apps.placeholders import Places, fill
from regressa.apps.process import Finished, Processes, decode
from regressa.checks.base import CheckContext, Outcome, errored, failed, passed, register
from regressa.checks.values import Text, bad_argument
from regressa.errors import RegressaError
from regressa.model import Frozen

WINDOWS = os.name == "nt"
SHOWN_CHARS = 300
_MODULE = re.compile(r"\s-m\s+([\w.]+)")
_PROGRAM = re.compile(r'\s*(?:"([^"]+)"|(\S+))')


class CommandArg(Frozen):
    run: Text
    seconds: float = Field(default=60, gt=0, allow_inf_nan=False)

    @model_validator(mode="before")
    @classmethod
    def _short_form(cls, value: Any) -> Any:
        return value if isinstance(value, dict) else {"run": value}

    @field_validator("run")
    @classmethod
    def _known_places(cls, value: str) -> str:
        if re.search(r"(?<!\$)\{version\}", value):
            raise bad_argument("`{version}` only works in `app`; checks are the same for both versions")
        return value


def _command(arg: CommandArg, ctx: CheckContext) -> Outcome:
    workspace = str(ctx.workspace or ctx.project_root)
    places = Places(project=str(ctx.project_root), version="", python=ctx.python, workspace=workspace)
    line = fill(arg.run, places)
    try:
        done = Processes().run(
            line,
            cwd=ctx.project_root,
            env={**_environment(), WORKSPACE_ENV: workspace},
            stdin=json.dumps(ctx.output).encode("ascii"),
            seconds=arg.seconds,
        )
    except RegressaError as err:
        return errored(str(err))
    return _judge(line, done)


def _judge(line: str, done: Finished) -> Outcome:
    if done.code == 0:
        return passed()
    printed = "\n".join(text for text in (_end(decode(done.stdout)), _end(done.stderr)) if text)
    after = f": {printed}" if printed else ""
    if done.code is None:
        # A grader that hangs is nearly always running code from the app that hangs.
        return failed(f"the script {done.problem}, so it was stopped{after}")
    if is_missing(line, done.code, printed):
        return errored(f"could not run `{line}`{after}")
    return failed(f"exit code {done.code}{after}")


def is_missing(line: str, code: int, printed: str) -> bool:
    """Whether the shell found no such program, or Python no such module.
    Windows has no exit code for the first, only a message."""
    module = _MODULE.search(line)
    if module and code == 1:
        # Not when a module that the script itself imports is missing: that may be the app's fault.
        unfound = (f"No module named {module[1]}", f"module specification for '{module[1]}'")
        if printed.rstrip().endswith(unfound[0]) or unfound[1] in printed:
            return True
    if not WINDOWS:
        return code in (126, 127)
    found = _PROGRAM.match(line)
    if found is None or code not in (1, 9009):
        return False
    program = found[1] or found[2]
    named = any(f"{quote}{program}{quote}" in printed for quote in "'\"")
    return named and shutil.which(program) is None


def _environment() -> dict[str, str]:
    basic = {name: os.environ[name] for name in BASE_ENV if name in os.environ}
    return {"PYTHONIOENCODING": "utf-8", **basic}


def _end(text: str) -> str:
    text = text.strip()
    if len(text) <= SHOWN_CHARS:
        return text
    # From a whole word on, because half of a secret would not be recognised as one.
    return f"...{''.join(re.split(r'(\s)', text[-SHOWN_CHARS:], maxsplit=1)[1:])}"


register("command", CommandArg, _command, needs_workspace=True)
