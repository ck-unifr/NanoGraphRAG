"""OpenAI-compatible client tests use an injected transport and never call a network."""

from __future__ import annotations

import io
import json
from collections.abc import Mapping
from typing import Any
from urllib import error as urllib_error

import pytest

from nanographrag import llm
from nanographrag.llm import (
    LLMError,
    LLMTimeoutError,
    OpenAICompatibleClient,
    TransientLLMError,
    UrllibTransport,
)


class StubTransport:
    def __init__(
        self,
        responses: list[Mapping[str, Any]] | None = None,
        errors: list[Exception] | None = None,
    ) -> None:
        self.responses = list(responses or [])
        self.errors = list(errors or [])
        self.calls: list[dict[str, Any]] = []

    def post_json(
        self,
        url: str,
        headers: Mapping[str, str],
        payload: Mapping[str, Any],
        timeout: float,
    ) -> Mapping[str, Any]:
        self.calls.append({"url": url, "headers": headers, "payload": payload, "timeout": timeout})
        if self.errors:
            raise self.errors.pop(0)
        return self.responses.pop(0)


def test_client_sends_glm_compatible_chat_request() -> None:
    transport = StubTransport(responses=[{"choices": [{"message": {"content": "answer"}}]}])
    client = OpenAICompatibleClient(
        api_key="secret",
        api_base="https://example.test/v1/",
        model="glm-test",
        transport=transport,
        max_retries=0,
    )

    answer = client.complete("question", system="system", json_mode=True, thinking="disabled")

    assert answer == "answer"
    call = transport.calls[0]
    assert call["url"] == "https://example.test/v1/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer secret"
    assert call["payload"]["messages"] == [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "question"},
    ]
    assert call["payload"]["response_format"] == {"type": "json_object"}
    assert call["payload"]["thinking"] == {"type": "disabled"}


def test_client_retries_transient_failures() -> None:
    transport = StubTransport(
        responses=[{"choices": [{"message": {"content": "ok"}}]}],
        errors=[TransientLLMError("busy")],
    )
    sleeps: list[float] = []
    client = OpenAICompatibleClient(
        api_key="secret",
        api_base="https://example.test/v1",
        model="glm-test",
        transport=transport,
        max_retries=1,
        retry_backoff=0.25,
        sleep=sleeps.append,
    )

    assert client.complete("question") == "ok"
    assert len(transport.calls) == 2
    assert sleeps == [0.25]


def test_client_does_not_retry_permanent_failure() -> None:
    transport = StubTransport(errors=[LLMError("invalid key")])
    client = OpenAICompatibleClient(
        api_key="secret",
        api_base="https://example.test/v1",
        model="glm-test",
        transport=transport,
        max_retries=3,
    )

    with pytest.raises(LLMError, match="invalid key"):
        client.complete("question")

    assert len(transport.calls) == 1


@pytest.mark.parametrize(
    "response",
    [{}, {"choices": []}, {"choices": [{"message": {"content": None}}]}],
)
def test_client_rejects_malformed_response(response: Mapping[str, Any]) -> None:
    client = OpenAICompatibleClient(
        api_key="secret",
        api_base="https://example.test/v1",
        model="glm-test",
        transport=StubTransport(responses=[response]),
        max_retries=0,
    )

    with pytest.raises(LLMError, match="response"):
        client.complete("question")


class FakeHTTPResponse:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload

    def __enter__(self) -> FakeHTTPResponse:
        return self

    def __exit__(self, *args: Any) -> None:
        return None

    def read(self) -> bytes:
        return self.payload


