from __future__ import annotations

import asyncio
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

PROGRESS_PREFIX = "__YTDLP_PROG__:"
FINAL_PATH_PREFIX = "__YTDLP_FILE__:"
TITLE_PREFIX = "__YTDLP_TITLE__:"

VIDEO_CONTAINERS = {"mp4", "mkv", "webm"}
AUDIO_FORMATS = {"mp3", "m4a", "flac", "opus", "wav"}
QUALITY_HEIGHTS = {"2160", "1440", "1080", "720", "480", "360"}
_SAFE_SUBFOLDER_PART = re.compile(r"^[a-zA-Z0-9._\- ]+$")
_SAFE_FORMAT_EXPR = re.compile(r"^[a-zA-Z0-9_+/\-\[\]=<>,.!@* ]+$")
_SAFE_PLAYLIST_ITEMS = re.compile(r"^[0-9,\-: ]+$")


def validate_url(url: str) -> str:
    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError("URL cannot be empty.")
    if cleaned.startswith("-"):
        raise ValueError("Invalid URL.")
    if any(ch in cleaned for ch in ("\r", "\n", "\x00")):
        raise ValueError("URL contains invalid control characters.")
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError("Only http:// and https:// URLs are supported.")
    if not parsed.netloc:
        raise ValueError("URL must include a valid hostname.")
    return cleaned


def sanitize_subfolder(download_dir: Path, subfolder: str | None) -> Path:
    raw = (subfolder or "").strip().replace("\\", "/")
    if not raw:
        return download_dir.resolve()
    parts = [p.strip() for p in raw.split("/") if p.strip() and p.strip() != "."]
    clean_parts: list[str] = []
    for part in parts:
        if part == ".." or not _SAFE_SUBFOLDER_PART.match(part):
            raise ValueError(f"Invalid subfolder name: {part!r}")
        clean_parts.append(part)
    target = (download_dir.joinpath(*clean_parts)).resolve()
    if not target.is_relative_to(download_dir.resolve()):
        raise ValueError("Subfolder escapes the download directory.")
    return target


def safe_resolve_in_dir(base_dir: Path, relative_path: str) -> Path:
    cleaned = (relative_path or "").strip().replace("\\", "/").lstrip("/")
    if not cleaned or "\x00" in cleaned:
        raise ValueError("Invalid file path.")
    base_resolved = base_dir.resolve()
    target = (base_resolved / cleaned).resolve()
    if target == base_resolved or not target.is_relative_to(base_resolved):
        raise ValueError("Path escapes the allowed directory.")
    return target


def get_tool_status() -> dict[str, Any]:
    ytdlp_version = "unknown"
    try:
        import yt_dlp  # type: ignore[import-untyped]

        ytdlp_version = yt_dlp.version.__version__
    except Exception:
        pass
    return {
        "ytdlp_version": ytdlp_version,
        "ffmpeg_available": shutil.which("ffmpeg") is not None,
        "node_available": shutil.which("node") is not None,
        "python_version": sys.version.split()[0],
    }


def compute_format_selector(mode: str, quality: str, container: str, custom_format: str | None) -> str:
    if mode == "custom" and custom_format:
        expr = custom_format.strip()
        if not _SAFE_FORMAT_EXPR.match(expr):
            raise ValueError("Custom format expression contains unsupported characters.")
        return expr

    if mode == "audio":
        return "bestaudio/best"

    q = (quality or "best").strip().lower()
    if q == "best":
        if container == "mp4":
            return "bestvideo*[ext=mp4]+bestaudio[ext=m4a]/bestvideo*+bestaudio/best[ext=mp4]/best"
        if container == "webm":
            return "bestvideo*[ext=webm]+bestaudio[ext=webm]/bestvideo*+bestaudio/best[ext=webm]/best"
        return "bestvideo*+bestaudio/best"

    if q in QUALITY_HEIGHTS:
        if container == "mp4":
            return (
                f"bestvideo*[height<={q}][ext=mp4]+bestaudio[ext=m4a]/"
                f"bestvideo*[height<={q}]+bestaudio/"
                f"best[height<={q}][ext=mp4]/best[height<={q}]/best"
            )
        if container == "webm":
            return (
                f"bestvideo*[height<={q}][ext=webm]+bestaudio[ext=webm]/"
                f"bestvideo*[height<={q}]+bestaudio/"
                f"best[height<={q}]/best"
            )
        return f"bestvideo*[height<={q}]+bestaudio/best[height<={q}]/best"

    # Fallback: treat as explicit format id
    if _SAFE_FORMAT_EXPR.match(q):
        return f"{q}+bestaudio/{q}"
    return "bestvideo*+bestaudio/best"


