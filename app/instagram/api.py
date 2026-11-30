"""Instagram Graph API calls, for apps set up with "API setup with Unified login".

The token travels in a header; error texts never contain it.
"""

import re
from collections.abc import Sequence
from typing import Any

import httpx
from pydantic import SecretStr

API = "https://graph.facebook.com/v27.0"
TIMEOUT = httpx.Timeout(20.0, connect=10.0)
MAX_ERROR_CHARS = 300
ACCOUNT_ID = re.compile(r"[0-9]{1,30}", re.ASCII)
ANY_ID = re.compile(r"[0-9]{8,}")

Json = dict[str, Any]


class InstagramError(Exception):
    """The API refused a request or could not be reached."""


class NotConnected(InstagramError):
    """No connection was made, so the request certainly did not arrive."""


def new_client(token: SecretStr) -> httpx.Client:
    """Client that sends the access token with every request."""
    value = token.get_secret_value()
    return httpx.Client(headers={"Authorization": f"Bearer {value}"}, timeout=TIMEOUT)


def call(
    client: httpx.Client, method: str, path: str, body: Json | None = None, **params: str
) -> Json:
    """Make one request and return the JSON object. Raises InstagramError."""
    try:
        response = client.request(method, f"{API}/{path}", params=params, json=body)
    except (httpx.ConnectError, httpx.ConnectTimeout):
        raise NotConnected("bağlantı kurulamadı") from None
    except httpx.HTTPError as exc:
        raise InstagramError(f"bağlantı hatası ({type(exc).__name__})") from None
    try:
        answer = response.json()
    except ValueError:
        answer = None
    if not isinstance(answer, dict):
        raise InstagramError(f"HTTP {response.status_code}, beklenmeyen cevap")
    if response.is_error or "error" in answer:
        text = _describe(response.status_code, answer.get("error"))
        raise InstagramError(_mask(text, client))
    return answer


def find_account(client: httpx.Client) -> Json:
    """The one Instagram account this token was given."""
    found = call(client, "GET", "me/assigned_instagram_accounts", fields="id,username")
    accounts = found.get("data") or []
    if len(accounts) != 1:
        names = ", ".join(f"@{account.get('username')}" for account in accounts) or "yok"
        raise InstagramError(f"tek bot hesabı bekleniyordu, bulunan: {names}")
    return accounts[0]


def send_text(
    client: httpx.Client,
    account_id: str,
    recipient_id: str,
    text: str,
    quick_replies: Sequence[str] = (),
) -> None:
    """Send a DM from the bot account, with buttons that send their title back as text.

    Retried only if there was no connection: otherwise it could arrive twice.
    """
    message: Json = {"text": text}
    if quick_replies:
        message["quick_replies"] = [
            {"content_type": "text", "title": title, "payload": title} for title in quick_replies
        ]
    body: Json = {"recipient": {"id": recipient_id}, "message": message}
    try:
        _send(client, account_id, body)
    except NotConnected:
        _send(client, account_id, body)


def send_typing(client: httpx.Client, account_id: str, recipient_id: str) -> None:
    """Show the typing indicator."""
    _send(client, account_id, {"recipient": {"id": recipient_id}, "sender_action": "typing_on"})


def _send(client: httpx.Client, account_id: str, body: Json) -> None:
    if not ACCOUNT_ID.fullmatch(account_id):
        raise InstagramError("hesap kimliği sayı değil")
    call(client, "POST", f"{account_id}/messages", body)


def _describe(status: int, error: object) -> str:
    if not isinstance(error, dict):
        return f"HTTP {status}"
    code = error.get("code")
    hint = {
        190: "token geçersiz, süresi dolmuş veya başka bir kurulumun token'ı",
        10: "izin yok; instagram_manage_messages verilmiş mi",
        200: "izin yok; instagram_manage_messages verilmiş mi",
        3: "uygulamanın bu yeteneği yok; izinler uygulamaya eklenmiş mi",
    }.get(code)
    subcode = f"/{error['error_subcode']}" if error.get("error_subcode") else ""
    text = f"HTTP {status}, kod {code}{subcode}: {error.get('message')}"
    return f"{text} ({hint})" if hint else text


def _mask(text: str, client: httpx.Client) -> str:
    """Meta may echo the token or someone's id back inside its error message."""
    token = client.headers.get("Authorization", "").removeprefix("Bearer ")
    text = text.replace(token, "***") if token else text
    return ANY_ID.sub("<id>", text)[:MAX_ERROR_CHARS]
