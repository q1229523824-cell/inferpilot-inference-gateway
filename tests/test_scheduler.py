import asyncio

import pytest

from inferpilot.core.scheduler import TokenAwareScheduler


async def _wait_for_queue(scheduler: TokenAwareScheduler, size: int) -> None:
    for _ in range(100):
        if scheduler.queue_size >= size:
            return
        await asyncio.sleep(0)
    raise AssertionError("jobs were not queued")


@pytest.mark.asyncio
async def test_priority_scheduler_orders_waiting_jobs() -> None:
    scheduler = TokenAwareScheduler(strategy="priority", workers=1, max_queue=10)
    await scheduler.start()
    started = asyncio.Event()
    release = asyncio.Event()
    seen: list[str] = []

    async def first() -> str:
        seen.append("first")
        started.set()
        await release.wait()
        return "first"

    async def named(name: str) -> str:
        seen.append(name)
        return name

    first_task = asyncio.create_task(scheduler.submit("first", 100, "low", first))
    await started.wait()
    high_task = asyncio.create_task(scheduler.submit("high", 10, "high", lambda: named("high")))
    normal_task = asyncio.create_task(scheduler.submit("normal", 10, "normal", lambda: named("normal")))
    await _wait_for_queue(scheduler, 2)
    release.set()
    await asyncio.gather(first_task, high_task, normal_task)
    await scheduler.stop()
    assert seen == ["first", "high", "normal"]


@pytest.mark.asyncio
async def test_shortest_scheduler_orders_waiting_jobs_by_estimate() -> None:
    scheduler = TokenAwareScheduler(strategy="shortest", workers=1, max_queue=10)
    await scheduler.start()
    started = asyncio.Event()
    release = asyncio.Event()
    seen: list[str] = []

    async def first() -> str:
        seen.append("first")
        started.set()
        await release.wait()
        return "first"

    async def named(name: str) -> str:
        seen.append(name)
        return name

    first_task = asyncio.create_task(scheduler.submit("first", 100, "normal", first))
    await started.wait()
    long_task = asyncio.create_task(scheduler.submit("long", 80, "normal", lambda: named("long")))
    short_task = asyncio.create_task(scheduler.submit("short", 5, "normal", lambda: named("short")))
    await _wait_for_queue(scheduler, 2)
    release.set()
    await asyncio.gather(first_task, long_task, short_task)
    await scheduler.stop()
    assert seen == ["first", "short", "long"]


@pytest.mark.asyncio
async def test_shortest_aging_serves_overdue_oldest_job_before_fresh_short_job() -> None:
    scheduler = TokenAwareScheduler(
        strategy="shortest_aging", workers=1, max_queue=10, max_wait_seconds=0.01
    )
    await scheduler.start()
    started = asyncio.Event()
    release = asyncio.Event()
    seen: list[str] = []

    async def first() -> str:
        seen.append("first")
        started.set()
        await release.wait()
        return "first"

    async def named(name: str) -> str:
        seen.append(name)
        return name

    first_task = asyncio.create_task(scheduler.submit("first", 100, "normal", first))
    await started.wait()
    long_task = asyncio.create_task(
        scheduler.submit("long", 1000, "normal", lambda: named("long"))
    )
    await _wait_for_queue(scheduler, 1)
    await asyncio.sleep(0.02)
    short_task = asyncio.create_task(
        scheduler.submit("short", 5, "normal", lambda: named("short"))
    )
    await _wait_for_queue(scheduler, 2)
    release.set()
    await asyncio.gather(first_task, long_task, short_task)
    await scheduler.stop()

    assert seen == ["first", "long", "short"]


@pytest.mark.asyncio
async def test_quota_fair_scheduler_rotates_to_long_lane() -> None:
    scheduler = TokenAwareScheduler(
        strategy="quota_fair",
        workers=1,
        max_queue=10,
        fair_short_token_threshold=100,
        fair_short_quota=2,
    )
    await scheduler.start()
    started = asyncio.Event()
    release = asyncio.Event()
    seen: list[str] = []

    async def first() -> str:
        seen.append("first")
        started.set()
        await release.wait()
        return "first"

    async def named(name: str) -> str:
        seen.append(name)
        return name

    first_task = asyncio.create_task(scheduler.submit("first", 1000, "normal", first))
    await started.wait()
    handles = [
        await scheduler.enqueue("s1", 10, "normal", lambda: named("s1")),
        await scheduler.enqueue("s2", 20, "normal", lambda: named("s2")),
        await scheduler.enqueue("s3", 30, "normal", lambda: named("s3")),
        await scheduler.enqueue("s4", 40, "normal", lambda: named("s4")),
        await scheduler.enqueue("l1", 1000, "normal", lambda: named("l1")),
        await scheduler.enqueue("l2", 1100, "normal", lambda: named("l2")),
    ]
    release.set()
    await first_task
    await asyncio.gather(*(handle.result() for handle in handles))
    await scheduler.stop()

    assert seen == ["first", "s1", "s2", "l1", "s3", "s4", "l2"]
