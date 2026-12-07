# Skool & Wistia Video Downloader

A lightweight, zero-dependency Python desktop app (Tkinter GUI + CLI) for downloading HLS (`.m3u8`) and `.mp4` video streams from **Skool (Mux)**, **Wistia**, and other direct stream hosts.

Videos are remuxed losslessly with `ffmpeg` (`-c copy -movflags +faststart`) — **no re-encoding**, full original quality, and fast downloads.

---

## Features

- **Modern GUI (Dark & Light Themes)** — Resizable layout, color-coded queue statuses, and saved preferences.
- **Flexible Input Parsing**:
  - Paste raw HTML (e.g., `<mux-video ...>` blocks) or plain URLs.
  - Supports **2-line `URL` + `Title`** lists (automatically maps titles to output filenames).
  - Supports single-line `TAB` or `|` delimited `urls.txt` files and `#referer` directives.
- **Smart Skool / Mux Handling**:
  - Automatically applies `Referer: https://www.skool.com/` for Skool stream URLs.
  - Detects expired JWT playback tokens (`?token=...`) and warns you immediately.
- **Fast & Reliable Downloads**:
  - Real-time progress (downloaded size, elapsed video time, speed).
  - **1–4 parallel downloads** in the GUI.
  - **Immediate Stop** (cancels active `ffmpeg` processes cleanly and removes partial files).
  - Automatic HTTP reconnect and retry handling for transient network drops.
- **Queue Management**:
  - Double-click or press `F2` to rename inline; select multiple rows to batch-rename with auto-numbering (`Lesson_01`, `Lesson_02`, …).
  - Windows-safe filename sanitization, duplicate URL removal, reorder (`Up`/`Down`), `Retry Failed`, `Clear Done`, and right-click context menu.

---

## Requirements

1. **Python 3.8+** (standard library only — no `pip install` needed; Linux users may need `python3-tk`).
2. **FFmpeg** (`ffmpeg` and `ffprobe` on `PATH`):
   - **Windows**: `winget install Gyan.FFmpeg`
   - **macOS**: `brew install ffmpeg`
   - **Ubuntu / Debian**: `sudo apt install ffmpeg python3-tk`

---

## Quick Start (GUI)

Clone or download this repository, then double-click the launcher for your OS:

| OS | Launcher | Notes |
| --- | --- | --- |
| **Windows** | `Launch_Windows.bat` | Opens the GUI silently with `pythonw` (no console window). |
| **macOS** | `Launch_macOS.command` | Right-click → **Open** on first run if Gatekeeper prompts. |
| **Linux** | `Launch_Linux.sh` | Run from file manager or `./Launch_Linux.sh`. |

Or launch manually from a terminal:

```bash
python download_videos_gui.py
```

### GUI Tips & Shortcuts
- **Paste & Parse**: Reads your clipboard, extracts video links (and titles if present), and queues them in one click.
- **Load File… / Save List…**: Import or export `urls.txt` lists.
- **Inline Rename**: Double-click any row or press `F2`.
- **Batch Rename**: Select multiple rows, enter a base name, and press `Enter` to auto-number them.
- **Shortcuts**: `Delete` removes selected rows, `Ctrl+A` selects all, right-click opens the context menu.

---

## Supported Input Formats

### 1. Alternating 2-Line (`URL` + `Title`)
```text
https://stream.video.skool.com/abc123.m3u8?token=...
Lesson 1: Getting Started
https://stream.video.skool.com/def456.m3u8?token=...
Lesson 2: Setup Guide
```

### 2. Single-Line (`TAB` or `|` separated)
```text
# Optional default referer for lines below (auto-detected for Skool)
#referer https://www.skool.com/

https://fast.wistia.com/embed/medias/5sbh8hjvcs.m3u8
https://fast.wistia.com/embed/medias/5sbh8hjvcs.m3u8	my_wistia_video
https://example.com/v.m3u8?token=...	https://www.skool.com/	orientation_slides
```

### 3. Raw HTML
Paste any HTML snippet (such as a `<mux-video ...>` element) directly into the GUI — HTML entities like `&amp;` are decoded automatically and only `.m3u8` / `.mp4` stream URLs are extracted.

---

## CLI Usage

You can also run batch downloads directly from the terminal using `download_videos.py`:

```bash
python download_videos.py urls.txt
python download_videos.py urls.txt --outdir "C:\Videos"
python download_videos.py urls.txt --default-referer https://www.skool.com/ --retries 3
python download_videos.py urls.txt --overwrite
```

A `results.txt` summary log is saved in the output folder after each run.

---

## Project Files

- `download_videos_gui.py` — Tkinter desktop GUI
- `download_videos.py` — Core downloader, parser, and CLI
- `Launch_Windows.bat` / `Launch_macOS.command` / `Launch_Linux.sh` — OS double-click launchers
- `urls.txt` — Example URL list template
