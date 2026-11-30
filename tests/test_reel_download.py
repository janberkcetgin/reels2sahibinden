from pathlib import Path

import pytest

from app import reel_download
from app.media import MediaError
from app.reel_download import (
    MAX_BYTES,
    ReelDownloadError,
    ReelTooLarge,
    canonical_reel_url,
    download_reel,
)

URL = "https://www.instagram.com/reel/ABCdef_12-x/?igsh=abc#frag"
CANON = "https://www.instagram.com/reel/ABCdef_12-x/"
MP4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 64


@pytest.mark.parametrize(
    "url",
    [
        URL,
        "https://instagram.com/reel/ABCdef_12-x",
        "https://www.instagram.com/reels/ABCdef_12-x/",
    ],
)
def test_canonical_accepts(url):
    assert canonical_reel_url(url) == CANON


@pytest.mark.parametrize(
    "url",
    [
        "http://www.instagram.com/reel/ABCdef12345/",
        "https://www.example.com/reel/ABCdef12345/",
        "https://instagram.com.evil.com/reel/ABCdef12345/",
        "https://evil.com/https://www.instagram.com/reel/ABCdef12345/",
        "https://user@www.instagram.com/reel/ABCdef12345/",
        "https://www.instagram.com@evil.com/reel/ABCdef12345/",
        "https://www.instagram.com:8443/reel/ABCdef12345/",
        "https://www.instagram.com:443/reel/ABCdef12345/",
        "https://www.instagram.com/p/ABCdef12345/",
        "https://www.instagram.com/reel/abc/",
        "https://www.instagram.com/reel/ABCdef12345/extra",
        "https://www.instagram.com/reel/٣٣٣٣٣٣/",
        "https://www.instagram.com/reel/ABCdefé1234/",
        "https://www.instagram.com/reel/ABCdef12345/\n",
        "https://www.instagram.com/reel/ABC\ndef12345/",
        "https://www.instagram.com/reel/ABCdef12345/\nhttps://evil.com",
        "https://www.instagram.com/reel/" + "a" * 41 + "/",
        "ftp://www.instagram.com/reel/ABCdef12345/",
        "",
    ],
)
def test_canonical_rejects(url):
    with pytest.raises(ReelDownloadError):
        canonical_reel_url(url)


class FakeYDL:
    """Stand-in for YoutubeDL; `action(options, url)` simulates the download."""

    def __init__(self, action):
        self.action = action
        self.options = None
        self.url = None

    def __call__(self, options):
        self.options = options
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url, download):
        assert download is True
        self.url = url
        self.action(self.options, url)


def write_file(folder, name="reel.mp4", data=MP4):
    def action(options, url):
        (folder / name).write_bytes(data)

    return action


@pytest.fixture
def fake_media(monkeypatch):
    monkeypatch.setattr(reel_download, "probe_duration", lambda path: 12.0)


def test_downloads_with_safe_options(tmp_path, fake_media):
    ydl = FakeYDL(write_file(tmp_path))
    path = download_reel(URL, tmp_path, ydl_factory=ydl)
    assert path == tmp_path / "reel.mp4"
    assert ydl.url == CANON
    o = ydl.options
    assert o["allowed_extractors"] == ["^instagram$"]
    assert o["noplaylist"] is True and o["playlist_items"] == "1"
    assert o["format"] == "best[protocol^=http]/bestvideo[protocol^=http]"
    assert o["fixup"] == "never"
    assert o["cachedir"] is False
    assert "max_filesize" not in o  # would skip the file without an error
    assert o["socket_timeout"] == 10
    assert o["quiet"] and o["no_warnings"] and o["noprogress"]
    assert o["retries"] <= 1 and o["extractor_retries"] <= 1 and o["fragment_retries"] <= 1
    assert not {"cookiefile", "cookiesfrombrowser", "usenetrc", "postprocessors"} & o.keys()
    assert o["outtmpl"]["default"] == str(tmp_path / "reel.%(ext)s")
    for level in ("debug", "info", "warning", "error"):
        assert getattr(o["logger"], level)("https://secret") is None


def test_allowed_extractor_pattern_routes_reel_to_instagram_only():
    yt_dlp = pytest.importorskip("yt_dlp")
    options = reel_download.download_options(Path("."), lambda status: None)
    ydl = yt_dlp.YoutubeDL({"allowed_extractors": options["allowed_extractors"], "quiet": True})
    assert [ie.IE_NAME for ie in ydl._ies.values()] == ["Instagram"]
    assert ydl._ies["Instagram"].suitable(CANON)


def test_invalid_url_never_calls_downloader(tmp_path):
    def factory(options):
        raise AssertionError("must not be called")

    with pytest.raises(ReelDownloadError):
        download_reel("http://www.instagram.com/reel/ABCdef12345/", tmp_path, ydl_factory=factory)


@pytest.mark.parametrize(
    "status",
    [
        {"downloaded_bytes": MAX_BYTES + 1},
        {"downloaded_bytes": 1024, "total_bytes": MAX_BYTES + 1},
    ],
)
def test_abort_on_size(tmp_path, status):
    def action(options, url):
        options["progress_hooks"][0](status)

    with pytest.raises(ReelTooLarge):
        download_reel(URL, tmp_path, ydl_factory=FakeYDL(action))


