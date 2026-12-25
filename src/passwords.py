import secrets
import string

DEFAULT_LENGTH = 20
MIN_LENGTH = 8
MAX_LENGTH = 128

# Without quotes, backslashes and spaces, which some websites reject
CHARACTER_SETS = {
    "lowercase": string.ascii_lowercase,
    "uppercase": string.ascii_uppercase,
    "digits": string.digits,
    "symbols": "!@#$%^&*()-_=+[]{};:,.?/",
}

class PasswordOptionsError(Exception):
    """Raised when a password cannot be generated with the given options."""

def generate_password(length=DEFAULT_LENGTH, sets=tuple(CHARACTER_SETS)):
    """Generates a random password with at least one character of each set.

    Args:
        length (int): Number of characters.
        sets (iterable): Names of the CHARACTER_SETS to use.

    Raises:
        PasswordOptionsError: If the length is not valid or there are no sets.
    """
    if not MIN_LENGTH <= length <= MAX_LENGTH:
        raise PasswordOptionsError(
            f"The password length must be between {MIN_LENGTH} and {MAX_LENGTH}.")
    groups = [CHARACTER_SETS[name] for name in sets]
    if not groups:
        raise PasswordOptionsError("Select at least one set of characters.")

    alphabet = "".join(groups)
    # Discarding the whole password keeps all the valid ones equally likely
    while True:
        password = "".join(secrets.choice(alphabet) for _ in range(length))
        if all(any(c in group for c in password) for group in groups):
            return password
