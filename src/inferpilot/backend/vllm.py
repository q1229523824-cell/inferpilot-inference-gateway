from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from inferpilot.backend.base import (
    BackendResult,
    BackendStreamChunk,
    BackendUnavailable,
    InferenceBackend,
)
from inferpilot.core.token_budget import estimate_prompt_tokens, estimate_tokens
from inferpilot.models import ChatCompletionRequest


class VLLMBackend(InferenceBackend):
    """Adapter for an upstream vLLM OpenAI-compatible HTTP server."""

    name = "vllm"

    def __init__(
        self,
        model_name: str,
        base_url: str,
        upstream_model: str | None = None,
        timeout_seconds: float = 60.0,
        api_key: str | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.model_name = model_name
        self.base_url = base_url.rstrip("/")
        self.upstream_model = upstream_model or model_name
        self.timeout_seconds = timeout_seconds
        self.api_key = api_key
        self._client = client
        self._owns_client = client is None

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}

    def _payload(self, request: ChatCompletionRequest, *, stream: bool = False) -> dict[str, Any]:
        return {
            "model": self.upstream_model,
            "messages": [message.model_dump(exclude_none=True) for message in request.messages],
            "max_tokens": request.max_tokens,
            "temperature": request.temperature,
            "stream": stream,
            **({"stream_options": {"include_usage": True}} if stream else {}),
        }

    async def startup(self) -> None:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self.timeout_seconds),
                limits=httpx.Limits(max_connections=100, max_keepalive_connections=20),
            )

    async def shutdown(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None

    async def _http_client(self) -> httpx.AsyncClient:
        if self._client is None:
            await self.startup()
        assert self._client is not None
        return self._client

    async def generate(self, request: ChatCompletionRequest) -> BackendResult:
        try:
            client = await self._http_client()
            response = await client.post(
                f"{self.base_url}/v1/chat/completions",
                json=self._payload(request),
                headers=self._headers(),
            )
            response.raise_for_status()
            data = response.json()
        except Exception as exc:
            raise BackendUnavailable(f"vLLM upstream request failed: {exc}") from exc

        try:
            choice = data["choices"][0]
            text = choice.get("message", {}).get("content") or ""
            usage = data.get("usage", {})
            prompt_tokens = int(usage.get("prompt_tokens", estimate_prompt_tokens(request)))
            completion_tokens = int(usage.get("completion_tokens", estimate_tokens(text)))
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise BackendUnavailable("vLLM returned an invalid chat completion payload") from exc
        return BackendResult(
            text=text,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            finish_reason=str(choice.get("finish_reason", "stop")),
            metadata={"upstream_id": data.get("id")},
        )

    async def stream(self, request: ChatCompletionRequest) -> AsyncIterator[BackendStreamChunk]:
        client = await self._http_client()
        emitted_finish = False
        saw_done = False
        try:
            async with client.stream(
                "POST",
                f"{self.base_url}/v1/chat/completions",
                json=self._payload(request, stream=True),
                headers=self._headers(),
            ) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    raw = line[5:].strip()
                    if not raw:
                        continue
                    if raw == "[DONE]":
                        saw_done = True
                        break
                    try:
                        data = json.loads(raw)
                    except json.JSONDecodeError as exc:
                        raise BackendUnavailable("vLLM returned malformed SSE JSON") from exc
                    if data.get("error"):
                        raise BackendUnavailable(f"vLLM stream error: {data['error']}")

                    usage = data.get("usage") or {}
                    prompt_tokens = _optional_int(usage.get("prompt_tokens"))
                    completion_tokens = _optional_int(usage.get("completion_tokens"))
                    choices = data.get("choices") or []
                    if not choices and (prompt_tokens is not None or completion_tokens is not None):
                        yield BackendStreamChunk(
                            prompt_tokens=prompt_tokens,
                            completion_tokens=completion_tokens,
                            metadata={"upstream_id": data.get("id")},
                        )
                        continue
                    for choice in choices:
                        delta = choice.get("delta") or {}
                        content = delta.get("content") or ""
                        finish_reason = choice.get("finish_reason")
                        emitted_finish = emitted_finish or finish_reason is not None
                        if content or finish_reason is not None or prompt_tokens is not None:
                            yield BackendStreamChunk(
                                content=str(content),
                                prompt_tokens=prompt_tokens,
                                completion_tokens=completion_tokens,
                                finish_reason=str(finish_reason) if finish_reason is not None else None,
                                metadata={"upstream_id": data.get("id")},
                            )
        except asyncio.CancelledError:
            raise
        except BackendUnavailable:
            raise
        except Exception as exc:
            raise BackendUnavailable(f"vLLM upstream stream failed: {exc}") from exc
        if not saw_done:
            raise BackendUnavailable("vLLM stream ended without [DONE]")
        if not emitted_finish:
            yield BackendStreamChunk(finish_reason="stop")

    async def health(self) -> bool:
        try:
            client = await self._http_client()
            response = await client.get(f"{self.base_url}/health", timeout=2.0)
            return response.is_success
        except httpx.HTTPError:
            return False

    async def metrics(self) -> dict[str, Any]:
        return {"upstream": self.base_url}


def _optional_int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None
