from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from inferpilot.backend.base import BackendUnavailable, InferenceBackend
from inferpilot.config import Settings
from inferpilot.core.scheduler import SchedulerQueueFull, SchedulerUnavailable
from inferpilot.core.token_budget import estimate_request_tokens
from inferpilot.models import (
    ChatChoice,
    ChatCompletionRequest,
    ChatCompletionResponse,
    ChoiceMessage,
    InferPilotMeta,
    ModelsResponse,
    TokenUsage,
)
from inferpilot.registry import build_backends
from inferpilot.service import AdmissionRejected, InferenceService, ModelNotFound

logger = logging.getLogger("inferpilot.gateway")


def _trace_id() -> str:
    return f"trace-{uuid.uuid4().hex}"


def _request_id(request: Request) -> str:
    return request.headers.get("x-request-id") or f"req-{uuid.uuid4().hex}"


def _api_key(request: Request) -> str:
    key = request.headers.get("x-api-key")
    if key:
        return key
    authorization = request.headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return "anonymous"


def _tenant_id(api_key: str) -> str:
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:12]


def _error(status: int, code: str, message: str, trace_id: str, retry_after: float | None = None) -> JSONResponse:
    headers: dict[str, str] = {"X-Trace-ID": trace_id}
    if retry_after is not None:
        headers["Retry-After"] = str(max(1, int(retry_after)))
    return JSONResponse(
        status_code=status,
        headers=headers,
        content={"error": {"type": "inferpilot_error", "code": code, "message": message, "trace_id": trace_id}},
    )


def _sse_payload(
    completion_id: str,
    model: str,
    delta: dict[str, Any],
    finish_reason: str | None = None,
    usage: TokenUsage | None = None,
    meta: InferPilotMeta | None = None,
) -> str:
    payload: dict[str, Any] = {
        "id": completion_id,
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": model,
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
    }
    if usage is not None:
        payload["usage"] = usage.model_dump(mode="json")
    if meta is not None:
        payload["inferpilot"] = meta.model_dump(mode="json")
    return json.dumps(payload, ensure_ascii=False)


def _sse_error(code: str, message: str, trace_id: str) -> str:
    return json.dumps(
        {"error": {"type": "inferpilot_error", "code": code, "message": message, "trace_id": trace_id}},
        ensure_ascii=False,
    )


