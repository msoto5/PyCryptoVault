import argparse
import curses
import math
import os
import signal
import sys
import threading
import time
import unicodedata
from contextlib import contextmanager, suppress
from getpass import getpass
import logging
import session
from backup import BackupError, OldDataLeftError
from clipboard import MAX_SECONDS, Clipboard, ClipboardError
from locking import VaultBusyError
from migration import MigrationError, migrate
from passwords import (CHARACTER_SETS, DEFAULT_LENGTH, MAX_LENGTH, MIN_LENGTH,
                       generate_password)
from session import (MAX_LOGIN_ATTEMPTS, SESSION_TIMEOUT, USER_ERRORS,
                     check_secret_name, printable)
from vault_app import (PyCryptoVault, AuthSystem, AuthException,
                       FileCorruptedException, SaveError, UserDeletedError)
from watch import SessionWatch, now

CHECK_SECONDS = 2       # How often it checks if the user has left

class SessionTimeout(Exception):
    """Raised when the user has been inactive for too long or has left."""

    def __init__(self, reason="due to inactivity"):
        super().__init__(f"Session closed {reason}.")

watch = SessionWatch()

class Terminated(BaseException):
    """Raised when the system asks the program to end, as KeyboardInterrupt."""

    def __init__(self, number):
        super().__init__()
        self.number = number

class Ending:
    """Ends the program when the system asks for it, but never during a save.

    For example, closing the terminal sends SIGHUP.
    """
    SIGNALS = (signal.SIGTERM, signal.SIGHUP)

    def __init__(self):
        self.requested = None       # The signal received
        self.waiting = False        # Whether the program is waiting for the user
        self.cancel = lambda: None  # Interrupts an operation that can take long

    @contextmanager
    def handled(self):
        self.requested = None
        previous = {number: signal.getsignal(number) for number in self.SIGNALS}
        read, write = os.pipe()
        os.set_blocking(write, False)
        previous_fd = signal.set_wakeup_fd(write, warn_on_full_buffer=False)
        thread = threading.Thread(target=self._insist, args=[read], daemon=True)
        thread.start()
        for number, handler in previous.items():
            if handler != signal.SIG_IGN:       # For example, with nohup
                signal.signal(number, self.receive)
        try:
            yield
        finally:
            for number, handler in previous.items():
                signal.signal(number, handler)
            signal.set_wakeup_fd(previous_fd)
            os.close(write)
            thread.join()

    def _insist(self, fd):
        """Repeats the signals until they are received, in another thread.

        If a signal arrives just before the program starts to wait, Python
        does not call receive until the wait ends, which can take minutes.
        """
        with open(fd, "rb", buffering=0) as signals:
            while number := signals.read(1):
                while number[0] in self.SIGNALS and not self.requested:
                    time.sleep(0.1)
                    if not self.requested:
                        signal.pthread_kill(threading.main_thread().ident, number[0])

    def receive(self, number, frame):
        self.requested = number
        if self.waiting:
            raise Terminated(number)
        self.cancel()

    @contextmanager
    def while_waiting(self):
        """Everything that waits for the user must be inside."""
        self.waiting = True
        try:
            if self.requested:      # During the last operation
                raise Terminated(self.requested)
            yield
        finally:
            self.waiting = False

ending = Ending()

def ask(prompt):
    """Like input(), for when there is no session."""
    with ending.while_waiting():
        return input(prompt)

def ask_password(prompt="Password: "):
    with ending.while_waiting():
        return getpass(prompt)

def check_session(start, check_screen=True):
    """Raises SessionTimeout if the session must be closed.

    Args:
        start: Time when it began to wait for the user.
        check_screen: Whether to ask the system if the screen is locked, which
            takes some milliseconds.
    """
    if watch.was_suspended():
        raise SessionTimeout("because the computer was suspended")
    if now() - start >= SESSION_TIMEOUT:
        raise SessionTimeout()
    if check_screen and watch.was_locked():
        raise SessionTimeout("because the screen was locked")

