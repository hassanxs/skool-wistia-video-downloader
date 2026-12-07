#!/usr/bin/env bash
set -e

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "$0" 2>/dev/null || echo "$0")")" && pwd)"
cd "$SCRIPT_DIR"

PYTHON_BIN=""
for candidate in python3 python; do
    if command -v "$candidate" >/dev/null 2>&1; then
        PYTHON_BIN="$(command -v "$candidate")"
        break
    fi
done

if [ -z "$PYTHON_BIN" ]; then
    MSG="Python 3 was not found. Please install python3 and python3-tk."
    if command -v zenity >/dev/null 2>&1; then
        zenity --error --title="Video Downloader" --text="$MSG"
    elif command -v notify-send >/dev/null 2>&1; then
        notify-send "Video Downloader" "$MSG"
    else
        echo "ERROR: $MSG"
        read -r -p "Press Enter to close..."
    fi
    exit 1
fi

nohup "$PYTHON_BIN" "$SCRIPT_DIR/download_videos_gui.py" >/dev/null 2>&1 &
disown || true