def test_urllib_transport_posts_utf8_json(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def urlopen(request, timeout):
        captured["request"] = request
        captured["timeout"] = timeout
        return FakeHTTPResponse(b'{"choices": []}')

    monkeypatch.setattr(llm.urllib_request, "urlopen", urlopen)

    response = UrllibTransport().post_json(
        "https://example.test/chat",
        {"Authorization": "Bearer secret"},
        {"prompt": "中文"},
        3.5,
    )

    assert response == {"choices": []}
    assert json.loads(captured["request"].data.decode("utf-8")) == {"prompt": "中文"}
    assert captured["timeout"] == 3.5


@pytest.mark.parametrize(
    ("status", "body", "error_type", "message"),
    [
        (429, b'{"error":{"message":"rate limited"}}', TransientLLMError, "rate limited"),
        (503, b"service unavailable", TransientLLMError, "service unavailable"),
        (401, b'{"message":"invalid key"}', LLMError, "invalid key"),
    ],
)
def test_urllib_transport_classifies_http_errors(
    monkeypatch: pytest.MonkeyPatch,
    status: int,
    body: bytes,
    error_type: type[Exception],
    message: str,
) -> None:
    def urlopen(request, timeout):
        del request, timeout
        raise urllib_error.HTTPError(
            "https://example.test", status, "failure", hdrs=None, fp=io.BytesIO(body)
        )

    monkeypatch.setattr(llm.urllib_request, "urlopen", urlopen)

    with pytest.raises(error_type, match=message):
        UrllibTransport().post_json("https://example.test", {}, {}, 1)


def test_urllib_transport_classifies_network_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def urlopen(request, timeout):
        del request, timeout
        raise urllib_error.URLError("offline")

    monkeypatch.setattr(llm.urllib_request, "urlopen", urlopen)

    with pytest.raises(TransientLLMError, match="offline"):
        UrllibTransport().post_json("https://example.test", {}, {}, 1)


def test_urllib_transport_classifies_timeout_separately(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def urlopen(request, timeout):
        del request, timeout
        raise TimeoutError("timed out")

    monkeypatch.setattr(llm.urllib_request, "urlopen", urlopen)

    with pytest.raises(LLMTimeoutError, match="timed out"):
        UrllibTransport().post_json("https://example.test", {}, {}, 1)


@pytest.mark.parametrize("payload", [b"not-json", b"[]"])
def test_urllib_transport_rejects_invalid_json_shape(
    monkeypatch: pytest.MonkeyPatch, payload: bytes
) -> None:
    monkeypatch.setattr(
        llm.urllib_request,
        "urlopen",
        lambda request, timeout: FakeHTTPResponse(payload),
    )

    with pytest.raises(LLMError, match="JSON|object"):
        UrllibTransport().post_json("https://example.test", {}, {}, 1)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"api_key": ""}, "api_key"),
        ({"api_base": "ftp://invalid"}, "api_base"),
        ({"model": ""}, "model"),
        ({"timeout": 0}, "timeout"),
        ({"max_retries": -1}, "max_retries"),
        ({"retry_backoff": -1}, "retry_backoff"),
    ],
)
def test_client_validates_constructor(overrides: Mapping[str, Any], message: str) -> None:
    arguments: dict[str, Any] = {
        "api_key": "secret",
        "api_base": "https://example.test/v1",
        "model": "glm-test",
        **overrides,
    }

    with pytest.raises(ValueError, match=message):
        OpenAICompatibleClient(**arguments)


@pytest.mark.parametrize(
    ("prompt", "thinking", "message"),
    [("  ", None, "prompt"), ("question", "sometimes", "thinking")],
)
def test_client_validates_completion_options(
    prompt: str, thinking: str | None, message: str
) -> None:
    client = OpenAICompatibleClient(
        api_key="secret",
        api_base="https://example.test/v1",
        model="glm-test",
        transport=StubTransport(),
    )

    with pytest.raises(ValueError, match=message):
        client.complete(prompt, thinking=thinking)


def test_client_raises_after_retry_budget_is_exhausted() -> None:
    transport = StubTransport(errors=[TransientLLMError("busy"), TransientLLMError("still busy")])
    client = OpenAICompatibleClient(
        api_key="secret",
        api_base="https://example.test/v1",
        model="glm-test",
        transport=transport,
        max_retries=1,
        retry_backoff=0,
    )

    with pytest.raises(TransientLLMError, match="still busy"):
        client.complete("question")

    assert len(transport.calls) == 2


def test_client_rejects_missing_transport_response() -> None:
    class NoneTransport:
        def post_json(self, *args: Any, **kwargs: Any):
            return None

    client = OpenAICompatibleClient(
        api_key="secret",
        api_base="https://example.test/v1",
        model="glm-test",
        transport=NoneTransport(),  # type: ignore[arg-type]
        max_retries=0,
    )

    with pytest.raises(LLMError, match="not received"):
        client.complete("question")
