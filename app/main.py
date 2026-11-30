"""Webhook server: python -m app.main (with a cloudflared tunnel to it)."""

import asyncio
import json
import logging
import sys
from collections.abc import AsyncIterator, Sequence
from contextlib import ExitStack, asynccontextmanager, closing
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI, Request, Response
from fastapi.responses import PlainTextResponse
from pydantic import SecretStr

from app import reel_download
from app.bot import LLM_MAX_S, Bot
from app.config import ConfigError, Settings, load_settings
from app.inbox import Inbox
from app.instagram import api, attachments
from app.instagram.webhook import (
    IncomingMessage,
    challenge_for,
    is_signed,
    parse_messages,
)
from app.llm.base import Usage, VisionLLM
from app.llm.factory import create_llm
from app.marketplaces.catalog import CatalogError
from app.marketplaces.factory import create_marketplace
from app.state import State, StateError

MAX_BODY = 1_000_000

log = logging.getLogger(__name__)


class BodyTooLarge(Exception):
    pass


class InstagramMessenger:
    """Messenger over the Graph API."""

    def __init__(self, client: httpx.Client) -> None:
        self._client = client

    def send_text(
        self, message: IncomingMessage, text: str, quick_replies: Sequence[str] = ()
    ) -> None:
        api.send_text(
            self._client, message.account_id, message.sender_id, text, quick_replies
        )

    def send_typing(self, message: IncomingMessage) -> None:
        api.send_typing(self._client, message.account_id, message.sender_id)


def create_app(inbox: Inbox, verify_token: SecretStr, app_secret: SecretStr) -> FastAPI:
    """The HTTP side only; everything else happens behind `inbox`."""

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await asyncio.to_thread(inbox.close)  # waits for running answers

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/webhook")
    def verify(request: Request) -> Response:
        challenge = challenge_for(request.query_params, verify_token.get_secret_value())
        log.info("webhook verification: %s", "ok" if challenge else "refused")
        if challenge is None:
            return Response(status_code=403)
        return PlainTextResponse(challenge)

    @app.post("/webhook")
    async def receive(request: Request) -> Response:
        try:
            body = await _read_body(request)
        except BodyTooLarge:
            return Response(status_code=413)
        signature = request.headers.get("X-Hub-Signature-256", "")
        if not is_signed(body, signature, app_secret.get_secret_value()):
            log.warning("webhook with a bad signature refused")
            return Response(status_code=403)
        try:
            payload = json.loads(body)
        except (ValueError, RecursionError):
            return Response(status_code=400)
        for message in parse_messages(payload):
            inbox.add(message)
        return PlainTextResponse("EVENT_RECEIVED")

    return app


async def _read_body(request: Request) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY:
            raise BodyTooLarge
    return bytes(body)


def create_bot(
    settings: Settings,
    graph: httpx.Client,
    files: httpx.Client,
    state: State,
    *,
    llm: VisionLLM | None = None,
) -> Bot:
    """The bot with its real services. Raises ConfigError or CatalogError."""
    fetches_reels = settings.reel_download_everyone or bool(settings.reel_download_senders)
    if fetches_reels and not reel_download.is_available():
        raise ConfigError('REEL_DOWNLOAD_SENDERS needs yt-dlp: uv pip install -e ".[demo]"')
    if settings.reel_download_everyone:
        log.warning("reel download: open to every sender (demo)")

    def download_attachment(url: str, target: Path) -> None:
        attachments.download_attachment(url, target, files)

    return Bot(
        llm=llm or create_llm(settings, on_usage=log_usage, max_seconds=LLM_MAX_S),
        marketplace=create_marketplace(settings),
        messenger=InstagramMessenger(graph),
        state=state,
        download_reel=reel_download.download_reel,
        download_attachment=download_attachment,
        reel_senders=settings.reel_download_senders,
        reel_everyone=settings.reel_download_everyone,
    )


def log_usage(usage: Usage) -> None:
    cost = "cost unknown" if usage.cost is None else f"${usage.cost:.4f}"
    log.info("LLM: %s, %s", usage.model, cost)


def required(value: SecretStr | None, name: str) -> SecretStr:
    if value is None:
        raise ConfigError(f"{name} is not set in .env")
    return value


def set_up_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    # These log full addresses, which carry tokens and signatures.
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    set_up_logging()
    try:
        settings = load_settings()
        verify_token = required(settings.ig_verify_token, "IG_VERIFY_TOKEN")
        app_secret = required(settings.meta_app_secret, "META_APP_SECRET")
        access_token = required(settings.ig_access_token, "IG_ACCESS_TOKEN")
        with ExitStack() as stack:
            state = stack.enter_context(closing(State(settings.state_file)))
            graph = stack.enter_context(api.new_client(access_token))
            files = stack.enter_context(attachments.new_client())
            llm = create_llm(settings, on_usage=log_usage, max_seconds=LLM_MAX_S)
            if callable(close_llm := getattr(llm, "close", None)):
                stack.callback(close_llm)
            bot = create_bot(settings, graph, files, state, llm=llm)
            inbox = Inbox(bot.handle, first_time=state.first_time, on_refused=bot.refuse)
            app = create_app(inbox, verify_token, app_secret)
            log.info("listening on http://%s:%d/webhook", settings.host, settings.port)
            # No access log: the verification address contains the verify token.
            uvicorn.run(
                app,
                host=settings.host,
                port=settings.port,
                access_log=False,
                log_level="warning",
            )
    except (ConfigError, CatalogError, StateError) as exc:
        print(f"Hata: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
