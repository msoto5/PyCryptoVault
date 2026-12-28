import os
import tempfile

import pytest

# The tests never open real windows
os.environ["QT_QPA_PLATFORM"] = "offscreen"
# Nor use the data of whoever runs them, not even in other processes
_data_home = tempfile.TemporaryDirectory(prefix="pycryptovault-tests-")
os.environ["XDG_DATA_HOME"] = _data_home.name

import paths
import session
import watch
from vault_app import VaultFileManager


@pytest.fixture
def vaults_dir(tmp_path, monkeypatch):
    """Redirects the vaults to a temporary folder: tests never touch real data."""
    path = tmp_path / "vaults"
    path.mkdir()
    monkeypatch.setattr(VaultFileManager, "DATA_PATH", str(path))
    return path


@pytest.fixture(autouse=True)
def old_project(tmp_path_factory, monkeypatch):
    """Where the data of version 1.0 is looked for. Otherwise, the tests could
    move the one of the real project."""
    path = tmp_path_factory.mktemp("project")
    monkeypatch.setattr(paths, "PROJECT_ROOT", str(path))
    return path


@pytest.fixture(autouse=True)
def same_limits(monkeypatch):
    """The limits of the process that runs the tests cannot be raised again."""
    monkeypatch.setattr(session, "protect_memory", lambda: None)


@pytest.fixture(autouse=True)
def unlocked_screen(monkeypatch):
    """The tests do not depend on the screen of whoever runs them."""
    monkeypatch.setattr(watch, "is_screen_locked", lambda: False)
