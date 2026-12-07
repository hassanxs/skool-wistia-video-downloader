#!/usr/bin/env python3
"""
download_videos.py

Reads a text file of video URLs and downloads each one as a single MP4 using
ffmpeg (HLS / .m3u8 streams are remuxed with `-c copy`, so there is no
re-encoding and quality is preserved).

--------------------------------------------------------------------------
INPUT FILE FORMAT  (one entry per line)
--------------------------------------------------------------------------
    <url>
    <url><TAB><name>
    <url><TAB><referer>
    <url><TAB><referer><TAB><name>

  * Lines starting with '#' are comments / blank lines are ignored.
  * <name> is optional. If omitted, the file is named after the URL's playback
    id (e.g. 'CKpFBUHW6QAvc1e52hnD6ClHgm14FzpxclG5ffiXXMo').
  * <referer> is optional. An extra field is treated as the referer only if it
    starts with 'http'; otherwise it is taken as the file name. If no referer
    is given, a default is used (auto-detected for stream.video.skool.com).
  * Instead of TAB you can also use the '|' character as a separator.
  * A comment line '#referer https://example.com/' sets a default referer for
    the lines that follow (a per-line referer overrides it).

Examples:

    #referer https://www.skool.com/
    https://stream.video.skool.com/CKpFBUHW6QAvc1e52hnD6ClHgm14FzpxclG5ffiXXMo.m3u8?token=...
    https://fast.wistia.com/embed/medias/5sbh8hjvcs.m3u8	my_wistia_video
    https://fast.wistia.com/embed/medias/5sbh8hjvcs.m3u8
    https://example.com/v.m3u8?token=...	https://www.skool.com/	orientation_slides

--------------------------------------------------------------------------
USAGE
--------------------------------------------------------------------------
    python download_videos.py urls.txt
    python download_videos.py urls.txt --outdir "C:\\Videos"
    python download_videos.py urls.txt --default-referer https://www.skool.com/
"""

import argparse
import os
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

# Referers that are needed for known signed-stream hosts.
AUTO_REFERERS = [
    ("stream.video.skool.com", "https://www.skool.com/"),
    ("video.skool.com", "https://www.skool.com/"),
]


def find_exe(name):
    """Locate an executable on PATH (Windows-friendly)."""
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        if not directory:
            continue
        for candidate in (os.path.join(directory, name), os.path.join(directory, name + ".exe")):
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
    return None


def parse_entries(path):
    """Parse the input file into a list of (url, referer, name)."""
    entries = []
    default_referer = ""
    text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            match = re.match(r"#\s*referer\s+(\S+)", line, re.IGNORECASE)
            if match:
                default_referer = match.group(1)
            continue

        if "\t" in line:
            parts = line.split("\t")
        elif "|" in line:
            parts = line.split("|")
        else:
            parts = [line]
        parts = [p.strip() for p in parts if p.strip()]
        if not parts:
            continue

        url = parts[0]
        referer = ""
        name = ""
        for field in parts[1:]:
            if field.lower().startswith("http") and not referer:
                referer = field
            elif not name:
                name = field
        entries.append({"url": url, "referer": referer or default_referer, "name": name})
    return entries


def resolve_referer(url, referer, cli_default):
    if referer:
        return referer
    if cli_default:
        return cli_default
    for host, ref in AUTO_REFERERS:
        if host in url:
            return ref
    return ""


def safe_filename(text):
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^\w.\- ]", "_", text)
    text = re.sub(r"\s+", "_", text).strip("_")
    return text


def default_name(url):
    stem = url.split("?", 1)[0].rstrip("/").split("/")[-1]
    stem = re.sub(r"\.m3u8$", "", stem, flags=re.IGNORECASE)
    return safe_filename(stem) or "video"


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)


def build_ffmpeg_cmd(url, referer, out_path, ffmpeg, progress=False):
    cmd = [ffmpeg, "-y", "-loglevel", "error"]
    if progress:
        cmd += ["-nostats", "-progress", "pipe:1"]
    headers = ""
    if referer:
        headers += "Referer: %s\r\n" % referer
        headers += "User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64)\r\n"
    if headers:
        cmd += ["-headers", headers]
    cmd += ["-i", url, "-c", "copy", out_path]
    return cmd


