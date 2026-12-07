#!/usr/bin/env bash
set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

# Include common Homebrew / Framework paths when double-clicked from Finder
export PATH="/opt/homebrew/bin:/usr/local/bin:/Library/Frameworks/Python.framework/Versions/Current/bin:$PATH"

PYTHON_BIN=""
for candidate in python3 python; do
    if command -v "$candidate" >/dev/null 2>&1; then
        PYTHON_BIN="$(command -v "$candidate")"
        break
    fi
done

if [ -z "$PYTHON_BIN" ]; then
    echo "ERROR: Python 3 was not found."
    echo "Install it via https://www.python.org/downloads/ or: brew install python"
    read -n 1 -s -r -p "Press any key to close..."
    exit 1
fi

nohup "$PYTHON_BIN" "$SCRIPT_DIR/download_videos_gui.py" >/dev/null 2>&1 &
disown || true
