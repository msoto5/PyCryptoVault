# Development notes

## Architecture

```mermaid
flowchart TD
    User([Terminal]) <--> Client["pycryptovault.py<br/>menu, commands and screens"]
    Desktop([Desktop]) <--> Window["pycryptovault_gui.py and gui/<br/>window"]
    Window --> PyCryptoVault
    Window --> Session
    Window --> Passwords
    Window --> Clipboard
    Client --> PyCryptoVault
    Client --> Session["session.py"]
    Client --> Passwords["passwords.py"]
    Client --> Clipboard["clipboard.py"]
    subgraph app [vault_app.py]
        PyCryptoVault --> AuthSystem
        PyCryptoVault --> VaultFileManager
        AuthSystem --> VaultFileManager
    end
    AuthSystem --> CryptoManager
    PyCryptoVault --> CryptoManager
    PyCryptoVault --> BackupManager
    VaultFileManager --> CryptoManager["CryptoManager<br/>cipher.py"]
    VaultFileManager <--> Files[("~/.local/share/pycryptovault/vaults")]
    BackupManager["BackupManager<br/>backup.py"] <--> Files
    BackupManager <--> Drive[(Google Drive)]
```

| File | Contents |
| --- | --- |
| [`pycryptovault.py`](../src/pycryptovault.py) | The client: menu, commands and `curses` screens. It only uses the application through the `PyCryptoVault` class |
| [`pycryptovault_gui.py`](../src/pycryptovault_gui.py) and [`gui/`](../src/gui) | The graphical client. Like the terminal one, it only uses the `PyCryptoVault` class |
| [`session.py`](../src/session.py) | The rules that are the same for every client: inactivity time, login attempts, errors explained to the user and deletion of the Google Drive access |
| [`vault_app.py`](../src/vault_app.py) | `PyCryptoVault`, the interface for clients; `AuthSystem`, registration and login; `VaultFileManager`, reading and writing files; `User`, the keys of the current user |
| [`models.py`](../src/models.py) | `Secret`, `ContainerInfo` and `ContainerManager`, the index of containers |
| [`cipher.py`](../src/cipher.py) | `CryptoManager`, all the cryptography, based on the `cryptography` library |
| [`passwords.py`](../src/passwords.py) | `generate_password`, the random password generator |
| [`clipboard.py`](../src/clipboard.py) | `Clipboard`, which copies secrets for a few seconds. It is also run as a separate process |
| [`locking.py`](../src/locking.py) | `data_lock`, which gives access to the local data to one session at a time |
| [`watch.py`](../src/watch.py) | `SessionWatch`, which notices if the computer has been locked or suspended |
| [`paths.py`](../src/paths.py) | Where the data is, following the XDG specification |
| [`migration.py`](../src/migration.py) | `migrate`, which moves the data of version 1.0. Both clients call it before anything else |
| [`appimage.py`](../src/appimage.py) | The start of the AppImage: opens one of the clients, or adds the program to the applications menu |
| [`backup.py`](../src/backup.py) | `BackupManager`, the backup to Google Drive with the official Google libraries |

### Data model

```mermaid
classDiagram
    class PyCryptoVault
    class User {
        username: str
        key: bytes
        private_key: RSAPrivateKey
    }
    class ContainerManager {
        containers: dict[id, ContainerInfo]
        name_index: dict[name, id]
    }
    class ContainerInfo {
        id: str
        name: str
        key: bytes
    }
    class Secret {
        name: str
        data: str
    }
    class BackupManager {
        data_dir: str
        drive: Resource
    }
    PyCryptoVault --> "0..1" User : user
    PyCryptoVault --> "0..1" ContainerManager : c_manager
    PyCryptoVault --> "0..1" BackupManager : backup_manager
    ContainerManager --> "*" ContainerInfo : containers
    ContainerInfo ..> "*" Secret : stored in its file
```

## Files on disk

Each user has a folder in `VaultFileManager.DATA_PATH`, which by default is `~/.local/share/pycryptovault/vaults`:

```text
~/.local/share/pycryptovault/vaults/<username>/
├── .keys/
│   ├── <username>_salt          Random salt for PBKDF2
│   ├── <username>_private_key   RSA key, encrypted with the password key
│   └── <username>_public_key
├── key                          User key: signature + RSA-OAEP ciphertext
├── main                         Index with the name and key of each container
└── <container id>               One file for each container, with its secrets
```

