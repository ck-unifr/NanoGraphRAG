"""Minimal OpenAI-compatible chat client used by the GLM adapters.

The implementation uses only the Python standard library. A narrow transport
protocol keeps HTTP behavior independently testable and allows applications to
replace it with their preferred networking stack.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from typing import Any, Protocol
from urllib import error as urllib_error
from urllib import request as urllib_request


class LLMError(RuntimeError):
    """A permanent model request or response error."""


class TransientLLMError(LLMError):
    """A retryable rate-limit, server, or network failure."""


class LLMTimeoutError(TransientLLMError):
    """The model endpoint did not respond within the configured deadline."""


class CompletionClient(Protocol):
    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        json_mode: bool = False,
        thinking: str | None = None,
    ) -> str:
        """Return the assistant's text response."""


class HTTPTransport(Protocol):
    def post_json(
        self,
        url: str,
        headers: Mapping[str, str],
        payload: Mapping[str, Any],
        timeout: float,
    ) -> Mapping[str, Any]:
        """POST a JSON object and return a decoded JSON object."""


class UrllibTransport:
    """Standard-library HTTP transport with useful provider error messages."""

    def post_json(
        self,
        url: str,
        headers: Mapping[str, str],
        payload: Mapping[str, Any],
        timeout: float,
    ) -> Mapping[str, Any]:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib_request.Request(
            url,
            data=body,
            headers=dict(headers),
            method="POST",
        )
        try:
            with urllib_request.urlopen(request, timeout=timeout) as response:
                raw_response = response.read().decode("utf-8")
        except urllib_error.HTTPError as error:
            response_text = error.read().decode("utf-8", errors="replace")
            message = _provider_error(response_text) or f"HTTP {error.code}"
            exception_type = (
                TransientLLMError if error.code == 429 or error.code >= 500 else LLMError
            )
            raise exception_type(f"model request failed: {message}") from error
        except TimeoutError as error:
            raise LLMTimeoutError(f"model request timed out: {error}") from error
        except urllib_error.URLError as error:
            if isinstance(error.reason, TimeoutError):
                raise LLMTimeoutError(f"model request timed out: {error.reason}") from error
            raise TransientLLMError(f"model request failed: {error}") from error
        except OSError as error:
            raise TransientLLMError(f"model request failed: {error}") from error

        try:
            decoded = json.loads(raw_response)
        except json.JSONDecodeError as error:
            raise LLMError("model response was not valid JSON") from error
        if not isinstance(decoded, dict):
            raise LLMError("model response must be a JSON object")
        return decoded


def _provider_error(response_text: str) -> str:
    try:
        payload = json.loads(response_text)
    except json.JSONDecodeError:
        return response_text[:300].strip()
    if not isinstance(payload, dict):
        return str(payload)[:300]
    error = payload.get("error")
    if isinstance(error, dict):
        return str(error.get("message") or error.get("code") or error)[:300]
    return str(error or payload.get("message") or "")[:300]


class OpenAICompatibleClient:
    """Small synchronous chat-completions client for GLM's compatible endpoint."""

    def __init__(
        self,
        api_key: str,
        api_base: str,
        model: str,
        *,
        temperature: float = 0.0,
        timeout: float = 60.0,
        max_retries: int = 2,
        retry_backoff: float = 0.5,
        transport: HTTPTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not api_key.strip():
            raise ValueError("api_key must not be empty")
        if not api_base.startswith(("http://", "https://")):
            raise ValueError("api_base must be an HTTP(S) URL")
        if not model.strip():
            raise ValueError("model must not be empty")
        if timeout <= 0:
            raise ValueError("timeout must be greater than zero")
        if max_retries < 0:
            raise ValueError("max_retries must not be negative")
        if retry_backoff < 0:
            raise ValueError("retry_backoff must not be negative")
        self.api_key = api_key.strip()
        self.api_url = api_base.rstrip("/") + "/chat/completions"
        self.model = model.strip()
        self.temperature = temperature
        self.timeout = timeout
        self.max_retries = max_retries
        self.retry_backoff = retry_backoff
        self.transport = transport or UrllibTransport()
        self.sleep = sleep

    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        json_mode: bool = False,
        thinking: str | None = None,
    ) -> str:
        prompt = prompt.strip()
        if not prompt:
            raise ValueError("prompt must not be empty")
        if thinking not in {None, "enabled", "disabled"}:
            raise ValueError("thinking must be enabled, disabled, or None")

        messages: list[dict[str, str]] = []
        if system and system.strip():
            messages.append({"role": "system", "content": system.strip()})
        messages.append({"role": "user", "content": prompt})
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        if thinking:
            payload["thinking"] = {"type": thinking}

        response: Mapping[str, Any] | None = None
        for attempt in range(self.max_retries + 1):
            try:
                response = self.transport.post_json(
                    self.api_url,
                    {
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                        "Accept": "application/json",
                    },
                    payload,
                    self.timeout,
                )
                break
            except TransientLLMError:
                if attempt >= self.max_retries:
                    raise
                self.sleep(self.retry_backoff * (2**attempt))

        if response is None:  # Defensive guard for alternative transports.
            raise LLMError("model response was not received")
        return self._content(response)

    @staticmethod
    def _content(response: Mapping[str, Any]) -> str:
        try:
            choices = response["choices"]
            if not isinstance(choices, list) or not choices:
                raise TypeError
            message = choices[0]["message"]
            content = message["content"]
        except (KeyError, IndexError, TypeError) as error:
            raise LLMError("model response did not contain assistant content") from error
        if not isinstance(content, str) or not content.strip():
            raise LLMError("model response did not contain assistant content")
        return content.strip()
