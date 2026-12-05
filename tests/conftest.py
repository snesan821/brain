"""Keep every test away from real user settings, indexes and caches."""

import pytest


@pytest.fixture(autouse=True)
def isolated_environment(tmp_path_factory, monkeypatch):
    base = tmp_path_factory.mktemp("isolated")
    for name, folder in (("XDG_CONFIG_HOME", "config"), ("XDG_DATA_HOME", "data"), ("XDG_CACHE_HOME", "cache")):
        monkeypatch.setenv(name, str(base / folder))
    import os

    for name in list(os.environ):
        if name.startswith("BRAIN_"):
            monkeypatch.delenv(name)