@contextmanager
def no_suspension():
    """Ignores Ctrl+Z during a session.

    A stopped program cannot close the session on time, and curses shows the
    last screen again when it continues.
    """
    # curses keeps this instead of using its own
    previous = signal.signal(signal.SIGTSTP, signal.SIG_IGN)
    try:
        yield
    finally:
        signal.signal(signal.SIGTSTP, previous)

def next_check(start):
    """Seconds until the session has to be checked again."""
    return max(min(CHECK_SECONDS, start + SESSION_TIMEOUT - now()), 0.01)

def session_input(prompt):
    """Like input(), but raises SessionTimeout if the user does not answer.

    The alarm is only active while waiting for the user, so it can never
    interrupt an operation that is writing files.
    """
    start = now()

    def check(signum, frame):
        check_session(start)
        signal.setitimer(signal.ITIMER_REAL, next_check(start))

    previous = signal.signal(signal.SIGALRM, check)
    signal.setitimer(signal.ITIMER_REAL, next_check(start))
    try:
        with ending.while_waiting():
            answer = input(prompt)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
    check_session(start, check_screen=False)    # It may have just woken up
    return answer

def delete_credentials():
    if session.delete_credentials():
        with suppress(OSError):     # The terminal may have been closed
            print("Credentials file deleted.")

def parse_args():
    parser = argparse.ArgumentParser(
        description="PyCryptoVault: container and secrets management application"
    )

    parser.add_argument(
        "-u", "--user",
        help="Specify the username to use for CLI operations"
    )
    parser.add_argument(
        "--clipboard",
        action="store_true",
        help="Allow copying secrets to the clipboard with 'c' when viewing them. "
             f"It is cleared within {MAX_SECONDS} seconds"
    )
    
    # Subparser for commands
    subparsers = parser.add_subparsers(
        dest="command",
        help="Available commands"
    )

    # Command: register
    subparsers.add_parser(
        "register",
        help="Register a new user with a username and password"
    )

    # Command: delete-user
    parser_delete_user = subparsers.add_parser(
        "delete-user",
        help="Delete the user and all their containers"
    )
    parser_delete_user.add_argument(
        "-y", "--yes",
        action="store_true",
        help="Do not ask for confirmation"
    )

    # Command: search-container
    parser_search = subparsers.add_parser(
        "search-container",
        help="Show all containers or a specific container by ID or name"
    )
    parser_search.add_argument(
        "search",
        nargs="?",
        default=None,
        help="Optional container ID or name to search for"
    )

    # Command: create-container
    parser_create = subparsers.add_parser(
        "create-container",
        help="Create a new container with the specified name"
    )
    parser_create.add_argument(
        "name",
        help="Name for the new container"
    )

    # Command: show-container
    parser_show = subparsers.add_parser(
        "show-container",
        help="View, edit and delete the secrets of a container"
    )
    parser_show.add_argument(
        "search",
        help="Container ID or name"
    )
    parser_show.add_argument(
        "--print",
        action="store_true",
        help="Print the secrets. They will stay in the terminal history, with "
             "the control characters escaped. If the output is redirected, they "
             "are written exactly"
    )

    # Command: delete-container
    parser_delete = subparsers.add_parser(
        "delete-container",
        help="Delete a container by ID or name"
    )
    parser_delete.add_argument(
        "search",
        help="Container ID or name"
    )
    parser_delete.add_argument(
        "-y", "--yes",
        action="store_true",
        help="Do not ask for confirmation"
    )

    # Command: add-secret
    parser_add_secret = subparsers.add_parser(
        "add-secret",
        help="Add a secret to a container"
    )
    parser_add_secret.add_argument(
        "search",
        help="Container ID or name"
    )

    # Command: generate-secret
    parser_generate = subparsers.add_parser(
        "generate-secret",
        help="Add a secret with a random password, which is not printed"
    )
    parser_generate.add_argument(
        "search",
        help="Container ID or name"
    )
    parser_generate.add_argument(
        "name",
        help="Name for the new secret"
    )
    parser_generate.add_argument(
        "--length",
        type=int,
        default=DEFAULT_LENGTH,
        help=f"From {MIN_LENGTH} to {MAX_LENGTH} characters (default: {DEFAULT_LENGTH})"
    )
    for name in CHARACTER_SETS:
        parser_generate.add_argument(
            f"--no-{name}",
            dest="excluded_sets",
            action="append_const",
            const=name,
            default=[],
            help=f"Do not use {name}"
        )

    # Command: link-google-drive
    subparsers.add_parser(
        "link-google-drive",
        help="Link Google Drive account"
    )

    # Command: backup-to-google-drive
    parser_backup = subparsers.add_parser(
        "backup-to-google-drive",
        help="Backup to Google Drive"
    )
    parser_backup.add_argument(
        "-y", "--yes",
        action="store_true",
        help="Replace the previous backup without asking"
    )

    # Command: load-backup-from-google-drive
    subparsers.add_parser(
        "load-backup-from-google-drive",
        help="Load backup from Google Drive"
    )

    args = parser.parse_args()
    return args

