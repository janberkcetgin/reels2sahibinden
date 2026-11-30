"""Verify Meta's webhook requests and read the DMs in them."""

import hashlib
import hmac
import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from urllib.parse import urlsplit

CHALLENGE = re.compile(r"[A-Za-z0-9_-]{1,200}", re.ASCII)
NUMERIC_ID = re.compile(r"[0-9]{1,30}", re.ASCII)
ATTACHMENT_TYPE = re.compile(r"[a-z_]{1,30}", re.ASCII)
MAX_MID_CHARS = 1000
MAX_TEXT_CHARS = 1000
MAX_SHAPE_CHARS = 600
MAX_SHAPE_ITEMS = 10
KEY = re.compile(r"[A-Za-z0-9_]{1,40}", re.ASCII)
HOST = re.compile(r"[a-z0-9.-]{1,100}", re.ASCII)
# Hosts named in the shape; any other address is only "url".
KNOWN_HOSTS = ("fbsbx.com", "fbcdn.net", "cdninstagram.com", "instagram.com")


class MessageKind(StrEnum):
    REEL = "ig_reel"
    POST = "ig_post"  # a shared post: caption and one image address (also for a carousel)
    IMAGE = "image"
    VIDEO = "video"
    TEXT = "text"  # typed, or the title of a tapped quick reply
    OTHER = "other"  # anything the bot does not handle


@dataclass(frozen=True)
class IncomingMessage:
    """One DM sent to the bot."""

    mid: str
    account_id: str  # the bot's account
    sender_id: str
    kind: MessageKind
    caption: str = ""
    url: str = ""
    text: str = ""
    attachment_type: str = ""  # of an OTHER message; safe to log
    attachment_shape: str = ""  # of an OTHER message: keys, types, lengths; safe to log


CAPTIONED = frozenset({MessageKind.REEL, MessageKind.POST})
HANDLED = CAPTIONED | {MessageKind.IMAGE, MessageKind.VIDEO}


def challenge_for(params: Mapping[str, str], verify_token: str) -> str | None:
    """The text Meta expects back, or None if this is not our verification request."""
    token = params.get("hub.verify_token", "")
    challenge = params.get("hub.challenge", "")
    if params.get("hub.mode") != "subscribe" or not CHALLENGE.fullmatch(challenge):
        return None
    return challenge if hmac.compare_digest(token.encode(), verify_token.encode()) else None


def is_signed(body: bytes, header: str, secret: str) -> bool:
    """True if the X-Hub-Signature-256 header matches the body."""
    digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(f"sha256={digest}".encode(), header.encode())


def parse_messages(payload: Any) -> list[IncomingMessage]:
    """The users' messages. Echoes, deletions and other events are left out."""
    return [
        message
        for entry in _dicts(_get(payload, "entry"))
        for event in _dicts(entry.get("messaging"))
        if (message := _parse_event(event))
    ]


def _parse_event(event: dict[str, Any]) -> IncomingMessage | None:
    message = event.get("message")
    if not isinstance(message, dict):
        return None
    if any(message.get(flag) for flag in ("is_echo", "is_deleted")):
        return None
    sender_id = _numeric_id(_get(event.get("sender"), "id"))
    account_id = _numeric_id(_get(event.get("recipient"), "id"))
    mid = _text(message.get("mid"))
    if not (mid and sender_id and account_id) or len(mid) > MAX_MID_CHARS:
        return None
    if sender_id == account_id:  # the bot itself
        return None
    kind, fields = _first_known(message)
    text = _text(message.get("text")).strip()[:MAX_TEXT_CHARS]
    if kind is MessageKind.OTHER and text and not _has_attachment(message):
        kind = MessageKind.TEXT
    return IncomingMessage(
        mid=mid,
        account_id=account_id,
        sender_id=sender_id,
        kind=kind,
        caption=_text(fields.get("title")) if kind in CAPTIONED else "",
        url=_text(fields.get("url")),
        text=text if kind is MessageKind.TEXT else "",
        attachment_type=_attachment_type(message) if kind is MessageKind.OTHER else "",
        attachment_shape=attachment_shape(message) if kind is MessageKind.OTHER else "",
    )


