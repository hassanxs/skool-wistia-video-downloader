#!/usr/bin/env python3
"""
download_videos_gui.py

A polished tkinter GUI front-end for download_videos.py.

Paste raw HTML (e.g. a whole <mux-video ...> block), plain URLs, or load a
urls.txt file. Extracts video stream URLs (.m3u8 / .mp4), cleans HTML entities,
deduplicates, supports inline/batch renaming, real-time ffmpeg progress,
immediate cancellation, parallel downloads, and Dark/Light themes.

Run it with:  python download_videos_gui.py
"""

import concurrent.futures
import html as html_mod
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from urllib.parse import urlparse

import download_videos as dv

# Matches a URL and stops at whitespace, a quote, an angle bracket or a slash-escape.
URL_RE = re.compile(r'https?://[^\s"\'<>\\]+', re.IGNORECASE)

CONFIG_PATH = Path(__file__).resolve().parent / "gui_config.json"
SUBPROCESS_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)

THEMES = {
    "dark": {
        "bg": "#111827",
        "surface": "#1f2937",
        "surface_alt": "#182130",
        "input_bg": "#0f172a",
        "border": "#374151",
        "fg": "#f3f4f6",
        "fg_muted": "#9ca3af",
        "accent": "#3b82f6",
        "accent_hover": "#2563eb",
        "accent_fg": "#ffffff",
        "danger": "#ef4444",
        "danger_hover": "#dc2626",
        "success": "#10b981",
        "warning": "#f59e0b",
        "select_bg": "#1d4ed8",
        "select_fg": "#ffffff",
        "btn_bg": "#2b3545",
        "btn_hover": "#374151",
        "header_bg": "#0f172a",
        "status_queued": "#9ca3af",
        "status_downloading": "#fbbf24",
        "status_done": "#34d399",
        "status_failed": "#f87171",
        "status_stopped": "#94a3b8",
        "badge_ok_bg": "#064e3b",
        "badge_ok_fg": "#6ee7b7",
        "badge_err_bg": "#7f1d1d",
        "badge_err_fg": "#fca5a5",
    },
    "light": {
        "bg": "#f1f5f9",
        "surface": "#ffffff",
        "surface_alt": "#f8fafc",
        "input_bg": "#ffffff",
        "border": "#cbd5e1",
        "fg": "#0f172a",
        "fg_muted": "#64748b",
        "accent": "#2563eb",
        "accent_hover": "#1d4ed8",
        "accent_fg": "#ffffff",
        "danger": "#dc2626",
        "danger_hover": "#b91c1c",
        "success": "#059669",
        "warning": "#d97706",
        "select_bg": "#dbeafe",
        "select_fg": "#1e3a8a",
        "btn_bg": "#e2e8f0",
        "btn_hover": "#cbd5e1",
        "header_bg": "#ffffff",
        "status_queued": "#64748b",
        "status_downloading": "#b45309",
        "status_done": "#047857",
        "status_failed": "#b91c1c",
        "status_stopped": "#64748b",
        "badge_ok_bg": "#d1fae5",
        "badge_ok_fg": "#065f46",
        "badge_err_bg": "#fee2e2",
        "badge_err_fg": "#991b1b",
    },
}

STATUS_LABELS = {
    "queued": "Queued",
    "downloading": "Downloading",
    "done": "Done",
    "failed": "Failed",
    "stopped": "Stopped",
}


def extract_urls(text):
    """Pull the video stream URLs out of arbitrary pasted text/HTML."""
    text = html_mod.unescape(text)  # &amp; -> &, etc.
    urls = []
    for match in URL_RE.finditer(text):
        url = match.group(0).rstrip(".,;)")
        low = url.lower()
        if ".m3u8" in low or ".mp4" in low:  # keep only stream/media URLs
            urls.append(url)
    seen = set()
    unique = []
    for url in urls:
        if url not in seen:
            seen.add(url)
            unique.append(url)
    return unique


def detect_source(url):
    """Return a short human-readable host badge for a URL."""
    host = (urlparse(url).hostname or "").lower()
    if "skool.com" in host:
        return "Skool"
    if "wistia" in host:
        return "Wistia"
    if "mux.com" in host:
        return "Mux"
    return host or "Web"


def format_duration(seconds):
    """Format seconds as MM:SS or H:MM:SS."""
    if seconds is None or seconds < 0:
        return "--:--"
    total = int(round(seconds))
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    if hrs:
        return "%d:%02d:%02d" % (hrs, mins, secs)
    return "%02d:%02d" % (mins, secs)


def format_size(num_bytes):
    """Format a byte count cleanly."""
    if num_bytes is None or num_bytes < 0:
        return ""
    if num_bytes < 1024 * 1024:
        return "%.0f KB" % (num_bytes / 1024.0)
    if num_bytes < 1024 * 1024 * 1024:
        return "%.1f MB" % (num_bytes / (1024.0 * 1024.0))
    return "%.2f GB" % (num_bytes / (1024.0 * 1024.0 * 1024.0))


def probe_duration_quiet(path, ffprobe):
    """Run ffprobe without flashing a console window on Windows."""
    if not ffprobe:
        return None
    try:
        res = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            capture_output=True,
            text=True,
            creationflags=SUBPROCESS_FLAGS,
        )
        raw = (res.stdout or "").strip()
        return float(raw) if raw else None
    except Exception:
        return None


