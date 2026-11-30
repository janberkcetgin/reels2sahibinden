"""Interface every vision LLM provider implements."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from app.schemas import CarGuess


class LLMError(Exception):
    """The provider could not produce a usable CarGuess."""


class LLMTimeout(LLMError):
    """The provider took too long."""


@dataclass(frozen=True)
class Usage:
    """What one billed request consumed, as reported by the provider."""

    model: str
    input_tokens: int = 0
    output_tokens: int = 0  # includes reasoning_tokens
    reasoning_tokens: int = 0
    cost: float | None = None  # USD; None if the provider does not report it
    provider: str | None = None  # upstream that answered, if a router reports it


UsageCallback = Callable[[Usage], None]


class VisionLLM(Protocol):
    def identify_car(self, frames: list[bytes], caption: str) -> CarGuess:
        """Identify the car from JPEG frames and the caption (may be empty).

        Raises LLMError if the provider fails.
        """
        ...
