"""Ways to run the app under test."""

from __future__ import annotations

from regressa.apps.base import App
from regressa.apps.command import CommandApp
from regressa.apps.function import FunctionApp
from regressa.apps.http import HttpApp
from regressa.config.models import Project
from regressa.proxy.base import Recorder
from regressa.versions.base import ReadyVersion


def make_app(ready: ReadyVersion, project: Project, recorder: Recorder | None) -> App:
    config = project.config
    if config.docker:
        from regressa.runner.docker import DockerApp  # It needs this package to be loaded first.

        return DockerApp(ready, project)
    if config.app.url:
        return HttpApp(ready, project, recorder.server_env(ready.info.side) if recorder else {})
    return FunctionApp(ready, project) if config.app.function else CommandApp(ready, project)


__all__ = ["make_app"]
