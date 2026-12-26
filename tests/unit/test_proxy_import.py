"""Every command imports the proxy package, so it must not load the server."""

import subprocess
import sys


def test_importing_the_package_does_not_load_the_server() -> None:
    code = (
        "import sys; from regressa.proxy import start_recorder; "
        "print([name for name in ('fastapi', 'uvicorn', 'httpx') if name in sys.modules])"
    )
    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=60, check=True
    )
    assert done.stdout.strip() == "[]"
