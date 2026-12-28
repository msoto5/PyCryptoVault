import io
import logging
import os
import shutil
import socket
import tempfile
import threading
import webbrowser
import zipfile
import zlib
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from urllib.parse import urlparse

import httplib2
from google.auth.exceptions import GoogleAuthError, RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow, WSGITimeoutError
from googleapiclient.discovery import build
from googleapiclient.errors import Error as GoogleApiError, HttpError
from googleapiclient.http import MediaIoBaseUpload
from oauthlib.oauth2 import OAuth2Error

from locking import data_lock

_SRC_DIR = os.path.dirname(os.path.abspath(__file__))
CLIENT_SECRETS_PATH = os.path.join(_SRC_DIR, "client_secrets.json")
CREDENTIALS_PATH = os.path.join(_SRC_DIR, "credentials.json")

# Only gives access to the files created by this application
SCOPES = ["https://www.googleapis.com/auth/drive.file"]
LOGIN_TIMEOUT = 300     # Seconds to accept the access in the browser
MAX_BACKUP_SIZE = 100 * 2 ** 20     # It is read in memory. Vaults are much smaller
RETRIES = 3

# At INFO level this library prints the authorization code received from Google
logging.getLogger("google_auth_oauthlib.flow").setLevel(logging.WARNING)


class BackupError(Exception):
    """Raised when a Google Drive operation could not be completed."""


class DriveNotConfiguredError(BackupError):
    """Raised when the Google OAuth client file is missing or not valid."""


class LoginCanceledError(BackupError):
    """Raised when the user stops waiting for the browser."""

    def __init__(self):
        super().__init__("Google login was canceled.")


class OldDataLeftError(BackupError):
    """Raised when the backup has been restored, but the data that it has
    replaced could not be deleted. The session must end."""

    def __init__(self, folder, error):
        super().__init__("The backup has been restored, but the encrypted files "
                         f"that it has replaced are still in {folder}: {error}.")


@contextmanager
def _explain_errors():
    """Turns the errors of the Google libraries into BackupError."""
    try:
        yield
    except HttpError as e:
        raise BackupError(
            f"Google Drive rejected the request ({e.status_code}): {e.reason}"
        ) from e
    except GoogleAuthError as e:
        raise BackupError(f"Google Drive access failed: {e}") from e
    except (GoogleApiError, httplib2.HttpLib2Error, OSError) as e:
        raise BackupError(f"Could not connect to Google Drive: {e}") from e


@dataclass(frozen=True)
class SavedBackup:
    """The backup that is in Google Drive.

    Attributes:
        id (str): Its file.
        date (str): When it was made, in ISO format.
    """
    id: str
    date: str


@dataclass
class DownloadedBackup:
    """A backup that is different from the local data.

    Attributes:
        date (str): When it was made, in ISO format.
        files (dict): Its content.
        local_files (dict): The local data that it would replace.
    """
    date: str
    files: dict[str, bytes]
    local_files: dict[str, bytes]