def run_drive_action(action, success_message):
    try:
        action()
    except BackupError as e:
        print("Error:", e)
        return
    print(success_message)

def back_up(vault: PyCryptoVault, skip_confirm=False):
    def confirm_replace(backup_date):
        if skip_confirm:
            return True
        print(f"There is already a backup of {backup_date}.")
        return confirm("Replace it with the data of this computer?")

    try:
        result = vault.backup_to_google_drive(confirm_replace)
    except BackupError as e:
        print("Error:", e)
        return
    if result == "saved":
        print("Backup to Google Drive completed successfully.")
    else:
        print("Operation canceled. The backup has not been changed.")

def confirm_restore(backup_date):
    print(f"The local data is different from the backup of {backup_date}.")
    return confirm("Replace the data of ALL local users with the backup?")

def restore_backup(vault: PyCryptoVault):
    """Restores the backup from Google Drive.

    Returns:
        bool: True if the local data was replaced, which ends the session.
    """
    try:
        result = vault.load_backup_from_google_drive(confirm_restore)
    except OldDataLeftError as e:
        print("Warning:", e, "Please login again.")
        return True
    except BackupError as e:
        print("Error:", e)
        return False

    if result == "restored":
        print("Backup restored successfully. Please login again.")
    elif result == "unchanged":
        print("The local data is the same as the backup. Nothing to restore.")
    else:
        print("Operation canceled. The local data has not been changed.")
    return result == "restored"

def execute_command(cmds, vault: PyCryptoVault, clipboard=None):
    if cmds.command == "search-container":
        if cmds.search:
            container = vault.list_containers(cmds.search)
            print(f"Container found: {container}")
        else:
            containers = vault.list_containers()
            print("Containers:")
            for container in containers:
                print("-", container)

    elif cmds.command == "create-container":
        new_container = vault.create_container(cmds.name)
        print(f"Container '{new_container.name}' created successfully.")

    elif cmds.command == "show-container":
        show_container(vault, cmds.search, print_secrets=cmds.print,
                       clipboard=clipboard)

    elif cmds.command == "delete-container":
        delete_container(vault, cmds.search, skip_confirm=cmds.yes)

    elif cmds.command == "add-secret":
        add_secret(vault, cmds.search)

    elif cmds.command == "generate-secret":
        generate_secret(vault, cmds.search, cmds.name, cmds.length,
                        [s for s in CHARACTER_SETS if s not in cmds.excluded_sets])

    elif cmds.command == "delete-user":
        delete_user(vault, skip_confirm=cmds.yes)
    
    elif cmds.command == "link-google-drive":
        run_drive_action(vault.link_google_drive, "Google Drive account linked successfully.")

    elif cmds.command == "backup-to-google-drive":
        back_up(vault, skip_confirm=cmds.yes)

    elif cmds.command == "load-backup-from-google-drive":
        restore_backup(vault)

    else:
        print("Invalid command. Use -h for help.")
        return

