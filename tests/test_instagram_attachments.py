import httpx
import pytest

from app.instagram.attachments import (
    AttachmentError,
    AttachmentTooLarge,
    download_attachment,
    is_allowed_url,
    new_client,
)

GOOD = "https://lookaside.fbsbx.com/ig_messaging_cdn/?asset_id=123&signature=SECRET"
CDN = "https://scontent.cdninstagram.com/v/video.mp4?sig=abc"


def client_for(handler, **kwargs) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), **kwargs)


def ok(content=b"data", **headers):
    return httpx.Response(200, content=content, headers=headers)


@pytest.mark.parametrize(
    "url",
    [
        "https://fbsbx.com/a",
        "https://lookaside.fbsbx.com/a?x=1",
        "https://SCONTENT.FBCDN.NET/a",
        "https://x.cdninstagram.com:443/a",
        "https://a.b.cdninstagram.com/a",
    ],
)
def test_allowed_urls(url):
    assert is_allowed_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://evilfbsbx.com/a",
        "https://fbsbx.com.evil.com/a",
        "http://lookaside.fbsbx.com/a",
        "https://user@lookaside.fbsbx.com/a",
        "https://user:pw@lookaside.fbsbx.com/a",
        "https://lookaside.fbsbx.com:8443/a",
        "https://127.0.0.1/a",
        "https://evil.com/?u=fbsbx.com",
        "https://lookaside.fbsbx.com:abc/a",
        "ftp://lookaside.fbsbx.com/a",
        "",
        "not a url",
        "https://[::1/a",
    ],
)
def test_denied_urls(url):
    assert not is_allowed_url(url)


def test_is_allowed_url_never_raises_on_garbage():
    assert not is_allowed_url(None)  # type: ignore[arg-type]
    assert not is_allowed_url("\x00\xff")


def test_normal_download(tmp_path):
    seen = []

    def handler(request):
        seen.append(request)
        return ok(b"hello")

    target = tmp_path / "a.bin"
    download_attachment(GOOD, target, client_for(handler))
    assert target.read_bytes() == b"hello"
    assert seen[0].headers["Accept-Encoding"] == "identity"


def test_redirect_to_allowed_host(tmp_path):
    def handler(request):
        if request.url.host == "lookaside.fbsbx.com":
            return httpx.Response(302, headers={"Location": CDN})
        return ok(b"video")

    target = tmp_path / "a.bin"
    download_attachment(GOOD, target, client_for(handler))
    assert target.read_bytes() == b"video"


def test_relative_redirect(tmp_path):
    def handler(request):
        if request.url.path == "/start":
            return httpx.Response(301, headers={"Location": "/final?x=1"})
        assert request.url.path == "/final"
        return ok(b"rel")

    target = tmp_path / "a.bin"
    download_attachment("https://x.fbcdn.net/start", target, client_for(handler))
    assert target.read_bytes() == b"rel"


def test_redirect_to_disallowed_host(tmp_path):
    hosts = []

    def handler(request):
        hosts.append(request.url.host)
        return httpx.Response(302, headers={"Location": "https://evil.com/steal"})

    target = tmp_path / "a.bin"
    with pytest.raises(AttachmentError):
        download_attachment(GOOD, target, client_for(handler))
    assert hosts == ["lookaside.fbsbx.com"]
    assert not target.exists()


def test_redirect_to_http_downgrade_rejected(tmp_path):
    def handler(request):
        return httpx.Response(302, headers={"Location": "http://x.fbcdn.net/a"})

    with pytest.raises(AttachmentError):
        download_attachment(GOOD, tmp_path / "a", client_for(handler))


def test_too_many_redirects(tmp_path):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(302, headers={"Location": CDN})

    with pytest.raises(AttachmentError, match="redirects"):
        download_attachment(GOOD, tmp_path / "a", client_for(handler))
    assert len(calls) == 4  # first request plus 3 redirects


def test_redirect_without_location(tmp_path):
    with pytest.raises(AttachmentError):
        download_attachment(GOOD, tmp_path / "a", client_for(lambda r: httpx.Response(302)))


def test_disallowed_initial_url_sends_nothing(tmp_path):
    def handler(request):
        raise AssertionError("must not be called")

    with pytest.raises(AttachmentError):
        download_attachment("https://evil.com/a", tmp_path / "a", client_for(handler))


def chunks(count, size=1000):
    for _ in range(count):
        yield b"x" * size


def test_size_limit_without_content_length(tmp_path):
    target = tmp_path / "a.bin"
    client = client_for(lambda r: httpx.Response(200, content=chunks(10)))
    with pytest.raises(AttachmentTooLarge):
        download_attachment(GOOD, target, client, max_bytes=3500)
    assert not target.exists()


