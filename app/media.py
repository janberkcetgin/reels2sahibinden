"""Extract still frames from a video with ffmpeg."""

import json
import math
import os
import shutil
import subprocess
import time
from collections.abc import Callable
from enum import StrEnum
from pathlib import Path

PROBE_TIMEOUT_S = 10
FRAME_TIMEOUT_S = 20
SNIFF_BYTES = 16
# ISO BMFF brands of still images (HEIC, AVIF): not videos.
_STILL_IMAGE_BRANDS = frozenset({b"heic", b"heix", b"mif1", b"msf1", b"avif", b"avis"})


class MediaError(Exception):
    """The video could not be read."""


class FileKind(StrEnum):
    VIDEO = "video"
    IMAGE = "image"


def sniff_kind(path: Path) -> FileKind:
    """Classify an untrusted file by its first bytes (never by name or extension).

    Only ISO BMFF video (mp4/mov), JPEG, PNG and WebP are accepted, so playlists
    and other text formats cannot reach ffmpeg.
    """
    try:
        with path.open("rb") as handle:
            head = handle.read(SNIFF_BYTES)
    except OSError as exc:
        raise MediaError("Could not read the file") from exc
    if head[4:8] == b"ftyp":
        if head[8:12] in _STILL_IMAGE_BRANDS:
            raise MediaError("Unsupported file type: still-image container")
        return FileKind.VIDEO
    if head.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")):
        return FileKind.IMAGE
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return FileKind.IMAGE
    raise MediaError("Unsupported file type")


def extract_frames(
    video: Path,
    count: int = 6,
    max_side: int = 1024,
    *,
    max_seconds: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> list[bytes]:
    """Return up to `count` evenly spaced JPEG frames, longest side <= `max_side`.

    Frames come from the middle of equal slices, which avoids the black or
    title frames that often open and close a reel. With `max_seconds`, probing
    and all frames share that total; when it runs out the frames already
    extracted are returned (MediaError if there are none).
    """
    if count < 1:
        raise ValueError("count must be at least 1")
    if max_side < 2:
        raise ValueError("max_side must be at least 2")
    if not video.is_file():
        raise MediaError(f"Video not found: {video}")

    deadline = math.inf if max_seconds is None else clock() + max_seconds
    if clock() >= deadline:
        raise MediaError("Out of time before the video could be read")
    duration = probe_duration(video, timeout=min(PROBE_TIMEOUT_S, deadline - clock()))
    frames: list[bytes] = []
    for i in range(count):
        left = deadline - clock()
        if left <= 0:
            break
        time_s = (i + 0.5) / count * duration
        try:
            frame = _grab_frame(video, time_s, max_side, timeout=min(FRAME_TIMEOUT_S, left))
        except MediaError:
            if frames and clock() >= deadline:
                break  # the deadline cut this frame short: keep what we have
            raise
        if frame:
            frames.append(frame)
    if not frames:
        raise MediaError(f"No frames could be extracted from {video}")
    return frames


def probe_duration(video: Path, *, timeout: float = PROBE_TIMEOUT_S) -> float:
    """Return the video's duration in seconds."""
    output = run_tool(
        [
            find_tool("ffprobe"), "-v", "error",
            "-select_streams", "v:0",
            "-show_entries", "stream=codec_type:format=duration",
            "-of", "json", str(video.absolute()),
        ],
        timeout=timeout,
    )
    try:
        info = json.loads(output)
        has_video = bool(info.get("streams"))
        duration = float(info["format"]["duration"])
    except (ValueError, KeyError, TypeError) as exc:
        raise MediaError(f"Could not read the duration of {video}") from exc
    if not has_video:
        raise MediaError(f"No video stream in {video}")
    if not math.isfinite(duration) or duration <= 0:
        raise MediaError(f"Invalid duration in {video}: {duration}")
    return duration


def image_frame(image: Path, max_side: int = 1024) -> bytes:
    """Return one JPEG from a JPEG/PNG/WebP file, longest side <= `max_side`."""
    if max_side < 2:
        raise ValueError("max_side must be at least 2")
    if not image.is_file():
        raise MediaError(f"Image not found: {image}")
    frame = run_tool(
        [
            find_tool("ffmpeg"), "-nostdin", "-v", "error",
            "-i", str(image.absolute()), *_jpeg_args(max_side),
        ],
        timeout=FRAME_TIMEOUT_S,
    )
    if not frame:
        raise MediaError(f"No image data in {image}")
    return frame


def _jpeg_args(max_side: int) -> list[str]:
    """ffmpeg output args: one scaled JPEG on stdout (never upscaled)."""
    scale = (
        f"scale=w='min({max_side},iw)':h='min({max_side},ih)'"
        ":force_original_aspect_ratio=decrease"
    )
    return [
        "-map", "0:v:0", "-frames:v", "1", "-vf", scale,
        "-c:v", "mjpeg", "-pix_fmt", "yuvj420p", "-strict", "unofficial",
        "-q:v", "3", "-f", "image2pipe", "pipe:1",
    ]


def _grab_frame(
    video: Path, timestamp: float, max_side: int, timeout: float = FRAME_TIMEOUT_S
) -> bytes:
    """Return one JPEG frame, or b"" if there is none at `timestamp`."""
    return run_tool(
        [
            find_tool("ffmpeg"), "-nostdin", "-v", "error",
            "-ss", f"{timestamp:.3f}", "-i", str(video.absolute()),
            *_jpeg_args(max_side),
        ],
        timeout=timeout,
    )


def find_tool(name: str) -> str:
    """Locate ffmpeg/ffprobe in FFMPEG_BIN_DIR if set, otherwise on PATH."""
    bin_dir = os.environ.get("FFMPEG_BIN_DIR") or None
    path = shutil.which(name, path=bin_dir)
    if path is None:
        where = bin_dir or "PATH"
        raise MediaError(f"{name} not found in {where}. Install ffmpeg or set FFMPEG_BIN_DIR.")
    return path


def run_tool(command: list[str], timeout: float) -> bytes:
    """Run ffmpeg/ffprobe and return its output. Raises MediaError if it fails."""
    tool = Path(command[0]).stem
    try:
        result = subprocess.run(command, capture_output=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise MediaError(f"{tool} timed out after {timeout:g} s") from exc
    except OSError as exc:
        raise MediaError(f"{tool} could not be started: {exc}") from exc
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise MediaError(f"{tool} failed: {detail or result.returncode}")
    return result.stdout
