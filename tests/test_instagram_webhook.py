import copy
import hashlib
import hmac
import json
from pathlib import Path

import pytest

from app.instagram.webhook import MessageKind, challenge_for, is_signed, parse_messages

FIXTURES = Path(__file__).parent / "fixtures" / "instagram"
PARAMS = {"hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "123"}


def load(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def with_message(**changes):
    payload = copy.deepcopy(load("ig_reel"))
    payload["entry"][0]["messaging"][0]["message"].update(changes)
    return payload


def test_challenge():
    assert challenge_for(PARAMS, "verify-me") == "123"


@pytest.mark.parametrize(
    "changes",
    [
        {"hub.verify_token": "wrong"},
        {"hub.verify_token": "şifre"},
        {"hub.verify_token": ""},
        {"hub.mode": "unsubscribe"},
        {"hub.challenge": "<script>"},
        {"hub.challenge": ""},
    ],
)
def test_challenge_is_refused(changes):
    assert challenge_for(PARAMS | changes, "verify-me") is None


def test_signature():
    digest = hmac.new(b"secret", b"body", hashlib.sha256).hexdigest()
    assert is_signed(b"body", f"sha256={digest}", "secret")
    assert not is_signed(b"body!", f"sha256={digest}", "secret")
    assert not is_signed(b"body", digest, "secret")
    assert not is_signed(b"body", "", "secret")
    assert not is_signed(b"body", "sha256=ş", "secret")


def test_reel():
    [message] = parse_messages(load("ig_reel"))
    assert message.kind is MessageKind.REEL
    assert message.caption == "Fiat Egea 1.4 Fire 🖤\n\n#fiat #egea"
    assert message.url == "https://www.instagram.com/reel/AAAAAAAAAAA/"
    assert (message.mid, message.account_id) == ("fake-mid-1", "17840000000000001")
    assert message.sender_id == "1000000000000001"


@pytest.mark.parametrize("name", ["image", "video"])
def test_uploads(name):
    [message] = parse_messages(load(name))
    assert message.kind is MessageKind(name)
    assert message.url.startswith("https://lookaside.fbsbx.com/")
    assert message.caption == ""


def test_text():
    [message] = parse_messages(load("text"))
    assert (message.kind, message.text) == (MessageKind.TEXT, "merhaba")


def test_tapped_button_is_a_text():
    [message] = parse_messages(load("quick_reply"))
    assert (message.kind, message.text) == (MessageKind.TEXT, "2")


def test_text_is_trimmed():
    payload = load("text")
    payload["entry"][0]["messaging"][0]["message"]["text"] = "  " + "x" * 5000
    [message] = parse_messages(payload)
    assert message.text == "x" * 1000


def test_text_of_a_reel_is_ignored():
    [message] = parse_messages(with_message(text="2"))
    assert (message.kind, message.text) == (MessageKind.REEL, "")


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"attachments": [{"type": "share"}], "text": "2"}, "share"),
        ({"attachments": [{"type": "x/../y"}]}, "unknown"),
        ({"attachments": [{"type": 5}]}, "unknown"),
        ({"attachments": None, "is_unsupported": True, "text": "2"}, "unsupported"),
        ({"attachments": None, "text": " \n"}, "none"),
    ],
)
def test_other_messages(changes, expected):
    [message] = parse_messages(with_message(**changes))
    assert (message.kind, message.attachment_type) == (MessageKind.OTHER, expected)
    assert message.text == ""


@pytest.mark.parametrize("flag", ["is_echo", "is_deleted"])
def test_flagged_messages_are_left_out(flag):
    assert parse_messages(with_message(**{flag: True})) == []


def test_own_messages_are_left_out():
    payload = load("ig_reel")
    event = payload["entry"][0]["messaging"][0]
    event["sender"] = event["recipient"]
    assert parse_messages(payload) == []


@pytest.mark.parametrize("sender", ["abc", "1/../2", "", None, 5, "١٢"])
def test_sender_must_be_numeric(sender):
    payload = load("ig_reel")
    payload["entry"][0]["messaging"][0]["sender"] = {"id": sender}
    assert parse_messages(payload) == []