def build_ytdlp_command(
    job: dict[str, Any],
    settings: dict[str, Any],
    download_dir: Path,
    cookies_path: Path,
) -> list[str]:
    url = validate_url(job["url"])
    mode = (job.get("mode") or "video").lower()
    quality = str(job.get("quality") or "best")
    container = str(job.get("container") or ("mp3" if mode == "audio" else "mp4")).lower()
    custom_format = job.get("custom_format")

    output_dir = sanitize_subfolder(download_dir, job.get("subfolder") or settings.get("default_subfolder"))
    output_dir.mkdir(parents=True, exist_ok=True)

    template = (job.get("output_template") or settings.get("default_output_template") or "%(title)s [%(id)s].%(ext)s").strip()
    if "\n" in template or "\r" in template or "\x00" in template or template.startswith("-"):
        template = "%(title)s [%(id)s].%(ext)s"
    # Prevent template from escaping output_dir
    template = template.replace("..", "").lstrip("/\\")
    outtmpl = str(output_dir / template)

    cmd: list[str] = [
        sys.executable,
        "-m",
        "yt_dlp",
        "--no-warnings",
        "--newline",
        "--progress",
        "--no-color",
        "--progress-template",
        (
            f"download:{PROGRESS_PREFIX}"
            '{"status":"%(progress.status)s","downloaded":%(progress.downloaded_bytes|null)s,'
            '"total":%(progress.total_bytes|null)s,"total_est":%(progress.total_bytes_estimate|null)s,'
            '"speed":%(progress.speed|null)s,"eta":%(progress.eta|null)s}'
        ),
        "--print",
        f"before_dl:{TITLE_PREFIX}%(title)s",
        "--print",
        f"after_move:{FINAL_PATH_PREFIX}%(filepath)s",
        "--no-simulate",
        "--windows-filenames",
        "-o",
        outtmpl,
    ]

    if cookies_path.is_file() and cookies_path.stat().st_size > 0:
        cmd.extend(["--cookies", str(cookies_path)])

    if job.get("no_playlist", settings.get("no_playlist", True)):
        cmd.append("--no-playlist")
    else:
        cmd.append("--yes-playlist")
        pi = (job.get("playlist_items") or "").strip()
        if pi and _SAFE_PLAYLIST_ITEMS.match(pi):
            cmd.extend(["--playlist-items", pi])

    rate_limit = str(settings.get("rate_limit") or "").strip()
    if rate_limit and re.match(r"^[0-9.]+[kKmMgG]?$", rate_limit):
        cmd.extend(["--limit-rate", rate_limit])

    if settings.get("restrict_filenames"):
        cmd.append("--restrict-filenames")

    format_selector = compute_format_selector(mode, quality, container, custom_format)
    cmd.extend(["-f", format_selector])

    if mode == "audio":
        audio_fmt = container if container in AUDIO_FORMATS else str(settings.get("default_audio_format") or "mp3")
        cmd.extend(["-x", "--audio-format", audio_fmt, "--audio-quality", "0"])
    else:
        if container in VIDEO_CONTAINERS:
            cmd.extend(["--merge-output-format", container])

    if job.get("subtitles"):
        sub_langs = str(settings.get("subtitle_langs") or "en.*,en").strip()
        if not re.match(r"^[a-zA-Z0-9,.*_\-]+$", sub_langs):
            sub_langs = "en.*,en"
        cmd.extend(["--write-subs", "--write-auto-subs", "--sub-langs", sub_langs])
        if mode != "audio" and container in ("mp4", "mkv"):
            cmd.append("--embed-subs")

    if job.get("embed_metadata", True):
        cmd.append("--embed-metadata")

    if job.get("embed_thumbnail", True) and mode != "audio" or (job.get("embed_thumbnail", True) and container in ("mp3", "m4a", "flac", "opus")):
        if container != "wav":
            cmd.append("--embed-thumbnail")

    if job.get("sponsorblock_remove"):
        cmd.extend(["--sponsorblock-remove", "default"])

    cmd.extend(["--", url])
    return cmd


def _summarize_formats(raw_formats: list[dict[str, Any]]) -> list[dict[str, Any]]:
    summarized: list[dict[str, Any]] = []
    for f in raw_formats:
        fmt_id = f.get("format_id")
        if not fmt_id:
            continue
        vcodec = f.get("vcodec") or "none"
        acodec = f.get("acodec") or "none"
        has_video = vcodec != "none"
        has_audio = acodec != "none"
        if not has_video and not has_audio:
            continue
        height = f.get("height")
        width = f.get("width")
        resolution = f.get("resolution") or (f"{width}x{height}" if width and height else ("audio only" if not has_video else "unknown"))
        size = f.get("filesize") or f.get("filesize_approx")
        kind = "video+audio" if (has_video and has_audio) else ("video" if has_video else "audio")
        summarized.append(
            {
                "format_id": str(fmt_id),
                "ext": f.get("ext") or "",
                "kind": kind,
                "resolution": resolution,
                "height": height,
                "fps": f.get("fps"),
                "vcodec": vcodec if has_video else None,
                "acodec": acodec if has_audio else None,
                "tbr": round(f["tbr"], 1) if isinstance(f.get("tbr"), (int, float)) else None,
                "filesize": int(size) if isinstance(size, (int, float)) else None,
                "note": f.get("format_note") or "",
            }
        )

    def sort_key(item: dict[str, Any]) -> tuple[int, int, float]:
        kind_rank = {"video+audio": 0, "video": 1, "audio": 2}.get(item["kind"], 3)
        height = -(item["height"] or 0)
        tbr = -(item["tbr"] or 0.0)
        return (kind_rank, height, tbr)

    summarized.sort(key=sort_key)
    return summarized