### CURSES SCREENS
# Secrets are only shown in these screens, so that they do not stay in the
# scroll history of the terminal.
KEYS_ENTER = ("\n", "\r", curses.KEY_ENTER)
KEY_ESCAPE = "\x1b"
KEY_CTRL_G = "\x07"
KEY_CTRL_U = "\x15"
HIDDEN_CONTENT = "********"     # Does not reveal the length

def run_screen(screen, *args):
    """Opens a curses screen and wipes it when it is closed."""
    def run(stdscr):
        curses.set_escdelay(25)     # Otherwise Esc takes one second
        try:
            return screen(stdscr, *args)
        finally:
            stdscr.erase()
            stdscr.refresh()

    return curses.wrapper(run)

def text_width(text):
    """Columns used in the terminal: some characters use two, others none."""
    return sum(0 if unicodedata.combining(c)
               else 2 if unicodedata.east_asian_width(c) in "WF" else 1
               for c in text)

def wrap_text(text, width):
    lines = [""]
    for char in map(printable, text):
        if lines[-1] and text_width(lines[-1] + char) > width:
            lines.append("")
        lines[-1] += char
    return lines

def curses_draw(window, y, text, attributes=curses.A_NORMAL):
    """Draws a line, cutting what does not fit in the window."""
    height, width = window.getmaxyx()
    if 0 <= y < height:
        with suppress(curses.error):
            window.addstr(y, 0, wrap_text(text, max(width - 1, 1))[0], attributes)

def curses_set_cursor(visible):
    with suppress(curses.error):    # Not supported by all terminals
        curses.curs_set(1 if visible else 0)

def curses_read_key(window):
    """Reads a key, raising SessionTimeout if the user does not press any."""
    start = now()
    while True:
        window.timeout(math.ceil(next_check(start) * 1000))
        try:
            with ending.while_waiting():
                key = window.get_wch()
        except curses.error:
            key = None
        # If there is a key, it may have just woken up
        check_session(start, check_screen=key is None)
        if key is not None:
            return key

def curses_get_input(window, prompt, y, x, text="", generate=None):
    """Reads a line, which can start with some text.

    Ctrl+G calls generate, if given. The line is what it returns, or the user
    continues writing if it returns None.

    Returns:
        str: The line, or None if the user cancels with Esc.
    """
    while True:
        # Only the end of the text is shown if it does not fit in the line
        available = max(window.getmaxyx()[1] - x - len(prompt) - 1, 1)
        visible = text[-available:]
        while text_width(visible) > available:
            visible = visible[1:]
        window.move(y, x)
        window.clrtoeol()
        window.addstr(y, x, prompt + visible)
        window.refresh()

        key = curses_read_key(window)
        if key in KEYS_ENTER:
            return text
        if key == KEY_ESCAPE:
            return None
        if key == KEY_CTRL_U:
            text = ""
        elif key == KEY_CTRL_G and generate:
            generated = generate()
            if generated is not None:
                return generated
        elif key in ("\b", "\x7f", curses.KEY_BACKSPACE):
            text = text[:-1]
        elif isinstance(key, str) and key.isprintable():
            text += key

