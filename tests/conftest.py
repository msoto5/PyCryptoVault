import pytest

from vault_app import VaultFileManager


@pytest.fixture
def vaults_dir(tmp_path, monkeypatch):
    """Redirects the vaults to a temporary folder: tests never touch real data."""
    path = tmp_path / "vaults"
    path.mkdir()
    monkeypatch.setattr(VaultFileManager, "DATA_PATH", str(path))
    return path
