# Requirements

This is an English summary of the original requirements document, written in Spanish in March 2025 for the course, with the current state of each requirement.

## Functional requirements

| Requirement | How it is met |
| --- | --- |
| Authenticate the user before giving access to the vault | Password login. Only restoring a backup on a computer without data skips it, and the restored files are still encrypted |
| Keep the database encrypted on disk at all times | Containers and their index use AES-256-GCM. Secrets are only decrypted in memory |
| Prevent offline brute-force attacks | PBKDF2 with 1,000,000 iterations and a salt for each user, plus password rules |
| Create, edit and delete containers | Commands, menu options and the window. Secrets can be added, edited and deleted one by one |
| View the content of a container from the command line | `show-container`, in a separate screen or with `--print` |
| Identify containers by name and by numeric identifier | By name and by UUID, instead of a plain number |
| Store the database in the cloud (Google Drive or OneDrive) | Google Drive |
| Recover the database if the local copy is lost | `load-backup-from-google-drive`, or the button in the login page of the window |

## Non-functional requirements

| Requirement | How it is met |
| --- | --- |
| Reasonable response times, also with many containers | Each container is a separate file, so opening one does not decrypt the others. There are no benchmarks |
| Integrity and confidentiality of the data | Authenticated encryption and a signed user key. See the [limitations](../README.md#what-it-does-not-protect-against) |
| Modern algorithms and good practices | The `cryptography` library, automated tests and dependency updates |
| Easy to use command line | Interactive menu and commands |
| Object-oriented and documented code | See the [development notes](development.md) |

## Restrictions

- Written in Python.
- `curses` is used to write, view and edit secrets.
- The database is never stored as plain text.

## Optional features

| Feature | State |
| --- | --- |
| A different encryption key for each container | Done |
| Graphical interface | Done, with everything that the menu can do. See the [user manual](user-manual.md#graphical-interface) |
