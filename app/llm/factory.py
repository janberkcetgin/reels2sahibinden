"""Build the VisionLLM chosen in the settings."""

import math

from app.config import ConfigError, Settings
from app.llm.base import UsageCallback, VisionLLM
from app.llm.openai_compat import OpenAICompatLLM


def create_llm(
    settings: Settings,
    on_usage: UsageCallback | None = None,
    *,
    max_seconds: float = math.inf,
) -> VisionLLM:
    """Return the configured provider. Raises ConfigError if it cannot be used.

    `max_seconds` limits one identify_car call, with its retries.
    """
    if settings.llm_provider == "openai_compat":
        if settings.openai_compat_api_key is None:
            raise ConfigError("OPENAI_COMPAT_API_KEY is not set in .env")
        if not settings.openai_compat_api_key.get_secret_value().isascii():
            raise ConfigError("OPENAI_COMPAT_API_KEY contains invalid characters")
        return OpenAICompatLLM(
            base_url=settings.openai_compat_base_url,
            api_key=settings.openai_compat_api_key,
            model=settings.llm_model,
            reasoning_effort=settings.llm_reasoning_effort,
            on_usage=on_usage,
            max_seconds=max_seconds,
        )
    if settings.llm_provider == "anthropic":
        raise ConfigError("LLM_PROVIDER=anthropic is not implemented yet; use openai_compat")
    raise ConfigError(f"Unknown LLM_PROVIDER: {settings.llm_provider!r}")
