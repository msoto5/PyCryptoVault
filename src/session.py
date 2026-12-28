"""Rules of a session that are the same for every client."""
import os
import resource

import backup
from locking import VaultBusyError
from models import (ContainerNotFoundError, InvalidContainerNameError,
                    InvalidSecretNameError, SecretNotFoundError)
from passwords import PasswordOptionsError
from vault_app import (DeletionError, FileCorruptedException, SaveError,
                       UserDeletedError)

SESSION_TIMEOUT = 300   # Seconds without activity
MAX_LOGIN_ATTEMPTS = 3

# Errors that are explained to the user without ending the program
USER_ERRORS = (ContainerNotFoundError, InvalidContainerNameError,
               InvalidSecretNameError, SecretNotFoundError,
               PasswordOptionsError, FileCorruptedException, UserDeletedError,
               DeletionError, SaveError, VaultBusyError)

def protect_memory():
    """Prevents the system from saving the memory, which has secrets, if the
    program crashes.

    With a limit of 1 byte, Linux does not even give it to a crash reporter,
    such as apport. With 0 it does.
    """
    maximum = resource.getrlimit(resource.RLIMIT_CORE)[1]
    limit = 0 if maximum == 0 else 1    # It cannot be raised
    resource.setrlimit(resource.RLIMIT_CORE, (limit, limit))

def delete_credentials():
    """Forgets the access to Google Drive.

    Returns:
        bool: Whether there was a file to delete.
    """
    try:
        os.remove(backup.CREDENTIALS_PATH)
    except FileNotFoundError:
        return False
    return True

def check_secret_name(name):
    """
    Raises:
        InvalidSecretNameError: If the name is empty or has control characters,
            which could alter the terminal when printing it.
    """
    if not name.strip() or not name.isprintable():
        raise InvalidSecretNameError()

def printable(text):
    """Replaces the characters that could alter how the text is shown."""
    return "".join(c if c.isprintable() else c.encode("unicode_escape").decode()
                   for c in text)