def test_size_limit_with_content_length_rejects_early(tmp_path):
    read = []

    def body():
        read.append(1)
        yield b"x"

    def handler(request):
        return httpx.Response(200, content=body(), headers={"Content-Length": "5000"})

    with pytest.raises(AttachmentTooLarge):
        download_attachment(GOOD, tmp_path / "a", client_for(handler), max_bytes=100)
    assert not read


def test_size_limit_uses_real_bytes_when_content_length_lies(tmp_path):
    def handler(request):
        return httpx.Response(200, content=chunks(10), headers={"Content-Length": "1"})

    # httpx may reject the mismatch itself; either way the result is AttachmentError.
    with pytest.raises(AttachmentError):
        download_attachment(GOOD, tmp_path / "a", client_for(handler), max_bytes=3500)


def test_exact_limit_is_allowed(tmp_path):
    target = tmp_path / "a.bin"
    download_attachment(GOOD, target, client_for(lambda r: ok(b"x" * 100)), max_bytes=100)
    assert len(target.read_bytes()) == 100


def test_time_limit(tmp_path):
    now = [0.0]

    def clock():
        now[0] += 10.0
        return now[0]

    target = tmp_path / "a.bin"
    client = client_for(lambda r: httpx.Response(200, content=chunks(50)))
    with pytest.raises(AttachmentError, match="too long"):
        download_attachment(GOOD, target, client, max_seconds=5, clock=clock)
    assert not target.exists()


def test_error_status(tmp_path):
    target = tmp_path / "a.bin"
    client = client_for(lambda r: httpx.Response(403, content=b"secret body text"))
    with pytest.raises(AttachmentError, match="403") as info:
        download_attachment(GOOD, target, client)
    assert "secret body text" not in str(info.value)
    assert not target.exists()


def test_empty_body(tmp_path):
    target = tmp_path / "a.bin"
    with pytest.raises(AttachmentError, match="empty"):
        download_attachment(GOOD, target, client_for(lambda r: ok(b"")))
    assert not target.exists()


def test_transport_error_hides_url(tmp_path):
    def handler(request):
        raise httpx.ConnectError(f"cannot reach {request.url}")

    with pytest.raises(AttachmentError) as info:
        download_attachment(GOOD, tmp_path / "a", client_for(handler))
    message = str(info.value)
    assert "ConnectError" in message
    assert "fbsbx" not in message and "SECRET" not in message
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__


def test_error_midstream_removes_partial_file(tmp_path):
    def body():
        yield b"partial"
        raise httpx.ReadError("boom")

    target = tmp_path / "a.bin"
    client = client_for(lambda r: httpx.Response(200, content=body()))
    with pytest.raises(AttachmentError, match="ReadError"):
        download_attachment(GOOD, target, client)
    assert not target.exists()


def test_existing_target_removed_on_failure(tmp_path):
    target = tmp_path / "a.bin"
    target.write_bytes(b"old")
    with pytest.raises(AttachmentError):
        download_attachment(GOOD, target, client_for(lambda r: httpx.Response(500)))
    assert not target.exists()


def test_error_messages_never_contain_url(tmp_path):
    cases = [
        httpx.Response(404),
        httpx.Response(302, headers={"Location": "https://evil.com/?t=SECRET"}),
        httpx.Response(200, content=b""),
    ]
    for response in cases:
        with pytest.raises(AttachmentError) as info:
            download_attachment(GOOD, tmp_path / "a", client_for(lambda r, resp=response: resp))
        text = str(info.value)
        assert "SECRET" not in text and "http" not in text


def test_no_credentials_sent(tmp_path):
    seen = []

    def handler(request):
        seen.append(request)
        if len(seen) == 1:
            return httpx.Response(302, headers={"Location": CDN, "Set-Cookie": "s=1"})
        return ok(b"x")

    client = client_for(handler, cookies={"session": "abc"}, auth=("user", "pass"))
    download_attachment(GOOD, tmp_path / "a", client)
    assert len(seen) == 2
    for request in seen:
        assert "authorization" not in request.headers
        assert "cookie" not in request.headers


def test_authorization_default_header_rejected(tmp_path):
    client = client_for(lambda r: ok(), headers={"Authorization": "Bearer t"})
    with pytest.raises(ValueError):
        download_attachment(GOOD, tmp_path / "a", client)


def test_new_client_does_not_follow_redirects():
    with new_client() as client:
        assert client.follow_redirects is False
        assert client.timeout.connect == 10
        assert client.timeout.read == 10
