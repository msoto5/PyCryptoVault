import os
import resource
import subprocess
import sys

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


CLIENTS = {
    "terminal": "import pycryptovault as p; p.ask = show; p.main()",
    "window": "import pycryptovault_gui as p; p.QApplication = show; p.main()",
}


@pytest.mark.parametrize("hard", [resource.RLIM_INFINITY, 0])
@pytest.mark.parametrize("client", CLIENTS)
def test_memory_is_never_saved_if_the_program_crashes(client, hard, tmp_path):
    """With 1, Linux does not even give it to the crash reporter. With 0, it does."""
    code = ("import resource, sys, paths\n"
            f"paths.PROJECT_ROOT = {str(tmp_path)!r}\n"
            "def show(*args):\n"
            "    print(resource.getrlimit(resource.RLIMIT_CORE)); sys.exit()\n"
            + CLIENTS[client])
    if hard and resource.getrlimit(resource.RLIMIT_CORE)[1] != hard:
        pytest.skip("The limit is already lower")

    def limit():
        resource.setrlimit(resource.RLIMIT_CORE, (hard, hard))

    result = subprocess.run([sys.executable, "-c", code], preexec_fn=limit,
                            cwd=os.path.dirname(session.__file__),
                            capture_output=True, text=True)
    expected = (1, 1) if hard else (0, 0)
    assert result.stdout.splitlines()[-1:] == [str(expected)], result.stderr
