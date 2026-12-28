import io
import json
import os
import re
import shutil
import socket
import stat
import threading
import time
import tracemalloc
import urllib.request
import warnings
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

import httplib2
import pytest
from googleapiclient.discovery import build

import backup
import pycryptovault
from backup import (BackupError, BackupManager, DriveNotConfiguredError,
                    LoginCanceledError)
from vault_app import PyCryptoVault

USER = "test_user"
PASSWORD = "Contrasena-1234!"


class FakeDrive:
    """Drive in memory. It only replaces the network: the Google client is real."""

    def __init__(self):
        self.files = {}
        self.sizes = {}         # Only if it is not the real one
        self.modified = "2026-01-01T00:00:00Z"
        self.fail_with = None
        self.pending = None

    def request(self, uri, method="GET", body=None, headers=None, **kwargs):
        if isinstance(self.fail_with, Exception):
            raise self.fail_with
        if self.fail_with:
            error = {"error": {"code": self.fail_with, "message": "motivo"}}
            return self.reply(error, status=self.fail_with)

        url = urlparse(uri)
        query = parse_qs(url.query)
        file_id = re.sub(r"^(/upload)?/drive/v3/files/?", "", url.path)
        if url.path == "/session":
            self.files[self.pending] = body if isinstance(body, bytes) else body.read()
            return self.reply({"id": self.pending})
        if url.path.startswith("/upload"):
            if not file_id:
                assert json.loads(body) == {"name": BackupManager.BACKUP_NAME}
                file_id = f"id-{len(self.files) + 1}"
            self.pending = file_id
            return self.reply({}, location="https://www.googleapis.com/session")
        if query.get("alt") == ["media"]:
            return httplib2.Response({"status": 200}), self.files[file_id]
        assert BackupManager.BACKUP_NAME in query["q"][0]
        return self.reply({"files": [
            {"id": i, "modifiedTime": self.modified,
             "size": str(self.sizes.get(i, len(content)))}
            for i, content in self.files.items()]})

    @staticmethod
    def reply(data, status=200, **headers):
        response = httplib2.Response(
            {"status": status, "content-type": "application/json", **headers})
        return response, json.dumps(data).encode()


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Any attempt to use the Internet makes the test fail."""
    resolve = socket.getaddrinfo

    def only_local(host, *args, **kwargs):
        assert host in ("localhost", "127.0.0.1", "::1"), f"Connection to {host}"
        return resolve(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", only_local)


@pytest.fixture(autouse=True)
def google_files(tmp_path, monkeypatch):
    """Tests never use the Google files of whoever runs them."""
    monkeypatch.setattr(backup, "CLIENT_SECRETS_PATH", str(tmp_path / "client.json"))
    monkeypatch.setattr(backup, "CREDENTIALS_PATH", str(tmp_path / "credentials.json"))
    return tmp_path


@pytest.fixture
def drive(monkeypatch):
    fake = FakeDrive()

    def link(self):
        self.drive = build("drive", "v3", http=fake, cache_discovery=False)

    monkeypatch.setattr(BackupManager, "link_account", link)
    return fake


@pytest.fixture
def vault(vaults_dir):
    vault = PyCryptoVault()
    vault.register(USER, PASSWORD)
    vault.create_container("correo")
    vault.add_secret_search("correo", "clave", "valor")
    return vault


def no_confirm(date):
    raise AssertionError("It should not ask")


def snapshot(folder):
    return {str(p.relative_to(folder)): p.read_bytes()
            for p in folder.rglob("*") if p.is_file()}


def make_zip(names, data=b"datos", compression=zipfile.ZIP_STORED):
    content = io.BytesIO()
    with zipfile.ZipFile(content, "w", compression) as zip_file:
        for name in names:
            zip_file.writestr(name, data)
    return content.getvalue()


def test_backup_and_restore_on_a_new_computer(vault, drive, vaults_dir):
    vault.upload_backup()
    os.rename(vaults_dir, vaults_dir.parent / "perdida")

    new = PyCryptoVault()
    assert not new.has_local_data()
    assert new.load_backup_from_google_drive(no_confirm) == "restored"
    new.login(USER, PASSWORD)
    secret, = new.show_container_search("correo")
    assert (secret.name, secret.data) == ("clave", "valor")
    for path in [vaults_dir, *vaults_dir.rglob("*")]:
        expected = 0o700 if path.is_dir() else 0o600
        assert stat.S_IMODE(path.stat().st_mode) == expected
    assert not list(vaults_dir.parent.glob(".restore-*"))


def test_second_backup_updates_the_same_file(vault, drive, vaults_dir):
    vault.upload_backup()
    (vaults_dir / USER / ".tmp-resto").write_bytes(b"a medias")
    vault.delete_container_search("correo")
    assert vault.backup_to_google_drive(lambda date: True) == "saved"
    assert len(drive.files) == 1
    content, = drive.files.values()
    names = zipfile.ZipFile(io.BytesIO(content)).namelist()
    # Neither the deleted container nor temporary files are in the backup
    assert sorted(names) == sorted(
        [f"{USER}/{n}" for n in ("key", "main")]
        + [f"{USER}/.keys/{USER}_{n}" for n in ("salt", "private_key", "public_key")])


def test_replacing_a_backup_asks_first(vault, drive):
    assert vault.backup_to_google_drive(no_confirm) == "saved"
    before = dict(drive.files)
    vault.create_container("nuevo")
    asked = []
    assert vault.backup_to_google_drive(asked.append) == "canceled"
    assert asked == [drive.modified] and drive.files == before
    with pytest.raises(BackupError, match="changed"):
        vault.upload_backup()       # It never replaces one that nobody has seen
    assert drive.files == before
    assert vault.backup_to_google_drive(lambda date: True) == "saved"
    assert drive.files.keys() == before.keys() and drive.files != before


@pytest.mark.parametrize("change", ["modified", "deleted", "another"])
def test_backup_changed_while_asking_is_not_replaced(vault, drive, change):
    vault.upload_backup()
    vault.create_container("nuevo")
    before = {}

    def confirm(date):
        if change == "modified":
            drive.modified = "2026-02-02T00:00:00Z"
        elif change == "deleted":
            drive.files.clear()
        else:
            drive.files = {"other": b"other"}
        before.update(drive.files)
        return True

    with pytest.raises(BackupError, match="changed"):
        vault.backup_to_google_drive(confirm)
    assert drive.files == before


def test_menu_and_command_ask_before_replacing_a_backup(
        vault, drive, monkeypatch, capsys):
    answers = []
    monkeypatch.setattr("builtins.input", lambda prompt: answers.pop(0))
    monkeypatch.setattr(pycryptovault, "getpass", lambda prompt: PASSWORD)
    command = ["pycryptovault.py", "-u", USER, "backup-to-google-drive"]
    pycryptovault.run_menu_option("7", vault)       # The first one does not ask
    assert "completed" in capsys.readouterr().out

    vault.create_container("nuevo")
    before = dict(drive.files)
    answers += ["", ""]
    pycryptovault.run_menu_option("7", vault)
    monkeypatch.setattr("sys.argv", command)
    pycryptovault.main()
    output = capsys.readouterr().out
    assert output.count(drive.modified) == output.count("canceled") == 2
    assert "completed" not in output and drive.files == before and not answers

    monkeypatch.setattr("sys.argv", [*command, "--yes"])
    pycryptovault.main()
    assert "completed" in capsys.readouterr().out and drive.files != before


def test_restore_asks_only_when_data_is_different(vault, drive, vaults_dir):
    vault.upload_backup()
    assert vault.load_backup_from_google_drive(no_confirm) == "unchanged"

    vault.create_container("nuevo")
    before = snapshot(vaults_dir)
    assert vault.load_backup_from_google_drive(lambda date: False) == "canceled"
    assert snapshot(vaults_dir) == before
    assert vault.user

    assert vault.load_backup_from_google_drive(lambda date: True) == "restored"
    assert vault.user is None     # The keys in memory may not be valid
    vault.login(USER, PASSWORD)
    assert [c.name for c in vault.list_containers()] == ["correo"]


@pytest.mark.parametrize("content", [
    make_zip([f"{USER}/main", "../fuera"]),
    make_zip([f"{USER}/../../fuera"]),
    make_zip(["/tmp/fuera"]),
    make_zip([f"{USER}/..\\fuera"]),
    make_zip([f"{USER}/otra/main"]),
    make_zip(["suelto"]),
    make_zip([]),
    make_zip([f"{USER}/.keys", f"{USER}/.keys/salt"]),
    b"esto no es un zip",
])
def test_invalid_backup_keeps_local_data(vault, drive, vaults_dir, content):
    drive.files["id"] = content
    before = snapshot(vaults_dir.parent)
    with pytest.raises(BackupError):
        vault.load_backup_from_google_drive(lambda date: True)
    assert snapshot(vaults_dir.parent) == before


LOGIN_FILES = [f"{USER}/key", f"{USER}/main", f"{USER}/.keys/{USER}_salt",
               f"{USER}/.keys/{USER}_private_key"]


def damaged(data, position):
    return data[:position] + bytes([data[position] ^ 0xff]) + data[position + 1:]


def duplicated():
    content = io.BytesIO()
    with warnings.catch_warnings(), zipfile.ZipFile(content, "w") as zip_file:
        warnings.simplefilter("ignore")
        for name in [*LOGIN_FILES, LOGIN_FILES[0]]:
            zip_file.writestr(name, b"datos")
    return content.getvalue()


def overlapped():
    """Many names for the same bytes, so that it is larger than its file."""
    content = make_zip([*LOGIN_FILES, f"{USER}/{'a' * 36}"], b"x" * 10000)
    directory = content.index(b"PK\x01\x02")
    first, second = (content.index(b"PK\x01\x02", directory + i) for i in (0, 1))
    extra = b""
    for i in range(20):
        extra += content[first:second].replace(b"/key", f"/k{i:02}".encode())
    end = content.index(b"PK\x05\x06")
    count, size = 25, end - directory + len(extra)
    return (content[:end] + extra + b"PK\x05\x06\0\0\0\0"
            + count.to_bytes(2, "little") * 2 + size.to_bytes(4, "little")
            + directory.to_bytes(4, "little") + b"\0\0")


@pytest.mark.parametrize("content", [
    make_zip(LOGIN_FILES, b"\0" * 10 ** 6, zipfile.ZIP_DEFLATED),
    make_zip(LOGIN_FILES, b"datos", zipfile.ZIP_BZIP2),
    damaged(make_zip(LOGIN_FILES, b"abc" * 100, zipfile.ZIP_DEFLATED), 44),
    damaged(make_zip(LOGIN_FILES), 50),
    duplicated(),
    overlapped(),
    *[make_zip([n for n in LOGIN_FILES if n != name]) for name in LOGIN_FILES],
    make_zip([*LOGIN_FILES, "other/main"]),
    make_zip([f"{USER}/.keys/{USER}_salt"]),
], ids=["zeros", "bzip2", "damaged deflate", "damaged", "duplicated", "overlapped",
        *["without " + name.rsplit("/")[-1] for name in LOGIN_FILES],
        "another user", "only keys"])
def test_unsafe_or_incomplete_backup_keeps_local_data(
        vault, drive, vaults_dir, content):
    drive.files["id"] = content
    before = snapshot(vaults_dir.parent)
    with pytest.raises(BackupError):
        vault.load_backup_from_google_drive(lambda date: True)
    assert snapshot(vaults_dir.parent) == before


def test_compressed_backup_is_rejected_without_reading_it():
    content = make_zip(LOGIN_FILES, b"\0" * 5 * 10 ** 7, zipfile.ZIP_DEFLATED)
    tracemalloc.start()
    try:
        with pytest.raises(BackupError):
            BackupManager._unpack(content)
        assert tracemalloc.get_traced_memory()[1] < 10 ** 6
    finally:
        tracemalloc.stop()


def test_too_large_backup_is_not_downloaded(vault, drive, monkeypatch):
    vault.upload_backup()
    vault.create_container("nuevo")
    drive.sizes = dict.fromkeys(drive.files, backup.MAX_BACKUP_SIZE + 1)
    drive.files = dict.fromkeys(drive.files, b"")   # Another error if it is downloaded
    with pytest.raises(BackupError, match="too large"):
        vault.load_backup_from_google_drive(no_confirm)


def test_backup_that_could_not_be_restored_is_not_uploaded(
        vault, drive, vaults_dir, monkeypatch):
    vault.upload_backup()
    before = dict(drive.files)
    key = vaults_dir / USER / "key"
    content = key.read_bytes()
    key.unlink()
    with pytest.raises(BackupError, match="'test_user'.*key"):
        vault.backup_to_google_drive(lambda date: True)
    key.write_bytes(content)
    monkeypatch.setattr(backup, "MAX_BACKUP_SIZE", 1000)
    with pytest.raises(BackupError, match="too large"):
        vault.backup_to_google_drive(lambda date: True)
    assert drive.files == before


def test_unfinished_registrations_are_not_data(vault, drive, vaults_dir):
    """Previous versions could leave a folder with only some of the keys, also
    inside a backup. It must not prevent using the data of the others."""
    keys = vaults_dir / "ana" / ".keys"
    keys.mkdir(parents=True)
    (keys / "ana_salt").write_bytes(b"x" * 16)
    files = {**BackupManager(str(vaults_dir))._walk_local_files(),
             "ana/.keys/ana_salt": b"x" * 16}
    drive.files["id"] = BackupManager._pack(files)
    vault.create_container("nuevo")
    assert vault.load_backup_from_google_drive(lambda date: True) == "restored"
    assert [p.name for p in vaults_dir.iterdir()] == [USER]
    vault.login(USER, PASSWORD)
    assert [c.name for c in vault.list_containers()] == ["correo"]


def test_failed_swap_recovers_local_data(vault, drive, vaults_dir, monkeypatch):
    vault.upload_backup()
    vault.create_container("nuevo")
    before = snapshot(vaults_dir.parent)
    rename = os.rename

    def fail(source, target):
        if source.endswith("new"):
            raise OSError("disco lleno")
        rename(source, target)

    monkeypatch.setattr(backup.os, "rename", fail)
    with pytest.raises(BackupError, match="disco lleno"):
        vault.load_backup_from_google_drive(lambda date: True)
    assert snapshot(vaults_dir.parent) == before


def test_errors_never_announce_success(vault, drive, monkeypatch, capsys):
    monkeypatch.setattr("time.sleep", lambda s: None)   # Retries of the client
    for error, text in [(403, "motivo"), (500, "500"),
                        (httplib2.ServerNotFoundError("sin red"), "sin red")]:
        drive.fail_with = error
        for option in ("7", "8"):
            assert pycryptovault.run_menu_option(option, vault)
            output = capsys.readouterr().out
            assert output.startswith("Error:") and text in output
            assert "success" not in output

    drive.fail_with = None
    assert pycryptovault.run_menu_option("8", vault)
    assert "No backup found" in capsys.readouterr().out


def test_restoring_from_the_menu_ends_the_session(vault, drive, monkeypatch, capsys):
    vault.upload_backup()
    vault.create_container("nuevo")
    answers = ["8", "y"]
    monkeypatch.setattr("builtins.input", lambda prompt: answers.pop(0))
    pycryptovault.menu_user(vault)
    assert vault.user is None
    assert "login again" in capsys.readouterr().out


def test_cli_restores_without_login_only_if_there_is_no_data(
        vault, drive, vaults_dir, monkeypatch, capsys):
    vault.upload_backup()
    prompts = []

    def ask(prompt):
        prompts.append(prompt)
        return "incorrecta"

    monkeypatch.setattr("sys.argv", ["pycryptovault.py", "-u", USER,
                                     "load-backup-from-google-drive"])
    monkeypatch.setattr(pycryptovault, "getpass", ask)
    pycryptovault.main()
    assert prompts and "Login failed" in capsys.readouterr().out

    os.rename(vaults_dir, vaults_dir.parent / "perdida")
    prompts.clear()
    pycryptovault.main()
    assert not prompts and "restored" in capsys.readouterr().out


### Login: uses the real library with a local server

@pytest.fixture
def google(google_files, monkeypatch):
    """A server that acts as Google and a browser that accepts the access."""
    state = {"tokens": [], "answer": "code=codigo", "revoked": False, "opened": []}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
            state["tokens"].append(body)
            revoked = state["revoked"] and body["grant_type"] == ["refresh_token"]
            data = {"error": "invalid_grant"} if revoked else {
                "access_token": "acceso", "refresh_token": "renovar",
                "expires_in": 3600, "token_type": "Bearer",
                "scope": backup.SCOPES[0]}
            self.send_response(400 if revoked else 200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(data).encode())

        def log_message(self, *args): pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    class Browser:
        def open(self, url, **kwargs):
            query = parse_qs(urlparse(url).query)
            state["opened"].append(query)
            answer = (f"{query['redirect_uri'][0]}?state={query['state'][0]}"
                      f"&{state['answer']}")
            if state["answer"]:
                threading.Thread(target=lambda: urllib.request.urlopen(answer).read(),
                                 daemon=True).start()

    # When refreshing, the library ignores the "token_uri" of the client
    monkeypatch.setattr("google.oauth2.credentials._GOOGLE_OAUTH2_TOKEN_ENDPOINT",
                        f"http://127.0.0.1:{server.server_port}/token")
    monkeypatch.setenv("OAUTHLIB_INSECURE_TRANSPORT", "1")
    monkeypatch.setattr(backup, "LOGIN_TIMEOUT", 8)     # Never minutes in a test
    monkeypatch.setattr("webbrowser.get", lambda using=None: Browser())
    (google_files / "client.json").write_text(json.dumps({"installed": {
        "client_id": "id-de-prueba", "client_secret": "valor-de-prueba",
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": f"http://127.0.0.1:{server.server_port}/token",
        "redirect_uris": ["http://localhost"]}}))
    yield state
    server.shutdown()
    server.server_close()


def test_login_is_saved_and_reused(google, google_files, tmp_path):
    credentials = google_files / "credentials.json"
    credentials.write_text("formato antiguo")
    credentials.chmod(0o644)

    manager = BackupManager(str(tmp_path / "vaults"))
    manager.link_account()
    assert manager.drive
    assert stat.S_IMODE(credentials.stat().st_mode) == 0o600
    request, = google["opened"]
    assert request["scope"] == ["https://www.googleapis.com/auth/drive.file"]
    assert request["code_challenge_method"] == ["S256"]

    BackupManager(str(tmp_path / "vaults")).link_account()
    assert len(google["opened"]) == 1   # The browser is not opened again
    assert google["tokens"][-1]["grant_type"] == ["refresh_token"]

    google["revoked"] = True            # Access revoked or expired
    BackupManager(str(tmp_path / "vaults")).link_account()
    assert len(google["opened"]) == 2


@pytest.mark.parametrize("answer, message", [
    ("error=access_denied", "access_denied"), ("", "in time")])
def test_rejected_or_abandoned_login(google, google_files, monkeypatch, answer, message):
    monkeypatch.setattr(backup, "LOGIN_TIMEOUT", 1)
    google["answer"] = answer
    with pytest.raises(BackupError, match=message):
        BackupManager("").link_account()
    assert not (google_files / "credentials.json").exists()


def test_login_canceled_before_it_starts(google, google_files, tmp_path):
    google["answer"] = ""
    manager = BackupManager(str(tmp_path / "vaults"))
    manager.cancel_login()      # While it was waiting for its turn
    start = time.monotonic()
    with pytest.raises(LoginCanceledError):
        manager.link_account()
    assert time.monotonic() - start < 5
    assert not google["opened"] and not manager.drive

    google["answer"] = "code=codigo"
    manager.link_account()      # It does not affect the next one
    assert manager.drive and len(google["opened"]) == 1


def test_login_canceled_when_it_was_about_to_end(google, google_files, tmp_path):
    manager = BackupManager(str(tmp_path / "vaults"))
    login = manager._login

    def cancel_at_the_end():
        credentials = login()
        manager.cancel_login()
        return credentials

    manager._login = cancel_at_the_end
    with pytest.raises(LoginCanceledError):
        manager.link_account()
    assert not manager.drive and not (google_files / "credentials.json").exists()


def test_client_secrets_problems_are_explained(google_files, vaults_dir, capsys):
    pycryptovault.run_drive_action(PyCryptoVault().link_google_drive, "completado")
    output = capsys.readouterr().out
    assert "Google Drive Setup" in output
    assert "completado" not in output

    (google_files / "client.json").write_text("{}")
    with pytest.raises(DriveNotConfiguredError):
        BackupManager("").link_account()


### Old data that cannot be deleted after restoring
@pytest.fixture
def undeletable(monkeypatch):
    rmtree = shutil.rmtree

    def fail(path, ignore_errors=False, **kwargs):
        if not ignore_errors:
            raise OSError("read-only")

    monkeypatch.setattr(backup.shutil, "rmtree", fail)
    yield
    monkeypatch.setattr(backup.shutil, "rmtree", rmtree)


def test_old_data_left_after_restoring_is_reported(
        vault, drive, vaults_dir, undeletable, monkeypatch, capsys):
    vault.upload_backup()
    vault.create_container("nuevo")
    answers = ["8", "y"]
    monkeypatch.setattr("builtins.input", lambda prompt: answers.pop(0))
    pycryptovault.menu_user(vault)
    output = capsys.readouterr().out
    folder, = vaults_dir.parent.glob(".restore-*")
    assert "restored" in output and str(folder) in output and "Error" not in output
    assert "login again" in output and not answers
    assert vault.user is None
    vault.login(USER, PASSWORD)
    assert [c.name for c in vault.list_containers()] == ["correo"]
