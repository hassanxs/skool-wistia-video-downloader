#!/usr/bin/env python3
"""
download_videos_gui.py

A small tkinter GUI front-end for download_videos.py.

Paste raw HTML (e.g. a whole <mux-video ...> block) or a list of plain URLs and
the GUI extracts only the video stream URLs (.m3u8 / .mp4), cleans them
(decodes &amp; and other HTML entities, drops duplicates), lets you give each
one a custom name, and downloads them to a folder with ffmpeg.

Run it with:  python download_videos_gui.py
"""

import html as html_mod
import queue
import re
import threading
import tkinter as tk
from pathlib import Path
from tkinter import ttk, filedialog, messagebox

import download_videos as dv

# Matches a URL and stops at whitespace, a quote, an angle bracket or a slash-escape.
URL_RE = re.compile(r'https?://[^\s"\'<>\\]+', re.IGNORECASE)


def extract_urls(text):
    """Pull the video stream URLs out of arbitrary pasted text/HTML."""
    text = html_mod.unescape(text)          # &amp; -> &, etc.
    urls = []
    for match in URL_RE.finditer(text):
        url = match.group(0).rstrip('.,;)')
        low = url.lower()
        if '.m3u8' in low or '.mp4' in low:  # keep only stream/media URLs
            urls.append(url)
    seen = set()
    unique = []
    for url in urls:
        if url not in seen:
            seen.add(url)
            unique.append(url)
    return unique


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Video Downloader")
        self.geometry("1000x760")
        self.minsize(840, 620)

        self.ffmpeg = dv.find_exe("ffmpeg")
        self.ffprobe = dv.find_exe("ffprobe")
        self.worker = None
        self.stop_flag = threading.Event()
        self._queue = queue.Queue()

        self._build()
        self.log("Ready. ffmpeg: %s" % (self.ffmpeg or "NOT FOUND"))
        self.after(100, self._poll_queue)

    # ------------------------------------------------------------------ UI
    def _build(self):
        pad = {"padx": 6, "pady": 4}

        top = ttk.LabelFrame(self, text="Paste raw HTML / links here (e.g. a <mux-video> block)")
        top.pack(fill="both", expand=False, **pad)
        self.paste = tk.Text(top, height=8, wrap="word")
        self.paste.pack(side="left", fill="both", expand=True, padx=4, pady=4)
        sb = ttk.Scrollbar(top, command=self.paste.yview)
        sb.pack(side="right", fill="y")
        self.paste.config(yscrollcommand=sb.set)

        btns = ttk.Frame(self)
        btns.pack(fill="x", **pad)
        ttk.Button(btns, text="Parse links", command=self.parse).pack(side="left")
        ttk.Button(btns, text="Clear paste",
                   command=lambda: self.paste.delete("1.0", "end")).pack(side="left", padx=4)
        ttk.Button(btns, text="Save list to urls.txt", command=self.save_list).pack(side="left", padx=4)

        mid = ttk.LabelFrame(self, text="Parsed videos")
        mid.pack(fill="both", expand=True, **pad)
        cols = ("name", "url", "status")
        self.tree = ttk.Treeview(mid, columns=cols, show="headings", selectmode="extended")
        self.tree.heading("name", text="Name")
        self.tree.heading("url", text="URL")
        self.tree.heading("status", text="Status")
        self.tree.column("name", width=230)
        self.tree.column("url", width=540)
        self.tree.column("status", width=120, anchor="center")
        self.tree.pack(side="left", fill="both", expand=True, padx=4, pady=4)
        sb2 = ttk.Scrollbar(mid, command=self.tree.yview)
        sb2.pack(side="right", fill="y")
        self.tree.config(yscrollcommand=sb2.set)

        edit = ttk.Frame(self)
        edit.pack(fill="x", **pad)
        ttk.Label(edit, text="Custom name:").pack(side="left")
        self.name_var = tk.StringVar()
        ttk.Entry(edit, textvariable=self.name_var, width=32).pack(side="left", padx=4)
        ttk.Button(edit, text="Apply to selected", command=self.apply_name).pack(side="left")
        ttk.Button(edit, text="Remove selected", command=self.remove_selected).pack(side="left", padx=4)

        out = ttk.LabelFrame(self, text="Output")
        out.pack(fill="x", **pad)
        ttk.Label(out, text="Folder:").grid(row=0, column=0, sticky="w", padx=4, pady=2)
        self.out_var = tk.StringVar(value=str(Path.home() / "Downloads"))
        ttk.Entry(out, textvariable=self.out_var).grid(row=0, column=1, sticky="ew", padx=4, pady=2)
        ttk.Button(out, text="Browse", command=self.browse).grid(row=0, column=2, padx=4, pady=2)
        ttk.Label(out, text="Default referer (optional):").grid(row=1, column=0, sticky="w", padx=4, pady=2)
        self.ref_var = tk.StringVar()
        ttk.Entry(out, textvariable=self.ref_var).grid(row=1, column=1, sticky="ew", padx=4, pady=2)
        out.columnconfigure(1, weight=1)

        act = ttk.Frame(self)
        act.pack(fill="x", **pad)
        self.progress = ttk.Progressbar(act, mode="determinate")
        self.progress.pack(side="left", fill="x", expand=True)
        self.download_btn = ttk.Button(act, text="Download", command=self.start_download)
        self.download_btn.pack(side="left", padx=6)
        self.stop_btn = ttk.Button(act, text="Stop", command=self.stop_download, state="disabled")
        self.stop_btn.pack(side="left")

        logf = ttk.LabelFrame(self, text="Log")
        logf.pack(fill="both", expand=True, **pad)
        self.log_box = tk.Text(logf, height=8, wrap="word", state="disabled")
        self.log_box.pack(side="left", fill="both", expand=True, padx=4, pady=4)
        sb3 = ttk.Scrollbar(logf, command=self.log_box.yview)
        sb3.pack(side="right", fill="y")
        self.log_box.config(yscrollcommand=sb3.set)

    # -------------------------------------------------------------- helpers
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
        self.after(100, self._poll_queue)

    def log(self, message):
        def _write(msg=message):
            self.log_box.config(state="normal")
            self.log_box.insert("end", msg + "\n")
            self.log_box.see("end")
            self.log_box.config(state="disabled")
        self._ui(_write)

    def set_status(self, item_id, text):
        self._ui(lambda: self.tree.set(item_id, "status", text))

    def existing_urls(self):
        return {self.tree.item(iid, "values")[1] for iid in self.tree.get_children()}

    # --------------------------------------------------------------- actions
    def parse(self):
        text = self.paste.get("1.0", "end")
        urls = extract_urls(text)
        if not urls:
            messagebox.showinfo("No links found",
                                "No .m3u8 or .mp4 URLs were found in the pasted text.")
            return
        known = self.existing_urls()
        added = 0
        for url in urls:
            if url in known:
                continue
            name = dv.default_name(url)
            self.tree.insert("", "end", values=(name, url, "queued"))
            known.add(url)
            added += 1
        self.log("Parsed %d URL(s), added %d new (skipped %d duplicate(s))."
                 % (len(urls), added, len(urls) - added))

    def apply_name(self):
        name = self.name_var.get().strip()
        if not name:
            return
        for iid in self.tree.selection():
            self.tree.set(iid, "name", name)
        self.name_var.set("")

    def remove_selected(self):
        for iid in self.tree.selection():
            self.tree.delete(iid)

    def browse(self):
        folder = filedialog.askdirectory(initialdir=self.out_var.get())
        if folder:
            self.out_var.set(folder)

    def save_list(self):
        rows = [self.tree.item(iid, "values") for iid in self.tree.get_children()]
        if not rows:
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".txt",
            filetypes=[("Text files", "*.txt")],
            initialfile="urls.txt",
            initialdir=str(Path(__file__).resolve().parent),
        )
        if not path:
            return
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("# Saved from Video Downloader GUI\n")
            for name, url, _status in rows:
                handle.write("%s\t%s\n" % (url, name))
        self.log("Saved %d link(s) to %s" % (len(rows), path))

    # -------------------------------------------------------------- download
    def start_download(self):
        if not self.ffmpeg:
            messagebox.showerror("ffmpeg missing", "ffmpeg was not found on PATH.")
            return
        items = [(iid, self.tree.item(iid, "values")) for iid in self.tree.get_children()]
        if not items:
            messagebox.showinfo("Nothing to download", "Parse some links first.")
            return

        outdir = Path(self.out_var.get()).expanduser()
        try:
            outdir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            messagebox.showerror("Bad folder", str(exc))
            return

        self.stop_flag.clear()
        self.download_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        self.progress.config(maximum=len(items), value=0)

        default_ref = self.ref_var.get().strip()  # read on the main thread
        self.worker = threading.Thread(target=self._worker, args=(items, outdir, default_ref), daemon=True)
        self.worker.start()

    def _worker(self, items, outdir, default_ref):
        done = 0
        for iid, values in items:
            if self.stop_flag.is_set():
                self.log("Stopped by user.")
                break
            name, url = values[0], values[1]
            self.set_status(iid, "downloading")
            self.log("[%d/%d] %s" % (done + 1, len(items), name + ".mp4"))

            out_path = outdir / (name + ".mp4")
            suffix = 1
            while out_path.exists():
                out_path = outdir / ("%s_%d.mp4" % (name, suffix))
                suffix += 1

            referer = dv.resolve_referer(url, "", default_ref)
            ok, err = dv.download(url, referer, str(out_path), self.ffmpeg)
            if ok:
                duration = dv.probe_duration(str(out_path), self.ffprobe)
                size_mb = out_path.stat().st_size / (1024 * 1024)
                self.set_status(iid, "done")
                self.log("    OK  %.1f MB, %s s" % (size_mb, duration or "?"))
            else:
                self.set_status(iid, "failed")
                self.log("    FAILED: %s" % (err.splitlines()[-1] if err else "unknown"))
                try:
                    if out_path.exists() and out_path.stat().st_size == 0:
                        out_path.unlink()
                except OSError:
                    pass
            done += 1
            self._ui(lambda v=done: self.progress.config(value=v))

        self._ui(self._download_finished)

    def _download_finished(self):
        self.download_btn.config(state="normal")
        self.stop_btn.config(state="disabled")
        self.log("Finished.")

    def stop_download(self):
        self.stop_flag.set()
        self.stop_btn.config(state="disabled")
        self.log("Stopping after the current file...")


if __name__ == "__main__":
    App().mainloop()