def curses_generate_password(window):
    """Asks for the options of a random password, which is never shown.

    Returns:
        str: The password, or None if the user cancels.
    """
    length = DEFAULT_LENGTH
    sets = list(CHARACTER_SETS)
    steps = {curses.KEY_LEFT: -1, curses.KEY_RIGHT: 1,
             curses.KEY_DOWN: -10, curses.KEY_UP: 10}

    while True:
        curses_set_cursor(False)
        window.erase()
        curses_draw(window, 0, "Random password for the content of the secret")
        curses_draw(window, 2, f"Length: {length}")
        for i, name in enumerate(CHARACTER_SETS, start=1):
            mark = "x" if name in sets else " "
            curses_draw(window, 2 + i, f"{i}. [{mark}] {name}")
        curses_draw(window, 8, "Left/Right: length -1/+1   Down/Up: length -10/+10")
        curses_draw(window, 9, "1-4: on/off   Enter: generate and save   Esc: back")
        window.refresh()

        key = curses_read_key(window)
        if key in KEYS_ENTER:
            return generate_password(length, sets)
        if key == KEY_ESCAPE:
            return None
        if key in steps:
            length = max(min(length + steps[key], MAX_LENGTH), MIN_LENGTH)
        elif key in ("1", "2", "3", "4"):
            name = list(CHARACTER_SETS)[int(key) - 1]
            if name not in sets:
                sets.append(name)
            elif len(sets) > 1:     # At least one is needed
                sets.remove(name)

def curses_secret_form(window, title, name="", content=""):
    """Asks for the name and content of a secret.

    Returns:
        tuple: (name, content), or None if the user cancels.
    """
    def draw():
        curses_set_cursor(True)
        window.erase()
        curses_draw(window, 0, title)
        curses_draw(window, 5, "Enter: continue   Esc: cancel   Ctrl+U: clear line")

    def draw_content_step():
        draw()
        curses_draw(window, 2, f"Secret name: {name}")
        curses_draw(window, 6, "Ctrl+G: generate a random password")

    def generate():
        password = curses_generate_password(window)
        if password is None:
            draw_content_step()
        return password

    draw()
    name = curses_get_input(window, "Secret name: ", 2, 0, name)
    if name is None:
        return None
    draw_content_step()
    content = curses_get_input(window, "Secret content: ", 3, 0, content, generate)
    if content is None:
        return None
    return name, content

def curses_add_secret(stdscr: curses.window, search, vault: PyCryptoVault):
    """Returns the container, or None if the user cancels."""
    secret = curses_secret_form(
        stdscr, f"Adding a secret to {search}. "
                "Please, complete the following information:")
    if not secret:
        return None

    container = vault.add_secret_search(search=search,
                                     secret_name=secret[0],
                                     secret_content=secret[1])

    stdscr.erase()
    curses_draw(stdscr, 0, f"Secret saved securely in {container.name}. "
                           "Press any key to exit.")
    curses_read_key(stdscr)

    return container

