import hashlib
import hmac
import json
import logging
from contextlib import closing
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app import main as main_module
from app.config import ConfigError, settings_from
from app.instagram.webhook import IncomingMessage, MessageKind
from app.llm.base import Usage
from app.main import (
    MAX_BODY,
    InstagramMessenger,
    create_app,
    create_bot,
    log_usage,
    set_up_logging,
)
from app.state import State

VERIFY, SECRET = "verify-me", "meta-secret"
FIXTURES = Path(__file__).parent / "fixtures" / "instagram"
REEL = (FIXTURES / "ig_reel.json").read_bytes()
TEXT = (FIXTURES / "text.json").read_bytes()


class FakeInbox:
    def __init__(self):
        self.messages = []
        self.closed = False

    def add(self, message):
        self.messages.append(message)
        return True

    def close(self):
        self.closed = True


@pytest.fixture
def server():
    inbox = FakeInbox()
    with TestClient(create_app(inbox, SecretStr(VERIFY), SecretStr(SECRET))) as client:
        yield client, inbox
    assert inbox.closed


def post(client, body, secret=SECRET):
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    headers = {"X-Hub-Signature-256": f"sha256={signature}"}
    return client.post("/webhook", content=body, headers=headers)


def test_health(server):
    assert server[0].get("/health").json() == {"status": "ok"}


def test_verification(server):
    params = {"hub.mode": "subscribe", "hub.verify_token": VERIFY, "hub.challenge": "123"}
    response = server[0].get("/webhook", params=params)
    assert (response.status_code, response.text) == (200, "123")
    response = server[0].get("/webhook", params=params | {"hub.verify_token": "no"})
    assert response.status_code == 403
    assert server[0].get("/webhook").status_code == 403


def test_signed_message_is_queued(server):
    client, inbox = server
    assert post(client, REEL).status_code == 200
    assert [message.kind for message in inbox.messages] == [MessageKind.REEL]


def test_other_messages_are_queued_too(server):
    client, inbox = server
    assert post(client, REEL.replace(b"ig_reel", b"share")).status_code == 200
    assert post(client, TEXT).status_code == 200
    assert [message.kind for message in inbox.messages] == [MessageKind.OTHER, MessageKind.TEXT]


def test_bad_signature(server):
    client, inbox = server
    assert post(client, REEL, secret="other").status_code == 403
    assert client.post("/webhook", content=REEL).status_code == 403
    assert inbox.messages == []


def test_signed_garbage(server):
    client, inbox = server
    assert post(client, b"not json").status_code == 400
    assert post(client, b"\xff\xfe\x00").status_code == 400
    assert post(client, b"[" * 100_000).status_code == 400
    assert post(client, json.dumps({"entry": [None]}).encode()).status_code == 200
    assert inbox.messages == []


def test_too_large_body(server):
    assert post(server[0], b"x" * (MAX_BODY + 1)).status_code == 413


def test_no_api_docs(server):
    for path in ("/docs", "/redoc", "/openapi.json", "/"):
        assert server[0].get(path).status_code == 404


def settings(**extra):
    return settings_from({"OPENAI_COMPAT_API_KEY": "k", **extra})


@pytest.fixture
def state(tmp_path):
    with closing(State(tmp_path / "state.sqlite")) as opened:
        yield opened


def test_create_bot(state):
    with httpx.Client() as client:
        assert create_bot(settings(), client, client, state)


def test_messenger_sends_buttons():
    sent = []

    def answer(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={})

    message = IncomingMessage(mid="m", account_id="9", sender_id="5", kind=MessageKind.REEL)
    with httpx.Client(transport=httpx.MockTransport(answer)) as client:
        InstagramMessenger(client).send_text(message, "metin", ["1", "2"])
    titles = [reply["title"] for reply in sent[0]["message"]["quick_replies"]]
    assert titles == ["1", "2"]


def test_unusable_state_file(monkeypatch, capsys, tmp_path):
    names = ("IG_VERIFY_TOKEN", "META_APP_SECRET", "IG_ACCESS_TOKEN")
    env = dict.fromkeys(names, "x") | {"STATE_FILE": str(tmp_path)}
    monkeypatch.setattr(main_module, "load_settings", lambda: settings_from(env))
    assert main_module.main() == 2
    assert "Hata" in capsys.readouterr().err


def test_listed_senders_need_ytdlp(state, monkeypatch):
    monkeypatch.setattr(main_module.reel_download, "is_available", lambda: False)
    with httpx.Client() as client:
        assert create_bot(settings(), client, client, state)
        with pytest.raises(ConfigError, match="yt-dlp"):
            create_bot(settings(REEL_DOWNLOAD_SENDERS="1"), client, client, state)
        with pytest.raises(ConfigError, match="yt-dlp"):
            create_bot(settings(REEL_DOWNLOAD_SENDERS="*"), client, client, state)


def test_open_reel_download_is_logged_without_ids(state, monkeypatch, caplog):
    monkeypatch.setattr(main_module.reel_download, "is_available", lambda: True)
    with httpx.Client() as client:
        create_bot(settings(REEL_DOWNLOAD_SENDERS="*"), client, client, state)
    assert "open to every sender" in caplog.text


def test_missing_settings(monkeypatch, capsys):
    monkeypatch.setattr(main_module, "load_settings", lambda: settings_from({}))
    assert main_module.main() == 2
    assert "IG_VERIFY_TOKEN" in capsys.readouterr().err


def test_bad_sender_list(monkeypatch, capsys):
    monkeypatch.setattr(
        main_module, "load_settings", lambda: settings_from({"REEL_DOWNLOAD_SENDERS": "@me"})
    )
    assert main_module.main() == 2
    assert "REEL_DOWNLOAD_SENDERS" in capsys.readouterr().err


def test_addresses_are_not_logged():
    set_up_logging()
    assert logging.getLogger("httpx").level == logging.WARNING
    assert logging.getLogger("httpcore").level == logging.WARNING


def test_log_usage(caplog):
    caplog.set_level("INFO")
    log_usage(Usage(model="m", cost=0.0008))
    log_usage(Usage(model="m"))
    assert "$0.0008" in caplog.text and "cost unknown" in caplog.text
