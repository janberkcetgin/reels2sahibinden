import os
import shutil
import struct
import subprocess
from pathlib import Path

import pytest

from app import media
from app.media import MediaError, extract_frames, probe_duration


def _find(name: str) -> str | None:
    return shutil.which(name, path=os.environ.get("FFMPEG_BIN_DIR") or None)


needs_ffmpeg = pytest.mark.skipif(
    not (_find("ffmpeg") and _find("ffprobe")), reason="ffmpeg is not installed"
)


def make_video(path: Path, size: str = "1080x1920", seconds: int = 2) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    command = [
        _find("ffmpeg"), "-v", "error", "-f", "lavfi",
        "-i", f"testsrc=size={size}:rate=10:duration={seconds}",
        "-pix_fmt", "yuv420p", "-y", str(path),
    ]  # fmt: skip
    subprocess.run(command, check=True)
    return path


def jpeg_size(data: bytes) -> tuple[int, int]:
    """Read (width, height) from the JPEG start-of-frame segment."""
    pos = 2
    while data[pos + 1] not in (0xC0, 0xC1, 0xC2):
        pos += 2 + struct.unpack(">H", data[pos + 2 : pos + 4])[0]
    height, width = struct.unpack(">HH", data[pos + 5 : pos + 9])
    return width, height


@needs_ffmpeg
def test_extracts_requested_number_of_distinct_jpegs(tmp_path):
    frames = extract_frames(make_video(tmp_path / "v.mp4"), count=4)
    assert len(frames) == 4
    assert len(set(frames)) == 4
    for frame in frames:
        assert frame.startswith(b"\xff\xd8\xff")
        assert frame.endswith(b"\xff\xd9")


@needs_ffmpeg
def test_portrait_video_is_scaled_down(tmp_path):
    frame = extract_frames(make_video(tmp_path / "v.mp4"), count=1)[0]
    assert jpeg_size(frame) == (576, 1024)


@needs_ffmpeg
def test_landscape_video_is_scaled_down(tmp_path):
    frame = extract_frames(make_video(tmp_path / "v.mp4", "1920x1080"), count=1)[0]
    assert jpeg_size(frame) == (1024, 576)


@needs_ffmpeg
def test_small_video_is_not_enlarged(tmp_path):
    frame = extract_frames(make_video(tmp_path / "v.mp4", "320x240"), count=1)[0]
    assert jpeg_size(frame) == (320, 240)


@needs_ffmpeg
def test_path_with_turkish_characters_and_spaces(tmp_path):
    video = make_video(tmp_path / "ÇETGİN klasörü" / "şahin araç.mp4", "320x240")
    assert len(extract_frames(video, count=2)) == 2


@needs_ffmpeg
def test_relative_path_starting_with_dash(tmp_path, monkeypatch):
    make_video(tmp_path / "-abc.mp4", "320x240")
    monkeypatch.chdir(tmp_path)
    assert len(extract_frames(Path("-abc.mp4"), count=1)) == 1


@needs_ffmpeg
def test_probe_duration(tmp_path):
    video = make_video(tmp_path / "v.mp4", "320x240", seconds=3)
    assert probe_duration(video) == pytest.approx(3, abs=0.2)


@needs_ffmpeg
def test_corrupt_video(tmp_path):
    video = tmp_path / "bad.mp4"
    video.write_bytes(b"this is not a video")
    with pytest.raises(MediaError, match="ffprobe failed"):
        extract_frames(video)


