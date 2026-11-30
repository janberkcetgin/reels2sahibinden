import base64
import gzip
import json

import httpx
import pytest
from pydantic import SecretStr

from app.llm.base import LLMError, LLMTimeout, Usage
from app.llm.openai_compat import MAX_RETRIES, MAX_RETRY_WAIT_S, OpenAICompatLLM
from app.llm.parsing import car_guess_schema

KEY = "sk-very-secret"
OPENROUTER = "https://openrouter.ai/api/v1"
LOCAL = "http://localhost:8000/v1"
ANSWER = json.dumps({"is_car": True, "make": "Fiat", "model": "Egea", "confidence": 0.9})


def completion(content=ANSWER, **choice):
    return {
        "model": "vendor/model-1",
        "choices": [{"finish_reason": "stop", "message": {"content": content}, **choice}],
        "usage": {
            "prompt_tokens": 5000,
            "completion_tokens": 400,
            "completion_tokens_details": {"reasoning_tokens": 250},
            "cost": 0.014,
        },
    }


def failure(status, message="nope", headers=None):
    body = {"error": {"code": status, "message": message}}
    return httpx.Response(status, json=body, headers=headers)


class Server:
    """Plays back responses (dict, httpx.Response or exception); the last one repeats."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []
        self.sleeps = []
        self.usages = []

    def __call__(self, request):
        self.requests.append(request)
        response = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(response, Exception):
            raise response
        return httpx.Response(200, json=response) if isinstance(response, dict) else response

    def llm(self, **options):
        defaults = {"base_url": OPENROUTER, "api_key": SecretStr(KEY), "model": "vendor/model"}
        return OpenAICompatLLM(
            **{**defaults, **options},
            on_usage=self.usages.append,
            client=httpx.Client(transport=httpx.MockTransport(self)),
            sleep=self.sleeps.append,
        )

    def identify(self, frames=(b"jpeg",), caption="Egea", **options):
        return self.llm(**options).identify_car(list(frames), caption)

    def payload(self):
        return json.loads(self.requests[-1].content)


def test_returns_the_guess():
    guess = Server(completion()).identify()
    assert (guess.make, guess.model, guess.confidence) == ("Fiat", "Egea", 0.9)


def test_request_shape():
    server = Server(completion())
    server.identify(frames=[b"one", b"two"], caption="Yeni Egea 🚗")
    request, payload = server.requests[0], server.payload()

    assert str(request.url) == OPENROUTER + "/chat/completions"
    assert request.headers["Authorization"] == f"Bearer {KEY}"
    assert not {"http-referer", "x-title"} & set(request.headers)
    assert payload["model"] == "vendor/model"
    assert "temperature" not in payload
    assert payload["response_format"]["json_schema"]["strict"] is True
    assert payload["response_format"]["json_schema"]["schema"] == car_guess_schema()

    system, user = payload["messages"]
    assert system["role"] == "system"
    *images, text = user["content"]
    prefix = "data:image/jpeg;base64,"
    assert [image["image_url"]["url"] for image in images] == [
        prefix + base64.b64encode(data).decode() for data in (b"one", b"two")
    ]
    assert "Yeni Egea 🚗" in text["text"]


def test_openrouter_options():
    server = Server(completion())
    server.identify()
    assert server.payload()["reasoning"] == {"effort": "low", "exclude": True}
    assert server.payload()["provider"] == {"require_parameters": True}
    assert "reasoning_effort" not in server.payload()


@pytest.mark.parametrize("base_url", [LOCAL + "/", "https://notopenrouter.ai/v1"])
def test_other_endpoints_get_standard_options_only(base_url):
    server = Server(completion())
    server.identify(base_url=base_url)
    assert server.payload()["reasoning_effort"] == "low"
    assert not {"reasoning", "provider"} & set(server.payload())
    assert str(server.requests[0].url) == base_url.rstrip("/") + "/chat/completions"


@pytest.mark.parametrize("base_url", [OPENROUTER, LOCAL])
def test_reasoning_can_be_left_out(base_url):
    server = Server(completion())
    server.identify(base_url=base_url, reasoning_effort=None)
    assert not {"reasoning", "reasoning_effort"} & set(server.payload())


def test_empty_caption_and_caption_only():
    server = Server(completion())
    server.identify(caption="  ")
    assert "<caption>" not in server.payload()["messages"][1]["content"][-1]["text"]
    server.identify(frames=[], caption="Fiat Egea")
    assert [c["type"] for c in server.payload()["messages"][1]["content"]] == ["text"]


def test_nothing_to_look_at():
    server = Server(completion())
    with pytest.raises(ValueError):
        server.identify(frames=[], caption=" ")
    assert server.requests == []


def test_usage_is_reported():
    server = Server(completion())
    server.identify()
    assert server.usages == [Usage("vendor/model-1", 5000, 400, 250, 0.014)]


def test_usage_is_reported_for_unusable_answers():
    server = Server(completion(content="no idea"))
    with pytest.raises(LLMError):
        server.identify()
    assert len(server.usages) == 1


def test_missing_usage():
    body = completion()
    del body["usage"], body["model"]
    server = Server(body)
    server.identify()
    assert server.usages == [Usage("vendor/model")]


@pytest.mark.parametrize("bad", ["abc", [1], {}, None, True, float("inf"), float("nan"), 10**400])
def test_odd_usage_never_loses_the_answer(bad):
    body = completion()
    body["usage"] = {
        "prompt_tokens": bad,
        "completion_tokens": bad,
        "completion_tokens_details": {"reasoning_tokens": bad},
        "cost": bad,
    }
    server = Server(httpx.Response(200, content=json.dumps(body).encode()))
    assert server.identify().model == "Egea"
    assert server.usages == [Usage("vendor/model-1")]


@pytest.mark.parametrize("usage", [None, [], "x", {"completion_tokens_details": []}])
def test_odd_usage_block(usage):
    server = Server({**completion(), "usage": usage})
    server.identify()
    assert server.usages == [Usage("vendor/model-1")]


@pytest.mark.parametrize("key", ["", "sk-ş"])
def test_unusable_key(key):
    with pytest.raises(ValueError, match="api_key"):
        Server(completion()).llm(api_key=SecretStr(key))


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (completion(finish_reason="length"), "cut off"),
        (completion(finish_reason="content_filter"), "refused"),
        (completion(finish_reason="error", error={"message": "upstream broke"}), "upstream broke"),
        (completion(content=None), "empty"),
        (completion(content="  "), "empty"),
        (completion(message=None), "empty"),
        ({"choices": []}, "no answer"),
        ({"choices": [None]}, "no answer"),
        ({"error": {"code": 502, "message": "provider down"}}, "provider down"),
        ({"error": "plain text"}, "plain text"),
    ],
)
def test_unusable_answers(body, message):
    with pytest.raises(LLMError, match=message):
        Server(body).identify()


@pytest.mark.parametrize("options", [{"text": "<html>"}, {"json": []}])
def test_unreadable_body(options):
    with pytest.raises(LLMError, match="unreadable"):
        Server(httpx.Response(200, **options)).identify()


@pytest.mark.parametrize(
    ("status", "hint"), [(400, "400"), (401, "API key"), (402, "credit"), (500, "500")]
)
def test_errors_that_are_not_retried(status, hint):
    server = Server(failure(status))
    with pytest.raises(LLMError, match=hint):
        server.identify()
    assert len(server.requests) == 1


@pytest.mark.parametrize(
    "first", [429, 502, 503, httpx.ConnectError("x"), httpx.ConnectTimeout("x")]
)
def test_temporary_errors_are_retried(first):
    server = Server(failure(first) if isinstance(first, int) else first, completion())
    assert server.identify().model == "Egea"
    assert len(server.requests) == 2
    assert server.sleeps == [1.0]


@pytest.mark.parametrize("error", [503, httpx.ConnectError("x")])
def test_gives_up_after_the_last_retry(error):
    server = Server(failure(error) if isinstance(error, int) else error)
    with pytest.raises(LLMError):
        server.identify()
    assert len(server.requests) == MAX_RETRIES + 1
    assert server.sleeps == [1.0, 2.0]


@pytest.mark.parametrize(
    ("header", "wait"),
    [
        ("3", 3.0),
        ("9999", MAX_RETRY_WAIT_S),
        ("inf", MAX_RETRY_WAIT_S),
        ("-5", 0.0),
        ("nan", 1.0),
        ("Wed, 21 Oct 2026 07:28:00 GMT", 1.0),
    ],
)
def test_retry_after(header, wait):
    server = Server(failure(429, headers={"Retry-After": header}), completion())
    server.identify()
    assert server.sleeps == [wait]


def test_read_timeout_is_not_retried():
    server = Server(httpx.ReadTimeout("x"))
    with pytest.raises(LLMError, match="timed out"):
        server.identify()
    assert len(server.requests) == 1


def test_other_transport_errors():
    with pytest.raises(LLMError, match="ReadError"):
        Server(httpx.ReadError("x")).identify()


def test_key_is_masked_in_choice_errors():
    server = Server(completion(error={"message": f"bad key {KEY}"}))
    with pytest.raises(LLMError) as error:
        server.identify()
    assert KEY not in str(error.value)


@pytest.mark.parametrize("padding", [0, 280])
def test_key_never_reaches_an_error_message(padding):
    server = Server(failure(401, "x" * padding + f"bad key {KEY} " + "x" * 1000))
    with pytest.raises(LLMError) as error:
        server.identify()
    assert KEY[:6] not in str(error.value)
    assert len(str(error.value)) < 400
    assert KEY not in repr(vars(server.llm()))


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class Drip(httpx.SyncByteStream):
    """Whitespace forever, `step` fake seconds per chunk."""

    def __init__(self, clock, step=10.0):
        self.clock, self.step, self.closed, self.chunks = clock, step, False, 0

    def __iter__(self):
        while True:
            self.chunks += 1
            self.clock.now += self.step
            yield b" "

    def close(self):
        self.closed = True


class SlowServer(Server):
    """Every request costs `cost` fake seconds."""

    def __init__(self, clock, cost, *responses):
        super().__init__(*responses)
        self.clock, self.cost = clock, cost

    def __call__(self, request):
        self.clock.now += self.cost
        return super().__call__(request)


def test_timeout_is_an_llm_error():
    assert issubclass(LLMTimeout, LLMError)


def test_drip_feed_hits_the_total_limit_and_is_not_retried():
    clock = Clock()
    stream = Drip(clock)
    server = Server(httpx.Response(200, stream=stream))
    with pytest.raises(LLMTimeout, match="timed out"):
        server.llm(clock=clock, max_seconds=35).identify_car([b"j"], "Egea")
    assert stream.chunks == 4 and stream.closed
    assert len(server.requests) == 1
    assert server.usages == []


def test_request_timeout_shrinks_with_remaining_time():
    clock = Clock()
    server = SlowServer(clock, 40, failure(503), completion())
    server.llm(clock=clock, max_seconds=100).identify_car([b"j"], "Egea")
    first, second = (r.extensions["timeout"] for r in server.requests)
    assert first == {"connect": 10.0, "read": 90.0, "write": 90.0, "pool": 90.0}
    assert second["read"] == 60.0 and second["connect"] == 10.0


def test_connect_timeout_is_capped_by_remaining_time():
    server = Server(completion())
    server.llm(clock=Clock(), max_seconds=4).identify_car([b"j"], "Egea")
    assert server.requests[0].extensions["timeout"]["connect"] == 4.0


def test_retry_wait_beyond_deadline_is_not_slept_for_a_status():
    server = Server(failure(429, headers={"Retry-After": "8"}), completion())
    with pytest.raises(LLMError, match="429") as error:
        server.llm(clock=Clock(), max_seconds=5).identify_car([b"j"], "Egea")
    assert not isinstance(error.value, LLMTimeout)
    assert server.sleeps == [] and len(server.requests) == 1


def test_retry_wait_beyond_deadline_is_not_slept_after_connect_error():
    server = Server(httpx.ConnectError("x"), completion())
    with pytest.raises(LLMError, match="connect"):
        server.llm(clock=Clock(), max_seconds=1.0).identify_car([b"j"], "Egea")
    assert server.sleeps == [] and len(server.requests) == 1


def test_deadline_passed_before_a_retry_raises_timeout():
    clock = Clock()
    server = SlowServer(clock, 50, failure(503, headers={"Retry-After": "0"}), completion())
    with pytest.raises(LLMTimeout):
        server.llm(clock=clock, max_seconds=40).identify_car([b"j"], "Egea")
    assert len(server.requests) == 1


def test_other_httpx_timeouts_are_llm_timeouts():
    with pytest.raises(LLMTimeout, match="timed out"):
        Server(httpx.WriteTimeout("x")).identify()


def test_streamed_gzip_body_is_decoded():
    raw = gzip.compress(json.dumps(completion()).encode())
    response = httpx.Response(
        200, content=raw, headers={"Content-Encoding": "gzip", "Content-Type": "application/json"}
    )
    assert Server(response).llm(clock=Clock()).identify_car([b"j"], "Egea").model == "Egea"


def test_retried_response_is_closed():
    first = httpx.Response(503, stream=Drip(Clock(), step=0.0))
    server = Server(first, completion())
    server.identify()
    assert first.is_closed


def test_close_only_closes_owned_client():
    owned = OpenAICompatLLM(
        base_url="https://example.test/v1", api_key=SecretStr("sk-test"), model="m"
    )
    with owned:
        assert not owned._client.is_closed
    assert owned._client.is_closed

    shared = httpx.Client()
    try:
        borrowed = OpenAICompatLLM(
            base_url="https://example.test/v1",
            api_key=SecretStr("sk-test"),
            model="m",
            client=shared,
        )
        with borrowed:
            assert not shared.is_closed
        assert not shared.is_closed
    finally:
        shared.close()
