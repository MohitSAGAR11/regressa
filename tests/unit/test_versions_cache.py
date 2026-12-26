"""Where old versions are kept on each system."""

from pathlib import Path

import pytest

from regressa.versions.cache import cache_folder


@pytest.mark.parametrize(
    ("system", "env", "expected"),
    [
        ("win32", {"LOCALAPPDATA": "local"}, "local/regressa"),
        ("win32", {}, "home/AppData/Local/regressa"),
        ("darwin", {}, "home/Library/Caches/regressa"),
        ("linux", {"XDG_CACHE_HOME": "xdg"}, "xdg/regressa"),
        ("linux", {}, "home/.cache/regressa"),
        ("linux", {"REGRESSA_CACHE": "mine"}, "mine"),
    ],
)
def test_the_cache_is_where_each_system_expects_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, system: str, env: dict[str, str], expected: str
) -> None:
    for name in ("REGRESSA_CACHE", "LOCALAPPDATA", "XDG_CACHE_HOME"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, str(tmp_path / value))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path / "home")
    with monkeypatch.context() as patch:
        patch.setattr("sys.platform", system)
        found = cache_folder()
    assert found == (tmp_path / expected).resolve()