def curses_view_container(stdscr: curses.window, container, vault: PyCryptoVault,
                          clipboard=None):
    """Shows the secrets of a container, which can be edited and deleted.

    The content is hidden, and only the selected secret can be revealed. It
    can also be copied, without revealing it, if there is a clipboard.
    """
    secrets = vault.show_container(container.id)
    selected = 0
    revealed = False
    top = 0             # First visible line
    follow = True       # Scroll to keep the selected secret visible
    message = ""        # Shown until the next key
    copy_help = "c: copy  " if clipboard else ""

    while True:
        height, width = stdscr.getmaxyx()
        page = max(height - 4, 1)

        lines = []
        for i, secret in enumerate(secrets):
            if i != selected:
                lines.append((f"  {secret.name}: {HIDDEN_CONTENT}", curses.A_NORMAL))
                continue
            first = len(lines)
            if revealed:
                lines.append((f"> {secret.name}:", curses.A_REVERSE))
                lines += [("    " + line, curses.A_NORMAL)
                          for line in wrap_text(secret.data, max(width - 5, 1))]
            else:
                lines.append((f"> {secret.name}: {HIDDEN_CONTENT}", curses.A_REVERSE))
            last = len(lines) - 1
        if not secrets:
            first = last = 0
            lines.append(("  There are no secrets.", curses.A_NORMAL))

        if follow:
            if last >= top + page:
                top = last - page + 1
            top = min(top, first)
        top = max(min(top, len(lines) - page), 0)

        curses_set_cursor(False)
        stdscr.erase()
        curses_draw(stdscr, 0, f"Container '{container.name}'")
        for y, (text, attributes) in enumerate(lines[top:top + page], start=2):
            curses_draw(stdscr, y, text, attributes)
        if message:
            curses_draw(stdscr, height - 2, message)
        curses_draw(stdscr, height - 1, "Up/Down: select  Enter: show/hide  "
                                        f"{copy_help}e: edit  d: delete  q: exit")
        stdscr.refresh()

        key = curses_read_key(stdscr)
        message = ""
        follow = key not in (curses.KEY_NPAGE, curses.KEY_PPAGE)
        if key in ("q", KEY_ESCAPE):
            return
        if key == curses.KEY_NPAGE:
            top += page
        elif key == curses.KEY_PPAGE:
            top -= page
        elif not secrets:
            continue
        elif key in (curses.KEY_UP, curses.KEY_DOWN):
            step = 1 if key == curses.KEY_DOWN else -1
            selected = max(min(selected + step, len(secrets) - 1), 0)
            revealed = False
        elif key in KEYS_ENTER or key == " ":
            revealed = not revealed
        elif key == "c" and clipboard:
            try:
                clipboard.copy(secrets[selected].data)
                message = f"Copied. It will be cleared within {MAX_SECONDS} seconds."
            except ClipboardError as e:
                message = f"Error: {e}"
        elif key == "e":
            secret = secrets[selected]
            new = curses_secret_form(stdscr, f"Editing '{secret.name}'",
                                     secret.name, secret.data)
            revealed = False
            if new:
                vault.edit_secret(container.id, secret, *new)
                secrets = vault.show_container(container.id)
        elif key == "d":
            secret = secrets[selected]
            stdscr.move(height - 1, 0)
            stdscr.clrtoeol()
            curses_draw(stdscr, height - 1, f"Delete? (y/n) '{secret.name}'")
            stdscr.refresh()
            if curses_read_key(stdscr) in ("y", "Y"):
                vault.delete_secret(container.id, secret)
                secrets = vault.show_container(container.id)
                selected = max(min(selected, len(secrets) - 1), 0)
                revealed = False

### COMMANDS SHARED BY THE CLI AND THE MENU
def confirm(question):
    return session_input(f"{question} (y/n): ").strip().lower() == "y"

def add_secret(vault: PyCryptoVault, search):
    vault.show_container_search(search)    # Fails now if it cannot be opened
    container = run_screen(curses_add_secret, search, vault)
    if container:
        print(f"Secret added to container '{container.name}' successfully.")
    else:
        print("Operation canceled. No secret has been added.")

def generate_secret(vault: PyCryptoVault, search, name, length, sets):
    check_secret_name(name)
    container = vault.add_secret_search(search, name,
                                        generate_password(length, sets))
    print(f"Secret with a random password added to container "
          f"'{container.name}' successfully.")

def show_container(vault: PyCryptoVault, search, print_secrets=False,
                   clipboard=None):
    container = vault.list_containers(search)
    secrets = vault.show_container(container.id)   # Fails now if it cannot be opened
    if print_secrets:
        print(f"Secrets in container '{container.name}':")
        # Scripts need the exact content, but it could alter a terminal
        show = printable if sys.stdout.isatty() else str
        for secret in secrets:
            print("-", show(str(secret)))
    elif not secrets:
        print(f"Container '{container.name}' has no secrets.")
    elif not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("Error: secrets are only shown in an interactive terminal. "
              "Use --print to write them anyway.")
    else:
        run_screen(curses_view_container, container, vault, clipboard)

