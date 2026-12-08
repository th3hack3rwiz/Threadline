#!/bin/bash
# macOS: double-click to start Threadline (opens in Terminal; close the window to stop it). Same as ./start.sh
cd "$(dirname "$0")" || exit 1
exec bash ./start.sh "$@"
