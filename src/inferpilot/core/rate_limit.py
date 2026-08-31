from __future__ import annotations

import asyncio
import hashlib
import time
from dataclasses import dataclass


@dataclass(slots=True)
class _Bucket:
    tokens: float
    updated_at: float


class InMemoryRateLimiter:
    """Process-local token bucket; replace with Redis for multi-worker deployments."""

    def __init__(self, rate_per_second: float, burst: int) -> None:
        self.rate_per_second = max(rate_per_second, 0.0)
        self.burst = max(burst, 1)
        self._buckets: dict[str, _Bucket] = {}
        self._lock = asyncio.Lock()

    async def allow(self, key: str, cost: float = 1.0) -> tuple[bool, float]:
        now = time.monotonic()
        async with self._lock:
            bucket = self._buckets.setdefault(key, _Bucket(float(self.burst), now))
            bucket.tokens = min(self.burst, bucket.tokens + (now - bucket.updated_at) * self.rate_per_second)
            bucket.updated_at = now
            if bucket.tokens >= cost:
                bucket.tokens -= cost
                return True, 0.0
            if self.rate_per_second <= 0:
                return False, 1.0
            return False, max((cost - bucket.tokens) / self.rate_per_second, 0.01)

    async def ping(self) -> bool:
        return True

    async def close(self) -> None:
        return None


_REDIS_TOKEN_BUCKET_LUA = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local rate = tonumber(ARGV[2])
local burst = tonumber(ARGV[3])
local cost = tonumber(ARGV[4])
local tokens = tonumber(redis.call('HGET', key, 'tokens') or burst)
local updated = tonumber(redis.call('HGET', key, 'updated') or now)
tokens = math.min(burst, tokens + (now - updated) * rate)
local allowed = 0
local retry = 0
if tokens >= cost then
  tokens = tokens - cost
  allowed = 1
elseif rate > 0 then
  retry = (cost - tokens) / rate
else
  retry = 1
end
redis.call('HSET', key, 'tokens', tokens, 'updated', now)
redis.call('EXPIRE', key, math.ceil(burst / math.max(rate, 0.001)) + 2)
return {allowed, retry}
"""


class RedisRateLimiter:
    """Redis-backed token bucket with an atomic Lua update."""

    def __init__(self, url: str, rate_per_second: float, burst: int, prefix: str = "inferpilot:ratelimit") -> None:
        try:
            import redis.asyncio as redis
        except ImportError as exc:  # pragma: no cover - dependency is part of the runtime package
            raise RuntimeError("RedisRateLimiter requires the redis package") from exc
        self.rate_per_second = max(rate_per_second, 0.0)
        self.burst = max(burst, 1)
        self.prefix = prefix
        self.client = redis.from_url(url, decode_responses=True)

    def _key(self, identity: str) -> str:
        digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()
        return f"{self.prefix}:{digest}"

    async def allow(self, key: str, cost: float = 1.0) -> tuple[bool, float]:
        result = await self.client.eval(
            _REDIS_TOKEN_BUCKET_LUA,
            1,
            self._key(key),
            time.time(),
            self.rate_per_second,
            self.burst,
            cost,
        )
        return bool(int(result[0])), float(result[1])

    async def ping(self) -> bool:
        return bool(await self.client.ping())

    async def close(self) -> None:
        await self.client.aclose()
