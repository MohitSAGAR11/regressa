"""Python functions, each call in a child process on the app's own interpreter."""

from __future__ import annotations

import json
from pathlib import Path

from regressa.apps._function_child import WRONG_CODE
from regressa.apps.base import AppReply
from regressa.apps.command import CommandApp
from regressa.apps.placeholders import host_places
from regressa.apps.process import Finished
from regressa.config.models import Project
from regressa.errors import AppError
from regressa.versions.base import ReadyVersion

HELPER = Path(__file__).with_name("_function_child.py")


class FunctionApp(CommandApp):
    def _command(self) -> str | tuple[str, ...]:
        python = host_places(self._ready, self._project).python
        function = self._project.config.app.function or ""
        return (python, str(HELPER), function, *_places(self._ready, self._project))

    def _reply(self, done: Finished) -> AppReply:
        if done.code != WRONG_CODE or not done.stdout:  # The app may use the same exit code.
            return super()._reply(done)
        module, file = json.loads(done.stdout)
        label = self._ready.info.label
        raise AppError(
            f"{label} did not run its own code: `{module}` was loaded from your working copy, {file}. "
            "Set PYTHONPATH in app.set to the folder it should come from, relative to app.cwd "
            f"(such as packages/name/src), or install the packages of {label} in app.setup"
        )


def _places(ready: ReadyVersion, project: Project) -> tuple[str, ...]:
    """(the user's repository, the checkout being tested), or nothing if they are the same."""
    root = project.root.resolve()
    if root.is_relative_to(ready.checkout.resolve()):
        return ()
    repository = next((folder for folder in (root, *root.parents) if (folder / ".git").exists()), root)
    return (str(repository), str(ready.checkout))
