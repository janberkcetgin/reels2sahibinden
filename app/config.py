"""Settings, read from the environment and the .env file."""

import os
import re
from collections.abc import Mapping
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, SecretStr

SENDER_ID = re.compile(r"[0-9]{1,30}", re.ASCII)
EVERYONE = "*"  # REEL_DOWNLOAD_SENDERS value: fetch reels for every sender (demo)
ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env"


class ConfigError(Exception):
    """A required setting is missing or invalid."""


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

    llm_provider: str = "openai_compat"
    llm_model: str = "anthropic/claude-haiku-5.5"
    llm_reasoning_effort: str | None = "low"  # None: let the model decide
    openai_compat_base_url: str = "https://openrouter.ai/api/v1"
    openai_compat_api_key: SecretStr | None = None
    marketplace: str = "sahibinden"
    ig_access_token: SecretStr | None = None
    ig_verify_token: SecretStr | None = None
    meta_app_secret: SecretStr | None = None
    # Demo only: senders whose reels may be fetched from their link. Empty: nobody.
    reel_download_senders: frozenset[str] = frozenset()
    # Demo only: REEL_DOWNLOAD_SENDERS=* fetches every sender's reels.
    reel_download_everyone: bool = False
    state_file: Path = ROOT / "state.sqlite"
    # Webhook server address. In the container HOST=0.0.0.0, PORT=8000.
    host: str = "127.0.0.1"
    port: int = 8000


def load_settings(env_file: Path = ENV_FILE) -> Settings:
    """Load .env into os.environ (existing variables win) and read the settings."""
    load_dotenv(env_file, override=False)
    return settings_from(os.environ)


def settings_from(env: Mapping[str, str]) -> Settings:
    """Build Settings from variables; blank or missing ones keep their default."""
    values = {
        name: value
        for name in Settings.model_fields
        if (value := env.get(name.upper(), "").strip())
    }
    # Unset means "low", but an explicitly blank value means "do not send it".
    if not env.get("LLM_REASONING_EFFORT", "low").strip():
        values["llm_reasoning_effort"] = None
    senders = env.get("REEL_DOWNLOAD_SENDERS", "").strip()
    values["reel_download_everyone"] = senders == EVERYONE
    values["reel_download_senders"] = frozenset() if senders == EVERYONE else _sender_ids(senders)
    if "port" in values:
        values["port"] = _port(values["port"])
    if "state_file" in values:  # relative to the project, not to where it is run
        values["state_file"] = ROOT / values["state_file"]
    return Settings(**values)


def _sender_ids(text: str) -> frozenset[str]:
    ids = frozenset(part for raw in text.split(",") if (part := raw.strip()))
    if not all(SENDER_ID.fullmatch(sender) for sender in ids):
        raise ConfigError(
            'REEL_DOWNLOAD_SENDERS must be comma separated numeric ids, or "*" alone'
        )
    return ids


def _port(text: str) -> int:
    if not (text.isascii() and text.isdigit() and 1 <= int(text) <= 65535):
        raise ConfigError("PORT must be a number between 1 and 65535")
    return int(text)
