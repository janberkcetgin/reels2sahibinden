import httpx
import pytest

from app.config import settings_from
from scripts import check_instagram as ci

TOKEN = "EAAtoken-very-secret"
ACCOUNTS = {"data": [{"id": "77", "username": "bot"}]}
SUBSCRIBED = {"data": [{"subscribed_fields": ["messages", "messaging_postbacks"]}]}
ME = ("GET", "me/assigned_instagram_accounts")
CONVERSATIONS = ("GET", "77/conversations")
SUBSCRIPTIONS = ("GET", "77/subscribed_apps")


def make_client(answers, seen=None):
    def handle(request):
        if seen is not None:
            seen.append(request)
        path = request.url.path.removeprefix("/v27.0/")
        status, body = answers.get((request.method, path), (404, {}))
        return httpx.Response(status, json=body)

    return httpx.Client(
        transport=httpx.MockTransport(handle), headers={"Authorization": f"Bearer {TOKEN}"}
    )


def good():
    return {
        ME: (200, ACCOUNTS),
        CONVERSATIONS: (200, {"data": [{"id": "c"}]}),
        SUBSCRIPTIONS: (200, SUBSCRIBED),
        ("POST", "77/subscribed_apps"): (200, {"success": True}),
    }


def error(code, message="nope"):
    return {"error": {"code": code, "message": message}}


def test_all_checks_pass_and_nothing_is_written(capsys):
    seen = []
    assert ci.run(make_client(good(), seen), TOKEN, do_subscribe=False) == 0
    out = capsys.readouterr().out
    assert "@bot" in out and "HATA" not in out
    assert {request.method for request in seen} == {"GET"}
    assert {request.url.host for request in seen} == {"graph.facebook.com"}
    assert all(TOKEN not in str(request.url) for request in seen)


def test_subscribe_posts_the_fields():
    seen = []
    assert ci.run(make_client(good(), seen), TOKEN, do_subscribe=True) == 0
    [post] = [request for request in seen if request.method == "POST"]
    assert post.url.params["subscribed_fields"] == ci.WEBHOOK_FIELDS
    assert TOKEN not in str(post.url)


def test_bad_token_stops_early_is_explained_and_masked(capsys):
    seen = []
    answers = good() | {ME: (400, error(190, f"bad {TOKEN}"))}
    assert ci.run(make_client(answers, seen), TOKEN, do_subscribe=True) == 1
    out = capsys.readouterr().out
    assert "kod 190" in out and "token geçersiz" in out
    assert TOKEN not in out
    assert len(seen) == 1


def test_one_failure_does_not_hide_the_other_checks(capsys):
    answers = good() | {CONVERSATIONS: (403, error(10))}
    assert ci.run(make_client(answers), TOKEN, do_subscribe=False) == 1
    out = capsys.readouterr().out
    assert "HATA  Mesajlar" in out and "OK    Webhook" in out


def test_error_with_status_200_is_an_error():
    client = make_client(good() | {ME: (200, error(3))})
    with pytest.raises(ci.InstagramError):
        ci.find_account(client)


@pytest.mark.parametrize(
    "accounts", [[], [{"id": "1", "username": "bot"}, {"id": "2", "username": "personal"}]]
)
def test_exactly_one_account_is_expected(accounts):
    client = make_client(good() | {ME: (200, {"data": accounts})})
    with pytest.raises(ci.InstagramError, match="tek bot hesabı"):
        ci.find_account(client)


@pytest.mark.parametrize("data", [[], [{"subscribed_fields": ["comments"]}], [{}]])
def test_missing_subscription(data):
    client = make_client(good() | {SUBSCRIPTIONS: (200, {"data": data})})
    with pytest.raises(ci.InstagramError, match="--subscribe"):
        ci.check_subscription(client, "77")


def test_connection_error_and_non_json_answer():
    def broken(request):
        raise httpx.ConnectError("boom")

    for handler in (broken, lambda request: httpx.Response(502, text="<html>")):
        client = httpx.Client(transport=httpx.MockTransport(handler))
        with pytest.raises(ci.InstagramError):
            ci.find_account(client)


def test_missing_token(monkeypatch, capsys):
    monkeypatch.setattr(ci, "load_settings", lambda: settings_from({}))
    assert ci.main([]) == 2
    assert "IG_ACCESS_TOKEN" in capsys.readouterr().err
