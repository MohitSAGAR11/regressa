"""Keeps Regressa processes out of each other's checkouts.

Both kinds of lock are held on open files, so the system releases them when a process dies.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import IO

from regressa.errors import VersionError

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

_claims: dict[Path, IO[bytes]] = {}


@contextmanager
def locked(checkout: Path, seconds: float) -> Iterator[None]:
    """For changing a checkout: one process at a time."""
    deadline = time.monotonic() + seconds
    # The file stays. Deleting it could leave two processes holding locks on two different files.
    with checkout.with_name(f"{checkout.name}.lock").open("a+b") as file:
        while not _try_lock(file):
            if time.monotonic() >= deadline:
                raise VersionError(f"another Regressa has been preparing {checkout.name} for too long")
            time.sleep(0.05)
        try:
            yield
        finally:
            _unlock(file)


def claim(checkout: Path) -> None:
    """For using a checkout, until this process ends. Any number of processes can."""
    if checkout in _claims:
        return
    file = _claim_file(checkout).open("a+b")
    _try_lock(file)
    _claims[checkout] = file


def release(checkout: Path) -> None:
    file = _claims.pop(checkout, None)
    if file is not None:
        file.close()
        _delete(_claim_file(checkout))


def release_all() -> None:
    for checkout in tuple(_claims):
        release(checkout)


def is_claimed(checkout: Path) -> bool:
    """By another process. Also clears away what processes that have died left behind."""
    others = checkout.parent.glob(f"{checkout.name}.*.use")
    held = [_is_held(path) for path in others if path != _claim_file(checkout)]
    return any(held)


def _claim_file(checkout: Path) -> Path:
    return checkout.with_name(f"{checkout.name}.{os.getpid()}.use")


def _is_held(path: Path) -> bool:
    with path.open("a+b") as file:
        if not _try_lock(file):
            return True
        _unlock(file)
    _delete(path)
    return False


def _delete(path: Path) -> None:
    with suppress(OSError):  # Windows refuses while another process looks at it.
        path.unlink()


if sys.platform == "win32":

    def _try_lock(file: IO[bytes]) -> bool:
        file.seek(0)
        try:
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True

    def _unlock(file: IO[bytes]) -> None:
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)

else:

    def _try_lock(file: IO[bytes]) -> bool:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        return True

    def _unlock(file: IO[bytes]) -> None:
        fcntl.flock(file, fcntl.LOCK_UN)