Next to `vaults` there is an empty file called `lock`, used to [coordinate the sessions](#simultaneous-sessions).

`main` and the containers are JSON encrypted with AES-256-GCM. The file starts with the 12-byte nonce, followed by the ciphertext and its tag.

### Login

1. Check that the user exists and read the salt. If any of the files is missing, the error says which one. The public key is not needed.
2. Derive the password key with PBKDF2.
3. Decrypt the RSA private key. If it fails, the password is wrong.
4. Verify the signature of `key` and decrypt it to get the user key.
5. Decrypt `main` and load the index of containers.

Opening a container uses its key from the index. Everything is decrypted in memory and never written to disk as plain text.

## Design decisions

### Encryption

- **AES-GCM instead of AES-CBC.** The first version used CBC, which does not detect changes, and reused the same key and IV on every save. GCM authenticates the data, and a new nonce is generated every time.
- **Files bound to their context.** The type of file and the username or container id are authenticated with each file, so an attacker cannot swap two valid files.
- **A signed user key.** Anyone can encrypt with a public key. Without the signature, someone with write access could replace `key` and `main` with their own.
- **One key for each container.** Exposing one container key does not expose the others.
- Argon2id would resist attacks with GPUs better than PBKDF2. It is a possible improvement.

### Files

- Files have permissions `0600` and folders `0700`.
- A file is written to a temporary copy and then replaced, so an interrupted save keeps the previous version.
- A new user is created in another folder and moved at the end, so they are never left half created. A user exists if their folder exists, even if files are missing: registering them again would destroy the keys of their containers. Only a folder that has nothing but `.keys`, left by an interrupted registration of a previous version, is replaced.
- The file name is the container id and never the name chosen by the user, which could contain `../`.

### Moving the data of version 1.0

- Version 1.0 kept the data inside the project folder, so a new copy of the program did not find it, and deleting the folder deleted the data. Now it is moved to the folder of the user, before the login.
- In the same disk the folder is renamed, so it is never half moved. Between two disks it is copied, saved and compared, and only then the old one is hidden and deleted. If the program is interrupted, the data is always complete in one of the two places.
- Data is never merged or replaced. If there is some in both places, only a warning is shown.
- If it fails, the program does not continue: an empty vault would look like lost data, and a new user could be created in it.
- Both folders are locked meanwhile, so a session of version 1.0 cannot be writing.

### Simultaneous sessions

- The same user can have several sessions open. Each operation locks the data, reads the index again, makes the change and releases the lock. Without reading it again, a session would save its old index and the keys of the containers created by the others would be lost.
- The lock is held for milliseconds, and never while waiting for the user or the network. After 5 seconds without getting it, the operation is canceled with an error.
- It uses `flock`, so the system releases it if the program ends unexpectedly. It may not work in network folders, or in folders synchronized between computers.
- There is one lock for all the users, outside of `vaults`, because restoring a backup replaces that whole folder.
- When restoring, the data is compared again after the confirmation. If another session has changed it meanwhile, nothing is restored.
- A user is deleted by moving their folder first, so they are never left half deleted.
- When deleting a container, the index is saved before deleting the file, so it never points to a missing file.

### Client

- Secrets are written, viewed and edited in a `curses` screen that is wiped when closed, so they do not stay in the terminal history. Only the selected secret can be revealed. An external editor would write the secret to a temporary file.
- Random passwords use the `secrets` module and go straight into the secret, without being shown. A password without all the selected types of characters is discarded whole, instead of forcing a character in some position, so that all the valid ones are equally likely.
- The menu closes after 3 failed logins, and sessions after 5 minutes without activity. The timer only runs while waiting for the user, so it never interrupts a save.
- While waiting for the user, it checks every 2 seconds if the computer has been suspended, by comparing two clocks, or locked, by asking `systemd-logind` with `busctl`. The first answer after waking up is not used. It does not delay the suspension, so the keys may be saved to the disk when hibernating: encrypt the disk to avoid it.
- `Ctrl+Z` is ignored during a session, and while the password is being checked, because a stopped process does not run its timer, and `curses` draws the last screen again when it continues. `SIGSTOP` cannot be ignored.
- `SIGTERM` and `SIGHUP`, which arrives when the terminal is closed, end the program at once if it is waiting for the user, or when the current operation ends. All the waits are inside `ending.while_waiting()`. A signal that arrives just before a wait starts would not be noticed until it ends, so another thread repeats it.
- The limit of 3 attempts does not stop someone who has copied the files. PBKDF2 and a good password do.
- Secrets are edited and deleted by comparing their content, not their position. If another session has changed the container, the wrong secret is not modified.

### Graphical interface

- It uses PySide6 (Qt), which is only needed for the window: its requirements are in a separate file.
- The operations run one by one in another thread, so the window does not freeze. While something is being saved the window is disabled, and closing it waits until it ends. Then the user sees the result before it closes, and if a dialog could not be saved the window stays open to keep what was written. If the system asks the program to end, with a signal, it does not wait for the user: errors go to the standard error output, with exit code 1.
- The inactivity time does not run during an operation, and includes the time the computer is suspended. The first key after the time is over closes the session instead of being used.
- Locking the screen or suspending the computer closes the session at once. `systemd-logind` tells it, and waits for the keys to be forgotten before suspending, so they are not saved to the disk when hibernating. A save in progress ends first. The change can be in the session of another user, so it asks `systemd-logind` about its own. If there is no answer in one second, it closes the session.
- Only one secret can be visible. It is hidden when choosing another one, and when the window is minimized. On Wayland a program is not told that it has been minimized, so it is also hidden when the window stops being drawn. The same happens to what is being written in a dialog, which is not lost.
- The visible content cannot be selected, because on Linux that copies it to a second clipboard (the primary selection) which is never cleared.
- When writing a secret, the visible field gives nothing to the clipboard of Qt, so selecting, dragging or `Ctrl+C` cannot leave a copy that is not cleared. Copying always uses `clipboard.py`. While the content is hidden, Qt does not allow copying it.
- The dialogs stay open until the data has been saved. If it fails, what has been written is kept.
- To restore a backup, it is downloaded first and the user is asked afterwards, with nothing running, so the inactivity time also counts while asking.
- The access to Google Drive never outlives the session. Without a session, it is deleted when a restore from the login page fails or is canceled, and when the screen is locked.
- Waiting for the browser can be canceled, and it is canceled when the computer is locked. The Google library does not support it, so PyCryptoVault connects to its local server to end the wait.
- Texts are never interpreted as HTML, and control characters are shown escaped.
- The window has the look of the system, light or dark, with its accent color for the main action. `gui/style.py` has everything else: icons, colors and small widgets. The colors are adjusted until they have the contrast of WCAG 2 AA (4.5), and nothing is told only with a color. The icons are from [Lucide](https://lucide.dev), version 1.96.0, and their [license](../src/gui/icons/LICENSE) is next to them.
- The requirements of the username and the password are in `AuthSystem`, with the function that checks each one, so the text and the check cannot differ.
- There is one window for each data folder. A lock file, which the system releases if the program ends, decides which one is the first. The next ones ask it to show itself through a local socket that only the user can open.
- An unexpected error is shown and closes the program, so it never continues in an unknown state. The session is closed before showing it, because there may be nobody at the computer. It includes the errors in the code that receives the answers, which Qt would only print. If the access to Google Drive cannot be deleted when closing, the window ends anyway, and the program says it before returning an error code. A failed write, for example with a full disk, is an expected error: the dialog stays open and can be tried again.

### AppImage

[`packaging/build_appimage.sh`](../packaging/build_appimage.sh) creates it in `dist/`, and [`check_appimage.py`](../packaging/check_appimage.py) uses the result as a user would do, with a virtual screen:

```bash
packaging/build_appimage.sh 1.2.0
packaging/check_appimage.py dist/PyCryptoVault-1.2.0-x86_64.AppImage
```

- It includes a normal Python instead of using PyInstaller, because the clipboard process is started with `sys.executable`. It is the one of [python-build-standalone](https://github.com/astral-sh/python-build-standalone), which works in any folder.
- Everything that is downloaded is in [`downloads.txt`](../packaging/downloads.txt), with its version and SHA-256. The Python packages are the ones in `requirements-gui.txt`. **Dependabot does not update `downloads.txt`**: look for a new version of Python 3.13 before each release, because OpenSSL and SQLite are inside it.
- An AppImage is mounted while the program that opened it is running, but the clipboard is cleared after closing PyCryptoVault. Without its files, the clipboard process could not run `xclip` to replace the secret, and GNOME would keep it. For that reason that process inherits the descriptor that keeps the AppImage mounted.
- It includes `xclip` and some X11 libraries that Qt needs and that a desktop may not have. The rest, such as `libEGL` and `fontconfig`, are in every desktop, and have to be the ones of the system to work with its graphics driver and its fonts. `xclip` is the one of the system if it is installed.
- `libxkbcommon-x11` only works with its own version of `libxkbcommon`: Qt crashed when one was included and the other was the one of the system. Both are included, and only used on X11 if the system does not have the first one.
- The parts of Qt, Python and the Google library that are not used are removed. If the window starts to use another module of Qt, add it to the script.
- Only the files in git are included, so private files in the project folder cannot end in it.
- `--install` copies the program to `~/.local/bin`, so that the menu works after deleting the download. It never replaces or deletes something that is not an AppImage.
- `xclip` has the GPL license, so its source code is published in the same release. [`THIRD_PARTY.md`](../packaging/THIRD_PARTY.md) lists the other licenses.
- It needs glibc 2.34 or later, from 2021, because of the Qt packages.

### Memory

- The secrets and the keys are in the memory of the program. If it crashes, the system could save all of it to the disk, so every process sets the limit of the core dumps (`RLIMIT_CORE`) to 1 byte before asking for a password. It is not 0 because Linux ignores that when the dumps are sent to a program such as `apport`, on Ubuntu, but with 1 it does not send them.

### Clipboard

- In the terminal it is off by default (`--clipboard`), because other programs can read the clipboard.
- A separate process owns the clipboard and clears it, so it is cleared even if PyCryptoVault is closed or killed, at any moment. If that process is asked to end, it clears the clipboard first. The time includes the time the computer is suspended.
- Stopping `xclip` is not enough: GNOME keeps the last text when the program that offered it ends. The text is replaced with an empty one, but only if the clipboard still has the secret.
- The secret goes through a pipe. Command arguments are visible to other users, and `wl-copy` writes its input to a file in `/tmp`, so `xclip` is also used on Wayland, through XWayland.
- WSL is rejected, because clearing the clipboard of Windows has not been tested.

### Backup

- The backup is a single zip with the encrypted data of all the local users, so an interrupted upload never leaves a mixed copy.
- Replacing the previous backup always asks first, showing its date: on a new computer it could be the only copy of the data. Nothing is locked while asking, so before uploading it checks that the backup is still the one that was shown.
- Only the `drive.file` permission is requested: the application cannot see the rest of the Drive.
- When restoring, file names that could leave the data folder are rejected. So are backups that are too large, compressed or with repeated files, which PyCryptoVault never creates, and those without the files that each user needs to log in. All of it is checked before replacing anything. For the same reason, local data that could not be restored is not uploaded.
- Folders with only `.keys`, left by an interrupted registration of a previous version, are not included in the backup and are ignored when restoring.
- The new data is written apart and swapped at the end, so an error keeps the current data. If the replaced data cannot be deleted, the error says in which folder it is, and the session ends as usual.
- The session ends after restoring, because the keys in memory may not match the restored files.
- On a computer without data, the backup can be restored without a PyCryptoVault login, because there are no users yet.
- Someone with access to the Google account can see the user names and the number of containers, or replace the backup with an old one. To read the secrets they would have to guess the PyCryptoVault password.

The general limitations are listed in the [README](../README.md#what-it-does-not-protect-against).

## Tests

The tests are in [`tests/`](../tests) and use a temporary folder instead of the real data. `conftest.py` changes `XDG_DATA_HOME`, also for other processes, and where the data of version 1.0 is looked for: a test that runs a client from another process has to change `paths.PROJECT_ROOT` too, or it could move the data of whoever runs it. [`tests/fixtures/test_user`](../tests/fixtures/test_user) is a vault created in advance, with a test password, which checks that library updates do not prevent opening existing vaults. If the file format changes on purpose, it must be created again.

The clipboard tests use a virtual screen, never the real clipboard. They need `xclip` and `Xvfb` (`sudo apt install xclip xvfb`), and are skipped without them. GitHub Actions installs both.

The window is tested without a screen, with the `offscreen` platform of Qt. The test of the primary selection uses `Xvfb`, and the ones of the screen lock use a private bus with an imitation of `systemd-logind`, which needs `dbus-daemon`. They are skipped without them.

Google Drive is replaced by a server in memory, but the Google client library is the real one.

## Releases

The versions are like `v1.2.3`: the first number changes if existing vaults or scripts need changes, the second one with new features, and the third one with fixes. To publish one, with `main` up to date and its tests passed:

```bash
git tag -a v1.2.3 -m "PyCryptoVault v1.2.3"
git push origin v1.2.3
```

[`release.yml`](../.github/workflows/release.yml) runs the tests again, checks that the tag is in `main`, [creates the AppImage](../.github/workflows/appimage.yml) and checks that it works, and publishes the release, with [the same introduction](../.github/release-notes.md) for all of them and the list of pull requests. GitHub adds the source code. If something fails, nothing is published.

## Possible improvements

- Clipboard on WSL and on more Wayland desktops.
- Other cloud services, such as OneDrive.
- Export and import a single container.
- Updating the AppImage from the window.
