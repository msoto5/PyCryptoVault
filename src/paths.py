"""Where PyCryptoVault keeps its files."""
import os

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

def _data_home():
    """The folder for the data of the programs, from the XDG specification."""
    path = os.environ.get("XDG_DATA_HOME", "")
    if not os.path.isabs(path):     # The specification says to ignore it
        path = os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(path, "pycryptovault")

DATA_HOME = _data_home()
VAULTS = os.path.join(DATA_HOME, "vaults")
CREDENTIALS = os.path.join(DATA_HOME, "credentials.json")
CLIENT_SECRETS = os.path.join(DATA_HOME, "client_secrets.json")
