"""Any OpenAI-compatible chat completions endpoint (OpenRouter by default)."""

import base64
import json
import math
import time
from collections.abc import Callable
from types import TracebackType
from typing import Any, Self
from urllib.parse import urlsplit

import httpx
from pydantic import SecretStr

from app.llm.base import LLMError, LLMTimeout, Usage, UsageCallback
from app.llm.parsing import car_guess_schema, parse_car_guess
from app.llm.prompt import SYSTEM_PROMPT, user_text
from app.schemas import CarGuess

TIMEOUT = httpx.Timeout(90.0, connect=10.0)
MAX_TOKENS = 8000  # reasoning tokens count too
MAX_RETRIES = 2
RETRY_STATUSES = {429, 502, 503}
MAX_RETRY_WAIT_S = 10.0
MAX_ERROR_CHARS = 300
TIMEOUT_TEXT = "The LLM provider timed out"


class OpenAICompatLLM:
    """VisionLLM over POST {base_url}/chat/completions."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: SecretStr,
        model: str,
        reasoning_effort: str | None = "low",
        on_usage: UsageCallback | None = None,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        max_seconds: float = math.inf,  # in total, with retries
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        key = api_key.get_secret_value()
        if not key or not key.isascii():  # cannot be sent as an HTTP header
            raise ValueError("api_key must be non-empty ASCII text")
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._api_key = api_key
        self._model = model
        self._reasoning_effort = reasoning_effort
        self._on_usage = on_usage
        self._owns_client = client is None
        self._client = client or httpx.Client(timeout=TIMEOUT)
        self._sleep = sleep
        self._max_seconds = max_seconds
        self._clock = clock

    def close(self) -> None:
        """Close the HTTP client if this instance created it."""
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def identify_car(self, frames: list[bytes], caption: str) -> CarGuess:
        if not frames and not caption.strip():
            raise ValueError("frames and caption are both empty")
        body = self._post(self._payload(frames, caption))
        # Reported before the answer is checked: an unusable answer is billed too.
        if self._on_usage:
            self._on_usage(_usage(body, self._model))
        return parse_car_guess(self._answer_text(body))

    def _payload(self, frames: list[bytes], caption: str) -> dict[str, Any]:
        content: list[dict[str, Any]] = [
            {"type": "image_url", "image_url": {"url": _data_url(frame)}} for frame in frames
        ]
        content.append({"type": "text", "text": user_text(caption, len(frames))})
        payload: dict[str, Any] = {
            "model": self._model,
            "max_tokens": MAX_TOKENS,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": content},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "car_guess",
                    "strict": True,
                    "schema": car_guess_schema(),
                },
            },
        }
        if _is_openrouter(self._url):
            # Only use upstream providers that honour the JSON schema.
            payload["provider"] = {"require_parameters": True}
            if self._reasoning_effort:
                payload["reasoning"] = {"effort": self._reasoning_effort, "exclude": True}
        elif self._reasoning_effort:
            payload["reasoning_effort"] = self._reasoning_effort
        return payload

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self._api_key.get_secret_value()}"}
        deadline = self._clock() + self._max_seconds
        for attempt in range(MAX_RETRIES + 1):
            remaining = deadline - self._clock()
            if remaining <= 0:
                raise LLMTimeout(TIMEOUT_TEXT)
            last = attempt == MAX_RETRIES
            timeout = httpx.Timeout(
                min(remaining, TIMEOUT.read),
                connect=min(remaining, TIMEOUT.connect),
            )
            try:
                with self._client.stream(
                    "POST", self._url, json=payload, headers=headers, timeout=timeout
                ) as response:
                    wait = _retry_wait(response, attempt)
                    retry = response.status_code in RETRY_STATUSES and not last
                    # A wait that does not fit makes this the last attempt.
                    if not retry or wait >= deadline - self._clock():
                        content = self._read_body(response, deadline)
                        return self._read(response.status_code, content)
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                wait = _backoff(attempt)
                if last or wait >= deadline - self._clock():
                    raise LLMError("Could not connect to the LLM provider") from exc
            except httpx.TimeoutException as exc:
                # Not retried: the first request may still be billed.
                raise LLMTimeout(TIMEOUT_TEXT) from exc
            except (httpx.HTTPError, httpx.InvalidURL) as exc:
                raise LLMError(f"LLM request failed: {type(exc).__name__}") from exc
            self._sleep(wait)
        raise AssertionError("unreachable")

    def _read_body(self, response: httpx.Response, deadline: float) -> bytes:
        """Read the whole (decoded) body, giving up once the deadline has passed."""
        chunks: list[bytes] = []
        for chunk in response.iter_bytes():
            chunks.append(chunk)
            if self._clock() >= deadline:
                raise LLMTimeout(TIMEOUT_TEXT)
        return b"".join(chunks)

    def _read(self, status_code: int, content: bytes) -> dict[str, Any]:
        try:
            body = json.loads(content)
        except ValueError:
            body = None
        if status_code != 200:
            raise LLMError(self._error_message(status_code, body))
        if not isinstance(body, dict):
            raise LLMError("The LLM provider returned an unreadable response")
        if body.get("error"):  # OpenRouter can report an error with status 200
            raise LLMError(self._error_message(status_code, body))
        return body

    def _error_message(self, status: int, body: Any) -> str:
        detail = self._error_detail(body.get("error") if isinstance(body, dict) else None)
        hint = {401: " (check the API key)", 402: " (out of credit)"}.get(status, "")
        return f"LLM provider error {status}{hint}: {detail}"

    def _answer_text(self, body: dict[str, Any]) -> str:
        """Return the assistant's text, or raise LLMError if it is unusable."""
        choices = body.get("choices")
        choice = choices[0] if isinstance(choices, list) and choices else None
        if not isinstance(choice, dict):
            raise LLMError("The LLM provider returned no answer")
        finish_reason = choice.get("finish_reason")
        if choice.get("error") or finish_reason == "error":
            detail = self._error_detail(choice.get("error"))
            raise LLMError(f"The LLM provider failed while answering: {detail}")
        if finish_reason == "length":
            raise LLMError("The model's answer was cut off (token limit)")
        if finish_reason == "content_filter":
            raise LLMError("The model refused to answer (content filter)")
        message = choice.get("message")
        text = message.get("content") if isinstance(message, dict) else None
        if not isinstance(text, str) or not text.strip():
            raise LLMError("The model returned an empty answer")
        return text

    def _error_detail(self, error: Any) -> str:
        message = error.get("message") if isinstance(error, dict) else error
        # A provider could echo the key back; never let it reach a log.
        detail = str(message or "").replace(self._api_key.get_secret_value(), "***")
        return detail[:MAX_ERROR_CHARS] or "no details"


