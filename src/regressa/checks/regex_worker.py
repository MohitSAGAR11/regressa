"""Searches with a user's regex in a helper process, because a bad pattern can take hours.

Python's `re` cannot be interrupted, not even from another thread. A process can be killed.
"""

from __future__ import annotations

import atexit
import contextlib
import json
import subprocess
import sys
import tempfile
import threading

SECONDS = 10.0
_HELPER = """
import json, re, sys
for line in sys.stdin.buffer:
    pattern, text = json.loads(line)
    print(int(re.search(pattern, text) is not None), flush=True)
"""


class RegexWorker:
    """Starts the helper when first needed and again after it was killed. Safe to share between threads."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._helper: subprocess.Popen[bytes] | None = None

    def matches(self, pattern: str, text: str) -> bool:
        """Raises TimeoutError when the search takes too long, OSError when the helper fails."""
        with self._lock:
            helper = self._running()
            timed_out = threading.Event()

            def give_up() -> None:
                timed_out.set()
                helper.kill()

            timer = threading.Timer(SECONDS, give_up)
            timer.start()
            try:
                answer = _ask(helper, json.dumps([pattern, text]).encode())
            finally:
                timer.cancel()
            if timed_out.is_set() or not answer:
                self._discard()
                raise TimeoutError if timed_out.is_set() else OSError("the regex helper stopped")
            return answer.strip() == b"1"

    def close(self) -> None:
        with self._lock:
            self._discard()

    def _discard(self) -> None:
        helper, self._helper = self._helper, None
        if helper is None:
            return
        helper.kill()
        helper.wait()
        for pipe in (helper.stdin, helper.stdout):
            if pipe is not None:
                with contextlib.suppress(OSError):  # unsent input cannot be flushed any more
                    pipe.close()

    def _running(self) -> subprocess.Popen[bytes]:
        if self._helper is not None and self._helper.poll() is None:
            return self._helper
        self._discard()
        # Windows cannot delete a process's working folder, so do not sit in the user's.
        self._helper = subprocess.Popen(
            [sys.executable, "-I", "-S", "-c", _HELPER],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=tempfile.gettempdir(),
        )
        return self._helper


def _ask(helper: subprocess.Popen[bytes], line: bytes) -> bytes:
    assert helper.stdin is not None and helper.stdout is not None
    try:
        helper.stdin.write(line + b"\n")
        helper.stdin.flush()
    except OSError:
        return b""
    return helper.stdout.readline()


_WORKER = RegexWorker()


def matches(pattern: str, text: str) -> bool:
    return _WORKER.matches(pattern, text)


@atexit.register
def _close() -> None:
    _WORKER.close()