def _available_heights(formats: list[dict[str, Any]]) -> list[int]:
    heights = sorted({int(f["height"]) for f in formats if isinstance(f.get("height"), int) and f["height"] > 0}, reverse=True)
    return heights


async def probe_url(url: str, cookies_path: Path, timeout: int = 60) -> dict[str, Any]:
    cleaned_url = validate_url(url)
    cmd = [
        sys.executable,
        "-m",
        "yt_dlp",
        "--dump-single-json",
        "--no-warnings",
        "--no-color",
        "--skip-download",
        "--flat-playlist",
    ]
    if cookies_path.is_file() and cookies_path.stat().st_size > 0:
        cmd.extend(["--cookies", str(cookies_path)])
    cmd.extend(["--", cleaned_url])

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise RuntimeError(f"Timed out inspecting URL after {timeout}s.")

    if proc.returncode != 0:
        err_text = stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(err_text.splitlines()[-1] if err_text else "Failed to inspect URL.")

    raw_text = stdout.decode("utf-8", errors="replace").strip()
    if not raw_text:
        raise RuntimeError("yt-dlp returned no metadata for this URL.")

    info = json.loads(raw_text)
    is_playlist = info.get("_type") == "playlist" and isinstance(info.get("entries"), list)

    if is_playlist:
        entries = []
        for idx, entry in enumerate(info.get("entries") or [], start=1):
            if not entry:
                continue
            entries.append(
                {
                    "index": idx,
                    "title": entry.get("title") or f"Item {idx}",
                    "url": entry.get("url") or entry.get("webpage_url") or "",
                    "duration": entry.get("duration"),
                    "thumbnail": entry.get("thumbnail"),
                }
            )
        return {
            "is_playlist": True,
            "url": info.get("webpage_url") or cleaned_url,
            "title": info.get("title") or "Playlist",
            "uploader": info.get("uploader") or info.get("channel") or "",
            "extractor": info.get("extractor_key") or info.get("extractor") or "",
            "thumbnail": info.get("thumbnail") or (entries[0]["thumbnail"] if entries else None),
            "entry_count": len(entries),
            "entries": entries[:100],
            "heights": [2160, 1440, 1080, 720, 480, 360],
            "formats": [],
        }

    formats = _summarize_formats(info.get("formats") or [])
    heights = _available_heights(formats)
    return {
        "is_playlist": False,
        "url": info.get("webpage_url") or cleaned_url,
        "title": info.get("title") or "Untitled",
        "uploader": info.get("uploader") or info.get("channel") or "",
        "duration": info.get("duration"),
        "thumbnail": info.get("thumbnail"),
        "extractor": info.get("extractor_key") or info.get("extractor") or "",
        "view_count": info.get("view_count"),
        "upload_date": info.get("upload_date"),
        "description": (info.get("description") or "")[:400],
        "heights": heights,
        "formats": formats[:120],
    }


def format_speed(speed_bps: float | None) -> str | None:
    if not speed_bps or speed_bps <= 0:
        return None
    units = ("B/s", "KiB/s", "MiB/s", "GiB/s")
    val = float(speed_bps)
    for u in units:
        if val < 1024 or u == units[-1]:
            return f"{val:.1f} {u}"
        val /= 1024
    return None


def format_eta(seconds: float | int | None) -> str | None:
    if seconds is None or seconds < 0:
        return None
    s = int(seconds)
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h:
        return f"{h:d}:{m:02d}:{sec:02d}"
    return f"{m:02d}:{sec:02d}"


def parse_progress_line(line: str) -> dict[str, Any] | None:
    if not line.startswith(PROGRESS_PREFIX):
        return None
    payload = line[len(PROGRESS_PREFIX) :].strip()
    try:
        data = json.loads(payload)
    except json.JSONDecodeError:
        return None
    downloaded = data.get("downloaded")
    total = data.get("total") or data.get("total_est")
    progress = None
    if isinstance(downloaded, (int, float)) and isinstance(total, (int, float)) and total > 0:
        progress = round(max(0.0, min(100.0, (downloaded / total) * 100.0)), 1)
    status = data.get("status")
    return {
        "status": status,
        "downloaded_bytes": int(downloaded) if isinstance(downloaded, (int, float)) else None,
        "total_bytes": int(total) if isinstance(total, (int, float)) else None,
        "progress": progress,
        "speed": format_speed(data.get("speed") if isinstance(data.get("speed"), (int, float)) else None),
        "eta": format_eta(data.get("eta") if isinstance(data.get("eta"), (int, float)) else None),
    }
