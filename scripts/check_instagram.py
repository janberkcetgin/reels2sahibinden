"""Check the Instagram access token and webhook subscription of the bot account.

    python scripts/check_instagram.py              # read-only
    python scripts/check_instagram.py --subscribe  # also turn on the DM webhook fields

For apps set up with "API setup with Unified login". The token travels in a header
and is never printed.
"""

import argparse
import sys
from collections.abc import Callable

import httpx

from app.config import load_settings
from app.instagram.api import InstagramError, Json, call, find_account, new_client

WEBHOOK_FIELDS = "messages,messaging_postbacks"


def check_messages(client: httpx.Client, account_id: str) -> str:
    path = f"{account_id}/conversations"
    found = call(client, "GET", path, platform="instagram").get("data")
    return f"mesaj izni çalışıyor, {len(found or [])} konuşma görünüyor"


def check_subscription(client: httpx.Client, account_id: str) -> str:
    apps = call(client, "GET", f"{account_id}/subscribed_apps").get("data") or []
    fields = {field for app in apps for field in app.get("subscribed_fields") or []}
    if "messages" not in fields:
        raise InstagramError("hesap 'messages' alanına abone değil; --subscribe ile aç")
    return "abone: " + ", ".join(sorted(fields))


def subscribe(client: httpx.Client, account_id: str) -> str:
    call(client, "POST", f"{account_id}/subscribed_apps", subscribed_fields=WEBHOOK_FIELDS)
    return f"abonelik istendi ({WEBHOOK_FIELDS})"


def run(client: httpx.Client, token: str, do_subscribe: bool) -> int:
    def report(name: str, step: Callable[[], str]) -> bool:
        try:
            print(f"OK    {name}: {step()}")
            return True
        except InstagramError as exc:
            # Meta may echo the token back inside its error message.
            print(f"HATA  {name}: {str(exc).replace(token, '***')}")
            return False

    account: Json = {}

    def check_account() -> str:
        account.update(find_account(client))
        return f"@{account.get('username')}"

    if not report("Hesap", check_account):
        return 1
    account_id = str(account.get("id"))
    steps = [("Mesajlar", check_messages)]
    if do_subscribe:
        steps.append(("Abone ol", subscribe))
    steps.append(("Webhook", check_subscription))
    results = [report(name, lambda step=step: step(client, account_id)) for name, step in steps]
    return 0 if all(results) else 1


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(
        description="Instagram token'ını ve webhook aboneliğini dener."
    )
    parser.add_argument("--subscribe", action="store_true", help="DM webhook alanlarına abone ol")
    args = parser.parse_args(argv)
    secret = load_settings().ig_access_token
    if secret is None:
        print("Hata: IG_ACCESS_TOKEN .env'de boş", file=sys.stderr)
        return 2
    token = secret.get_secret_value()
    with new_client(secret) as client:
        return run(client, token, args.subscribe)


if __name__ == "__main__":
    sys.exit(main())
