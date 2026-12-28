# PyCryptoVault :closed_lock_with_key:

[![Tests](https://github.com/msoto5/PyCryptoVault/actions/workflows/tests.yml/badge.svg)](https://github.com/msoto5/PyCryptoVault/actions/workflows/tests.yml)

PyCryptoVault is a vault for passwords and other secrets, written in Python, with a graphical interface and a command-line client. Secrets are grouped in containers, each one encrypted with its own key, and can be backed up to Google Drive.

It started as a lab project for the Cybersecurity course at Universidad Autónoma de Madrid (UAM) in 2025, and was later updated with authenticated encryption, safer file handling and automated tests.

> [!WARNING]
> This is an educational project. It has only been audited by an LLM. Do not use it as your only password manager.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/window-dark.png">
  <img alt="The window, with the containers on the left and the secrets of the selected one on the right" src="docs/images/window-light.png" width="760">
</picture>

##### The same container in the terminal

```text
Container 'web'

> github:
    correct-horse-battery-staple
  mail: ********
  bank: ********

Up/Down: select  Enter: show/hide  e: edit  d: delete  q: exit
```

## Features

- Several users on the same computer, each with their own password and keys
- Containers encrypted with AES-256-GCM, so any modified file is detected
- Secrets are viewed and edited in a separate screen, and do not stay in the terminal history
- Random password generator, which saves the password without showing it
- Optional copy to the clipboard, which is cleared within 10 seconds
- Sessions close after 5 minutes without activity, and when the computer is locked or suspended
- Optional backup to Google Drive, already encrypted and with access only to its own files
- Graphical interface, interactive menu in the terminal, and commands that can be used in scripts

## Installation

### AppImage

A single file for 64-bit Linux (x86-64), with everything that it needs. It has been tested on Ubuntu 22.04 and 26.04, Debian 12 and Fedora 43. Download the `.AppImage` file of the latest [release](https://github.com/msoto5/PyCryptoVault/releases/latest), and from its folder:

```bash
chmod +x PyCryptoVault-*.AppImage
./PyCryptoVault-*.AppImage --install      # Optional: adds it to the applications menu
```

Without `--install`, open the file to use the window. The manual explains [how to use it in the terminal, update it and check the download](docs/user-manual.md#appimage).

### From the source code

It needs Python 3.13 or later on Linux. PyCryptoVault uses `curses` and Unix signals, so on Windows it needs WSL. Clone the repository, or download the source code of a [release](https://github.com/msoto5/PyCryptoVault/releases):

```bash
git clone https://github.com/msoto5/PyCryptoVault.git
cd PyCryptoVault
python3 -m venv .venv
source .venv/bin/activate
```

Then install the window, which includes the terminal client:

```bash
python -m pip install -r requirements-gui.txt
sudo apt install xclip libxcb-cursor0     # Debian and Ubuntu: to copy secrets, and for X11
```

Or only the terminal client, which needs fewer packages:

```bash
python -m pip install -r requirements.txt
```

## Usage

Both clients use the same users and data, which is in `~/.local/share/pycryptovault`, and can be open at the same time. If you installed the source code, run them from the `src` folder, with the virtual environment activated. With the AppImage, open it from the menu, and in the terminal write `pycryptovault` instead of `python pycryptovault.py`.

### Window

```bash
cd src
python pycryptovault_gui.py
```

Choose **Create a new user**, and then create your first container. The manual explains [everything that the window can do](docs/user-manual.md#graphical-interface).

### Terminal

```bash
cd src
python pycryptovault.py        # Interactive menu
python pycryptovault.py -h     # List of commands
```

A first example with commands:

```bash
python pycryptovault.py -u alice register
python pycryptovault.py -u alice create-container web
python pycryptovault.py -u alice add-secret web
python pycryptovault.py -u alice show-container web
```

The [user manual](docs/user-manual.md) explains every command, how to [update](docs/user-manual.md#updating) without losing your data, how to set up Google Drive and how to run the demo.

## How it protects your secrets

```mermaid
flowchart TD
    P([Password]) -->|PBKDF2 + salt| K1[Password key]
    K1 -->|decrypts| K2[RSA private key]
    K2 -->|verifies and decrypts| K3[User key]
    K3 -->|decrypts| K4[Container keys]
    K4 -->|decrypt| C[(Secrets)]
```

| Purpose | Algorithm |
| --- | --- |
| Deriving a key from the password | PBKDF2-HMAC-SHA256, 1,000,000 iterations, random salt for each user |
| Encrypting containers and their index | AES-256-GCM, with a new random nonce each time a file is saved |
| Protecting the user key | RSA-3072 with OAEP, signed with PSS |

- Every encrypted file is bound to its type and its owner or container, so files cannot be swapped.
- Files can only be read by their owner, and are replaced atomically: an interrupted save does not damage the previous version.
- The restored backup is validated before it replaces the local data.

### What it does not protect against

- **Weak passwords.** Someone with a copy of the files can try passwords offline. PBKDF2 makes each attempt slow, but cannot save an easy password.
- **Old copies.** If someone replaces your files with an older, complete and valid copy, PyCryptoVault does not notice.
- **Metadata.** User names and the number and size of the containers are visible. Their names and contents are not.
- **Clipboard history.** If you turn on the clipboard, other programs can read a copied secret, and a clipboard manager may keep it.
- **A compromised computer.** Malware running as your user can read the memory, the keyboard or the screen.

The [development notes](docs/development.md) explain the design in more detail.

## Tests

```bash
python -m pip install -r requirements-dev.txt
python -m pytest
```

The tests do not need a Google account and never use the network or your real data. Some of them are skipped if `xclip`, `Xvfb` or `dbus-daemon` are not installed. GitHub Actions runs all of them on every pull request, and Dependabot keeps the dependencies up to date.

## Documentation

- [User manual](docs/user-manual.md)
- [Development notes](docs/development.md): architecture, file format and design decisions
- [Requirements](docs/requirements.md): what the project had to do and how it does it
- [Security policy](SECURITY.md): how to report a vulnerability

## Authors

- Miguel Soto Martín ([@msoto5](https://github.com/msoto5))
- Antonio Van-Oers ([@omg-56](https://github.com/omg-56))

## License

[MIT](LICENSE). The icons of the window are from [Lucide](https://lucide.dev), with its [own license](src/gui/icons/LICENSE). The AppImage also includes [other software](packaging/THIRD_PARTY.md).
