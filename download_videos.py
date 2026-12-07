#!/usr/bin/env python3
"""
download_videos.py

Reads a text file of video URLs and downloads each one as a single MP4 using
ffmpeg (HLS / .m3u8 streams are remuxed with `-c copy -movflags +faststart`,
so there is no re-encoding and quality is preserved).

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
    python download_videos.py urls.txt --retries 2
"""

import argparse
import base64
import html as html_mod
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
from pathlib import Path
from urllib.parse import parse_qs, urlparse

# Referers that are needed for known signed-stream hosts.
AUTO_REFERERS = [
    ("stream.video.skool.com", "https://www.skool.com/"),
    ("video.skool.com", "https://www.skool.com/"),
]

# Matches a URL and stops at whitespace, a quote, an angle bracket or a slash-escape.
URL_RE = re.compile(r'https?://[^\s"\'<>\\]+', re.IGNORECASE)

WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
    "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
}

MAX_FILENAME_LEN = 180


def find_exe(name):
    """Locate an executable on PATH (Windows-friendly)."""
    found = shutil.which(name)
    if found:
        return found
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        if not directory:
            continue
        for candidate in (os.path.join(directory, name), os.path.join(directory, name + ".exe")):
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
    return None


def extract_urls(text):
    """Pull unique video stream URLs (.m3u8 / .mp4) out of arbitrary text or HTML."""
    text = html_mod.unescape(text)  # &amp; -> &, etc.
    seen = set()
    unique = []
    for match in URL_RE.finditer(text):
        url = match.group(0).rstrip(".,;)")
        low = url.lower()
        if (".m3u8" in low or ".mp4" in low) and url not in seen:
            seen.add(url)
            unique.append(url)
    return unique


def extract_entries(text):
    """Parse text/HTML into a deduplicated list of {url, referer, name}.

    Supports:
      * Single-line formats: <url>, <url><TAB><name>, <url><TAB><referer><TAB><name> (or '|')
      * Two-line alternating format:
            <url>
            <Title>
      * Raw HTML / mixed text containing .m3u8 or .mp4 URLs
      * '#referer <url>' directive lines
    """
    entries = []
    seen_urls = set()
    default_referer = ""
    pending_title_entry = None

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            match = re.match(r"#\s*referer\s+(\S+)", line, re.IGNORECASE)
            if match:
                default_referer = match.group(1)
            continue

        # Direct URL line (optionally TAB or '|' separated with referer/name)
        if re.match(r"^https?://", line, re.IGNORECASE):
            if "\t" in line:
                parts = line.split("\t")
            elif "|" in line:
                parts = line.split("|")
            else:
                parts = [line]
            parts = [p.strip() for p in parts if p.strip()]
            if not parts:
                pending_title_entry = None
                continue

            url = html_mod.unescape(parts[0])
            if url in seen_urls:
                pending_title_entry = None
                continue
            seen_urls.add(url)

            referer = ""
            name = ""
            for field in parts[1:]:
                if field.lower().startswith("http") and not referer:
                    referer = field
                elif not name:
                    name = field
            entry = {"url": url, "referer": referer or default_referer, "name": name}
            entries.append(entry)
            pending_title_entry = entry if not name else None
            continue

        # Embedded stream URLs (e.g. pasted raw HTML like <mux-video ...>)
        found_urls = extract_urls(line)
        if found_urls:
            pending_title_entry = None
            for url in found_urls:
                if url in seen_urls:
                    continue
                seen_urls.add(url)
                entries.append({"url": url, "referer": default_referer, "name": ""})
            continue

        # Plain text line immediately following a nameless URL line -> treat as title
        if pending_title_entry is not None and not line.startswith("<"):
            pending_title_entry["name"] = line
            pending_title_entry = None

    return entries


def parse_entries(path):
    """Parse an input file into a deduplicated list of {url, referer, name}."""
    text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    return extract_entries(text)