def create_app(settings: Settings | None = None, backends: dict[str, InferenceBackend] | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    if backends is None:
        backends = build_backends(settings)
    service = InferenceService(settings, backends)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await service.start()
        service.refresh_metrics()
        yield
        await service.stop()

    app = FastAPI(title="InferPilot", version="0.4.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.service = service

    async def authenticate(request: Request, trace_id: str) -> str | JSONResponse:
        if settings.api_keys and _api_key(request) not in settings.api_keys:
            return _error(401, "invalid_api_key", "missing or invalid API key", trace_id)
        return _api_key(request)

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready")
    async def ready() -> JSONResponse:
        is_ready, states = await service.readiness()
        service.refresh_metrics()
        return JSONResponse(
            status_code=200 if is_ready else 503,
            content={
                "status": "ready" if is_ready else "not_ready",
                "backends": states,
                "scheduler": service.scheduler.snapshot(),
            },
        )

    @app.get("/metrics")
    async def metrics() -> Response:
        service.refresh_metrics()
        return Response(content=service.metrics.render(), media_type="text/plain; version=0.0.4")

    @app.get("/v1/models", response_model=ModelsResponse)
    async def models(request: Request) -> ModelsResponse | JSONResponse:
        trace_id = _trace_id()
        auth = await authenticate(request, trace_id)
        if isinstance(auth, JSONResponse):
            return auth
        return ModelsResponse(data=await service.model_list())

    @app.post("/v1/chat/completions", response_model=ChatCompletionResponse)
    async def chat(request: Request, payload: ChatCompletionRequest) -> ChatCompletionResponse | JSONResponse | StreamingResponse:
        request_id = _request_id(request)
        trace_id = _trace_id()
        auth = await authenticate(request, trace_id)
        if isinstance(auth, JSONResponse):
            return auth
        try:
            allowed, retry_after = await service.rate_limiter.allow(str(auth))
        except Exception:
            logger.exception("rate limiter unavailable", extra={"request_id": request_id, "trace_id": trace_id})
            return _error(503, "rate_limiter_unavailable", "rate limiter is unavailable", trace_id, 1.0)
        if not allowed:
            return _error(429, "rate_limited", "rate limit exceeded", trace_id, retry_after)

        tenant = _tenant_id(str(auth))
        estimated_tokens = estimate_request_tokens(payload)
        started_at = time.perf_counter()

        if payload.stream:
            try:
                stream_execution = await service.open_stream(payload, request_id)
            except ModelNotFound:
                service.metrics.requests.labels(payload.model, "model_not_found").inc()
                return _error(404, "model_not_found", f"unknown model: {payload.model}", trace_id)
            except AdmissionRejected as exc:
                service.metrics.requests.labels(payload.model, "admission_rejected").inc()
                return _error(429, exc.reason, "request rejected by admission control", trace_id, exc.retry_after_seconds)
            except SchedulerQueueFull:
                service.metrics.requests.labels(payload.model, "queue_full").inc()
                return _error(429, "queue_full", "scheduler queue is full", trace_id, 0.25)
            except SchedulerUnavailable as exc:
                service.metrics.requests.labels(payload.model, "backend_unavailable").inc()
                return _error(503, "backend_unavailable", str(exc), trace_id, 1.0)

            completion_id = f"chatcmpl-{uuid.uuid4().hex}"

            async def event_stream():
                prompt_tokens = 0
                completion_tokens = 0
                finish_reason = "stop"
                first_content_at: float | None = None
                try:
                    async with asyncio.timeout(settings.request_timeout_seconds):
                        async for chunk in stream_execution.events():
                            if chunk.prompt_tokens is not None:
                                prompt_tokens = chunk.prompt_tokens
                            if chunk.completion_tokens is not None:
                                completion_tokens = chunk.completion_tokens
                            if chunk.finish_reason is not None:
                                finish_reason = chunk.finish_reason
                            if chunk.content:
                                if first_content_at is None:
                                    first_content_at = time.perf_counter()
                                    yield f"data: {_sse_payload(completion_id, payload.model, {'role': 'assistant'})}\n\n"
                                yield f"data: {_sse_payload(completion_id, payload.model, {'content': chunk.content})}\n\n"

                    finished_at = time.perf_counter()
                    elapsed_ms = (finished_at - started_at) * 1000
                    ttft_ms = (
                        (first_content_at - started_at) * 1000
                        if first_content_at is not None
                        else elapsed_ms
                    )
                    usage = TokenUsage(
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        total_tokens=prompt_tokens + completion_tokens,
                    )
                    meta = InferPilotMeta(
                        trace_id=trace_id,
                        request_id=request_id,
                        queue_time_ms=round(stream_execution.queue_time_ms, 3),
                        ttft_ms=round(ttft_ms, 3),
                        backend=stream_execution.backend_name,
                    )
                    yield f"data: {_sse_payload(completion_id, payload.model, {}, finish_reason, usage, meta)}\n\n"
                    yield "data: [DONE]\n\n"

                    service.metrics.requests.labels(payload.model, "ok").inc()
                    service.metrics.request_latency.labels(payload.model).observe(elapsed_ms / 1000)
                    service.metrics.ttft.labels(payload.model).observe(ttft_ms / 1000)
                    service.metrics.queue_time.labels(payload.model).observe(stream_execution.queue_time_ms / 1000)
                    service.metrics.tokens.labels(payload.model, "prompt").inc(prompt_tokens)
                    service.metrics.tokens.labels(payload.model, "completion").inc(completion_tokens)
                    service.metrics.record_tenant_tokens(tenant, payload.model, prompt_tokens, completion_tokens)
                    if completion_tokens > 1:
                        service.metrics.tpot.labels(payload.model).observe(
                            max(0.0, elapsed_ms - ttft_ms) / 1000 / (completion_tokens - 1)
                        )
                    service.refresh_metrics()
                    logger.info(
                        json.dumps(
                            {
                                "event": "inference_stream_completed",
                                "request_id": request_id,
                                "trace_id": trace_id,
                                "model": payload.model,
                                "backend": stream_execution.backend_name,
                                "estimated_tokens": estimated_tokens,
                                "prompt_tokens": prompt_tokens,
                                "completion_tokens": completion_tokens,
                                "queue_time_ms": round(stream_execution.queue_time_ms, 3),
                                "ttft_ms": round(ttft_ms, 3),
                                "latency_ms": round(elapsed_ms, 3),
                            },
                            ensure_ascii=False,
                        )
                    )
                except asyncio.CancelledError:
                    service.metrics.requests.labels(payload.model, "cancelled").inc()
                    service.metrics.stream_cancellations.labels(payload.model).inc()
                    raise
                except (asyncio.TimeoutError, TimeoutError):
                    service.metrics.requests.labels(payload.model, "timeout").inc()
                    yield f"data: {_sse_error('request_timeout', 'inference request timed out', trace_id)}\n\n"
                    yield "data: [DONE]\n\n"
                except (BackendUnavailable, SchedulerUnavailable) as exc:
                    service.metrics.requests.labels(payload.model, "backend_unavailable").inc()
                    yield f"data: {_sse_error('backend_unavailable', str(exc), trace_id)}\n\n"
                    yield "data: [DONE]\n\n"
                except Exception:
                    logger.exception("stream failed", extra={"request_id": request_id, "trace_id": trace_id})
                    service.metrics.requests.labels(payload.model, "error").inc()
                    yield f"data: {_sse_error('internal_error', 'internal inference gateway error', trace_id)}\n\n"
                    yield "data: [DONE]\n\n"
                finally:
                    await stream_execution.close()
                    service.refresh_metrics()

            return StreamingResponse(
                event_stream(),
                media_type="text/event-stream",
                headers={"X-Trace-ID": trace_id, "Cache-Control": "no-cache", "Connection": "keep-alive"},
            )

        try:
            execution = await asyncio.wait_for(
                service.complete(payload, request_id), timeout=settings.request_timeout_seconds
            )
            elapsed_ms = (time.perf_counter() - started_at) * 1000
        except ModelNotFound:
            service.metrics.requests.labels(payload.model, "model_not_found").inc()
            return _error(404, "model_not_found", f"unknown model: {payload.model}", trace_id)
        except AdmissionRejected as exc:
            service.metrics.requests.labels(payload.model, "admission_rejected").inc()
            return _error(429, exc.reason, "request rejected by admission control", trace_id, exc.retry_after_seconds)
        except SchedulerQueueFull:
            service.metrics.requests.labels(payload.model, "queue_full").inc()
            return _error(429, "queue_full", "scheduler queue is full", trace_id, 0.25)
        except (asyncio.TimeoutError, TimeoutError):
            service.metrics.requests.labels(payload.model, "timeout").inc()
            return _error(504, "request_timeout", "inference request timed out", trace_id)
        except (BackendUnavailable, SchedulerUnavailable) as exc:
            service.metrics.requests.labels(payload.model, "backend_unavailable").inc()
            return _error(503, "backend_unavailable", str(exc), trace_id, 1.0)
        except Exception:
            logger.exception("request failed", extra={"request_id": request_id, "trace_id": trace_id})
            service.metrics.requests.labels(payload.model, "error").inc()
            return _error(500, "internal_error", "internal inference gateway error", trace_id)

        result = execution.backend
        prompt_tokens = result.prompt_tokens
        completion_tokens = result.completion_tokens
        usage = TokenUsage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
        )
        completion_id = f"chatcmpl-{uuid.uuid4().hex}"
        meta = InferPilotMeta(
            trace_id=trace_id,
            request_id=request_id,
            queue_time_ms=round(execution.queue_time_ms, 3),
            # Mock and the default adapter return a completed result; this is a TTFT fallback.
            ttft_ms=round(elapsed_ms, 3),
            backend=execution.backend_name,
        )
        response = ChatCompletionResponse(
            id=completion_id,
            created=int(time.time()),
            model=payload.model,
            choices=[ChatChoice(message=ChoiceMessage(content=result.text), finish_reason=result.finish_reason)],
            usage=usage,
            inferpilot=meta,
        )
        service.metrics.requests.labels(payload.model, "ok").inc()
        service.metrics.request_latency.labels(payload.model).observe(elapsed_ms / 1000)
        service.metrics.ttft.labels(payload.model).observe(elapsed_ms / 1000)
        service.metrics.queue_time.labels(payload.model).observe(execution.queue_time_ms / 1000)
        service.metrics.tokens.labels(payload.model, "prompt").inc(prompt_tokens)
        service.metrics.tokens.labels(payload.model, "completion").inc(completion_tokens)
        service.metrics.record_tenant_tokens(tenant, payload.model, prompt_tokens, completion_tokens)
        service.refresh_metrics()
        logger.info(
            json.dumps(
                {
                    "event": "inference_completed",
                    "request_id": request_id,
                    "trace_id": trace_id,
                    "model": payload.model,
                    "backend": execution.backend_name,
                    "estimated_tokens": estimated_tokens,
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "queue_time_ms": round(execution.queue_time_ms, 3),
                    "latency_ms": round(elapsed_ms, 3),
                },
                ensure_ascii=False,
            )
        )
        return response

    return app


app = create_app()
