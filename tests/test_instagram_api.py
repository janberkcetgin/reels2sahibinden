import json

import httpx
import pytest
from pydantic import SecretStr

from app.instagram import api

TOKEN = "EAAtoken-very-secret"


def client_for(handler):
    return httpx.Client(
        transport=httpx.MockTransport(handler), headers={"Authorization": f"Bearer {TOKEN}"}
    )


def answering(status, body, seen=None):
    def handle(request):
        if seen is not None:
            seen.append(request)
        return httpx.Response(status, json=body)

    return client_for(handle)


def test_send_text():
    seen = []
    api.send_text(answering(200, {"message_id": "m"}, seen), "77", "55", "Şahin")
    [request] = seen
    assert str(request.url) == f"{api.API}/77/messages"
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert json.loads(request.content) == {
        "recipient": {"id": "55"},
        "message": {"text": "Şahin"},
    }


def test_buttons():
    seen = []
    api.send_text(answering(200, {}, seen), "77", "55", "x", ["1", "2"])
    assert json.loads(seen[0].content)["message"] == {
        "text": "x",
        "quick_replies": [
            {"content_type": "text", "title": "1", "payload": "1"},
            {"content_type": "text", "title": "2", "payload": "2"},
        ],
    }


def test_send_typing():
    seen = []
    api.send_typing(answering(200, {}, seen), "77", "55")
    assert json.loads(seen[0].content) == {
        "recipient": {"id": "55"},
        "sender_action": "typing_on",
    }


@pytest.mark.parametrize("account", ["", "me", "7/7", "7?x=1", "٧٧"])
def test_account_id_must_be_numeric(account):
    seen = []
    with pytest.raises(api.InstagramError):
        api.send_text(answering(200, {}, seen), account, "55", "x")
    assert seen == []


def test_error_is_described_and_the_token_is_masked():
    error = {"code": 10, "error_subcode": 2534022, "message": f"outside window {TOKEN}"}
    with pytest.raises(api.InstagramError) as info:
        api.send_text(answering(400, {"error": error}), "77", "55", "x")
    assert "kod 10/2534022" in str(info.value) and "izin yok" in str(info.value)
    assert TOKEN not in str(info.value)


def test_ids_are_masked():
    error = {"code": 100, "message": "Object with ID '1000000000000001' does not exist"}
    with pytest.raises(api.InstagramError, match="ID '<id>'"):
        api.send_text(answering(400, {"error": error}), "77", "55", "x")


@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ConnectTimeout])
def test_retried_once_if_there_was_no_connection(error):
    calls = []

    def broken(request):
        calls.append(request)
        if len(calls) == 1:
            raise error("boom")
        return httpx.Response(200, json={})

    api.send_text(client_for(broken), "77", "55", "x")
    assert len(calls) == 2


def test_not_retried_more_than_once():
    calls = []

    def broken(request):
        calls.append(request)
        raise httpx.ConnectError(f"boom {TOKEN}")

    with pytest.raises(api.InstagramError) as info:
        api.send_text(client_for(broken), "77", "55", "x")
    assert len(calls) == 2
    assert TOKEN not in str(info.value)


@pytest.mark.parametrize("error", [httpx.ReadTimeout, httpx.WriteError])
def test_a_message_is_never_sent_twice(error):
    calls = []

    def broken(request):
        calls.append(request)
        raise error(f"boom {TOKEN}")

    with pytest.raises(api.InstagramError) as info:
        api.send_text(client_for(broken), "77", "55", "x")
    assert len(calls) == 1
    assert TOKEN not in str(info.value)


def test_non_json_answer():
    client = client_for(lambda request: httpx.Response(502, text="<html>"))
    with pytest.raises(api.InstagramError, match="502"):
        api.send_text(client, "77", "55", "x")


def test_new_client_sends_the_token_in_a_header():
    with api.new_client(SecretStr(TOKEN)) as client:
        assert client.headers["Authorization"] == f"Bearer {TOKEN}"
