import pytest

import backup
import session
from models import InvalidSecretNameError


def test_delete_credentials(tmp_path, monkeypatch):
    path = tmp_path / "credentials.json"
    path.write_text("access")
    monkeypatch.setattr(backup, "CREDENTIALS_PATH", str(path))
    assert session.delete_credentials() is True
    assert not path.exists()
    assert session.delete_credentials() is False


def test_check_secret_name():
    session.check_secret_name("mi contraseña")
    for name in ("", "  ", "a\nb", "\x1b[2J"):
        with pytest.raises(InvalidSecretNameError):
            session.check_secret_name(name)
