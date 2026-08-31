from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

import httpx
import pytest

from inferpilot.app import create_app
from inferpilot.backend.base import BackendResult, BackendStreamChunk, InferenceBackend
from inferpilot.backend.vllm import VLLMBackend
from inferpilot.config import Settings
from inferpilot.models import ChatCompletionRequest, ChatMessage
from inferpilot.service import InferenceService


@pytest.mark.asyncio
async def test_gateway_forwards_native_vllm_sse_and_usage() -> None:
    captured: dict[str, object] = {}

    class SSEByteStream(httpx.AsyncByteStream):
        def __init__(self) -> None:
            payloads = [
                {
                    "id": "upstream-1",
                    "choices": [{"index": 0, "delta": {"content": "你"}, "finish_reason": None}],
                },
                {
                    "id": "upstream-1",
                    "choices": [{"index": 0, "delta": {"content": "好"}, "finish_reason": None}],
                },
                {
                    "id": "upstream-1",
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                },
                {
                    "id": "upstream-1",
                    "choices": [],
                    "usage": {"prompt_tokens": 7, "completion_tokens": 2, "total_tokens": 9},
                },
            ]
            self._chunks = iter(
                [f"data: {json.dumps(item, ensure_ascii=False)}\n\n".encode() for item in payloads]
                + [b"data: [DONE]\n\n"]
            )

        def __aiter__(self) -> "SSEByteStream":
            return self

        async def __anext__(self) -> bytes:
            try:
                return next(self._chunks)
            except StopIteration as exc:
                raise StopAsyncIteration from exc

        async def aclose(self) -> None:
            return None

    async def upstream_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        captured["payload"] = json.loads(request.content)
        captured["authorization"] = request.headers.get("authorization")
        return httpx.Response(200, stream=SSEByteStream(), headers={"content-type": "text/event-stream"})

    upstream_client = httpx.AsyncClient(
        transport=httpx.MockTransport(upstream_handler), base_url="http://upstream"
    )
    backend = VLLMBackend(
        model_name="public-qwen",
        upstream_model="Qwen/Qwen3-0.6B",
        base_url="http://upstream",
        api_key="upstream-secret",
        client=upstream_client,
    )
    settings = Settings(
        api_keys=("test-key",),
        default_model="public-qwen",
        rate_limit_per_second=100,
        rate_limit_burst=100,
    )
    app = create_app(settings, {"public-qwen": backend})

    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://gateway") as client:
                response = await client.post(
                    "/v1/chat/completions",
                    headers={"X-API-Key": "test-key"},
                    json={
                        "model": "public-qwen",
                        "messages": [{"role": "user", "content": "你好"}],
                        "max_tokens": 8,
                        "stream": True,
                    },
                )
    finally:
        await upstream_client.aclose()

    assert response.status_code == 200
    lines = [line[6:] for line in response.text.splitlines() if line.startswith("data: {")]
    chunks = [json.loads(line) for line in lines]
    assert "".join(
        choice["delta"].get("content", "")
        for chunk in chunks
        for choice in chunk.get("choices", [])
    ) == "你好"
    final = chunks[-1]
    assert final["choices"][0]["finish_reason"] == "stop"
    assert final["usage"] == {"prompt_tokens": 7, "completion_tokens": 2, "total_tokens": 9}
    assert final["inferpilot"]["backend"] == "vllm"
    assert "data: [DONE]" in response.text

    upstream_payload = captured["payload"]
    assert isinstance(upstream_payload, dict)
    assert upstream_payload["model"] == "Qwen/Qwen3-0.6B"
    assert upstream_payload["stream"] is True
    assert upstream_payload["stream_options"] == {"include_usage": True}
    assert captured["authorization"] == "Bearer upstream-secret"


class _CancellableBackend(InferenceBackend):
    name = "cancellable"
    model_name = "cancel-model"

    def __init__(self) -> None:
        self.cancelled = asyncio.Event()

    async def generate(self, request: ChatCompletionRequest) -> BackendResult:
        return BackendResult("after cancellation", 1, 2)

    async def stream(self, request: ChatCompletionRequest) -> AsyncIterator[BackendStreamChunk]:
        try:
            yield BackendStreamChunk(content="first")
            await asyncio.Event().wait()
        finally:
            self.cancelled.set()


@pytest.mark.asyncio
async def test_closing_stream_cancels_backend_releases_budget_and_keeps_worker_alive() -> None:
    backend = _CancellableBackend()
    settings = Settings(rate_limit_per_second=100, rate_limit_burst=100)
    service = InferenceService(settings, {backend.model_name: backend})
    request = ChatCompletionRequest(
        model=backend.model_name,
        messages=[ChatMessage(role="user", content="cancel")],
        max_tokens=8,
        stream=True,
    )
    await service.start()
    try:
        execution = await service.open_stream(request, "stream-cancel")
        events = execution.events()
        first = await anext(events)
        assert first.content == "first"
        await events.aclose()
        await asyncio.wait_for(backend.cancelled.wait(), timeout=1)
        assert service.admission.active_requests == 0
        assert service.admission.reserved_tokens == 0

        follow_up = request.model_copy(update={"stream": False})
        result = await asyncio.wait_for(service.complete(follow_up, "after-cancel"), timeout=1)
        assert result.backend.text == "after cancellation"
    finally:
        await service.stop()
