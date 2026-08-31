from __future__ import annotations

import asyncio
import heapq
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

T = TypeVar("T")


class SchedulerUnavailable(RuntimeError):
    pass


class SchedulerQueueFull(RuntimeError):
    pass


_PRIORITY_RANK = {"low": 0, "normal": 1, "high": 2}


@dataclass(slots=True)
class _Job(Generic[T]):
    request_id: str
    estimated_tokens: int
    priority: str
    sequence: int
    runner: Callable[[], Awaitable[T]]
    future: asyncio.Future[T]
    enqueued_at: float
    runner_task: asyncio.Task[T] | None = None
    cancel_requested: bool = False


class ScheduledHandle(Generic[T]):
    """A queued or running scheduler job that can be awaited or cancelled."""

    def __init__(self, job: _Job[T]) -> None:
        self._job = job

    async def result(self) -> T:
        try:
            return await self._job.future
        except asyncio.CancelledError:
            self.cancel()
            raise

    def cancel(self) -> None:
        self._job.cancel_requested = True
        if self._job.runner_task is not None:
            self._job.runner_task.cancel()
        if not self._job.future.done():
            self._job.future.cancel()


class TokenAwareScheduler:
    """Small admission-facing scheduler; backend batching remains backend-owned."""

    VALID_STRATEGIES = {
        "fifo",
        "priority",
        "shortest",
        "shortest_aging",
        "quota_fair",
    }

    def __init__(
        self,
        strategy: str = "fifo",
        workers: int = 1,
        max_queue: int = 64,
        max_wait_seconds: float = 2.0,
        fair_short_token_threshold: int = 768,
        fair_short_quota: int = 3,
    ) -> None:
        if strategy not in self.VALID_STRATEGIES:
            raise ValueError(f"unknown scheduler strategy: {strategy}")
        if (
            workers < 1
            or max_queue < 1
            or max_wait_seconds <= 0
            or fair_short_token_threshold < 1
            or fair_short_quota < 1
        ):
            raise ValueError(
                "workers, max_queue, max_wait_seconds, fair_short_token_threshold, "
                "and fair_short_quota must be positive"
            )
        self.strategy = strategy
        self.workers = workers
        self.max_queue = max_queue
        self.max_wait_seconds = max_wait_seconds
        self.fair_short_token_threshold = fair_short_token_threshold
        self.fair_short_quota = fair_short_quota
        self._heap: list[tuple[tuple[int, ...], _Job[Any]]] = []
        self._condition = asyncio.Condition()
        self._tasks: list[asyncio.Task[None]] = []
        self._running = False
        self._sequence = 0
        self._in_flight = 0
        self._short_jobs_since_long = 0

    @property
    def queue_size(self) -> int:
        return len(self._heap)

    @property
    def in_flight(self) -> int:
        return self._in_flight

    def _key(self, job: _Job[Any]) -> tuple[int, ...]:
        if self.strategy == "priority":
            return (-_PRIORITY_RANK.get(job.priority, 1), job.sequence)
        if self.strategy in {"shortest", "shortest_aging", "quota_fair"}:
            return (job.estimated_tokens, job.sequence)
        return (job.sequence,)

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._tasks = [asyncio.create_task(self._worker(), name=f"inferpilot-worker-{i}") for i in range(self.workers)]

    async def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        async with self._condition:
            self._condition.notify_all()
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        while self._heap:
            _, job = heapq.heappop(self._heap)
            if not job.future.done():
                job.future.set_exception(SchedulerUnavailable("scheduler stopped"))

    async def submit(
        self,
        request_id: str,
        estimated_tokens: int,
        priority: str,
        runner: Callable[[], Awaitable[T]],
    ) -> T:
        handle = await self.enqueue(request_id, estimated_tokens, priority, runner)
        return await handle.result()

    async def enqueue(
        self,
        request_id: str,
        estimated_tokens: int,
        priority: str,
        runner: Callable[[], Awaitable[T]],
    ) -> ScheduledHandle[T]:
        """Enqueue a job without waiting for it to finish.

        Streaming requests use this to surface queue-full errors before HTTP
        response headers are sent while the scheduler still owns execution.
        """

        if not self._running:
            raise SchedulerUnavailable("scheduler is not running")
        loop = asyncio.get_running_loop()
        future: asyncio.Future[T] = loop.create_future()
        async with self._condition:
            if len(self._heap) >= self.max_queue:
                raise SchedulerQueueFull("scheduler queue is full")
            job = _Job(
                request_id,
                estimated_tokens,
                priority,
                self._sequence,
                runner,
                future,
                loop.time(),
            )
            self._sequence += 1
            heapq.heappush(self._heap, (self._key(job), job))
            self._condition.notify()
        return ScheduledHandle(job)

    async def _next_job(self) -> _Job[Any] | None:
        async with self._condition:
            while self._running and not self._heap:
                await self._condition.wait()
            if not self._running and not self._heap:
                return None
            job = self._pop_next_job()
            self._in_flight += 1
            return job

    def _pop_next_job(self) -> _Job[Any]:
        if self.strategy == "quota_fair":
            short_indices = [
                index
                for index, (_, job) in enumerate(self._heap)
                if job.estimated_tokens <= self.fair_short_token_threshold
            ]
            long_indices = [
                index
                for index, (_, job) in enumerate(self._heap)
                if job.estimated_tokens > self.fair_short_token_threshold
            ]
            if short_indices and long_indices and self._short_jobs_since_long >= self.fair_short_quota:
                index = min(long_indices, key=lambda item: self._heap[item][1].sequence)
                self._short_jobs_since_long = 0
                return self._remove_job(index)
            if short_indices:
                index = min(short_indices, key=lambda item: self._heap[item][0])
                if long_indices:
                    self._short_jobs_since_long += 1
                else:
                    # A drained queue is a new fairness episode; do not carry
                    # a partial short-lane streak into a later long request.
                    self._short_jobs_since_long = 0
                return self._remove_job(index)
            index = min(long_indices, key=lambda item: self._heap[item][1].sequence)
            self._short_jobs_since_long = 0
            return self._remove_job(index)
        if self.strategy == "shortest_aging":
            now = asyncio.get_running_loop().time()
            overdue = [
                (job.sequence, index)
                for index, (_, job) in enumerate(self._heap)
                if now - job.enqueued_at >= self.max_wait_seconds
            ]
            if overdue:
                _, index = min(overdue)
                _, job = self._heap[index]
                last = self._heap.pop()
                if index < len(self._heap):
                    self._heap[index] = last
                    heapq.heapify(self._heap)
                return job
        _, job = heapq.heappop(self._heap)
        return job

    def _remove_job(self, index: int) -> _Job[Any]:
        _, job = self._heap[index]
        last = self._heap.pop()
        if index < len(self._heap):
            self._heap[index] = last
            heapq.heapify(self._heap)
        return job

    async def _worker(self) -> None:
        while True:
            job = await self._next_job()
            if job is None:
                return
            if job.cancel_requested:
                self._in_flight -= 1
                if not job.future.done():
                    job.future.cancel()
                continue
            job.runner_task = asyncio.create_task(job.runner(), name=f"inferpilot-run-{job.request_id}")
            try:
                result = await job.runner_task
            except asyncio.CancelledError:
                if not job.future.done():
                    job.future.cancel()
                if not self._running:
                    raise
            except Exception as exc:
                if not job.future.done():
                    job.future.set_exception(exc)
            else:
                if not job.future.done():
                    job.future.set_result(result)
            finally:
                self._in_flight -= 1

    def snapshot(self) -> dict[str, float | int | str]:
        return {
            "strategy": self.strategy,
            "queue_size": self.queue_size,
            "in_flight": self.in_flight,
            "workers": self.workers,
            "max_wait_seconds": self.max_wait_seconds,
            "fair_short_token_threshold": self.fair_short_token_threshold,
            "fair_short_quota": self.fair_short_quota,
        }
