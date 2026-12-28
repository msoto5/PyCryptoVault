#!/usr/bin/env python3
"""Checks that an AppImage works, with a temporary user and a virtual screen.

    packaging/check_appimage.py dist/PyCryptoVault-1.2.0-x86_64.AppImage

It needs FUSE, Xvfb and xclip. The AppImage cannot find that xclip, so that
the included one is tested.
"""
import os
import pty
import re
import select
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PASSWORD = "Contrasena-1234!"       # Test data only
XCLIP = "/usr/bin/xclip"

def start_screen():
    read, write = os.pipe()
    server = subprocess.Popen(
        ["Xvfb", "-displayfd", str(write), "-nolisten", "tcp", "-noreset"],
        pass_fds=[write], stderr=subprocess.DEVNULL)
    os.close(write)
    with os.fdopen(read) as pipe:
        return server, ":" + pipe.readline().strip()

def make_environment(folder, display):
    """Nothing from the user, and every program of the system except xclip."""
    programs = folder / "programs"
    programs.mkdir()
    for directory in ("/usr/bin", "/bin"):
        for program in Path(directory).iterdir():
            link = programs / program.name
            if program.name != "xclip" and not link.is_symlink():
                link.symlink_to(program)
    home = folder / "home"
    home.mkdir()
    runtime = folder / "runtime"
    runtime.mkdir(mode=0o700)
    return {"HOME": str(home), "XDG_RUNTIME_DIR": str(runtime), "PATH": str(programs), "DISPLAY": display,
            "TERM": "xterm", "LANG": "C.UTF-8", "QT_QPA_PLATFORM": "xcb"}

def run(command, environment, code=0):
    result = subprocess.run(command, env=environment, capture_output=True,
                            text=True, timeout=60)
    assert result.returncode == code, (command, result)
    return result.stdout

def in_terminal(command, environment, answers):
    """Runs a command in its own terminal, and writes each answer when the text
    that goes with it appears."""
    pid, terminal = pty.fork()
    if pid == 0:
        os.execve(command[0], command, environment)
    output = b""
    end = time.monotonic() + 60
    answers = list(answers)
    while time.monotonic() < end:
        if select.select([terminal], [], [], 0.2)[0]:
            try:
                output += os.read(terminal, 4096)
            except OSError:         # The program has ended
                break
        if answers and answers[0][0].encode() in output:
            output = output.split(answers[0][0].encode(), 1)[1]
            time.sleep(0.3)         # Until it starts to read
            os.write(terminal, answers.pop(0)[1].encode())
    else:
        raise AssertionError(f"{command} does not end: {output}")
    code = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
    os.close(terminal)
    assert code == 0 and not answers, (command, code, answers, output)
    return output.decode()

def check_options(app, environment):
    version = re.search(r"-(\d+\.\d+\.\d+)-", app).group(1)
    assert run([app, "--version"], environment) == f"PyCryptoVault {version}\n"
    text = run([app, "-h"], environment)
    assert "--install" in text and "create-container" in text
    print("ok: options")

def check_installation(app, environment):
    run([app, "--install"], environment)
    home = Path(environment["HOME"])
    command = home / ".local/bin/pycryptovault"
    entry = home / ".local/share/applications/pycryptovault.desktop"
    assert command.read_bytes() == Path(app).read_bytes()
    assert f'Exec="{command}"' in entry.read_text()
    run([str(command), "--version"], environment)
    run([str(command), "--install"], environment)
    run([str(command), "--uninstall"], environment)
    assert not command.exists() and not entry.exists()
    print("ok: installation")

def read_clipboard(environment):
    result = subprocess.run([XCLIP, "-selection", "clipboard", "-out"],
                            env=environment, capture_output=True, timeout=2)
    return result.stdout if result.returncode == 0 else None

def check_terminal(app, environment):
    password = ("assword", PASSWORD + "\n")
    in_terminal([app, "-u", "alice", "register"], environment, [password, password])
    in_terminal([app, "-u", "alice", "create-container", "web"], environment, [password])
    in_terminal([app, "-u", "alice", "generate-secret", "web", "mail"], environment, [password])
    in_terminal([app, "--clipboard", "-u", "alice", "show-container", "web"],
                environment, [password, ("mail", "c"), ("opied", "q")])
    start = time.monotonic()        # PyCryptoVault has already ended
    secret = read_clipboard(environment)
    assert secret, "The secret was not copied"
    while (now := read_clipboard(environment)) == secret:
        assert time.monotonic() - start < 11, "The secret is still in the clipboard"
        time.sleep(0.1)
    # Without an empty text, the desktop could keep the last one
    assert now == b"", f"The clipboard has not been cleared: {now}"
    print(f"ok: terminal client, clipboard cleared after {time.monotonic() - start:.1f} s")

def check_window(app, environment):
    window = subprocess.Popen([app], env=environment, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True)
    end = time.monotonic() + 30
    lock = Path(environment["HOME"]) / ".local/share/pycryptovault"
    while not lock.exists() and window.poll() is None and time.monotonic() < end:
        time.sleep(0.2)
    time.sleep(3)
    if window.poll() is None:
        # The first window answers, so it is working
        assert "already open" in run([app], environment)
        window.terminate()
    output = window.communicate(timeout=30)[0]
    assert window.returncode == 0, (window.returncode, output)
    # A container may not have systemd-logind. Anything else is a problem
    problems = [line for line in output.splitlines()
                if line and "systemd-logind is not available" not in line]
    assert not problems, output
    print("ok: window")

def main():
    app = os.path.abspath(sys.argv[1])
    server, display = start_screen()
    try:
        with tempfile.TemporaryDirectory() as folder, ThreadPoolExecutor() as pool:
            checks = []
            for check in (check_options, check_installation, check_terminal, check_window):
                own = Path(folder) / check.__name__
                own.mkdir()
                checks.append(pool.submit(check, app, make_environment(own, display)))
            for check in checks:
                check.result()
    finally:
        server.terminate()
        server.wait()

if __name__ == "__main__":
    main()