def download(url, referer, out_path, ffmpeg):
    cmd = build_ffmpeg_cmd(url, referer, out_path, ffmpeg, progress=False)
    result = run(cmd)
    return result.returncode == 0, (result.stderr or "").strip()


def probe_duration(path, ffprobe):
    if not ffprobe:
        return ""
    result = run([ffprobe, "-v", "error",
                  "-show_entries", "format=duration",
                  "-of", "default=noprint_wrappers=1:nokey=1", path])
    return result.stdout.strip()


def main():
    parser = argparse.ArgumentParser(description="Download a list of HLS/video URLs to MP4.")
    parser.add_argument("input", help="Text file with one URL per line.")
    parser.add_argument("--outdir", default=None,
                        help="Output folder (default: a 'downloads' folder next to the input file).")
    parser.add_argument("--default-referer", default="",
                        help="Fallback Referer header for URLs that don't specify one.")
    parser.add_argument("--overwrite", action="store_true",
                        help="Re-download even if the output file already exists.")
    args = parser.parse_args()

    ffmpeg = find_exe("ffmpeg")
    ffprobe = find_exe("ffprobe")
    if not ffmpeg:
        sys.exit("ERROR: ffmpeg was not found on PATH. Install it and try again.")
    if not ffprobe:
        ffprobe = None

    input_path = Path(args.input).expanduser()
    if not input_path.is_file():
        sys.exit("ERROR: input file not found: %s" % input_path)

    outdir = Path(args.outdir).expanduser() if args.outdir else input_path.parent / "downloads"
    outdir.mkdir(parents=True, exist_ok=True)

    entries = parse_entries(input_path)
    if not entries:
        sys.exit("No URLs found in %s" % input_path)

    print("Found %d URL(s). Output folder: %s" % (len(entries), outdir))
    print("-" * 70)

    results = []
    for index, entry in enumerate(entries, start=1):
        url = entry["url"]
        referer = resolve_referer(url, entry["referer"], args.default_referer)
        name = safe_filename(entry["name"]) if entry["name"] else default_name(url)

        # Avoid filename collisions.
        out_path = outdir / (name + ".mp4")
        suffix = 1
        while out_path.exists() and not args.overwrite:
            out_path = outdir / ("%s_%d.mp4" % (name, suffix))
            suffix += 1

        if out_path.exists() and not args.overwrite:
            print("[%d/%d] SKIP (exists): %s" % (index, len(entries), out_path.name))
            results.append((out_path.name, "skipped", ""))
            continue

        print("[%d/%d] Downloading: %s" % (index, len(entries), name + ".mp4"))
        if referer:
            print("        Referer: %s" % referer)

        ok, err = download(url, referer, str(out_path), ffmpeg)
        if not ok:
            print("        FAILED: %s" % (err.splitlines()[-1] if err else "unknown error"))
            # Remove a partial/empty file.
            try:
                if out_path.exists() and out_path.stat().st_size == 0:
                    out_path.unlink()
            except OSError:
                pass
            results.append((name + ".mp4", "failed", err.splitlines()[-1] if err else ""))
            continue

        duration = probe_duration(str(out_path), ffprobe)
        size_mb = out_path.stat().st_size / (1024 * 1024)
        dur_text = ("%s s" % duration) if duration else "unknown"
        print("        OK  ->  %.1f MB, %s" % (size_mb, dur_text))
        results.append((out_path.name, "ok", "%.1f MB, %s" % (size_mb, dur_text)))

    print("-" * 70)
    ok_count = sum(1 for _, status, _ in results if status == "ok")
    skip_count = sum(1 for _, status, _ in results if status == "skipped")
    fail_count = sum(1 for _, status, _ in results if status == "failed")
    print("Done: %d downloaded, %d skipped, %d failed." % (ok_count, skip_count, fail_count))

    log_path = outdir / "results.txt"
    with log_path.open("w", encoding="utf-8") as handle:
        for name, status, detail in results:
            handle.write("%s\t%s\t%s\n" % (status.upper(), name, detail))
    print("Log saved to: %s" % log_path)

    if fail_count:
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nCancelled.")
        sys.exit(130)
