import asyncio

import httpx
import pytest

from inferpilot.app import create_app
from inferpilot.config import Settings


@pytest.fixture
def settings() -> Settings:
    return Settings(
        api_keys=("test-key",),
        mock_delay_seconds=0,
        scheduler_max_queue=4,
        rate_limit_per_second=100,
        rate_limit_burst=100,
    )


@pytest.mark.asyncio
async def test_gateway_auth_models_and_completion(settings: Settings) -> None:
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            unauthorized = await client.get("/v1/models")
            assert unauthorized.status_code == 401

            models = await client.get("/v1/models", headers={"X-API-Key": "test-key"})
            assert models.status_code == 200
            assert models.json()["data"][0]["id"] == "mock-gpt"

            response = await client.post(
                "/v1/chat/completions",
                headers={"X-API-Key": "test-key", "X-Request-ID": "req-fixed"},
                json={
                    "model": "mock-gpt",
                    "messages": [{"role": "user", "content": "hello"}],
                    "max_tokens": 16,
                },
            )
            assert response.status_code == 200
            body = response.json()
            assert body["id"].startswith("chatcmpl-")
            assert body["choices"][0]["message"]["content"] == "Mock response for: hello"
            assert body["usage"]["total_tokens"] == body["usage"]["prompt_tokens"] + body["usage"]["completion_tokens"]
            assert body["inferpilot"]["request_id"] == "req-fixed"


@pytest.mark.asyncio
async def test_gateway_stream_and_metrics(settings: Settings) -> None:
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/v1/chat/completions",
                headers={"X-API-Key": "test-key"},
                json={
                    "model": "mock-gpt",
                    "messages": [{"role": "user", "content": "stream me"}],
                    "max_tokens": 8,
                    "stream": True,
                },
            )
            assert response.status_code == 200
            assert "data: [DONE]" in response.text
            assert "chat.completion.chunk" in response.text

            metrics = await client.get("/metrics")
            assert metrics.status_code == 200
            assert "inferpilot_requests_total" in metrics.text
            assert "inferpilot_tokens_total" in metrics.text
            assert "inferpilot_tpot_seconds" in metrics.text
            assert "inferpilot_tenant_tokens_total" in metrics.text
            assert "inferpilot_gpu_available" in metrics.text
            assert "test-key" not in metrics.text


@pytest.mark.asyncio
async def test_gateway_rejects_unknown_model(settings: Settings) -> None:
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/v1/chat/completions",
                headers={"X-API-Key": "test-key"},
                json={"model": "does-not-exist", "messages": [{"role": "user", "content": "x"}]},
            )
            assert response.status_code == 404
            assert response.json()["error"]["code"] == "model_not_found"


@pytest.mark.asyncio
async def test_readiness_and_live_are_public(settings: Settings) -> None:
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            assert (await client.get("/health/live")).json() == {"status": "ok"}
            ready = await client.get("/health/ready")
            assert ready.status_code == 200
            assert ready.json()["status"] == "ready"
            assert ready.json()["scheduler"] == {
                "strategy": "fifo",
                "queue_size": 0,
                "in_flight": 0,
                "workers": 1,
                "max_wait_seconds": 2.0,
                "fair_short_token_threshold": 768,
                "fair_short_quota": 3,
            }


@pytest.mark.asyncio
async def test_timeout_cancels_backend_and_releases_admission() -> None:
    settings = Settings(
        api_keys=("test-key",),
        mock_delay_seconds=0.2,
        request_timeout_seconds=0.01,
        rate_limit_per_second=100,
        rate_limit_burst=100,
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/v1/chat/completions",
                headers={"X-API-Key": "test-key"},
                json={"model": "mock-gpt", "messages": [{"role": "user", "content": "slow"}]},
            )
            assert response.status_code == 504
            await asyncio.sleep(0)
            assert app.state.service.admission.active_requests == 0
            assert app.state.service.admission.reserved_tokens == 0