def test_unknown_attachment_is_skipped_for_a_known_one():
    reel = {"type": "ig_reel", "payload": {"title": "T", "url": "u"}}
    [message] = parse_messages(with_message(attachments=[{"type": "share"}, reel]))
    assert (message.kind, message.caption) == (MessageKind.REEL, "T")


@pytest.mark.parametrize(
    "attachments",
    [None, "x", [1], [{}], [{"type": ["ig_reel"]}], [{"type": {}}], [{"type": "other"}]],
)
def test_odd_attachments_are_other(attachments):
    [message] = parse_messages(with_message(attachments=attachments))
    assert message.kind is MessageKind.OTHER


@pytest.mark.parametrize("payload", [None, "x", {"title": 5, "url": None}])
def test_odd_attachment_payload(payload):
    [message] = parse_messages(
        with_message(attachments=[{"type": "ig_reel", "payload": payload}])
    )
    assert (message.kind, message.caption, message.url) == (MessageKind.REEL, "", "")


@pytest.mark.parametrize(
    "payload",
    [
        None, [], "x", {}, {"entry": "x"}, {"entry": [1, {"messaging": [None]}]},
        {"entry": [{"messaging": [{"read": {}}, {"message": "x"}, {"message": {}}]}]},
        {"entry": [{"changes": [{"field": "messages"}]}]},
    ],
)  # fmt: skip
def test_survives_odd_payloads(payload):
    assert parse_messages(payload) == []


def test_lone_surrogates_are_dropped():
    raw = '{"type": "ig_reel", "payload": {"title": "Egea \\ud800!", "url": "u\\udfff"}}'
    [message] = parse_messages(with_message(attachments=[json.loads(raw)]))
    assert (message.caption, message.url) == ("Egea !", "u")


def test_shape_of_an_unsupported_attachment_has_no_values():
    post = {
        "type": "share",
        "payload": {
            "title": "Gizli açıklama 0532",
            "url": "https://lookaside.fbsbx.com/ig_messaging_cdn/?asset_id=123&signature=SECRET",
            "link": "https://example.com/secret/path",
            "ig_post_media_id": 17900000000000001,
            "is_carousel": True,
            "media": [{"url": "https://scontent.cdninstagram.com/v/x.jpg?sig=S"}],
            "nothing": None,
        },
    }
    [message] = parse_messages(with_message(attachments=[post, {"type": "share"}]))
    assert message.attachment_shape == (
        "2: share{title:str(19),url:lookaside.fbsbx.com,link:url,"
        "ig_post_media_id:num,is_carousel:bool,"
        "media:list(1)[{url:scontent.cdninstagram.com}],nothing:null}, share"
    )
    for secret in ("Gizli", "0532", "SECRET", "123", "example", "secret", "sig=", "1790"):
        assert secret not in message.attachment_shape


def test_shape_hides_odd_keys_and_is_bounded():
    payload = {f"k{i}": "x" for i in range(30)} | {"bad key!": "y"}
    attachments = [{"type": "share", "payload": payload}] * 50
    [message] = parse_messages(with_message(attachments=attachments))
    assert message.attachment_shape.startswith("50: share{k0:str(1),")
    assert len(message.attachment_shape) <= 600
    assert "bad key" not in message.attachment_shape


def test_known_messages_have_no_shape():
    [message] = parse_messages(load("ig_reel"))
    assert message.attachment_shape == ""


def test_shared_post():
    [message] = parse_messages(load("ig_post"))
    assert message.kind is MessageKind.POST
    assert message.caption == "Renault Clio 5 Touch 🚗\n\n#renault #clio"
    assert message.url.startswith("https://lookaside.fbsbx.com/ig_messaging_cdn/")
    assert (message.text, message.attachment_type, message.attachment_shape) == ("", "", "")


def test_post_without_payload():
    [message] = parse_messages(with_message(attachments=[{"type": "ig_post"}]))
    assert (message.kind, message.caption, message.url) == (MessageKind.POST, "", "")