def _usage(body: dict[str, Any], requested_model: str) -> Usage:
    raw = _dict(body.get("usage"))
    provider = body.get("provider")
    details = _dict(raw.get("completion_tokens_details"))
    return Usage(
        model=str(body.get("model") or requested_model),
        input_tokens=int(_number(raw.get("prompt_tokens")) or 0),
        output_tokens=int(_number(raw.get("completion_tokens")) or 0),
        reasoning_tokens=int(_number(details.get("reasoning_tokens")) or 0),
        cost=_number(raw.get("cost")),
        provider=provider if isinstance(provider, str) else None,
    )


def _number(value: Any) -> float | None:
    """Return a finite number, or None for anything else."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _data_url(jpeg: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")


def _is_openrouter(url: str) -> bool:
    host = urlsplit(url).hostname or ""
    return host == "openrouter.ai" or host.endswith(".openrouter.ai")


def _backoff(attempt: int) -> float:
    return 1.0 * 2**attempt


def _retry_wait(response: httpx.Response, attempt: int) -> float:
    try:
        wait = float(response.headers["Retry-After"])
    except (KeyError, ValueError):  # missing, or an HTTP date
        wait = math.nan
    if math.isnan(wait):
        wait = _backoff(attempt)
    return min(max(wait, 0.0), MAX_RETRY_WAIT_S)
