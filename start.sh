#!/usr/bin/env bash
# Start Threadline on macOS / Linux: checks the setup, starts the server and opens http://localhost:8000.
#   ./start.sh [--port 8000] [--no-browser] [--skip-ai] [--lan]
# (macOS: double-click "Start Threadline.command"; Linux: "Threadline" in the applications menu after ./install.sh)
cd "$(dirname "$0")" || exit 1

pause_if_window() {
    # keep a double-clicked window open so the message can be read
    if [ -t 0 ]; then read -r -p "Press Enter to close this window. " _ || true; fi
}

if [ ! -x .venv/bin/python ] || [ ! -f web/dist/index.html ]; then
    printf '\033[93m%s\033[0m\n' "First run - installing Threadline (Python environment + dashboard build) ..."
    if ! bash ./install.sh --yes --skip-ai; then
        printf '\033[91m%s\033[0m\n' "Setup failed (see above)."
        pause_if_window
        exit 1
    fi
fi

.venv/bin/python scripts/launch.py "$@"
rc=$?
if [ "$rc" -ne 0 ] && [ "$rc" -ne 130 ]; then pause_if_window; fi
exit "$rc"
