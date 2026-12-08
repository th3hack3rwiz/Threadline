#!/bin/bash
# macOS: double-click to install Threadline (opens in Terminal). Same as running ./install.sh
cd "$(dirname "$0")" || exit 1
bash ./install.sh "$@"
rc=$?
echo
read -r -p "Press Enter to close this window. " _ || true
exit "$rc"
