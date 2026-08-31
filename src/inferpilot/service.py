from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass

from inferpilot.backend.base import BackendResult, BackendStreamChunk, InferenceBackend
from inferpilot.config import Settings
from inferpilot.core.admission import AdmissionController
from inferpilot.core.rate_limit import InMemoryRateLimiter, RedisRateLimiter
from inferpilot.core.scheduler import ScheduledHandle, TokenAwareScheduler
from inferpilot.core.token_budget import estimate_request_tokens
from inferpilot.metrics import Metrics
from inferpilot.models import ChatCompletionRequest, ModelInfo


class ModelNotFound(LookupError):
    pass


class AdmissionRejected(RuntimeError):
    def __init__(self, reason: str, retry_after_seconds: float | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.retry_after_seconds = retry_after_seconds


@dataclass(frozen=True, slots=True)
class ExecutionResult:
    backend: BackendResult
    backend_name: str
    queue_time_ms: float


@dataclass(frozen=True, slots=True)
class _StreamFailure:
    error: BaseException


_STREAM_END = object()


class StreamExecution:
    """Owns one scheduled backend stream and releases its admission budget."""

    def __init__(
        self,
        backend_name: str,
        queue: asyncio.Queue[BackendStreamChunk | _StreamFailure | object],
        handle: ScheduledHandle[None],
        queue_time: list[float],
        release: Callable[[], Awaitable[None]],
    ) -> None:
        self.backend_name = backend_name
        self._queue_time = queue_time
        self._queue = queue
        self._handle = handle
        self._release = release
        self._closed = False
        self._watcher = asyncio.create_task(self._watch(), name="inferpilot-stream-watch")

    @property
    def queue_time_ms(self) -> float:
        return self._queue_time[0]

    async def _watch(self) -> None:
        try:
            await self._handle.result()
        except asyncio.CancelledError:
            if not self._closed:
                await self._queue.put(_StreamFailure(asyncio.CancelledError()))
        except BaseException as exc:
            await self._queue.put(_StreamFailure(exc))
        finally:
            await self._queue.put(_STREAM_END)

    async def events(self) -> AsyncIterator[BackendStreamChunk]:
        try:
            while True:
                item = await self._queue.get()
                if item is _STREAM_END:
                    return
                if isinstance(item, _StreamFailure):
                    raise item.error
                assert isinstance(item, BackendStreamChunk)
                yield item
        finally:
            await self.close()

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._handle.cancel()
        if not self._watcher.done():
            self._watcher.cancel()
        await asyncio.gather(self._watcher, return_exceptions=True)
        await self._release()


class InferenceService:
    def __init__(self, settings: Settings, backends: Mapping[str, InferenceBackend], metrics: Metrics | None = None) -> None:
        self.settings = settings
        self.backends = dict(backends)
        self.metrics = metrics or Metrics()
        self.admission = AdmissionController(
            settings.admission_max_tokens,
            settings.admission_max_request_tokens,
            settings.admission_max_requests,
        )
        if settings.rate_limit_backend == "redis":
            self.rate_limiter = RedisRateLimiter(
                settings.redis_url, settings.rate_limit_per_second, settings.rate_limit_burst
            )
        elif settings.rate_limit_backend == "memory":
            self.rate_limiter = InMemoryRateLimiter(settings.rate_limit_per_second, settings.rate_limit_burst)
        else:
            raise ValueError(f"unknown rate limit backend: {settings.rate_limit_backend}")
        self.scheduler = TokenAwareScheduler(
            settings.scheduler_strategy,
            settings.scheduler_workers,
            settings.scheduler_max_queue,
            settings.scheduler_max_wait_seconds,
            settings.scheduler_fair_short_token_threshold,
            settings.scheduler_fair_short_quota,
        )

    async def start(self) -> None:
        await self.rate_limiter.ping()
        for backend in self.backends.values():
            await backend.startup()
        await self.scheduler.start()

    async def stop(self) -> None:
        await self.scheduler.stop()
        for backend in self.backends.values():
            await backend.shutdown()
        await self.rate_limiter.close()

    def backend_for(self, model: str) -> InferenceBackend:
        try:
            return self.backends[model]
        except KeyError as exc:
            raise ModelNotFound(model) from exc

    async def complete(self, request: ChatCompletionRequest, request_id: str) -> ExecutionResult:
        backend = self.backend_for(request.model)
        estimated_tokens = estimate_request_tokens(request)
        decision = await self.admission.admit(request_id, estimated_tokens)
        if not decision.admitted:
            raise AdmissionRejected(decision.reason or "admission_rejected", decision.retry_after_seconds)
        submitted_at = time.perf_counter()
        queue_time_ms = 0.0

        async def run() -> BackendResult:
            nonlocal queue_time_ms
            queue_time_ms = (time.perf_counter() - submitted_at) * 1000
            return await backend.generate(request)

        try:
            result = await self.scheduler.submit(
                request_id, estimated_tokens, request.priority, run
            )
            return ExecutionResult(result, backend.name, queue_time_ms)
        finally:
            await self.admission.release(request_id)
            self.metrics.refresh(self.scheduler.queue_size, self.scheduler.in_flight, self.admission.reserved_tokens)

    async def open_stream(self, request: ChatCompletionRequest, request_id: str) -> StreamExecution:
        backend = self.backend_for(request.model)
        estimated_tokens = estimate_request_tokens(request)
        decision = await self.admission.admit(request_id, estimated_tokens)
        if not decision.admitted:
            raise AdmissionRejected(decision.reason or "admission_rejected", decision.retry_after_seconds)

        queue: asyncio.Queue[BackendStreamChunk | _StreamFailure | object] = asyncio.Queue(maxsize=32)
        submitted_at = time.perf_counter()
        queue_time = [0.0]

        async def run() -> None:
            queue_time[0] = (time.perf_counter() - submitted_at) * 1000
            async for event in backend.stream(request):
                await queue.put(event)

        async def release() -> None:
            await self.admission.release(request_id)
            self.metrics.refresh(
                self.scheduler.queue_size,
                self.scheduler.in_flight,
                self.admission.reserved_tokens,
            )

        try:
            handle = await self.scheduler.enqueue(
                request_id, estimated_tokens, request.priority, run
            )
        except BaseException:
            await release()
            raise
        return StreamExecution(backend.name, queue, handle, queue_time, release)

    async def readiness(self) -> tuple[bool, list[dict[str, str | bool]]]:
        try:
            rate_limiter_ready = await self.rate_limiter.ping()
        except Exception:
            rate_limiter_ready = False
        states: list[dict[str, str | bool]] = []
        for model, backend in self.backends.items():
            ready = await backend.health()
            self.metrics.set_backend_health(model, backend.name, ready)
            states.append({"model": model, "backend": backend.name, "ready": ready})
        return rate_limiter_ready and bool(states) and all(bool(item["ready"]) for item in states), states

    async def model_list(self) -> list[ModelInfo]:
        result: list[ModelInfo] = []
        for model, backend in sorted(self.backends.items()):
            ready = await backend.health()
            self.metrics.set_backend_health(model, backend.name, ready)
            result.append(ModelInfo(id=model, backend=backend.name, ready=ready))
        return result

    def refresh_metrics(self) -> None:
        self.metrics.refresh(self.scheduler.queue_size, self.scheduler.in_flight, self.admission.reserved_tokens)
