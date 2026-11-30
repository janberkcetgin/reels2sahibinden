"""Download a photo/video a user sent in a DM, from the URL given in the signed webhook."""

import contextlib
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx

ALLOWED_DOMAINS = ("fbsbx.com", "fbcdn.net", "cdninstagram.com")
MAX_REDIRECTS = 3
REDIRECT_STATUSES = {301, 302, 303, 307, 308}
CHUNK_SIZE = 64 * 1024
TIMEOUT = httpx.Timeout(10.0, connect=10.0, read=10.0)


class AttachmentError(Exception):
    """The attachment could not be downloaded (message never contains the URL)."""


class AttachmentTooLarge(AttachmentError):
    pass


def is_allowed_url(url: str) -> bool:
    """True only for plain https URLs on Meta's media domains. Never raises."""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        port = parts.port
        has_userinfo = (
            parts.username is not None or parts.password is not None or "@" in parts.netloc
        )
    except (ValueError, TypeError, AttributeError):
        return False
    if parts.scheme.lower() != "https" or has_userinfo or port not in (None, 443):
        return False
    return any(host == d or host.endswith("." + d) for d in ALLOWED_DOMAINS)


def new_client() -> httpx.Client:
    """A client with short timeouts that never follows redirects."""
    return httpx.Client(timeout=TIMEOUT, follow_redirects=False)


def download_attachment(
    url: str,
    target: Path,
    client: httpx.Client,
    *,
    max_bytes: int = 50 * 1024 * 1024,
    max_seconds: float = 30,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Stream `url` to `target`, or raise AttachmentError (partial file removed)."""
    if "authorization" in client.headers:
        raise ValueError("client must not have an Authorization header")
    deadline = clock() + max_seconds
    try:
        _download(url, target, client, max_bytes, deadline, clock)
    except AttachmentError:
        _remove(target)
        raise
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        _remove(target)
        raise AttachmentError(f"Download failed: {type(exc).__name__}") from None
    except OSError:
        _remove(target)
        raise AttachmentError("Could not write the downloaded file") from None


def _download(
    url: str,
    target: Path,
    client: httpx.Client,
    max_bytes: int,
    deadline: float,
    clock: Callable[[], float],
) -> None:
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        if not is_allowed_url(current):
            raise AttachmentError("Attachment host is not allowed")
        response = _send(client, current)
        try:
            if response.status_code in REDIRECT_STATUSES:
                location = response.headers.get("Location")
                if not location:
                    raise AttachmentError("Redirect without a location")
                current = urljoin(current, location)
                continue
            if response.status_code != 200:
                raise AttachmentError(f"Unexpected status {response.status_code}")
            _save(response, target, max_bytes, deadline, clock)
            return
        finally:
            response.close()
    raise AttachmentError("Too many redirects")


def _send(client: httpx.Client, url: str) -> httpx.Response:
    """One credential-free GET that is never auto-redirected."""
    request = client.build_request("GET", url, headers={"Accept-Encoding": "identity"})
    request.headers.pop("cookie", None)
    request.headers.pop("authorization", None)
    return client.send(request, stream=True, auth=None, follow_redirects=False)


def _save(
    response: httpx.Response,
    target: Path,
    max_bytes: int,
    deadline: float,
    clock: Callable[[], float],
) -> None:
    declared = response.headers.get("Content-Length", "")
    if declared.isdigit() and int(declared) > max_bytes:
        raise AttachmentTooLarge("Attachment is too large")
    written = 0
    with target.open("wb") as out:
        for chunk in response.iter_bytes(CHUNK_SIZE):
            if clock() > deadline:
                raise AttachmentError("Download took too long")
            written += len(chunk)
            if written > max_bytes:
                raise AttachmentTooLarge("Attachment is too large")
            out.write(chunk)
    if clock() > deadline:
        raise AttachmentError("Download took too long")
    if written == 0:
        raise AttachmentError("Attachment is empty")


def _remove(target: Path) -> None:
    with contextlib.suppress(OSError):
        target.unlink(missing_ok=True)