def delete_container(vault: PyCryptoVault, search, skip_confirm=False):
    container = vault.list_containers(search)
    if not skip_confirm and not confirm(
            f"Delete container '{container.name}' and all its secrets?"):
        print("Operation canceled.")
        return
    vault.delete_container(container.id)
    print(f"Container '{container.name}' deleted successfully.")

def delete_user(vault: PyCryptoVault, skip_confirm=False):
    """Returns True if the user has been deleted, which ends the session."""
    if not skip_confirm and not confirm(
            f"Delete user '{vault.user.username}' and all their containers?"):
        print("Operation canceled.")
        return False
    vault.delete_user()
    print("User deleted successfully.")
    delete_credentials()
    return True

def register_user(vault: PyCryptoVault, username):
    is_name_valid, is_username_valid = vault.is_username_valid(
        username, is_a_new_user=True)
    
    if not is_name_valid:
        print("Invalid username. It contains invalid characters."\
              "\nValid characters are:", AuthSystem.USERNAME_VALID_CHARS)
        return
    if not is_username_valid:
        print("Username already exists.")
        return
    
    password = ask_password()
    is_password_valid = vault.is_password_valid(password, username)
    if not is_password_valid:
        print("Invalid password. Password requirements:")
        for tip in AuthSystem.PASSWORD_RULES:
            print(f"- {tip}")
        return

    password_confirm = ask_password("Confirm Password: ")
    if password != password_confirm:
        print("Passwords do not match.")
        return

    try:
        vault.register(username, password)
    except Exception as e:
        print("Error:", e)
        print("Registration failed.")
        return

    print(f"User {username} registered successfully.")
    return

def run_pycryptovault(args, clipboard=None):
    logging.basicConfig(
        level=logging.INFO,
        format='[{levelname}] {message}',
        style='{',
        datefmt='%Y-%m-%d %H:%M:%S'
    )
        
    vault = PyCryptoVault()
    ending.cancel = vault.cancel_google_login
    logging.debug("PyCryptoVault initialized")
    logging.debug("Command line arguments: %s", args)

    # On a new computer there is no user to login with yet
    if (args.command == "load-backup-from-google-drive"
            and not vault.has_local_data()):
        restore_backup(vault)
        return

    if not args.user:
        username = ask("Username: ")
    else:
        username = args.user

    if args.command == "register":
        register_user(vault, username)
        return

    password = ask_password()
    with no_suspension():
        run_session(args, vault, username, password, clipboard)

def run_session(args, vault: PyCryptoVault, username, password, clipboard=None):
    """Logs in and runs a command."""
    try:
        vault.login(username, password)
    except AuthException as e:
        logging.debug("Login failed: %s", e)
        print("Login failed:", e)
        print("- Please check your username and password.")
        print("- If you are a new user, please register first.")
        return
    except FileCorruptedException as e:
        # vault.user is only set once the password has been verified
        if args.command == "delete-user" and vault.user:
            print("Warning:", e)
            try:
                delete_user(vault, skip_confirm=args.yes)
            except USER_ERRORS + (SessionTimeout,) as error:
                print("Error:", error)
        else:
            print("Error:", e)
        return

    try:
        watch.start()
        execute_command(args, vault, clipboard)
    except USER_ERRORS + (SessionTimeout,) as e:
        print("Error:", e)

def start_terminal_ui(clipboard=None):
    vault = PyCryptoVault()
    ending.cancel = vault.cancel_google_login
    menu_start(vault, clipboard)

