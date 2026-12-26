"""Shared by every test."""

from collections.abc import Iterator

import pytest

from regressa.versions.locks import release_all


@pytest.fixture(scope="session", autouse=True)
def own_cache(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """Old versions are never checked out in the real cache."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("REGRESSA_CACHE", str(tmp_path_factory.mktemp("cache")))
        yield
        release_all()
