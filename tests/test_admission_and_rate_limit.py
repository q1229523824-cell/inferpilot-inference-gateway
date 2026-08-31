import asyncio

import pytest

from inferpilot.core.admission import AdmissionController
from inferpilot.core.rate_limit import InMemoryRateLimiter


@pytest.mark.asyncio
async def test_admission_releases_reserved_budget() -> None:
    controller = AdmissionController(max_tokens=10, max_request_tokens=8, max_requests=2)
    assert (await controller.admit("a", 6)).admitted
    rejected = await controller.admit("b", 5)
    assert not rejected.admitted
    assert rejected.reason == "token_budget_exceeded"
    await controller.release("a")
    assert (await controller.admit("b", 5)).admitted
    assert controller.reserved_tokens == 5


@pytest.mark.asyncio
async def test_admission_rejects_oversized_request() -> None:
    controller = AdmissionController(max_tokens=100, max_request_tokens=8, max_requests=2)
    decision = await controller.admit("a", 9)
    assert not decision.admitted
    assert decision.reason == "request_token_budget_exceeded"


@pytest.mark.asyncio
async def test_rate_limiter_burst_then_refill() -> None:
    limiter = InMemoryRateLimiter(rate_per_second=100, burst=2)
    assert (await limiter.allow("tenant"))[0]
    assert (await limiter.allow("tenant"))[0]
    allowed, retry_after = await limiter.allow("tenant")
    assert not allowed
    assert retry_after > 0
    await asyncio.sleep(0.02)
    assert (await limiter.allow("tenant"))[0]
