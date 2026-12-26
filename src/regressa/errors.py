"""Errors that are the user's to fix. The CLI prints the message without a traceback."""


class RegressaError(Exception):
    """Base for every expected failure."""


class ConfigError(RegressaError):
    """The config or a case file is wrong."""


class VersionError(RegressaError):
    """A git version could not be found, checked out or set up."""


class AppError(RegressaError):
    """The app under test could not be started at all."""


class LimitReached(RegressaError):
    """A request or spending limit stopped the run. Finished trials are kept."""