def menu_start(vault: PyCryptoVault, clipboard=None):
    failed_attempts = 0

    while True:
        print("\n--- PyCryptoVault Start Menu ---")
        print("1. Login")
        print("2. Register")
        print("3. Exit")
        choice = ask("Select an option: ")

        if choice == "3":
            print("Goodbye!")
            return
        if choice not in ("1", "2"):
            print("\nInvalid option. Try again.")
            continue

        username = ask("Username: ")
        password = ask_password()
        # Also while checking the password. Otherwise, continuing the program
        # much later would open the session
        with no_suspension():
            try:
                if choice == "1":
                    vault.login(username, password)
                else:
                    vault.register(username, password)
            except (AuthException, SaveError, FileCorruptedException,
                    VaultBusyError) as e:
                if choice == "2":
                    print("Registration failed:", e)
                    continue
                print("Login failed:", e)
                if not isinstance(e, AuthException):
                    vault.logout()
                    continue
                failed_attempts += 1
                if failed_attempts >= MAX_LOGIN_ATTEMPTS:
                    print("Too many failed attempts. Closing PyCryptoVault.")
                    return
                continue

            failed_attempts = 0
            menu_user(vault, clipboard)

def menu_user(vault: PyCryptoVault, clipboard=None):
    watch.start()
    try:
        while True:
            print("\n--- User Menu ---")
            print("1. List containers")
            print("2. Create a new container")
            print("3. View, edit or delete secrets")
            print("4. Add a secret to a container")
            print("5. Delete a container")
            print("6. Link Google Drive account")
            print("7. Backup to Google Drive")
            print("8. Load backup from Google Drive")
            print("9. Delete user")
            print("10. Logout")
            print("11. Logout and exit")

            option = session_input("Select an option: ")
            try:
                if not run_menu_option(option, vault, clipboard):
                    return
            except UserDeletedError as e:
                print("Error:", e, "The session has been closed.")
                return
            except USER_ERRORS as e:
                print("Error:", e)
    except SessionTimeout as e:
        print(f"\n{e} You must login again.")
    finally:
        vault.logout()
        delete_credentials()

def run_menu_option(option, vault: PyCryptoVault, clipboard=None):
    """Runs an option of the user menu.

    Returns:
        bool: False if the session has ended, True otherwise.
    """
    if option == "1":
        print("Containers:")
        for container in vault.list_containers():
            print("-", container)
    elif option == "2":
        container = vault.create_container(session_input("Enter container name: "))
        print(f"Container '{container.name}' created successfully.")
    elif option == "3":
        show_container(vault, session_input("Enter container ID or name: "),
                       clipboard=clipboard)
    elif option == "4":
        add_secret(vault, session_input("Enter container ID or name: "))
    elif option == "5":
        delete_container(vault, session_input("Enter container ID or name: "))
    elif option == "6":
        run_drive_action(vault.link_google_drive, "Google Drive account linked successfully.")
    elif option == "7":
        back_up(vault)
    elif option == "8":
        return not restore_backup(vault)
    elif option == "9":
        return not delete_user(vault)
    elif option == "10":
        print("Logged out successfully.")
        return False
    elif option == "11":
        print("Logged out successfully. Goodbye!")
        sys.exit()      # menu_user closes the session before leaving
    else:
        print("\nInvalid option, try again.")
    return True

def main():
    session.protect_memory()
    args = parse_args()
    with ending.handled():
        run(args)

def run(args):
    try:
        migrated = migrate()
    except (MigrationError, VaultBusyError) as e:
        print("Error:", e, file=sys.stderr)
        sys.exit(1)
    if migrated.text:       # Not in the output, which scripts may read
        print(migrated.text, file=sys.stderr)

    try:
        clipboard = Clipboard() if args.clipboard else None
    except ClipboardError as e:
        print("Error:", e)
        return

    try:
        if args.command:
            run_pycryptovault(args, clipboard)
        else:
            start_terminal_ui(clipboard)
    except (KeyboardInterrupt, EOFError):
        print("\nInterrupted. Exiting safely.")
        delete_credentials()
    except Terminated as e:
        delete_credentials()
        sys.exit(128 + e.number)    # As if the signal had ended it
    except VaultBusyError as e:     # Before login there is nothing else to do
        print("Error:", e)
    except Exception:
        delete_credentials()
        raise

if __name__ == "__main__":
    main()