class BackupManager:
    """Saves and restores the data of all the local users in Google Drive.

    The backup is a single zip file, so an interrupted upload never leaves a
    half-updated copy. The files inside are already encrypted by PyCryptoVault.
    """
    BACKUP_NAME = "pycryptovault-backup.zip"

    def __init__(self, data_dir):
        """
        Args:
            data_dir (str): The directory with one folder for each user.
        """
        self.data_dir = data_dir
        self.drive = None
        self._flow = None           # Only while waiting for the browser
        self._canceled = False

    ### Google Drive
    def link_account(self):
        """Links the Google Drive account, using the browser if needed.

        Raises:
            LoginCanceledError: If cancel_login is called before it ends, even
                if it was before it started.
        """
        try:
            with _explain_errors():
                credentials = self._load_credentials()
            is_new = not credentials
            if is_new:
                credentials = self._login()
            if self._canceled:
                raise LoginCanceledError()
            if is_new:
                self._save_credentials(credentials)
            self.drive = build("drive", "v3", credentials=credentials,
                               cache_discovery=False)
        finally:
            self._canceled = False      # The next one is not canceled

    @staticmethod
    def _load_credentials():
        """Returns the saved credentials, or None if they cannot be used."""
        try:
            credentials = Credentials.from_authorized_user_file(
                CREDENTIALS_PATH, SCOPES)
            # Always refreshed, to find out now if the access was revoked
            credentials.refresh(Request())
            return credentials
        except (FileNotFoundError, ValueError, RefreshError):
            return None

    def cancel_login(self):
        """Stops waiting for the browser. It is called from another thread.

        If there is no login running, it cancels the next one.
        """
        self._canceled = True
        if self._flow:
            threading.Thread(target=self._interrupt, args=[self._flow],
                             daemon=True).start()

    def _interrupt(self, flow):
        # The library cannot be canceled, but it stops waiting when something
        # connects to its local server without the answer of Google
        done = threading.Event()
        while self._flow is flow:
            with suppress(OSError, TypeError):
                address = urlparse(flow.redirect_uri)
                socket.create_connection((address.hostname, address.port), 1).close()
            done.wait(0.2)

    def _login(self):
        try:
            flow = InstalledAppFlow.from_client_secrets_file(
                CLIENT_SECRETS_PATH, SCOPES)
        except FileNotFoundError:
            raise DriveNotConfiguredError(
                f"Google Drive is not configured: {CLIENT_SECRETS_PATH} not "
                "found. See 'Google Drive Setup' in docs/user-manual.md."
            ) from None
        except ValueError as e:
            raise DriveNotConfiguredError(
                f"{CLIENT_SECRETS_PATH} is not a valid OAuth client file: {e}"
            ) from e

        try:
            webbrowser.get()
            has_browser = True
        except webbrowser.Error:
            has_browser = False     # The user can still open the printed URL

        self._flow = flow
        try:
            if self._canceled:
                raise LoginCanceledError()
            return flow.run_local_server(
                port=0, open_browser=has_browser, timeout_seconds=LOGIN_TIMEOUT,
                success_message="PyCryptoVault has received the answer. "
                                "You can close this window.")
        except WSGITimeoutError as e:
            if self._canceled:
                raise LoginCanceledError() from e
            raise BackupError("Google login was not completed in time.") from e
        # oauthlib raises a Warning if the granted permissions are different
        except (OAuth2Error, Warning, GoogleAuthError, OSError) as e:
            raise BackupError(f"Google login failed: {e}") from e
        finally:
            self._flow = None

    @staticmethod
    def _save_credentials(credentials):
        try:
            if os.path.exists(CREDENTIALS_PATH):
                os.remove(CREDENTIALS_PATH)
            # Only the owner can read the file
            fd = os.open(CREDENTIALS_PATH,
                         os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(credentials.to_json())
        except OSError as e:
            raise BackupError(f"Could not save the Google access: {e}") from e

    def _find_backup(self):
        """Returns the id and date of the most recent backup, or None."""
        if not self.drive:
            raise BackupError("Google Drive account not linked.")
        with _explain_errors():
            found = self.drive.files().list(
                q=f"name = '{self.BACKUP_NAME}' and trashed = false",
                orderBy="modifiedTime desc", pageSize=1,
                fields="files(id, modifiedTime, size)"
            ).execute(num_retries=RETRIES)["files"]
        return found[0] if found else None

    def find_backup(self):
        """Returns the SavedBackup that a new one would replace, or None."""
        found = self._find_backup()
        return SavedBackup(found["id"], found["modifiedTime"]) if found else None

    def upload_backup(self, replaces: SavedBackup = None):
        """Uploads the local data.

        Args:
            replaces: The previous backup, which the user has agreed to
                replace. Nothing is uploaded if it is not the current one.
        """
        files = self._read_local_files()
        if not files:
            raise BackupError("There is no local data to back up.")
        if problem := self._find_problem(files):
            raise BackupError("The local data has not been uploaded, because it "
                              f"could not be restored: {problem}.")
        content = self._pack(files)
        if len(content) > MAX_BACKUP_SIZE:
            raise BackupError("The local data is too large to back it up.")

        previous = self.find_backup()
        if previous != replaces:
            raise BackupError("The backup in Google Drive has changed meanwhile. "
                              "Nothing has been uploaded. Try again.")
        media = MediaIoBaseUpload(io.BytesIO(content),
                                  mimetype="application/zip", resumable=True)
        with _explain_errors():
            if previous:
                request = self.drive.files().update(
                    fileId=previous.id, media_body=media, fields="id")
            else:
                request = self.drive.files().create(
                    body={"name": self.BACKUP_NAME}, media_body=media,
                    fields="id")
            request.execute(num_retries=RETRIES)

    def save_backup(self, confirm):
        """Uploads the local data, asking before replacing another backup.

        Args:
            confirm: Function that receives the date of the previous backup and
                returns whether it can be replaced.

        Returns:
            str: "saved" or "canceled".
        """
        previous = self.find_backup()
        if previous and not confirm(previous.date):
            return "canceled"
        self.upload_backup(previous)
        return "saved"

    def download_backup(self):
        """Downloads the backup without changing the local data.

        Returns:
            DownloadedBackup: Or None if it is the same as the local data.
        """
        backup = self._find_backup()
        if not backup:
            raise BackupError("No backup found on Google Drive.")
        if int(backup.get("size", 0)) > MAX_BACKUP_SIZE:
            raise BackupError("The backup is too large to be valid.")
        with _explain_errors():
            content = self.drive.files().get_media(
                fileId=backup["id"]).execute(num_retries=RETRIES)

        files = self._unpack(content)
        local_files = self._read_local_files()
        if files == local_files:
            return None
        return DownloadedBackup(backup["modifiedTime"], files, local_files)

    def restore_backup(self, backup: DownloadedBackup):
        """Replaces the local data, unless it has changed since the download.

        Raises:
            OldDataLeftError: If it has been replaced, but the old one is still
                on the disk.
        """
        try:
            with data_lock(self.data_dir):
                # Another session may have saved something in the meantime
                if self._walk_local_files() != backup.local_files:
                    raise BackupError("The local data has changed meanwhile. "
                                      "Nothing has been restored. Try again.")
                self._replace_local_files(backup.files)
        except OSError as e:
            raise BackupError(f"Could not restore the backup: {e}") from e

    def load_backup(self, confirm):
        """Replaces the local data with the backup.

        Args:
            confirm: Function that receives the date of the backup and returns
                whether the local data, which is different, can be replaced.

        Returns:
            str: "restored", "unchanged" or "canceled".
        """
        backup = self.download_backup()
        if not backup:
            return "unchanged"
        if backup.local_files and not confirm(backup.date):
            return "canceled"
        self.restore_backup(backup)
        return "restored"

    ### Zip file
    @staticmethod
    def _pack(files: dict[str, bytes]) -> bytes:
        content = io.BytesIO()
        # Encrypted data cannot be compressed
        with zipfile.ZipFile(content, "w", zipfile.ZIP_STORED) as zip_file:
            for name, data in files.items():
                zip_file.writestr(name, data)
        return content.getvalue()

    @classmethod
    def _unpack(cls, content: bytes) -> dict[str, bytes]:
        """Returns the files, if they can be safely used to replace the data.

        Someone with access to the Google account can change the backup, so it
        is checked before reading it, and nothing unexpected is accepted.
        """
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as zip_file:
                entries = zip_file.infolist()
                # _pack does not compress, so nothing can be larger than the zip
                if (any(e.compress_type != zipfile.ZIP_STORED for e in entries)
                        or sum(e.file_size for e in entries) > len(content)
                        or len({e.filename for e in entries}) != len(entries)):
                    raise BackupError("The backup was not created by PyCryptoVault.")
                files = {e.filename: zip_file.read(e) for e in entries}
        except (zipfile.BadZipFile, NotImplementedError, RuntimeError,
                EOFError, ValueError, zlib.error) as e:
            raise BackupError(f"The backup is damaged: {e}") from e

        files = cls._without_unfinished(files)
        if problem := cls._find_problem(files) if files else "it is empty":
            raise BackupError("The backup does not contain valid PyCryptoVault "
                              f"data: {problem}.")
        return files

    @classmethod
    def _find_problem(cls, files) -> str | None:
        """Explains why these files are not the data of some users that can log
        in, or returns None if they are."""
        for name in files:
            if not cls._is_valid_name(name):
                return f"unexpected file {name!r}"
        for user in {name.split("/")[0] for name in files}:
            for name in ("key", "main", f".keys/{user}_salt",
                         f".keys/{user}_private_key"):
                if f"{user}/{name}" not in files:
                    return f"the user {user!r} does not have the file {name!r}"
        return None

    @staticmethod
    def _without_unfinished(files: dict[str, bytes]) -> dict[str, bytes]:
        """Ignores the users that only have the folder .keys. They were left by
        an interrupted registration of a previous version."""
        unfinished = ({name.split("/")[0] for name in files}
                      - {name.split("/")[0] for name in files
                         if "/.keys/" not in name})
        return {name: data for name, data in files.items()
                if name.split("/")[0] not in unfinished}

    @staticmethod
    def _is_valid_name(name: str) -> bool:
        """Accepts only 'user/file' and 'user/.keys/file', so that nothing can
        be written outside of the data directory."""
        parts = name.split("/")
        if any(part in ("", ".", "..") or "\\" in part or ":" in part
               for part in parts):
            return False
        return len(parts) == 2 or (len(parts) == 3 and parts[1] == ".keys")

    ### Local data
    def has_local_data(self) -> bool:
        return bool(self._read_local_files())

    def _read_local_files(self) -> dict[str, bytes]:
        with data_lock(self.data_dir):
            return self._walk_local_files()

    def _walk_local_files(self) -> dict[str, bytes]:
        """The data must be locked."""
        files = {}
        for folder, _, names in os.walk(self.data_dir):
            for name in names:
                if name.startswith(".tmp-"):    # Left by an interrupted save
                    continue
                path = os.path.join(folder, name)
                relative = os.path.relpath(path, self.data_dir)
                with open(path, "rb") as f:
                    files[relative.replace(os.sep, "/")] = f.read()
        return self._without_unfinished(files)

    def _replace_local_files(self, files: dict[str, bytes]):
        """Writes the new data in another folder and then swaps them, so the
        current data is kept if anything fails. The data must be locked."""
        parent = os.path.dirname(self.data_dir)
        os.makedirs(parent, mode=0o700, exist_ok=True)
        # mkdtemp creates the folder with permissions 0700
        temp_dir = tempfile.mkdtemp(dir=parent, prefix=".restore-")
        new_dir = os.path.join(temp_dir, "new")
        old_dir = os.path.join(temp_dir, "old")
        try:
            os.mkdir(new_dir, 0o700)
            for name, data in files.items():
                path = os.path.join(new_dir, *name.split("/"))
                folder = new_dir
                for part in name.split("/")[:-1]:
                    folder = os.path.join(folder, part)
                    os.makedirs(folder, mode=0o700, exist_ok=True)
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())

            if os.path.exists(self.data_dir):
                os.rename(self.data_dir, old_dir)
            os.rename(new_dir, self.data_dir)
        except BaseException:
            if os.path.exists(old_dir) and not os.path.exists(self.data_dir):
                os.rename(old_dir, self.data_dir)
            shutil.rmtree(temp_dir, ignore_errors=True)
            raise
        try:
            shutil.rmtree(temp_dir)
        except OSError as e:
            raise OldDataLeftError(temp_dir, e) from e
