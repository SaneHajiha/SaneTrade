"""Loopback Ollama and opt-in metered API adapters with bounded, fixed destinations."""

import hashlib
import http.client
import ipaddress
import json
import socket
import ssl
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal
from time import monotonic
from typing import Any

from pydantic import SecretStr

from packages.ai.gateway import Advisory, Completion, Request

REMOTE = "api.openai.com"
MAX_RESPONSE = 96 * 1024


def _exchange(
    connection: http.client.HTTPConnection,
    method: str,
    path: str,
    *,
    payload: dict[str, Any] | None = None,
    authorization: str | None = None,
) -> dict[str, Any]:
    headers = {"Accept": "application/json"}
    body = None
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode()
        headers["Content-Type"] = "application/json"
    if authorization:
        headers["Authorization"] = f"Bearer {authorization}"
    with closing(connection):
        connection.request(method, path, body=body, headers=headers)
        with connection.getresponse() as response:
            if response.status != 200:
                # Never expose vendor response bodies or redirect to another origin.
                raise OSError("Advisory endpoint unavailable")
            raw = response.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE:
                raise OSError("Advisory response exceeds the configured bound")
    try:
        result = json.loads(raw)
    except ValueError:
        raise OSError("Invalid advisory transport response") from None
    if not isinstance(result, dict):
        raise OSError("Unexpected advisory transport schema")
    return result


def _timeout(request: Request) -> float:
    remaining = request.deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError("Advisory deadline expired")
    return remaining


def _messages(request: Request) -> list[dict[str, str]]:
    data = [
        {
            "id": item.key,
            "time": item.available_at.isoformat(),
            "topic": item.topic,
            "text": item.text,
        }
        for item in request.evidence
    ]
    return [
        {"role": "system", "content": request.instruction},
        {
            "role": "user",
            "content": json.dumps({"quoted_evidence": data, "reactions": request.reaction}),
        },
    ]


def _text(reply: dict[str, Any]) -> str:
    if not isinstance(reply.get("content"), str) or reply.get("tool_calls"):
        raise OSError("Unexpected non-advisory model response")
    return reply["content"]  # type: ignore[no-any-return]


class Ollama:
    """Uses the fixed local process and checks the installed model digest before inference."""

    def __call__(self, request: Request) -> Completion:
        def local() -> http.client.HTTPConnection:
            return http.client.HTTPConnection("127.0.0.1", 11434, timeout=_timeout(request))

        messages = _messages(request)
        # Conservative UTF-8 envelope plus chat-template allowance for the pinned 2k context.
        if (
            sum(len(item["content"].encode()) for item in messages) + request.max_output + 128
            > 2048
        ):
            raise OSError("Local context budget exceeded")
        tags = _exchange(local(), "GET", "/api/tags")
        installed = tags.get("models")
        if not isinstance(installed, list) or not any(
            isinstance(item, dict)
            and item.get("model") == request.model
            and item.get("digest") == request.model_digest
            for item in installed
        ):
            raise OSError("Pinned Ollama model is not installed")
        reply = _exchange(
            local(),
            "POST",
            "/api/chat",
            payload={
                "model": request.model,
                "messages": messages,
                "stream": False,
                "think": False,
                "format": Advisory.model_json_schema(),
                "options": {"num_predict": request.max_output, "num_ctx": 2048, "num_thread": 2},
            },
        )
        if reply.get("model") != request.model or reply.get("done") is not True:
            raise OSError("Unexpected local model identity or incomplete response")
        message = reply.get("message")
        if not isinstance(message, dict):
            raise OSError("Invalid local advisory message")
        counts = (reply.get("prompt_eval_count"), reply.get("eval_count"))
        if any(value is not None and (type(value) is not int or value < 0) for value in counts):
            raise OSError("Invalid local token accounting")
        if (
            counts[0] is None
            or counts[1] is None
            or counts[1] > request.max_output
            or counts[0] + counts[1] > 2048
        ):
            raise OSError("Incomplete or excessive local usage")
        return Completion(_text(message), request.model_digest, Decimal(0), *counts)


class PinnedHTTPS(http.client.HTTPSConnection):
    """Use one validated public DNS response with normal TLS hostname verification."""

    def __init__(self, *, timeout: float) -> None:
        self.tls = ssl.create_default_context()
        super().__init__(REMOTE, timeout=timeout, context=self.tls)

    def connect(self) -> None:
        records = socket.getaddrinfo(REMOTE, 443, type=socket.SOCK_STREAM)
        addresses = {str(record[4][0]) for record in records}
        if not addresses or any(
            not ipaddress.ip_address(address).is_global for address in addresses
        ):
            raise OSError("Advisory endpoint did not resolve exclusively to global addresses")
        raw = socket.create_connection((sorted(addresses)[0], 443), timeout=self.timeout)
        try:
            self.sock = self.tls.wrap_socket(raw, server_hostname=REMOTE)
        except OSError:
            raw.close()
            raise


@dataclass(frozen=True)
class MeteredAPI:
    key: Callable[[], SecretStr]
    input_rate: Decimal
    output_rate: Decimal
    enabled: bool = False

    def __call__(self, request: Request) -> Completion:
        if not self.enabled:
            raise OSError("Paid advisory transport is disabled")
        if hashlib.sha256(request.model.encode()).hexdigest() != request.model_digest or not all(
            rate.is_finite() and rate > 0 for rate in (self.input_rate, self.output_rate)
        ):
            raise OSError("Remote API requires a pinned model identifier and verified prices")
        messages = _messages(request)
        # Conservative UTF-8 envelope allowance. Actual billed usage is checked again.
        upper = len(json.dumps(messages, ensure_ascii=False).encode()) + 2048
        if upper * self.input_rate + request.max_output * self.output_rate > request.max_cost:
            raise OSError("Remote request would exceed the preflight budget")
        reply = _exchange(
            PinnedHTTPS(timeout=_timeout(request)),
            "POST",
            "/v1/chat/completions",
            payload={
                "model": request.model,
                "messages": messages,
                "max_completion_tokens": request.max_output,
                "response_format": {"type": "json_object"},
            },
            authorization=self.key().get_secret_value(),
        )
        try:
            if reply["model"] != request.model:
                raise ValueError
            usage = reply["usage"]
            tokens = (usage["prompt_tokens"], usage["completion_tokens"])
            if not all(type(count) is int and count >= 0 for count in tokens):
                raise ValueError
            cost = tokens[0] * self.input_rate + tokens[1] * self.output_rate
            return Completion(
                _text(reply["choices"][0]["message"]), request.model_digest, cost, *tokens
            )
        except (KeyError, IndexError, TypeError, ValueError):
            raise OSError("Invalid remote model or token accounting") from None