def _apply_windows_titlebar(window, dark):
    """Sync the Windows 10/11 window title bar with the active theme."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        if not hwnd:
            hwnd = window.winfo_id()
        value = ctypes.c_int(1 if dark else 0)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attr, ctypes.byref(value), ctypes.sizeof(value)
            )
    except Exception:
        pass


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Skool & Wistia Video Downloader")
        self.minsize(920, 680)

        self.config_data = self._load_config()
        self.theme_name = self.config_data.get("theme", "dark")
        if self.theme_name not in THEMES:
            self.theme_name = "dark"

        self.geometry(self.config_data.get("geometry", "1100x800"))

        self.ffmpeg = dv.find_exe("ffmpeg")
        self.ffprobe = dv.find_exe("ffprobe")

        self.worker = None
        self.is_downloading = False
        self.stop_flag = threading.Event()
        self._queue = queue.Queue()
        self._proc_lock = threading.Lock()
        self._active_procs = set()
        self._path_lock = threading.Lock()
        self._reserved_paths = set()
        self._item_meta = {}  # iid -> {"referer": str, "status_key": str, "out_path": str}
        self._inline_editor = None

        self.style = ttk.Style(self)
        try:
            self.style.theme_use("clam")
        except tk.TclError:
            pass

        self._build()
        self._apply_theme()
        self._bind_shortcuts()

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.log("Ready. ffmpeg: %s" % (self.ffmpeg or "NOT FOUND"))
        if not self.ffprobe:
            self.log("Note: ffprobe not found on PATH (duration probing disabled).")
        self._update_summary()
        self.after(80, self._poll_queue)

    # ------------------------------------------------------------- config
    def _load_config(self):
        try:
            if CONFIG_PATH.is_file():
                return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
        return {}

    def _save_config(self):
        data = {
            "theme": self.theme_name,
            "outdir": self.out_var.get().strip(),
            "default_referer": self.ref_var.get().strip(),
            "concurrency": int(self.concurrency_var.get() or 2),
            "geometry": self.geometry(),
        }
        try:
            CONFIG_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except Exception:
            pass

    # ------------------------------------------------------------------ UI
    def _build(self):
        # Header bar
        self.header = tk.Frame(self, height=54)
        self.header.pack(fill="x", side="top")
        self.header.pack_propagate(False)

        title_box = tk.Frame(self.header)
        title_box.pack(side="left", padx=14, pady=8)
        self.title_box = title_box

        self.title_lbl = tk.Label(
            title_box,
            text="Video Downloader",
            font=("Segoe UI", 13, "bold"),
            anchor="w",
        )
        self.title_lbl.pack(side="left")

        self.subtitle_lbl = tk.Label(
            title_box,
            text="  |  Skool / Mux / Wistia lossless remuxer",
            font=("Segoe UI", 9),
            anchor="w",
        )
        self.subtitle_lbl.pack(side="left", padx=(4, 0), pady=(3, 0))

        header_right = tk.Frame(self.header)
        header_right.pack(side="right", padx=14, pady=8)
        self.header_right = header_right

        self.ffmpeg_badge = tk.Label(
            header_right,
            text=("  ffmpeg ready  " if self.ffmpeg else "  ffmpeg missing  "),
            font=("Segoe UI", 9, "bold"),
            padx=8,
            pady=3,
        )
        self.ffmpeg_badge.pack(side="left", padx=(0, 10))

        self.theme_btn = ttk.Button(
            header_right,
            text="Light Theme",
            command=self.toggle_theme,
            width=12,
        )
        self.theme_btn.pack(side="left")

        self.header_sep = tk.Frame(self, height=1)
        self.header_sep.pack(fill="x", side="top")

        # Main container
        self.main_wrap = ttk.Frame(self, padding=(12, 10, 12, 6))
        self.main_wrap.pack(fill="both", expand=True)

        # Resizable vertical PanedWindow
        self.paned = ttk.PanedWindow(self.main_wrap, orient="vertical")
        self.paned.pack(fill="both", expand=True)

        # ---- Pane 1: Input / Paste ----
        paste_frame = ttk.LabelFrame(
            self.paned,
            text="  Paste Raw HTML / Video URLs  (e.g. <mux-video> block or .m3u8 / .mp4 links)  ",
            padding=(8, 6),
        )
        self.paned.add(paste_frame, weight=2)

        paste_text_wrap = ttk.Frame(paste_frame)
        paste_text_wrap.pack(fill="both", expand=True)

        self.paste = tk.Text(
            paste_text_wrap,
            height=5,
            wrap="word",
            font=("Consolas", 9),
            relief="flat",
            borderwidth=1,
            highlightthickness=1,
            undo=True,
        )
        self.paste.pack(side="left", fill="both", expand=True)
        sb_paste = ttk.Scrollbar(paste_text_wrap, orient="vertical", command=self.paste.yview)
        sb_paste.pack(side="right", fill="y")
        self.paste.config(yscrollcommand=sb_paste.set)

        paste_btns = ttk.Frame(paste_frame)
        paste_btns.pack(fill="x", pady=(6, 0))

        ttk.Button(
            paste_btns,
            text="Paste & Parse",
            style="Accent.TButton",
            command=self.paste_and_parse,
        ).pack(side="left")
        ttk.Button(paste_btns, text="Parse Links", command=self.parse).pack(
            side="left", padx=(6, 0)
        )
        ttk.Button(paste_btns, text="Load File...", command=self.load_list).pack(
            side="left", padx=(6, 0)
        )
        ttk.Button(paste_btns, text="Save List...", command=self.save_list).pack(
            side="left", padx=(6, 0)
        )
        ttk.Button(
            paste_btns,
            text="Clear Input",
            command=lambda: self.paste.delete("1.0", "end"),
        ).pack(side="right")

        # ---- Pane 2: Queue Table ----
        queue_frame = ttk.LabelFrame(
            self.paned,
            text="  Video Queue  (double-click or press F2 to rename inline)  ",
            padding=(8, 6),
        )
        self.paned.add(queue_frame, weight=5)

        tree_wrap = ttk.Frame(queue_frame)
        tree_wrap.pack(fill="both", expand=True)

        cols = ("name", "source", "url", "progress", "status")
        self.tree = ttk.Treeview(
            tree_wrap,
            columns=cols,
            show="headings",
            selectmode="extended",
        )
        self.tree.heading("name", text="Output Name")
        self.tree.heading("source", text="Source")
        self.tree.heading("url", text="Stream URL")
        self.tree.heading("progress", text="Progress / Info")
        self.tree.heading("status", text="Status")

        self.tree.column("name", width=230, minwidth=120)
        self.tree.column("source", width=80, minwidth=65, anchor="center", stretch=False)
        self.tree.column("url", width=410, minwidth=180)
        self.tree.column("progress", width=180, minwidth=120, anchor="center", stretch=False)
        self.tree.column("status", width=105, minwidth=85, anchor="center", stretch=False)

        self.tree.pack(side="left", fill="both", expand=True)
        sb_tree = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.tree.yview)
        sb_tree.pack(side="right", fill="y")
        self.tree.config(yscrollcommand=sb_tree.set)

        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.tree.bind("<Double-1>", self._on_tree_double_click)
        self.tree.bind("<Button-3>", self._on_tree_right_click)

        # Queue toolbar
        qbar = ttk.Frame(queue_frame)
        qbar.pack(fill="x", pady=(6, 0))

        ttk.Label(qbar, text="Name:").pack(side="left")
        self.name_var = tk.StringVar()
        self.name_entry = ttk.Entry(qbar, textvariable=self.name_var, width=28)
        self.name_entry.pack(side="left", padx=(4, 4))
        self.name_entry.bind("<Return>", lambda _e: self.apply_name())

        ttk.Button(qbar, text="Apply", command=self.apply_name).pack(side="left")
        ttk.Separator(qbar, orient="vertical").pack(side="left", fill="y", padx=8, pady=2)

        ttk.Button(qbar, text="Up", width=4, command=lambda: self.move_selected(-1)).pack(
            side="left"
        )
        ttk.Button(qbar, text="Down", width=5, command=lambda: self.move_selected(1)).pack(
            side="left", padx=(4, 0)
        )
        ttk.Separator(qbar, orient="vertical").pack(side="left", fill="y", padx=8, pady=2)

        ttk.Button(qbar, text="Retry Failed", command=self.retry_failed).pack(side="left")
        ttk.Button(qbar, text="Remove", command=self.remove_selected).pack(
            side="left", padx=(4, 0)
        )
        ttk.Button(qbar, text="Clear Done", command=self.clear_done).pack(
            side="left", padx=(4, 0)
        )
        ttk.Button(qbar, text="Clear All", command=self.clear_all).pack(side="right")

        # Context menu for queue
        self.ctx_menu = tk.Menu(self, tearoff=0)
        self.ctx_menu.add_command(label="Rename (F2)", command=self.start_inline_rename)
        self.ctx_menu.add_command(label="Copy URL", command=self.copy_selected_urls)
        self.ctx_menu.add_command(label="Mark as Queued (Retry)", command=self.retry_selected)
        self.ctx_menu.add_separator()
        self.ctx_menu.add_command(label="Open Output Folder", command=self.open_output_folder)
        self.ctx_menu.add_separator()
        self.ctx_menu.add_command(label="Remove Selected (Del)", command=self.remove_selected)

        # ---- Pane 3: Output, Controls & Log ----
        bottom_pane = ttk.Frame(self.paned)
        self.paned.add(bottom_pane, weight=3)

        out = ttk.LabelFrame(bottom_pane, text="  Output & Download Settings  ", padding=(8, 6))
        out.pack(fill="x", pady=(0, 6))

        ttk.Label(out, text="Output Folder:").grid(row=0, column=0, sticky="w", padx=(0, 6), pady=3)
        default_dir = self.config_data.get("outdir") or str(Path.home() / "Downloads")
        self.out_var = tk.StringVar(value=default_dir)
        ttk.Entry(out, textvariable=self.out_var).grid(row=0, column=1, columnspan=3, sticky="ew", pady=3)
        ttk.Button(out, text="Browse...", command=self.browse).grid(row=0, column=4, padx=(6, 4), pady=3)
        ttk.Button(out, text="Open Folder", command=self.open_output_folder).grid(row=0, column=5, pady=3)

        ttk.Label(out, text="Default Referer:").grid(row=1, column=0, sticky="w", padx=(0, 6), pady=3)
        self.ref_var = tk.StringVar(value=self.config_data.get("default_referer", ""))
        ttk.Entry(out, textvariable=self.ref_var).grid(row=1, column=1, sticky="ew", pady=3)

        ttk.Label(out, text="Parallel:").grid(row=1, column=2, sticky="e", padx=(14, 4), pady=3)
        saved_conc = int(self.config_data.get("concurrency", 2))
        saved_conc = max(1, min(4, saved_conc))
        self.concurrency_var = tk.IntVar(value=saved_conc)
        self.conc_spin = ttk.Spinbox(
            out,
            from_=1,
            to=4,
            textvariable=self.concurrency_var,
            width=4,
            state="readonly",
        )
        self.conc_spin.grid(row=1, column=3, sticky="w", pady=3)

        self.redownload_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            out,
            text="Re-download done",
            variable=self.redownload_var,
        ).grid(row=1, column=4, columnspan=2, sticky="e", padx=(8, 0), pady=3)

        out.columnconfigure(1, weight=1)

        # Action bar
        act = ttk.Frame(bottom_pane)
        act.pack(fill="x", pady=(0, 6))

        self.progress = ttk.Progressbar(act, mode="determinate")
        self.progress.pack(side="left", fill="x", expand=True)

        self.progress_lbl = ttk.Label(act, text="0 / 0", width=9, anchor="center")
        self.progress_lbl.pack(side="left", padx=(6, 6))

        self.download_btn = ttk.Button(
            act,
            text="Download",
            style="Accent.TButton",
            width=14,
            command=self.start_download,
        )
        self.download_btn.pack(side="left", padx=(0, 6))

        self.stop_btn = ttk.Button(
            act,
            text="Stop",
            style="Danger.TButton",
            width=10,
            command=self.stop_download,
            state="disabled",
        )
        self.stop_btn.pack(side="left")

        # Log panel
        logf = ttk.LabelFrame(bottom_pane, text="  Activity Log  ", padding=(8, 6))
        logf.pack(fill="both", expand=True)

        log_top = ttk.Frame(logf)
        log_top.pack(fill="both", expand=True)

        self.log_box = tk.Text(
            log_top,
            height=6,
            wrap="word",
            state="disabled",
            font=("Consolas", 9),
            relief="flat",
            borderwidth=1,
            highlightthickness=1,
        )
        self.log_box.pack(side="left", fill="both", expand=True)
        sb_log = ttk.Scrollbar(log_top, orient="vertical", command=self.log_box.yview)
        sb_log.pack(side="right", fill="y")
        self.log_box.config(yscrollcommand=sb_log.set)

        log_btns = ttk.Frame(logf)
        log_btns.pack(fill="x", pady=(4, 0))
        ttk.Button(log_btns, text="Clear Log", command=self.clear_log).pack(side="right")

        # Bottom status bar
        self.status_sep = tk.Frame(self, height=1)
        self.status_sep.pack(fill="x", side="bottom")

        self.statusbar = tk.Frame(self, height=28)
        self.statusbar.pack(fill="x", side="bottom")
        self.statusbar.pack_propagate(False)

        self.summary_var = tk.StringVar(value="Queue empty")
        self.summary_lbl = tk.Label(
            self.statusbar,
            textvariable=self.summary_var,
            font=("Segoe UI", 9),
            anchor="w",
        )
        self.summary_lbl.pack(side="left", padx=12)

        self.activity_var = tk.StringVar(value="Idle")
        self.activity_lbl = tk.Label(
            self.statusbar,
            textvariable=self.activity_var,
            font=("Segoe UI", 9),
            anchor="e",
        )
        self.activity_lbl.pack(side="right", padx=12)

    # ------------------------------------------------------------ theming
    def toggle_theme(self):
        self.theme_name = "light" if self.theme_name == "dark" else "dark"
        self._apply_theme()
        self._save_config()

    def _apply_theme(self):
        p = THEMES[self.theme_name]
        is_dark = self.theme_name == "dark"

        self.configure(bg=p["bg"])
        self.theme_btn.config(text=("Light Theme" if is_dark else "Dark Theme"))

        # Header & statusbar tk widgets
        self.header.config(bg=p["header_bg"])
        self.title_box.config(bg=p["header_bg"])
        self.header_right.config(bg=p["header_bg"])
        self.title_lbl.config(bg=p["header_bg"], fg=p["fg"])
        self.subtitle_lbl.config(bg=p["header_bg"], fg=p["fg_muted"])
        self.header_sep.config(bg=p["border"])

        if self.ffmpeg:
            self.ffmpeg_badge.config(bg=p["badge_ok_bg"], fg=p["badge_ok_fg"])
        else:
            self.ffmpeg_badge.config(bg=p["badge_err_bg"], fg=p["badge_err_fg"])

        self.status_sep.config(bg=p["border"])
        self.statusbar.config(bg=p["header_bg"])
        self.summary_lbl.config(bg=p["header_bg"], fg=p["fg_muted"])
        self.activity_lbl.config(bg=p["header_bg"], fg=p["fg_muted"])

        # Text widgets
        for txt in (self.paste, self.log_box):
            txt.config(
                bg=p["input_bg"],
                fg=p["fg"],
                insertbackground=p["fg"],
                selectbackground=p["select_bg"],
                selectforeground=p["select_fg"],
                highlightbackground=p["border"],
                highlightcolor=p["accent"],
            )

        # Context menu
        self.ctx_menu.config(
            bg=p["surface"],
            fg=p["fg"],
            activebackground=p["select_bg"],
            activeforeground=p["select_fg"],
        )

        # ttk Styles
        s = self.style
        s.configure(".", background=p["bg"], foreground=p["fg"], font=("Segoe UI", 9))
        s.configure("TFrame", background=p["bg"])
        s.configure("TPanedwindow", background=p["bg"])
        s.configure("Sash", sashthickness=6, gripcount=0, background=p["border"])
        s.configure("TSeparator", background=p["border"])

        s.configure(
            "TLabelframe",
            background=p["bg"],
            bordercolor=p["border"],
            lightcolor=p["border"],
            darkcolor=p["border"],
        )
        s.configure(
            "TLabelframe.Label",
            background=p["bg"],
            foreground=p["fg_muted"],
            font=("Segoe UI", 9, "bold"),
        )
        s.configure("TLabel", background=p["bg"], foreground=p["fg"])
        s.configure("TCheckbutton", background=p["bg"], foreground=p["fg"])
        s.map("TCheckbutton", background=[("active", p["bg"])])

        s.configure(
            "TEntry",
            fieldbackground=p["input_bg"],
            foreground=p["fg"],
            bordercolor=p["border"],
            lightcolor=p["border"],
            darkcolor=p["border"],
            insertcolor=p["fg"],
            padding=(6, 4),
        )
        s.map("TEntry", bordercolor=[("focus", p["accent"])])

        s.configure(
            "TSpinbox",
            fieldbackground=p["input_bg"],
            foreground=p["fg"],
            background=p["btn_bg"],
            arrowcolor=p["fg"],
            bordercolor=p["border"],
            padding=(4, 3),
        )

        s.configure(
            "TButton",
            background=p["btn_bg"],
            foreground=p["fg"],
            bordercolor=p["border"],
            lightcolor=p["btn_bg"],
            darkcolor=p["btn_bg"],
            padding=(10, 4),
            font=("Segoe UI", 9),
        )
        s.map(
            "TButton",
            background=[("active", p["btn_hover"]), ("disabled", p["surface_alt"])],
            foreground=[("disabled", p["fg_muted"])],
        )

        s.configure(
            "Accent.TButton",
            background=p["accent"],
            foreground=p["accent_fg"],
            bordercolor=p["accent"],
            lightcolor=p["accent"],
            darkcolor=p["accent"],
            padding=(12, 5),
            font=("Segoe UI", 9, "bold"),
        )
        s.map(
            "Accent.TButton",
            background=[("active", p["accent_hover"]), ("disabled", p["surface_alt"])],
            foreground=[("disabled", p["fg_muted"])],
        )

        s.configure(
            "Danger.TButton",
            background=p["danger"],
            foreground=p["accent_fg"],
            bordercolor=p["danger"],
            lightcolor=p["danger"],
            darkcolor=p["danger"],
            padding=(10, 5),
            font=("Segoe UI", 9, "bold"),
        )
        s.map(
            "Danger.TButton",
            background=[("active", p["danger_hover"]), ("disabled", p["surface_alt"])],
            foreground=[("disabled", p["fg_muted"])],
        )

        s.configure(
            "Treeview",
            background=p["surface"],
            fieldbackground=p["surface"],
            foreground=p["fg"],
            bordercolor=p["border"],
            rowheight=26,
            font=("Segoe UI", 9),
        )
        s.configure(
            "Treeview.Heading",
            background=p["surface_alt"],
            foreground=p["fg"],
            bordercolor=p["border"],
            relief="flat",
            padding=(6, 5),
            font=("Segoe UI", 9, "bold"),
        )
        s.map(
            "Treeview",
            background=[("selected", p["select_bg"])],
            foreground=[("selected", p["select_fg"])],
        )
        s.map(
            "Treeview.Heading",
            background=[("active", p["btn_hover"])],
        )

        s.configure(
            "Horizontal.TProgressbar",
            troughcolor=p["surface_alt"],
            background=p["accent"],
            bordercolor=p["border"],
            lightcolor=p["accent"],
            darkcolor=p["accent"],
            thickness=14,
        )

        s.configure(
            "Vertical.TScrollbar",
            background=p["btn_bg"],
            troughcolor=p["surface_alt"],
            bordercolor=p["border"],
            arrowcolor=p["fg_muted"],
        )

        # Row status tags
        self.tree.tag_configure("queued", foreground=p["status_queued"])
        self.tree.tag_configure("downloading", foreground=p["status_downloading"])
        self.tree.tag_configure("done", foreground=p["status_done"])
        self.tree.tag_configure("failed", foreground=p["status_failed"])
        self.tree.tag_configure("stopped", foreground=p["status_stopped"])
        self.tree.tag_configure("odd", background=p["surface_alt"])
        self.tree.tag_configure("even", background=p["surface"])

        _apply_windows_titlebar(self, is_dark)

    def _bind_shortcuts(self):
        self.tree.bind("<Delete>", lambda _e: self.remove_selected())
        self.tree.bind("<F2>", lambda _e: self.start_inline_rename())
        self.tree.bind("<Control-a>", self._select_all_tree)
        self.tree.bind("<Control-A>", self._select_all_tree)

    def _select_all_tree(self, _event=None):
        self.tree.selection_set(self.tree.get_children())
        return "break"

    # ------------------------------------------------------------ helpers
    def _ui(self, fn):
        """Schedule a UI update to run on the main thread (thread-safe)."""
        self._queue.put(fn)

    def _poll_queue(self):
        while True:
            try:
                fn = self._queue.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except Exception:
                pass
        self.after(80, self._poll_queue)

    def log(self, message):
        ts = datetime.now().strftime("%H:%M:%S")
        line = "[%s] %s\n" % (ts, message)

        def _write(text=line):
            self.log_box.config(state="normal")
            self.log_box.insert("end", text)
            self.log_box.see("end")
            self.log_box.config(state="disabled")

        self._ui(_write)

    def clear_log(self):
        self.log_box.config(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.config(state="disabled")

    def _restripe_tree(self):
        for idx, iid in enumerate(self.tree.get_children()):
            status_key = self._item_meta.get(iid, {}).get("status_key", "queued")
            stripe = "odd" if idx % 2 else "even"
            self.tree.item(iid, tags=(status_key, stripe))

    def _set_item_status(self, iid, status_key, progress_text=None):
        def _apply():
            if not self.tree.exists(iid):
                return
            meta = self._item_meta.setdefault(iid, {"referer": "", "status_key": "queued", "out_path": ""})
            meta["status_key"] = status_key
            self.tree.set(iid, "status", STATUS_LABELS.get(status_key, status_key))
            if progress_text is not None:
                self.tree.set(iid, "progress", progress_text)
            idx = self.tree.index(iid)
            stripe = "odd" if idx % 2 else "even"
            self.tree.item(iid, tags=(status_key, stripe))
            self._update_summary()

        self._ui(_apply)

    def _set_item_progress(self, iid, progress_text):
        def _apply():
            if self.tree.exists(iid):
                self.tree.set(iid, "progress", progress_text)

        self._ui(_apply)

    def _update_summary(self):
        children = self.tree.get_children()
        total = len(children)
        if not total:
            self.summary_var.set("Queue empty")
            return
        counts = {"queued": 0, "downloading": 0, "done": 0, "failed": 0, "stopped": 0}
        for iid in children:
            key = self._item_meta.get(iid, {}).get("status_key", "queued")
            counts[key] = counts.get(key, 0) + 1
        parts = ["Total: %d" % total]
        if counts["downloading"]:
            parts.append("Downloading: %d" % counts["downloading"])
        if counts["queued"]:
            parts.append("Queued: %d" % counts["queued"])
        if counts["done"]:
            parts.append("Done: %d" % counts["done"])
        if counts["failed"]:
            parts.append("Failed: %d" % counts["failed"])
        if counts["stopped"]:
            parts.append("Stopped: %d" % counts["stopped"])
        self.summary_var.set("  |  ".join(parts))

    def existing_urls(self):
        return {self.tree.item(iid, "values")[2] for iid in self.tree.get_children()}

    def _add_queue_item(self, url, name="", referer=""):
        clean_name = dv.safe_filename(name) if name else dv.default_name(url)
        if not clean_name:
            clean_name = dv.default_name(url)
        source = detect_source(url)
        idx = len(self.tree.get_children())
        stripe = "odd" if idx % 2 else "even"
        iid = self.tree.insert(
            "",
            "end",
            values=(clean_name, source, url, "-", STATUS_LABELS["queued"]),
            tags=("queued", stripe),
        )
        self._item_meta[iid] = {"referer": referer, "status_key": "queued", "out_path": ""}
        return iid

    # ------------------------------------------------------------ actions
    def paste_and_parse(self):
        try:
            clip = self.clipboard_get()
        except tk.TclError:
            messagebox.showinfo("Clipboard empty", "No text found on the clipboard.")
            return
        if not clip.strip():
            messagebox.showinfo("Clipboard empty", "Clipboard text is empty.")
            return
        self.paste.delete("1.0", "end")
        self.paste.insert("1.0", clip)
        self.parse()

    def parse(self):
        text = self.paste.get("1.0", "end")
        urls = extract_urls(text)
        if not urls:
            messagebox.showinfo(
                "No links found",
                "No .m3u8 or .mp4 URLs were found in the pasted text.",
            )
            return
        known = self.existing_urls()
        added = 0
        for url in urls:
            if url in known:
                continue
            self._add_queue_item(url)
            known.add(url)
            added += 1
        self._update_summary()
        self.log(
            "Parsed %d URL(s), added %d new (skipped %d duplicate(s))."
            % (len(urls), added, len(urls) - added)
        )

    def load_list(self):
        path = filedialog.askopenfilename(
            title="Load URL list",
            filetypes=[("Text files", "*.txt"), ("All files", "*.*")],
            initialdir=str(Path(__file__).resolve().parent),
        )
        if not path:
            return
        try:
            entries = dv.parse_entries(path)
        except OSError as exc:
            messagebox.showerror("Load failed", str(exc))
            return
        if not entries:
            messagebox.showinfo("Empty list", "No URLs found in %s" % Path(path).name)
            return
        known = self.existing_urls()
        added = 0
        for entry in entries:
            url = entry["url"]
            if url in known:
                continue
            self._add_queue_item(url, name=entry.get("name", ""), referer=entry.get("referer", ""))
            known.add(url)
            added += 1
        self._update_summary()
        self.log(
            "Loaded %d URL(s) from %s (%d new, %d duplicate(s))."
            % (len(entries), Path(path).name, added, len(entries) - added)
        )

    def save_list(self):
        children = self.tree.get_children()
        if not children:
            messagebox.showinfo("Nothing to save", "The queue is empty.")
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".txt",
            filetypes=[("Text files", "*.txt")],
            initialfile="urls.txt",
            initialdir=str(Path(__file__).resolve().parent),
        )
        if not path:
            return
        default_ref = self.ref_var.get().strip()
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("# Saved from Video Downloader GUI\n")
            if default_ref:
                handle.write("#referer %s\n" % default_ref)
            for iid in children:
                name, _src, url, _prog, _status = self.tree.item(iid, "values")
                ref = self._item_meta.get(iid, {}).get("referer", "")
                if ref:
                    handle.write("%s\t%s\t%s\n" % (url, ref, name))
                else:
                    handle.write("%s\t%s\n" % (url, name))
        self.log("Saved %d link(s) to %s" % (len(children), path))

    def _on_tree_select(self, _event=None):
        sel = self.tree.selection()
        if len(sel) == 1:
            self.name_var.set(self.tree.item(sel[0], "values")[0])

    def _on_tree_double_click(self, event):
        region = self.tree.identify_region(event.x, event.y)
        if region != "cell":
            return
        iid = self.tree.identify_row(event.y)
        if iid:
            self.tree.selection_set(iid)
            self.start_inline_rename(iid)

    def _on_tree_right_click(self, event):
        iid = self.tree.identify_row(event.y)
        if iid and iid not in self.tree.selection():
            self.tree.selection_set(iid)
        if self.tree.selection():
            try:
                self.ctx_menu.tk_popup(event.x_root, event.y_root)
            finally:
                self.ctx_menu.grab_release()

    def start_inline_rename(self, iid=None):
        if self.is_downloading:
            return
        self._cancel_inline_rename()
        if iid is None:
            sel = self.tree.selection()
            if not sel:
                return
            iid = sel[0]
        bbox = self.tree.bbox(iid, "name")
        if not bbox:
            return
        x, y, w, h = bbox
        current = self.tree.item(iid, "values")[0]

        entry = ttk.Entry(self.tree)
        entry.insert(0, current)
        entry.select_range(0, "end")
        entry.place(x=x, y=y, width=max(w, 120), height=h)
        entry.focus_set()

        committed = {"done": False}

        def commit(_event=None):
            if committed["done"]:
                return
            committed["done"] = True
            raw = entry.get().strip()
            entry.destroy()
            self._inline_editor = None
            if raw and self.tree.exists(iid):
                clean = dv.safe_filename(raw) or current
                self.tree.set(iid, "name", clean)
                self.name_var.set(clean)

        def cancel(_event=None):
            if committed["done"]:
                return
            committed["done"] = True
            entry.destroy()
            self._inline_editor = None

        entry.bind("<Return>", commit)
        entry.bind("<Escape>", cancel)
        entry.bind("<FocusOut>", commit)
        self._inline_editor = entry

    def _cancel_inline_rename(self):
        if self._inline_editor is not None:
            try:
                self._inline_editor.destroy()
            except Exception:
                pass
            self._inline_editor = None

    def apply_name(self):
        raw = self.name_var.get().strip()
        if not raw:
            return
        sel = self.tree.selection()
        if not sel:
            return
        clean_base = dv.safe_filename(raw)
        if not clean_base:
            messagebox.showwarning("Invalid name", "Please enter a valid filename.")
            return
        if len(sel) == 1:
            self.tree.set(sel[0], "name", clean_base)
        else:
            width = max(2, len(str(len(sel))))
            for idx, iid in enumerate(sel, start=1):
                numbered = "%s_%0*d" % (clean_base, width, idx)
                self.tree.set(iid, "name", numbered)
        self.name_var.set("")

    def move_selected(self, delta):
        if self.is_downloading:
            return
        sel = list(self.tree.selection())
        if not sel:
            return
        if delta > 0:
            sel.reverse()
        total = len(self.tree.get_children())
        for iid in sel:
            idx = self.tree.index(iid)
            new_idx = max(0, min(total - 1, idx + delta))
            self.tree.move(iid, "", new_idx)
        self._restripe_tree()

    def copy_selected_urls(self):
        sel = self.tree.selection()
        if not sel:
            return
        urls = [self.tree.item(iid, "values")[2] for iid in sel]
        self.clipboard_clear()
        self.clipboard_append("\n".join(urls))
        self.log("Copied %d URL(s) to clipboard." % len(urls))

    def retry_selected(self):
        if self.is_downloading:
            return
        count = 0
        for iid in self.tree.selection():
            self._set_item_status(iid, "queued", "-")
            count += 1
        if count:
            self.log("Marked %d item(s) as queued." % count)

    def retry_failed(self):
        if self.is_downloading:
            return
        count = 0
        for iid in self.tree.get_children():
            key = self._item_meta.get(iid, {}).get("status_key")
            if key in ("failed", "stopped"):
                self._set_item_status(iid, "queued", "-")
                count += 1
        if count:
            self.log("Re-queued %d failed/stopped item(s)." % count)

    def remove_selected(self):
        if self.is_downloading:
            return
        for iid in self.tree.selection():
            self.tree.delete(iid)
            self._item_meta.pop(iid, None)
        self._restripe_tree()
        self._update_summary()

    def clear_done(self):
        if self.is_downloading:
            return
        removed = 0
        for iid in list(self.tree.get_children()):
            if self._item_meta.get(iid, {}).get("status_key") == "done":
                self.tree.delete(iid)
                self._item_meta.pop(iid, None)
                removed += 1
        if removed:
            self._restripe_tree()
            self._update_summary()
            self.log("Cleared %d completed item(s)." % removed)

    def clear_all(self):
        if self.is_downloading:
            return
        if not self.tree.get_children():
            return
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        self._item_meta.clear()
        self._update_summary()

    def browse(self):
        folder = filedialog.askdirectory(initialdir=self.out_var.get())
        if folder:
            self.out_var.set(folder)
            self._save_config()

    def open_output_folder(self):
        outdir = Path(self.out_var.get()).expanduser()
        if not outdir.exists():
            try:
                outdir.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                messagebox.showerror("Cannot open folder", str(exc))
                return
        try:
            if sys.platform == "win32":
                os.startfile(str(outdir))
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(outdir)])
            else:
                subprocess.Popen(["xdg-open", str(outdir)])
        except Exception as exc:
            messagebox.showerror("Cannot open folder", str(exc))

    # ----------------------------------------------------------- download
    def _reserve_output_path(self, outdir, raw_name):
        base = dv.safe_filename(raw_name) or "video"
        with self._path_lock:
            candidate = outdir / (base + ".mp4")
            suffix = 1
            while candidate.exists() or str(candidate) in self._reserved_paths:
                candidate = outdir / ("%s_%d.mp4" % (base, suffix))
                suffix += 1
            self._reserved_paths.add(str(candidate))
            return candidate

    def _release_output_path(self, path):
        with self._path_lock:
            self._reserved_paths.discard(str(path))

    def start_download(self):
        if not self.ffmpeg:
            messagebox.showerror("ffmpeg missing", "ffmpeg was not found on PATH.")
            return

        redownload = self.redownload_var.get()
        jobs = []
        for iid in self.tree.get_children():
            status_key = self._item_meta.get(iid, {}).get("status_key", "queued")
            if status_key == "done" and not redownload:
                continue
            vals = self.tree.item(iid, "values")
            ref = self._item_meta.get(iid, {}).get("referer", "")
            jobs.append((iid, vals[0], vals[2], ref))

        if not jobs:
            if self.tree.get_children():
                messagebox.showinfo(
                    "All done",
                    "All queued videos are already marked Done.\n"
                    "Check 'Re-download done' or use Retry to download them again.",
                )
            else:
                messagebox.showinfo("Nothing to download", "Parse or load some links first.")
            return

        outdir = Path(self.out_var.get()).expanduser()
        try:
            outdir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            messagebox.showerror("Bad folder", str(exc))
            return

        self._save_config()
        self.stop_flag.clear()
        self.is_downloading = True
        self.download_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        self.conc_spin.config(state="disabled")
        self.progress.config(maximum=len(jobs), value=0)
        self.progress_lbl.config(text="0 / %d" % len(jobs))
        self.activity_var.set("Starting %d download(s)..." % len(jobs))

        default_ref = self.ref_var.get().strip()
        concurrency = max(1, min(4, int(self.concurrency_var.get() or 1)))

        self.worker = threading.Thread(
            target=self._coordinator,
            args=(jobs, outdir, default_ref, concurrency),
            daemon=True,
        )
        self.worker.start()

    def _coordinator(self, jobs, outdir, default_ref, concurrency):
        total = len(jobs)
        completed = 0
        lock = threading.Lock()

        def run_one(job):
            nonlocal completed
            iid, name, url, item_ref = job
            if self.stop_flag.is_set():
                self._set_item_status(iid, "stopped", "Cancelled")
                return

            out_path = self._reserve_output_path(outdir, name)
            referer = dv.resolve_referer(url, item_ref, default_ref)
            self._set_item_status(iid, "downloading", "Connecting...")
            self.log("Downloading: %s" % out_path.name)

            ok, cancelled, err = self._download_with_progress(iid, url, referer, out_path)
            self._release_output_path(out_path)

            if cancelled:
                self._cleanup_file(out_path, force=True)
                self._set_item_status(iid, "stopped", "Cancelled")
                self.log("Cancelled: %s" % out_path.name)
            elif ok:
                dur = probe_duration_quiet(out_path, self.ffprobe)
                size_str = format_size(out_path.stat().st_size) if out_path.exists() else ""
                dur_str = format_duration(dur) if dur is not None else "?"
                info = "%s  |  %s" % (size_str, dur_str)
                self._item_meta.setdefault(iid, {})["out_path"] = str(out_path)
                self._set_item_status(iid, "done", info)
                self.log("OK: %s (%s)" % (out_path.name, info))
            else:
                self._cleanup_file(out_path, force=False)
                err_line = err.splitlines()[-1] if err else "unknown error"
                self._set_item_status(iid, "failed", "Error")
                self.log("FAILED: %s -> %s" % (out_path.name, err_line))

            with lock:
                completed += 1
                c_val = completed
            self._ui(lambda v=c_val: self._update_progress_bar(v, total))

        with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
            futures = [pool.submit(run_one, job) for job in jobs]
            for fut in concurrent.futures.as_completed(futures):
                try:
                    fut.result()
                except Exception as exc:
                    self.log("Unexpected worker error: %s" % exc)

        self._ui(self._download_finished)

    def _download_with_progress(self, iid, url, referer, out_path):
        cmd = dv.build_ffmpeg_cmd(url, referer, str(out_path), self.ffmpeg, progress=True)
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                creationflags=SUBPROCESS_FLAGS,
            )
        except OSError as exc:
            return False, False, str(exc)

        with self._proc_lock:
            self._active_procs.add(proc)

        # Drain stderr in a helper thread so the pipe never blocks
        stderr_chunks = []

        def _drain_stderr():
            try:
                if proc.stderr:
                    stderr_chunks.append(proc.stderr.read())
            except Exception:
                pass

        err_thread = threading.Thread(target=_drain_stderr, daemon=True)
        err_thread.start()

        out_time_us = None
        total_size = None
        speed = ""
        last_update = 0.0

        try:
            if proc.stdout:
                for raw_line in proc.stdout:
                    if self.stop_flag.is_set():
                        break
                    line = raw_line.strip()
                    if "=" not in line:
                        continue
                    key, val = line.split("=", 1)
                    if key == "out_time_us":
                        try:
                            out_time_us = int(val)
                        except ValueError:
                            pass
                    elif key == "total_size":
                        try:
                            total_size = int(val)
                        except ValueError:
                            pass
                    elif key == "speed":
                        speed = val.strip()
                    elif key == "progress":
                        now = time.monotonic()
                        if now - last_update >= 0.15 or val == "end":
                            last_update = now
                            parts = []
                            if total_size is not None and total_size > 0:
                                parts.append(format_size(total_size))
                            if out_time_us is not None and out_time_us > 0:
                                parts.append(format_duration(out_time_us / 1_000_000.0))
                            if speed and speed != "N/A":
                                parts.append(speed)
                            if parts:
                                text = "  |  ".join(parts)
                                self._set_item_progress(iid, text)
                                self._ui(lambda t=text: self.activity_var.set("Active: %s" % t))
        finally:
            if self.stop_flag.is_set() and proc.poll() is None:
                try:
                    proc.terminate()
                except Exception:
                    pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                    proc.wait(timeout=2)
                except Exception:
                    pass
            err_thread.join(timeout=2)
            with self._proc_lock:
                self._active_procs.discard(proc)

        if self.stop_flag.is_set():
            return False, True, ""
        err_text = "".join(stderr_chunks).strip()
        return proc.returncode == 0, False, err_text

    def _cleanup_file(self, path, force=False):
        try:
            if path.exists() and (force or path.stat().st_size == 0):
                path.unlink()
        except OSError:
            pass

    def _update_progress_bar(self, done, total):
        self.progress.config(value=done)
        self.progress_lbl.config(text="%d / %d" % (done, total))

    def _download_finished(self):
        self.is_downloading = False
        self.download_btn.config(state="normal")
        self.stop_btn.config(state="disabled")
        self.conc_spin.config(state="readonly")
        if self.stop_flag.is_set():
            self.activity_var.set("Stopped")
            self.log("Downloads stopped.")
        else:
            self.activity_var.set("Finished")
            self.log("All downloads finished.")
        self._update_summary()

    def stop_download(self):
        if not self.is_downloading:
            return
        self.stop_flag.set()
        self.stop_btn.config(state="disabled")
        self.activity_var.set("Stopping...")
        self.log("Stopping active downloads immediately...")
        with self._proc_lock:
            procs = list(self._active_procs)
        for proc in procs:
            try:
                proc.terminate()
            except Exception:
                pass

    def _on_close(self):
        if self.is_downloading:
            if not messagebox.askyesno(
                "Downloads in progress",
                "Downloads are still running. Cancel them and exit?",
            ):
                return
            self.stop_download()
        self._save_config()
        self.destroy()


if __name__ == "__main__":
    App().mainloop()
