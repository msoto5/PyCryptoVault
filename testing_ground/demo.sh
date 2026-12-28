#!/bin/bash
# PyCryptoVault demo. See "Demo" in docs/user-manual.md.
set -euo pipefail

if ! command -v expect > /dev/null; then
    echo "This demo needs 'expect'. On Debian or Ubuntu: sudo apt install expect"
    exit 1
fi

# The demo uses a temporary copy, so that it never touches real data
SRC_DIR="$(cd "$(dirname "$0")/../src" && pwd)"
DEMO_DIR="$(mktemp -d)"
trap 'rm -rf "$DEMO_DIR"' EXIT
mkdir "$DEMO_DIR/src"
cp "$SRC_DIR"/*.py "$DEMO_DIR/src/"
cd "$DEMO_DIR/src"
export XDG_DATA_HOME="$DEMO_DIR/data"     # Instead of the folder of the user

# step <title> <pycryptovault arguments> <answers, as expect commands>
step() {
    echo
    read -rp "=== $1. Press Enter to continue "
    expect <<END
        set timeout 30
        proc answer {text reply} {
            expect {
                \$text { sleep 0.5; send -- \$reply }
                timeout { puts "\nThe demo has failed: '\$text' not found"; exit 1 }
                eof { puts "\nThe demo has failed: '\$text' not found"; exit 1 }
            }
        }
        spawn python3 pycryptovault.py -u demo_user $2
        answer "Password:" "Demo-Pass-1234!\r"
        $3
        expect eof
END
}

add_secret() {
    step "Add the secret '$1'" "add-secret web" "
        answer \"Secret name:\" \"$1\r\"
        answer \"Secret content:\" \"$2\r\"
        answer \"Press any key\" \" \""
}

step "Register a user" "register" 'answer "Confirm Password:" "Demo-Pass-1234!\r"'
step "Create a container" "create-container web" ""
step "List the containers" "search-container" ""
add_secret "github" "first-secret"
add_secret "mail" "second-secret"
step "Add a secret with a random password" "generate-secret web bank" ""
step "Show the first secret in the viewer" "show-container web" '
        answer "show/hide" "\r"
        answer "first-secret" ""
        sleep 2
        send "q"'
step "Print the secrets as plain text" "show-container web --print" ""
step "Delete the container" "delete-container web" 'answer "(y/n):" "y\r"'
step "Delete the user" "delete-user" 'answer "(y/n):" "y\r"'

echo
echo "Demo finished."