def _first_known(message: dict[str, Any]) -> tuple[MessageKind, dict[str, Any]]:
    """The first attachment the bot handles, and its payload."""
    for attachment in _dicts(message.get("attachments")):
        kind = attachment.get("type")
        fields = attachment.get("payload")
        if isinstance(kind, str) and kind in HANDLED:
            return MessageKind(kind), fields if isinstance(fields, dict) else {}
    return MessageKind.OTHER, {}


def _has_attachment(message: dict[str, Any]) -> bool:
    return bool(message.get("attachments") or message.get("is_unsupported"))


def _attachment_type(message: dict[str, Any]) -> str:
    """Type of the first attachment, if it is a plain word."""
    for attachment in _dicts(message.get("attachments")):
        name = _text(attachment.get("type"))
        return name if ATTACHMENT_TYPE.fullmatch(name) else "unknown"
    return "unsupported" if message.get("is_unsupported") else "none"


def attachment_shape(message: dict[str, Any]) -> str:
    """The attachments' layout without any of their values, for the log.

    E.g. `1: ig_post{title:str(214),url:lookaside.fbsbx.com}`. Texts are shown
    as their length, addresses as their host if it is Meta's, numbers as `num`.
    """
    attachments = message.get("attachments")
    if not isinstance(attachments, list):
        return ""
    parts = []
    for attachment in attachments[:MAX_SHAPE_ITEMS]:
        if not isinstance(attachment, dict):
            parts.append(_value_shape(attachment, 0))
            continue
        name = _text(attachment.get("type"))
        name = name if ATTACHMENT_TYPE.fullmatch(name) else "?"
        payload = _value_shape(attachment["payload"], 1) if "payload" in attachment else ""
        parts.append(name + payload)
    shape = f"{len(attachments)}: " + ", ".join(parts)
    return shape if len(shape) <= MAX_SHAPE_CHARS else shape[: MAX_SHAPE_CHARS - 3] + "..."


def _value_shape(value: Any, depth: int) -> str:
    if isinstance(value, dict):
        if depth > 3:
            return "{...}"
        items = list(value.items())[:MAX_SHAPE_ITEMS]
        inner = ",".join(
            f"{key if isinstance(key, str) and KEY.fullmatch(key) else '?'}:"
            f"{_value_shape(item, depth + 1)}"
            for key, item in items
        )
        return "{" + inner + ("" if len(value) <= MAX_SHAPE_ITEMS else ",...") + "}"
    if isinstance(value, list):
        first = _value_shape(value[0], depth + 1) if value and depth <= 3 else ""
        return f"list({len(value)}){'[' + first + ']' if first else ''}"
    if isinstance(value, str):
        return _text_shape(value)
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int | float):
        return "num"
    return "null" if value is None else "?"


def _text_shape(value: str) -> str:
    if not value.startswith(("http://", "https://")):
        return f"str({len(value)})"
    try:
        host = (urlsplit(value).hostname or "").lower()
    except ValueError:
        return "url"
    known = any(host == d or host.endswith("." + d) for d in KNOWN_HOSTS)
    return host if known and HOST.fullmatch(host) else "url"


def _numeric_id(value: Any) -> str:
    text = _text(value)
    return text if NUMERIC_ID.fullmatch(text) else ""


def _text(value: Any) -> str:
    """The value if it is text, without lone surrogates: JSON allows them, UTF-8 does not."""
    return value.encode(errors="ignore").decode() if isinstance(value, str) else ""


def _get(value: Any, key: str) -> Any:
    return value.get(key) if isinstance(value, dict) else None


def _dicts(value: Any) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []
