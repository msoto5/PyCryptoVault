"""Moves the data of version 1.0 to the folder of the user.

That version kept everything inside the project folder. The data is never
merged or replaced: if there is some in both places, the old one stays.
"""
import errno
import os
import shutil
import tempfile
from contextlib import suppress
from dataclasses import dataclass

import paths
from locking import data_lock

MOVED = ".moved-"       # Old data that has been copied, and has to be deleted
COPYING = ".migrate-"   # Copy that was not finished

class MigrationError(Exception):
    """Raised when the data could not be moved. The old one is kept."""

    def __init__(self, source, target, error):
        super().__init__(
            f"The data could not be moved from {source} to {target}: {error}. "
            "Nothing has been lost. Solve the problem and open PyCryptoVault again.")

@dataclass(frozen=True)
class Migrated:
    """What has been done.

    Attributes:
        text (str): For the user. Empty if there was nothing to do.
        is_warning (bool): Whether the user has to do something.
    """
    text: str = ""
    is_warning: bool = False

def migrate() -> Migrated:
    """Moves the old data, if any. It must be called before using the data.

    Raises:
        MigrationError: The program must not continue: with an empty vault, it
            would seem that the data has been lost.
        VaultBusyError: If another session is using the data.
    """
    old_home = os.path.join(paths.PROJECT_ROOT, ".pycryptovault")
    old_vaults = os.path.join(old_home, "vaults")
    old_files = {
        os.path.join(paths.PROJECT_ROOT, "src", os.path.basename(new)): new
        for new in (paths.CREDENTIALS, paths.CLIENT_SECRETS)}
    # The user may have linked one to the other
    is_linked = os.path.realpath(old_vaults) == os.path.realpath(paths.VAULTS)

    moved, kept, left = [], [], []
    try:
        if not is_linked and (_has_files(old_vaults) or _leftovers(old_home, MOVED)):
            with data_lock(old_vaults), data_lock(paths.VAULTS):
                # Another client may have moved it while waiting
                if _has_files(old_vaults):
                    if _has_files(paths.VAULTS):
                        kept.append(old_vaults)
                    else:
                        left += _delete(_move_folder(old_vaults, paths.VAULTS))
                        _make_private(paths.VAULTS)
                        moved.append(old_vaults)
                # From another time that was interrupted
                left += [f for f in _delete(_leftovers(old_home, MOVED))
                         if f not in left]
        if any(map(os.path.exists, old_files)):
            with data_lock(paths.VAULTS):
                for old, new in old_files.items():
                    if os.path.exists(old):
                        if os.path.exists(new):
                            kept.append(old)
                        else:
                            _move_file(old, new)
                            moved.append(old)
    except OSError as e:
        raise MigrationError(paths.PROJECT_ROOT, paths.DATA_HOME, e) from e
    return _explain(moved, kept, left)

def _explain(moved, kept, left):
    lines = []
    if moved:
        lines.append(f"Your data has been moved to {paths.DATA_HOME}.")
    if kept:
        lines.append(f"There is also data of a previous version in {', '.join(kept)}. "
                     f"It is not used, because there is already some in "
                     f"{paths.DATA_HOME}. Nothing has been deleted.")
    if left:
        lines.append("The old encrypted files could not be deleted, and are still "
                     f"in {', '.join(left)}.")
    return Migrated("\n".join(lines), bool(kept or left))

def _has_files(folder):
    """Raises OSError if it exists but cannot be read."""
    try:
        return bool(os.listdir(folder))
    except FileNotFoundError:
        return False

def _leftovers(folder, prefix):
    if not os.path.isdir(folder):
        return []
    return [os.path.join(folder, name) for name in os.listdir(folder)
            if name.startswith(prefix)]

def _delete(folders):
    """Returns the ones that are still there."""
    for folder in folders:
        shutil.rmtree(folder, ignore_errors=True)
    return [folder for folder in folders if os.path.exists(folder)]

def _sync(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)

def _make_private(folder):
    """The user may have copied the old data with other permissions."""
    with suppress(OSError):     # Some disks do not support them
        for parent, _, names in os.walk(folder):
            os.chmod(parent, 0o700)
            for name in names:
                os.chmod(os.path.join(parent, name), 0o600)

def _move_folder(old, new):
    """Both must be locked, and the new one empty or missing.

    Returns:
        list: Old folders that have been copied, and can be deleted.
    """
    old = os.path.realpath(old)
    try:
        os.rename(old, new)     # At once: it is never half done
        return []
    except OSError as e:
        if e.errno != errno.EXDEV:
            raise

    # They are in different disks. The old data is not touched until all of it
    # is in the new one
    home = os.path.dirname(new)
    _delete(_leftovers(home, COPYING))
    temp = tempfile.mkdtemp(dir=home, prefix=COPYING)
    try:
        copy = os.path.join(temp, "vaults")
        shutil.copytree(old, copy)
        for folder, _, names in os.walk(copy):
            for name in names:
                _sync(os.path.join(folder, name))
            _sync(folder)
        if _read_all(copy) != _read_all(old):
            raise OSError("the copy is different")
        os.rename(copy, new)
        _sync(home)
    finally:
        shutil.rmtree(temp, ignore_errors=True)
    # With another name, it is not taken for data if it is only half deleted
    hidden = tempfile.mkdtemp(dir=os.path.dirname(old), prefix=MOVED)
    os.rename(old, hidden)
    return [hidden]

def _read_all(folder):
    files = {}
    for parent, _, names in os.walk(folder):
        for name in names:
            path = os.path.join(parent, name)
            with open(path, "rb") as f:
                files[os.path.relpath(path, folder)] = f.read()
    return files

def _move_file(old, new):
    """Only the owner will be able to read the new one."""
    with open(old, "rb") as f:
        data = f.read()
    # mkstemp creates the file with permissions 0600
    fd, temp = tempfile.mkstemp(dir=os.path.dirname(new), prefix=COPYING)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.rename(temp, new)
    except BaseException:
        with suppress(FileNotFoundError):
            os.remove(temp)
        raise
    os.remove(old)
