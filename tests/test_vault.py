import shutil
from pathlib import Path

import pytest

from cipher import CryptoManager
from models import (
    ContainerManager, ContainerNotFoundError, InvalidContainerNameError)
from vault_app import (
    AuthException, FileCorruptedException, VaultFileManager, PyCryptoVault)

FIXTURES = Path(__file__).parent / "fixtures"
USER = "test_user"
PASSWORD = "Contrasena-1234!"
CONTAINER = "2a2935be-5ff3-4e57-8af2-5946c8f5d33f"


def test_secret_survives_logout_and_login(vaults_dir):
    vault = PyCryptoVault()
    vault.register(USER, PASSWORD)
    vault.create_container("correo")
    vault.add_secret_search("correo", "clave", "s3creto-ñ")

    # No content can be left as plain text on disk
    for path in vaults_dir.rglob("*"):
        if path.is_file():
            assert "s3creto-ñ".encode() not in path.read_bytes()

    other = PyCryptoVault()
    other.login(USER, PASSWORD)
    secrets = other.show_container_search("correo")
    assert [(s.name, s.data) for s in secrets] == [("clave", "s3creto-ñ")]


def test_opens_existing_vault(vaults_dir):
    """Library updates must not prevent opening existing vaults.

    The vault in fixtures was created with cryptography 51.0.1 and only has
    test data. Do not create it again to make the test pass: if it fails,
    current users could not open theirs either. It is only created again if
    the file format is changed on purpose.
    """
    shutil.copytree(FIXTURES / USER, vaults_dir / USER)
    vault = PyCryptoVault()
    vault.login(USER, PASSWORD)
    secrets = vault.show_container_search("prueba")
    assert [(s.name, s.data) for s in secrets] == [("nombre", "valor-ñ")]


def test_wrong_password_is_rejected(vaults_dir):
    shutil.copytree(FIXTURES / USER, vaults_dir / USER)
    with pytest.raises(AuthException):
        PyCryptoVault().login(USER, "Otra-clave-1234!")


def open_fixture():
    vault = PyCryptoVault()
    vault.login(USER, PASSWORD)
    return vault.show_container_search("prueba")


@pytest.mark.parametrize("name", ["key", "main", CONTAINER])
def test_modified_file_is_detected(vaults_dir, name):
    shutil.copytree(FIXTURES / USER, vaults_dir / USER)
    path = next((vaults_dir / USER).glob(name))
    data = bytearray(path.read_bytes())
    data[-1] ^= 1
    path.write_bytes(data)
    with pytest.raises(FileCorruptedException):
        open_fixture()


def test_swapped_containers_are_detected(vaults_dir):
    shutil.copytree(FIXTURES / USER, vaults_dir / USER)
    vault = PyCryptoVault()
    vault.login(USER, PASSWORD)
    other = vault.create_container("otro")
    path = VaultFileManager.get_container_filepath(USER, other)
    shutil.copy(path, next((vaults_dir / USER).glob(CONTAINER)))
    with pytest.raises(FileCorruptedException):
        open_fixture()


def test_key_forged_with_public_key_is_detected(vaults_dir):
    """The public key can encrypt, but not impersonate the user."""
    shutil.copytree(FIXTURES / USER, vaults_dir / USER)
    vault = PyCryptoVault()
    vault.login(USER, PASSWORD)
    fake_key = CryptoManager.generate_key_symmetric()
    attacker_key, _ = CryptoManager.generate_key_rsa()
    encrypted = CryptoManager.rsa_encrypt(vault.user.private_key.public_key(), fake_key)
    signature = CryptoManager.sign(
        attacker_key, VaultFileManager._context("key", USER) + encrypted)
    (vaults_dir / USER / "key").write_bytes(signature + encrypted)
    (vaults_dir / USER / "main").write_bytes(
        VaultFileManager.encrypt_main_data(USER, fake_key, ContainerManager()))
    with pytest.raises(FileCorruptedException):
        open_fixture()


def test_damaged_account_can_be_deleted(vaults_dir):
    shutil.copytree(FIXTURES / USER, vaults_dir / USER)
    (vaults_dir / USER / "main").write_bytes(b"")
    vault = PyCryptoVault()
    with pytest.raises(FileCorruptedException):
        vault.login(USER, PASSWORD)
    vault.delete_user()
    assert not (vaults_dir / USER).exists()


@pytest.fixture
def vault(vaults_dir):
    shutil.copytree(FIXTURES / USER, vaults_dir / USER)
    vault = PyCryptoVault()
    vault.login(USER, PASSWORD)
    return vault


@pytest.mark.parametrize("name", ["../../fuera", "/tmp/fuera", "a/b", "..", "ñ 日本"])
def test_container_name_never_changes_the_path(vault, vaults_dir, name):
    before = {p for p in vaults_dir.parent.rglob("*")}
    container = vault.create_container(name)
    created = {p for p in vaults_dir.parent.rglob("*")} - before
    assert created == {vaults_dir / USER / container.id}
    vault.add_secret_search(name, "clave", "valor")
    assert vault.show_container_search(name)[0].data == "valor"


@pytest.mark.parametrize("name", ["", "   ", "a\nb", "\x1b[2J"])
def test_invalid_container_names_are_rejected(vault, name):
    with pytest.raises(InvalidContainerNameError):
        vault.create_container(name)
    assert len(vault.list_containers()) == 1


def test_missing_container_always_raises_the_same_error(vault):
    for action in (
        lambda: vault.list_containers("nada"),
        lambda: vault.show_container_search("nada"),
        lambda: vault.add_secret_search("nada", "a", "b"),
        lambda: vault.delete_container_search("nada"),
    ):
        with pytest.raises(ContainerNotFoundError):
            action()


def test_files_are_private(vaults_dir):
    vault = PyCryptoVault()
    vault.register("ana", PASSWORD)
    vault.create_container("correo")
    for path in [vaults_dir / "ana", *(vaults_dir / "ana").rglob("*")]:
        expected = 0o700 if path.is_dir() else 0o600
        assert path.stat().st_mode & 0o777 == expected, path


def test_failed_write_keeps_previous_data(vault, vaults_dir, monkeypatch):
    def fail(*args):
        raise OSError("disco lleno")

    before = sorted((vaults_dir / USER).iterdir())
    with monkeypatch.context() as m:
        m.setattr("vault_app.os.replace", fail)
        with pytest.raises(OSError):
            vault.add_secret_search("prueba", "otro", "valor")
    assert sorted((vaults_dir / USER).iterdir()) == before
    assert len(open_fixture()) == 1


def test_logout_forgets_the_keys(vault):
    vault.logout()
    assert vault.user is None and vault.c_manager is None
    with pytest.raises(AuthException):
        vault.list_containers()