def resolve_referer(url, referer, cli_default):
    if referer:
        return referer
    if cli_default:
        return cli_default
    host = (urlparse(url).hostname or "").lower()
    for known_host, ref in AUTO_REFERERS:
        if host == known_host or host.endswith("." + known_host):
            return ref
    return ""


def safe_filename(text):
    """Sanitize a string into a safe cross-platform / Windows filename stem."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^\w.\- ]", "_", text)
    text = re.sub(r"[\s_]+", "_", text)
    text = text.strip("._- ")
    if len(text) > MAX_FILENAME_LEN:
        text = text[:MAX_FILENAME_LEN].rstrip("._- ")
    if not text:
        return ""
    stem_upper = text.split(".", 1)[0].upper()
    if stem_upper in WINDOWS_RESERVED_NAMES:
        text = "_" + text
    return text


def default_name(url):
    stem = url.split("?", 1)[0].rstrip("/").split("/")[-1]
    stem = re.sub(r"\.m3u8$", "", stem, flags=re.IGNORECASE)
    stem = re.sub(r"\.mp4$", "", stem, flags=re.IGNORECASE)
    return safe_filename(stem) or "video"


def format_duration(seconds):
    """Format seconds as MM:SS or H:MM:SS."""
    if seconds is None or seconds < 0:
        return "unknown"
    total = int(round(seconds))
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    if hrs:
        return "%d:%02d:%02d" % (hrs, mins, secs)
    return "%02d:%02d" % (mins, secs)


def format_size(num_bytes):
    """Format a byte count cleanly (KB / MB / GB)."""
    if num_bytes is None or num_bytes < 0:
        return "0 KB"
    if num_bytes < 1024 * 1024:
        return "%.0f KB" % (num_bytes / 1024.0)
    if num_bytes < 1024 * 1024 * 1024:
        return "%.1f MB" % (num_bytes / (1024.0 * 1024.0))
    return "%.2f GB" % (num_bytes / (1024.0 * 1024.0 * 1024.0))


def _format_relative(seconds):
    secs = int(abs(seconds))
    days, rem = divmod(secs, 86400)
    hrs, rem = divmod(rem, 3600)
    mins, rem = divmod(rem, 60)
    if days:
        return "%dd %dh" % (days, hrs) if hrs else "%dd" % days
    if hrs:
        return "%dh %dm" % (hrs, mins) if mins else "%dh" % hrs
    if mins:
        return "%dm" % mins
    return "%ds" % rem


def check_token_expiry(url, now=None):
    """Inspect a JWT ?token=... parameter (e.g. Skool/Mux) for expiry.

    Returns None if no valid JWT with an 'exp' claim is present, otherwise a dict:
        {"expired": bool, "exp": float, "delta_seconds": float, "summary": str}
    """
    qs = parse_qs(urlparse(url).query)
    tokens = qs.get("token")
    if not tokens:
        return None
    parts = tokens[0].split(".")
    if len(parts) != 3:
        return None
    try:
        payload_b64 = parts[1]
        payload_b64 += "=" * (-len(payload_b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_b64).decode("utf-8"))
    except Exception:
        return None
    exp = payload.get("exp")
    if not isinstance(exp, (int, float)):
        return None
    current = time.time() if now is None else now
    delta = exp - current
    expired = delta < 0
    rel = _format_relative(delta)
    summary = ("expired %s ago" % rel) if expired else ("expires in %s" % rel)
    return {
        "expired": expired,
        "exp": float(exp),
        "delta_seconds": float(delta),
        "summary": summary,
    }


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)


def build_ffmpeg_cmd(url, referer, out_path, ffmpeg, progress=False):
    cmd = [ffmpeg, "-y", "-loglevel", "error"]
    if progress:
        cmd += ["-nostats", "-progress", "pipe:1"]
    if url.lower().startswith(("http://", "https://")):
        cmd += [
            "-reconnect", "1",
            "-reconnect_streamed", "1",
            "-reconnect_on_network_error", "1",
            "-reconnect_delay_max", "5",
        ]
    headers = ""
    if referer:
        headers += "Referer: %s\r\n" % referer
        headers += "User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64)\r\n"
    if headers:
        cmd += ["-headers", headers]
    cmd += ["-i", url, "-c", "copy", "-movflags", "+faststart", out_path]
    return cmd


def _is_permanent_http_error(err_text):
    low = (err_text or "").lower()
    return any(code in low for code in ("401 unauthorized", "403 forbidden", "404 not found", "410 gone"))


def download(url, referer, out_path, ffmpeg, retries=0):
    cmd = build_ffmpeg_cmd(url, referer, out_path, ffmpeg, progress=False)
    attempts = max(1, int(retries) + 1)
    last_err = ""
    for attempt in range(1, attempts + 1):
        result = run(cmd)
        if result.returncode == 0:
            return True, ""
        last_err = (result.stderr or "").strip()
        if attempt < attempts and not _is_permanent_http_error(last_err):
            time.sleep(min(2 * attempt, 6))
            continue
        break
    return False, last_err


def probe_duration(path, ffprobe):
    """Return video duration in seconds (float), or None if unavailable."""
    if not ffprobe:
        return None
    result = run([
        ffprobe, "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        path,
    ])
    raw = (result.stdout or "").strip()
    try:
        return float(raw) if raw else None
    except ValueError:
        return None


def main():
    parser = argparse.ArgumentParser(description="Download a list of HLS/video URLs to MP4.")
    parser.add_argument("input", help="Text file with one URL per line.")
    parser.add_argument("--outdir", default=None,
                        help="Output folder (default: a 'downloads' folder next to the input file).")
    parser.add_argument("--default-referer", default="",
                        help="Fallback Referer header for URLs that don't specify one.")
    parser.add_argument("--overwrite", action="store_true",
                        help="Re-download even if the output file already exists.")
    parser.add_argument("--retries", type=int, default=2,
                        help="Number of retries on transient download failures (default: 2).")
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

    print("Found %d unique URL(s). Output folder: %s" % (len(entries), outdir))
    print("-" * 70)

    started_at = time.monotonic()
    total_bytes = 0
    results = []

    for index, entry in enumerate(entries, start=1):
        url = entry["url"]
        referer = resolve_referer(url, entry["referer"], args.default_referer)
        name = safe_filename(entry["name"]) if entry["name"] else default_name(url)
        if not name:
            name = default_name(url)

        # Avoid filename collisions unless --overwrite is specified.
        out_path = outdir / (name + ".mp4")
        suffix = 1
        while out_path.exists() and not args.overwrite:
            out_path = outdir / ("%s_%d.mp4" % (name, suffix))
            suffix += 1

        print("[%d/%d] Downloading: %s" % (index, len(entries), out_path.name))
        if referer:
            print("        Referer: %s" % referer)

        token_info = check_token_expiry(url)
        if token_info and token_info["expired"]:
            print("        WARNING: Signed URL token %s (download may fail with 403)" % token_info["summary"])

        ok, err = download(url, referer, str(out_path), ffmpeg, retries=args.retries)
        if not ok:
            err_line = err.splitlines()[-1] if err else "unknown error"
            print("        FAILED: %s" % err_line)
            try:
                if out_path.exists() and out_path.stat().st_size == 0:
                    out_path.unlink()
            except OSError:
                pass
            results.append((out_path.name, "failed", err_line))
            continue

        duration = probe_duration(str(out_path), ffprobe)
        size_bytes = out_path.stat().st_size if out_path.exists() else 0
        total_bytes += size_bytes
        size_text = format_size(size_bytes)
        dur_text = format_duration(duration)
        print("        OK  ->  %s, %s" % (size_text, dur_text))
        results.append((out_path.name, "ok", "%s, %s" % (size_text, dur_text)))

    elapsed = time.monotonic() - started_at
    print("-" * 70)
    ok_count = sum(1 for _, status, _ in results if status == "ok")
    fail_count = sum(1 for _, status, _ in results if status == "failed")
    print(
        "Done: %d downloaded (%s), %d failed in %s."
        % (ok_count, format_size(total_bytes), fail_count, format_duration(elapsed))
    )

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
