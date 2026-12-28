# User manual

Install PyCryptoVault as explained in the [README](../README.md#installation). This manual uses the commands of the source code: activate the virtual environment and go to the `src` folder. With the AppImage, see [its section](#appimage). PyCryptoVault has a [window](#graphical-interface), and can also be used in the terminal in two ways:

```bash
python pycryptovault.py                       # Interactive menu
python pycryptovault.py -u alice <command>    # A single command
```

If `-u` is not given, commands ask for the username. All of them ask for the password, which is not shown while typing.

## AppImage

The AppImage has the window and the terminal client. After `--install`, the command is `pycryptovault`. Without installing it, use the name of the file:

```bash
pycryptovault                        # Window
pycryptovault --terminal             # Interactive menu
pycryptovault -u alice <command>     # The same commands as python pycryptovault.py
pycryptovault --version
```

`--install` does not need `sudo`: it copies the file to `~/.local/bin`, and adds an entry to the applications menu. You can delete the downloaded file afterwards. If the terminal does not find `pycryptovault`, log out and in again, because some systems only use that folder if it already existed.

- **To update**, close PyCryptoVault, download the new file and run it with `--install`. It does not update itself, and the libraries inside it only change with a new version, so follow the [releases](https://github.com/msoto5/PyCryptoVault/releases).
- **To remove it**, run `pycryptovault --uninstall`. [Your data](#where-your-data-is) is kept.
- **To check the download**, save `SHA256SUMS` from the release in the same folder and run `sha256sum --check --ignore-missing SHA256SUMS`.

If it says that it cannot be mounted, FUSE is missing or not allowed. Install it (`sudo apt install fuse3` on Debian and Ubuntu), or run the file with `--appimage-extract-and-run`. It also happens in the terminal of programs installed as a snap, such as VS Code: use the one of the system.

## Commands

| Command | Menu option | Description |
| --- | --- | --- |
| `register` | Register | Create a user |
| `search-container [search]` | 1 | List all the containers, or find one |
| `create-container <name>` | 2 | Create a container |
| `show-container <search> [--print]` | 3 | View, edit and delete its secrets |
| `add-secret <search>` | 4 | Add a secret |
| `generate-secret <search> <name> [options]` | 4, with `Ctrl+G` | Add a secret with a random password |
| `delete-container <search> [--yes]` | 5 | Delete a container and its secrets |
| `link-google-drive` | 6 | Give access to Google Drive |
| `backup-to-google-drive [--yes]` | 7 | Upload a backup |
| `load-backup-from-google-drive` | 8 | Restore the backup |
| `delete-user [--yes]` | 9 | Delete the user and all their containers |

`<search>` is the name or the ID of a container. If the name of a container is the ID of another one, the ID has priority. `--yes` skips the confirmation, for use in scripts.

## Users and sessions

- The username can contain letters, numbers, `_` and `-`, and cannot start with a number.
- The password needs at least 10 characters, with a lowercase letter, an uppercase letter, a digit and a special character. It cannot contain the username.
- **The password cannot be recovered.** If you forget it, the secrets are lost.
- If a file needed to log in is missing, PyCryptoVault says which one, and the user cannot be registered again, because that would destroy the rest of their data. To recover it from the [backup](#backup-and-restore), move the folder `vaults` of [your data](#where-your-data-is) to another place and restore the backup as on a new computer. It replaces the data of all the users.
- In the menu, the session closes after 5 minutes without activity, or when the screen is locked or the computer is suspended. The screen lock is only noticed with `systemd` and a desktop that tells it, such as GNOME or KDE Plasma. The program closes after 3 failed logins.
- During a session, `Ctrl+Z` does nothing: a stopped program could not close the session on time. PyCryptoVault cannot prevent another program from stopping it with the signal `SIGSTOP`. In that case the session closes as soon as it continues.
- To leave, use **Logout** to return to the start menu, or **Logout and exit**. `Ctrl+C` also exits safely.

### Several sessions at the same time

The same user can have several sessions open, for example in the window and in a terminal. If a secret has been changed or deleted in another session, PyCryptoVault shows an error instead of overwriting it. If the user has been deleted, the session closes.

Do not keep the data in a network folder or in one synchronized between computers: there PyCryptoVault cannot protect it from simultaneous changes.

## Containers and secrets

If you create a container with a name that already exists, PyCryptoVault adds `_2` to the new one.

`add-secret` opens a screen to write the name and the content of the secret. Press Enter to continue, `Esc` to cancel or `Ctrl+U` to clear the line.

### Random passwords

When writing the content of a secret, both to add it and to edit it, press `Ctrl+G` to generate a random password:

| Key | Action |
| --- | --- |
| Left / Right | Change the length by 1 |
| Down / Up | Change the length by 10 |
| `1` to `4` | Use or not lowercase letters, uppercase letters, digits and symbols |
| Enter | Generate the password and save the secret |
| `Esc` | Go back without generating it |

By default it has 20 characters of all the types. The length can be from 8 to 128, and the password has at least one character of each selected type. **When editing, it replaces the previous content, which cannot be recovered.**

The `generate-secret` command adds a new secret with a random password:

```bash
python pycryptovault.py -u alice generate-secret web github
python pycryptovault.py -u alice generate-secret web bank --length 12 --no-symbols
```

The other options are `--no-lowercase`, `--no-uppercase` and `--no-digits`. The name of the secret stays in the history of your shell, but the password does not. In both cases the password is saved without showing it: use `show-container` to see it.

### Viewing secrets

`show-container` opens a screen with the secrets, with their content hidden:

| Key | Action |
| --- | --- |
| Up / Down | Select a secret |
| Enter or Space | Show or hide its content |
| `c` | Copy it, only with [`--clipboard`](#clipboard) |
| `e` | Edit it |
| `d` | Delete it, after confirming |
| Page Up / Page Down | Scroll |
| `q` or `Esc` | Exit and wipe the screen |

This way the secrets do not stay in the terminal history. `show-container <search> --print` writes them as plain text instead. In a terminal, control characters and line breaks are shown escaped, such as `\x1b` or `\n`, because they could alter it. If you redirect the output to a file or to another program, the content is exact.

### Clipboard

Copying secrets is optional and turned off by default. To use it, install `xclip` (`sudo apt install xclip` on Debian and Ubuntu; the AppImage includes it) and add `--clipboard` before the command, or without a command to use the menu:

```bash
python pycryptovault.py --clipboard
python pycryptovault.py --clipboard -u alice show-container web
```

Press `c` to copy the selected secret, even if it is hidden. **The clipboard is cleared within 10 seconds**, also if you close PyCryptoVault. If you copy something else before, it is not touched.

Before using it, consider the risks:

- During those seconds, any program in your session can read the secret.
- Clipboard managers and desktops with a clipboard history, such as KDE Plasma, may save it. PyCryptoVault cannot delete it from there, so turn the history off.
- If the computer shares its clipboard with other devices or with a virtual machine, the secret may reach them.

It works on X11 and on GNOME with Wayland. Other Wayland desktops have not been tested, and may not see what is copied. It does not work on WSL, because Windows keeps its own copy of the clipboard.

## Graphical interface

With the AppImage, open it from the applications menu. With the source code, install its requirements, in the same virtual environment, and open it from the `src` folder:

```bash
python -m pip install -r requirements-gui.txt
cd src
python pycryptovault_gui.py
```

To copy secrets it also needs `xclip`, and on X11 Qt needs `libxcb-cursor0`. On Debian and Ubuntu:

```bash
sudo apt install xclip libxcb-cursor0
```

When you create a user, the requirements of the username and the password are marked while you write.

The containers are on the left, and the secrets of the selected one on the right. Use **Show**, Enter, Space or a double click to show or hide the selected secret. It is also hidden when you choose another one or minimize the window. On Wayland this can take a few seconds.

- **New container**, **New secret**, **Edit** and **Delete** change the vault. To delete the whole container, use the button with three dots next to its name. Deleting always asks first.
- When writing a secret, its content is hidden unless you choose **Show content**. It is hidden again, without losing it, if you minimize the window. **Generate a random password** saves a new password without showing it. When editing, it replaces the previous content, which cannot be recovered.
- `Ctrl+C` or **Copy** copies the selected secret, even if it is hidden. The clipboard is cleared within 10 seconds, also if you close the window. It has the same [risks and limits](#clipboard) as in the terminal.
- If the data cannot be saved, for example because the disk is full, the dialog stays open with what you have written, so that you can try again.
- If a secret has been changed in another session while you were editing it, there is a warning and nothing is overwritten.
- **Google Drive** links the account, makes a backup or restores it, as explained [below](#google-drive). While the browser is open, you can cancel. On a computer without data, the login page has a button to restore the backup.
- The button with your username has **Log out** and **Delete user**, which deletes the user and all their containers, but not the backup in Google Drive. If the data is damaged and you cannot log in, the window offers it after checking the password.
- The button with two arrows (`F5`) loads the changes made in other sessions, for example in the terminal.
- After 4 and a half minutes without activity there is a warning, and 30 seconds later the session closes. Press any key or move the mouse to continue.
- The session also closes when you lock the screen or suspend the computer. It needs `systemd` and a desktop that tells it that the screen is locked, such as GNOME or KDE Plasma.
- Only one window can be open. If you open it again, the first one is shown. On GNOME, a notification may appear instead of the window.
- The window follows the theme of the system, light or dark.
- Other programs can take screenshots of the window. PyCryptoVault cannot prevent it.

## Google Drive

### Setup

PyCryptoVault works without Google Drive. To use the backup you need your own Google OAuth client:

1. Create a project in the [Google Cloud Console](https://console.cloud.google.com/) and enable the **Google Drive API**.
2. Configure the OAuth consent screen as **External** and add your Google account as a **test user**.
3. Create an OAuth client of type **Desktop app** and download its JSON file.
4. Save it as `client_secrets.json` in the folder of [your data](#where-your-data-is), by default `~/.local/share/pycryptovault`. See `src/client_secrets.example.json` for the expected format.

Never share `client_secrets.json` or `credentials.json`.

### Linking the account

The first time, PyCryptoVault opens the browser to ask for access. It only asks for the `drive.file` permission, so it can only see the files it has created, never the rest of your Drive. While the OAuth app is in testing mode, Google asks you to log in again every 7 days.

The access is saved in `credentials.json`, in the same folder. The menu and the window delete it when you log out, also if you close the terminal or the system asks the program to end. The window deletes it too if you try to restore a backup without logging in, and when the screen is locked. After using commands it stays there, so delete the file if you do not want to keep it.

### Backup and restore

The backup is a single file called `pycryptovault-backup.zip`, with the encrypted data of **all** the users of the computer. Each backup replaces the previous one. If there is one, PyCryptoVault shows its date and asks before replacing it. Check that it is not from another computer with data that you do not have in this one. If you use `backup-to-google-drive` in a script, add `--yes`.

If a file of a user is missing, the backup is not made, because it could not be restored: the error says which file it is. The same happens if there are other files in the data folder, or if the backup is larger than 100 MB.

If the local data is different, PyCryptoVault asks before replacing the data of **all** the local users. After restoring you must log in again, with the password you had when the backup was made.

On a new computer, use the `load-backup-from-google-drive` command: if there is no local data, it does not ask for a PyCryptoVault user. In the window, use **Restore a backup from Google Drive**, in the login page.

## Where your data is

Everything is in `~/.local/share/pycryptovault`, or in `$XDG_DATA_HOME/pycryptovault` if that variable is set:

| File | Contents |
| --- | --- |
| `vaults` | The encrypted data of all the users |
| `client_secrets.json` | Your Google client, if you use the backup |
| `credentials.json` | The access to your Google Drive, while it is linked |

It is outside the folder of the program, so you can update or delete the program without losing it.

## Updating

Close PyCryptoVault before updating. For the AppImage, see [its section](#appimage). If you cloned the repository, run this from the project folder, with the virtual environment activated:

```bash
git pull
python -m pip install -r requirements-gui.txt     # Or requirements.txt, without the window
```

If you downloaded a release, install the new one in another folder, as explained in the [README](../README.md#installation).

### From version 1.0

Version 1.0 kept the data inside its own folder. The first time you open a later version, it moves the data and tells you the new place. If you have installed the new version **in another folder**, it cannot find the old data, so copy it before opening the new one:

```bash
cp -a old-folder/.pycryptovault new-folder/
cp -a old-folder/src/client_secrets.json new-folder/src/     # Only if you use Google Drive
```

The AppImage cannot find it either. To use it, copy the data to its new place, only if there is not a `vaults` folder there yet:

```bash
mkdir -p -m 700 ~/.local/share/pycryptovault
cp -a -n old-folder/.pycryptovault/vaults ~/.local/share/pycryptovault/
cp -a -n old-folder/src/client_secrets.json ~/.local/share/pycryptovault/     # Only if you use Google Drive
```

Check that you can open your secrets before deleting the old folder.

- If there is data in both places, nothing is moved or deleted. The new one is used, and there is a warning with the place of the other.
- If the data cannot be moved, PyCryptoVault closes with an error and the old data stays where it was.
- Version 1.0 cannot find the data after moving it. To use that version again, move `vaults` back to `old-folder/.pycryptovault/`.

## Demo

The [demo script](../testing_ground/demo.sh) goes through the main features, waiting for you between steps. It needs `expect` (`sudo apt install expect` on Debian and Ubuntu). From the project folder:

```bash
./testing_ground/demo.sh
```

It works on a temporary copy, so it does not touch your data. Google Drive is not included.
