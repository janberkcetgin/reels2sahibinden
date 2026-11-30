"""Fetch a reel's video from its public link (no login, no cookies; demo only).

This is the only module that downloads a reel. The downloaded file is
untrusted: it is size/time limited and sniffed before ffmpeg ever sees it.
"""

import importlib.util
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from app.media import FileKind, MediaError, probe_duration, sniff_kind

MAX_BYTES = 50 * 1024 * 1024
MAX_SECONDS = 20.0
MAX_DURATION_S = 180.0
FILE_STEM = "reel"

_HOSTS = frozenset({"www.instagram.com", "instagram.com"})
_PATH = re.compile(r"/reels?/([A-Za-z0-9_-]{5,40})/?", re.ASCII)


class ReelDownloadError(Exception):
    """The reel could not be downloaded or failed a safety check."""


class ReelTooLarge(ReelDownloadError):
    """The video is too long or too big."""


class _Abort(Exception):
    """Raised from the progress hook to stop a download."""


class _SilentLogger:
    """yt-dlp logger that discards everything (messages contain URLs)."""

    def debug(self, msg: object) -> None: ...
    def info(self, msg: object) -> None: ...
    def warning(self, msg: object) -> None: ...
    def error(self, msg: object) -> None: ...


def canonical_reel_url(url: str) -> str:
    """Return `https://www.instagram.com/reel/<code>/` or raise ReelDownloadError."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise ReelDownloadError("Not a reel link") from None
    match = _PATH.fullmatch(parts.path) if parts.path.isascii() else None
    ok = (
        parts.scheme == "https"
        and parts.netloc in _HOSTS
        and port is None
        and "@" not in parts.netloc
        and match is not None
        and url.isascii()
        and not any(c in url for c in "\r\n\t ")
    )
    if not ok or match is None:
        raise ReelDownloadError("Not a reel link")
    return f"https://www.instagram.com/reel/{match.group(1)}/"


def is_available() -> bool:
    """True if yt-dlp is installed."""
    return importlib.util.find_spec("yt_dlp") is not None


def download_options(folder: Path, progress_hook: Callable[[dict], None]) -> dict[str, Any]:
    """yt-dlp options: Instagram extractor only, one file, hard limits, no output."""
    return {
        "allowed_extractors": ["^instagram$"],
        "outtmpl": {"default": str(folder / f"{FILE_STEM}.%(ext)s")},
        # A ready-made file over plain HTTP: nothing to merge, convert or stream.
        "format": "best[protocol^=http]/bestvideo[protocol^=http]",
        "fixup": "never",
        "noplaylist": True,
        "playlist_items": "1",
        "cachedir": False,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "retries": 1,
        "extractor_retries": 1,
        "fragment_retries": 1,
        "socket_timeout": 10,
        # No max_filesize: yt-dlp skips such a file without saying why. The hook checks it.
        "logger": _SilentLogger(),
        "progress_hooks": [progress_hook],
    }


def _make_hook(
    clock: Callable[[], float], state: dict[str, ReelDownloadError]
) -> Callable[[dict], None]:
    started = clock()

    def hook(status: dict) -> None:
        size = max(status.get("downloaded_bytes") or 0, status.get("total_bytes") or 0)
        if size > MAX_BYTES:
            state["error"] = ReelTooLarge("Video is too big")
            raise _Abort
        if clock() - started > MAX_SECONDS:
            state["error"] = ReelDownloadError("Download exceeded the time limit")
            raise _Abort

    return hook


def download_reel(
    url: str,
    folder: Path,
    *,
    ydl_factory: Callable[[dict[str, Any]], Any] | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> Path:
    """Download the reel video into `folder` as reel.<ext> and return its path."""
    canonical = canonical_reel_url(url)
    state: dict[str, ReelDownloadError] = {}
    options = download_options(folder, _make_hook(clock, state))
    try:
        factory = ydl_factory or _default_factory()
        with factory(options) as ydl:
            ydl.extract_info(canonical, download=True)
    except Exception as exc:
        if "error" in state:
            raise state["error"] from None
        raise ReelDownloadError(f"Download failed ({type(exc).__name__})") from None
    if "error" in state:
        raise state["error"]
    return _checked_file(folder)


def _default_factory() -> Callable[[dict[str, Any]], Any]:
    from yt_dlp import YoutubeDL

    return YoutubeDL


def _checked_file(folder: Path) -> Path:
    """Return the single downloaded file after size, type and duration checks."""
    files = [p for p in folder.glob(f"{FILE_STEM}.*") if p.is_file()]
    if len(files) != 1 or files[0].suffix == ".part":
        raise ReelDownloadError("No video file was downloaded")
    path = files[0]
    size = path.stat().st_size
    if size == 0:
        raise ReelDownloadError("Downloaded file is empty")
    if size > MAX_BYTES:
        raise ReelTooLarge("Video is too big")
    try:
        if sniff_kind(path) is not FileKind.VIDEO:
            raise ReelDownloadError("Downloaded file is not a video")
        duration = probe_duration(path)
    except MediaError:
        raise ReelDownloadError("Downloaded file is not a readable video") from None
    if duration > MAX_DURATION_S:
        raise ReelTooLarge("Video is too long")
    return path
