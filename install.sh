#!/usr/bin/env bash
# Threadline one-step installer for macOS and Linux.
#
#   Without a copy of Threadline (downloads it to ~/Threadline, then installs):
#       curl -fsSL https://raw.githubusercontent.com/th3hack3rwiz/Threadline/main/install.sh | bash
#   In a downloaded copy:
#       ./install.sh            (macOS: or double-click "Install Threadline.command")
#   Options are passed to setup.py:  --yes (no questions)  --skip-ui  --skip-ai
#   Non-interactive one-liner:  curl -fsSL .../install.sh | bash -s -- --yes
#   THREADLINE_DIR=/path  changes where the one-liner puts Threadline (THREADLINE_BRANCH: branch, default main).
#
# Needs only curl (or wget) and tar. uv provides Python 3.12; setup.py installs everything else
# (Python packages, a private Node.js if needed, the dashboard build, .env, shortcuts).
set -euo pipefail

REPO="https://github.com/th3hack3rwiz/Threadline"
BRANCH="${THREADLINE_BRANCH:-main}"
say() { printf '\033[96m%s\033[0m\n' "$*"; }
err() { printf '\033[91m%s\033[0m\n' "$*" >&2; }
fetch() {
    if command -v curl >/dev/null 2>&1; then curl -fsSL "$1"
    elif command -v wget >/dev/null 2>&1; then wget -qO- "$1"
    else err "Please install curl (or wget) first."; exit 1
    fi
}

# ---- 1. the project folder: this script's folder, or download Threadline
here=""
src="${BASH_SOURCE[0]:-}"
if [ -n "$src" ] && [ -f "$src" ]; then here="$(cd "$(dirname "$src")" && pwd)"; fi
if [ -n "$here" ] && [ -f "$here/setup.py" ] && [ -d "$here/socmint" ]; then
    cd "$here"
else
    dest="${THREADLINE_DIR:-$HOME/Threadline}"
    if [ -f "$dest/setup.py" ] && [ -d "$dest/socmint" ]; then
        say "Threadline is already in $dest - installing from there."
        if [ -d "$dest/.git" ] && command -v git >/dev/null 2>&1; then
            git -C "$dest" pull --ff-only || say "(could not update it with git pull - continuing with this copy)"
        fi
    elif [ -e "$dest" ] && [ -n "$(ls -A "$dest" 2>/dev/null)" ]; then
        err "$dest exists and is not a Threadline folder. Choose another place: THREADLINE_DIR=/path/to/Threadline"
        exit 1
    elif command -v git >/dev/null 2>&1; then
        say "Downloading Threadline to $dest ..."
        git clone --depth 1 --branch "$BRANCH" "$REPO.git" "$dest"
    else
        say "Downloading Threadline to $dest (no git found - using the $BRANCH branch archive) ..."
        mkdir -p "$dest"
        fetch "$REPO/archive/refs/heads/$BRANCH.tar.gz" | tar -xz -C "$dest" --strip-components=1
    fi
    cd "$dest"
fi

# ---- 2. uv (Python manager; it downloads Python 3.12 for Threadline, the system Python is not touched)
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
if ! command -v uv >/dev/null 2>&1; then
    say "Installing uv (Python manager from astral.sh) ..."
    fetch https://astral.sh/uv/install.sh | sh
    export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
fi
command -v uv >/dev/null 2>&1 || { err "uv could not be installed - see https://docs.astral.sh/uv/"; exit 1; }

# ---- 3. the installer itself. With "curl ... | bash" our stdin is the script, so questions read the terminal.
if [ ! -t 0 ] && (exec </dev/tty) 2>/dev/null; then
    uv run --no-project --python 3.12 setup.py ${1+"$@"} </dev/tty
else
    uv run --no-project --python 3.12 setup.py ${1+"$@"}
fi