def test_abort_on_time(tmp_path):
    ticks = iter([0.0, 5.0, 31.0])

    def action(options, url):
        hook = options["progress_hooks"][0]
        hook({"downloaded_bytes": 10})
        hook({"downloaded_bytes": 20})

    with pytest.raises(ReelDownloadError, match="time limit"):
        download_reel(URL, tmp_path, ydl_factory=FakeYDL(action), clock=lambda: next(ticks))


def test_abort_is_reported_even_if_swallowed(tmp_path):
    def action(options, url):
        try:
            options["progress_hooks"][0]({"downloaded_bytes": MAX_BYTES + 1})
        except Exception:
            pass
        (tmp_path / "reel.mp4").write_bytes(MP4)

    with pytest.raises(ReelTooLarge):
        download_reel(URL, tmp_path, ydl_factory=FakeYDL(action))


def test_progress_under_limits_continues(tmp_path, fake_media):
    def action(options, url):
        options["progress_hooks"][0]({"downloaded_bytes": 1000})
        (tmp_path / "reel.mp4").write_bytes(MP4)

    assert download_reel(URL, tmp_path, ydl_factory=FakeYDL(action)).name == "reel.mp4"


def test_missing_file(tmp_path):
    with pytest.raises(ReelDownloadError, match="No video file"):
        download_reel(URL, tmp_path, ydl_factory=FakeYDL(lambda o, u: None))


def test_part_file_is_rejected(tmp_path):
    with pytest.raises(ReelDownloadError, match="No video file"):
        download_reel(URL, tmp_path, ydl_factory=FakeYDL(write_file(tmp_path, "reel.mp4.part")))


def test_two_files_are_rejected(tmp_path):
    def action(options, url):
        (tmp_path / "reel.mp4").write_bytes(MP4)
        (tmp_path / "reel.webm").write_bytes(MP4)

    with pytest.raises(ReelDownloadError, match="No video file"):
        download_reel(URL, tmp_path, ydl_factory=FakeYDL(action))


def test_empty_file(tmp_path):
    with pytest.raises(ReelDownloadError, match="empty"):
        download_reel(URL, tmp_path, ydl_factory=FakeYDL(write_file(tmp_path, data=b"")))


def test_oversized_file(tmp_path, monkeypatch):
    monkeypatch.setattr(reel_download, "MAX_BYTES", 10)
    with pytest.raises(ReelTooLarge):
        download_reel(URL, tmp_path, ydl_factory=FakeYDL(write_file(tmp_path)))


@pytest.mark.parametrize(
    "data",
    [
        b"#EXTM3U\n#EXT-X-STREAM-INF\nfile:///etc/passwd\n",
        b"\xff\xd8\xff\xe0" + b"\x00" * 32,
        b"\x00\x00\x00\x18ftypheic" + b"\x00" * 32,
    ],
)
def test_wrong_kind_never_reaches_ffmpeg(tmp_path, monkeypatch, data):
    def boom(path):
        raise AssertionError("ffprobe must not run")

    monkeypatch.setattr(reel_download, "probe_duration", boom)
    with pytest.raises(ReelDownloadError, match="not a"):
        download_reel(URL, tmp_path, ydl_factory=FakeYDL(write_file(tmp_path, data=data)))


def test_unreadable_video(tmp_path, monkeypatch):
    def fail(path):
        raise MediaError("ffprobe failed: secret detail")

    monkeypatch.setattr(reel_download, "probe_duration", fail)
    with pytest.raises(ReelDownloadError) as info:
        download_reel(URL, tmp_path, ydl_factory=FakeYDL(write_file(tmp_path)))
    assert "secret" not in str(info.value)


def test_too_long(tmp_path, monkeypatch):
    monkeypatch.setattr(reel_download, "probe_duration", lambda path: 181.0)
    with pytest.raises(ReelTooLarge, match="too long"):
        download_reel(URL, tmp_path, ydl_factory=FakeYDL(write_file(tmp_path)))


def test_ytdlp_exception_is_wrapped_without_url_or_text(tmp_path):
    def action(options, url):
        raise RuntimeError(f"ERROR: {url} login required, cookie=abc")

    with pytest.raises(ReelDownloadError) as info:
        download_reel(URL, tmp_path, ydl_factory=FakeYDL(action))
    message = str(info.value)
    assert "RuntimeError" in message
    for leak in ("instagram", "http", "login", "cookie", "ABCdef"):
        assert leak not in message
    assert info.value.__cause__ is None


def test_error_messages_contain_no_url(tmp_path):
    with pytest.raises(ReelDownloadError) as info:
        download_reel(URL, tmp_path, ydl_factory=FakeYDL(lambda o, u: None))
    assert "instagram" not in str(info.value) and "ABCdef" not in str(info.value)


def test_is_available():
    assert isinstance(reel_download.is_available(), bool)