@needs_ffmpeg
def test_audio_only_file(tmp_path):
    audio = tmp_path / "a.wav"
    subprocess.run(
        [_find("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", "sine=duration=1", str(audio)],
        check=True,
    )
    with pytest.raises(MediaError, match="No video stream"):
        extract_frames(audio)


def test_missing_file(tmp_path):
    with pytest.raises(MediaError, match="not found"):
        extract_frames(tmp_path / "nope.mp4")


@pytest.mark.parametrize("kwargs", [{"count": 0}, {"max_side": 1}])
def test_invalid_arguments(tmp_path, kwargs):
    with pytest.raises(ValueError):
        extract_frames(tmp_path / "v.mp4", **kwargs)


def test_ffmpeg_missing(tmp_path, monkeypatch):
    video = tmp_path / "v.mp4"
    video.touch()
    monkeypatch.setenv("FFMPEG_BIN_DIR", str(tmp_path))
    with pytest.raises(MediaError, match="FFMPEG_BIN_DIR"):
        extract_frames(video)


def test_timeout_is_reported(monkeypatch):
    def slow(command, **kwargs):
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(media.subprocess, "run", slow)
    with pytest.raises(MediaError, match="timed out"):
        media.run_tool(["ffmpeg"], timeout=1)


@pytest.mark.parametrize("output", [b"{}", b"not json", b'{"streams": [{}], "format": {}}'])
def test_unreadable_probe_output(tmp_path, monkeypatch, output):
    monkeypatch.setattr(media, "find_tool", lambda name: name)
    monkeypatch.setattr(media, "run_tool", lambda command, timeout: output)
    with pytest.raises(MediaError, match="duration"):
        probe_duration(tmp_path / "v.mp4")


def test_no_frames_is_an_error(tmp_path, monkeypatch):
    video = tmp_path / "v.mp4"
    video.touch()
    monkeypatch.setattr(media, "probe_duration", lambda video, timeout: 1.0)
    monkeypatch.setattr(media, "_grab_frame", lambda *args, **options: b"")
    with pytest.raises(MediaError, match="No frames"):
        extract_frames(video)


# --- image_frame and sniff_kind ---


def make_image(path: Path, size: str = "800x400") -> Path:
    command = [
        _find("ffmpeg"), "-v", "error", "-f", "lavfi",
        "-i", f"testsrc=size={size}:rate=1:duration=1",
        "-frames:v", "1", "-y", str(path),
    ]  # fmt: skip
    subprocess.run(command, check=True)
    return path


@needs_ffmpeg
@pytest.mark.parametrize("suffix", [".jpg", ".png", ".webp"])
def test_image_frame_scales_down(tmp_path, suffix):
    frame = media.image_frame(make_image(tmp_path / f"i{suffix}", "2000x1000"))
    assert frame.startswith(b"\xff\xd8\xff")
    assert jpeg_size(frame) == (1024, 512)


@needs_ffmpeg
def test_image_frame_not_enlarged_and_custom_side(tmp_path):
    image = make_image(tmp_path / "i.png", "320x240")
    assert jpeg_size(media.image_frame(image)) == (320, 240)
    assert jpeg_size(media.image_frame(image, max_side=160)) == (160, 120)


@needs_ffmpeg
def test_image_frame_corrupt(tmp_path):
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not an image")
    with pytest.raises(MediaError):
        media.image_frame(bad)


def test_image_frame_missing_and_invalid(tmp_path):
    with pytest.raises(MediaError, match="not found"):
        media.image_frame(tmp_path / "nope.png")
    with pytest.raises(ValueError):
        media.image_frame(tmp_path / "x.png", max_side=1)


def test_image_frame_empty_output(tmp_path, monkeypatch):
    image = tmp_path / "i.png"
    image.touch()
    monkeypatch.setattr(media, "find_tool", lambda name: name)
    monkeypatch.setattr(media, "run_tool", lambda command, timeout: b"")
    with pytest.raises(MediaError, match="No image data"):
        media.image_frame(image)


@pytest.mark.parametrize(
    ("data", "kind"),
    [
        (b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 8, media.FileKind.VIDEO),
        (b"\x00\x00\x00\x14ftypqt  " + b"\x00" * 8, media.FileKind.VIDEO),
        (b"\xff\xd8\xff\xe0" + b"\x00" * 8, media.FileKind.IMAGE),
        (b"\x89PNG\r\n\x1a\n" + b"\x00" * 8, media.FileKind.IMAGE),
        (b"RIFF\x10\x00\x00\x00WEBPVP8 ", media.FileKind.IMAGE),
    ],
)
def test_sniff_kind_accepts(tmp_path, data, kind):
    path = tmp_path / "noextension"
    path.write_bytes(data)
    assert media.sniff_kind(path) is kind


@pytest.mark.parametrize(
    "data",
    [
        b"#EXTM3U\n#EXT-X-VERSION:3\n",
        b"ffconcat version 1.0\nfile '/etc/passwd'\n",
        b"\x00\x00\x00\x18ftypheic" + b"\x00" * 8,
        b"\x00\x00\x00\x18ftypavif" + b"\x00" * 8,
        b"\x00\x00\x00\x18ftypmif1" + b"\x00" * 8,
        b"RIFF\x10\x00\x00\x00WAVEfmt ",
        b"GIF89a" + b"\x00" * 8,
        b"",
    ],
)
def test_sniff_kind_rejects_without_leaking_content(tmp_path, data):
    path = tmp_path / "x.mp4"
    path.write_bytes(data)
    with pytest.raises(MediaError) as info:
        media.sniff_kind(path)
    assert "EXTM3U" not in str(info.value) and "passwd" not in str(info.value)


def test_sniff_kind_missing_file(tmp_path):
    with pytest.raises(MediaError):
        media.sniff_kind(tmp_path / "nope")


class _Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def _timed_media(monkeypatch, tmp_path, clock, frame_cost, fail_at=None):
    """Fake tools: probe costs 1 s, each frame `frame_cost`; call number `fail_at` times out."""
    video = tmp_path / "v.mp4"
    video.touch()
    calls = []

    def fake(command, timeout):
        calls.append(timeout)
        if Path(command[0]).stem == "ffprobe":
            clock.now += 1
            return b'{"streams":[{"codec_type":"video"}],"format":{"duration":"12"}}'
        clock.now += frame_cost
        if len(calls) - 1 == fail_at:
            raise MediaError("ffmpeg timed out")
        return b"jpeg"

    monkeypatch.setattr(media, "find_tool", lambda name: name)
    monkeypatch.setattr(media, "run_tool", fake)
    return video, calls


def test_extract_frames_total_limit_returns_what_it_has(monkeypatch, tmp_path):
    clock = _Clock()
    video, calls = _timed_media(monkeypatch, tmp_path, clock, frame_cost=4)
    frames = extract_frames(video, count=6, max_seconds=10, clock=clock)
    assert len(frames) == 3  # probe ends at 1 s, frames at 5, 9, 13
    assert calls == [10, 9, 5, 1]


def test_extract_frames_deadline_timeout_keeps_earlier_frames(monkeypatch, tmp_path):
    clock = _Clock()
    video, _ = _timed_media(monkeypatch, tmp_path, clock, frame_cost=5, fail_at=3)
    frames = extract_frames(video, count=6, max_seconds=12, clock=clock)
    assert len(frames) == 2


def test_extract_frames_limit_without_frames_raises(monkeypatch, tmp_path):
    clock = _Clock()
    video, _ = _timed_media(monkeypatch, tmp_path, clock, frame_cost=50, fail_at=1)
    with pytest.raises(MediaError):
        extract_frames(video, count=3, max_seconds=10, clock=clock)
    clock = _Clock()
    video, _ = _timed_media(monkeypatch, tmp_path, clock, frame_cost=5)
    with pytest.raises(MediaError):
        extract_frames(video, count=3, max_seconds=0, clock=clock)


def test_extract_frames_limit_keeps_normal_timeouts_when_time_is_plentiful(
    monkeypatch, tmp_path
):
    clock = _Clock()
    video, calls = _timed_media(monkeypatch, tmp_path, clock, frame_cost=1)
    extract_frames(video, count=2, max_seconds=1000, clock=clock)
    assert calls == [media.PROBE_TIMEOUT_S, media.FRAME_TIMEOUT_S, media.FRAME_TIMEOUT_S]


def test_probe_duration_timeout_keyword(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(media, "find_tool", lambda name: name)
    monkeypatch.setattr(
        media,
        "run_tool",
        lambda command, timeout: seen.append(timeout)
        or b'{"streams":[{}],"format":{"duration":"3"}}',
    )
    assert probe_duration(tmp_path / "v.mp4", timeout=2.5) == 3.0
    assert seen == [2.5]
