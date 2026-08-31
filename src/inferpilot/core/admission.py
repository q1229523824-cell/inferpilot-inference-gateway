from __future__ import annotations

import asyncio
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class AdmissionDecision:
    admitted: bool
    reason: str | None = None
    retry_after_seconds: float | None = None


class AdmissionController:
    """Protect the backend with a bounded request and token reservation budget."""

    def __init__(self, max_tokens: int, max_request_tokens: int, max_requests: int) -> None:
        self.max_tokens = max_tokens
        self.max_request_tokens = max_request_tokens
        self.max_requests = max_requests
        self._reserved_tokens = 0
        self._reservations: dict[str, int] = {}
        self._lock = asyncio.Lock()

    @property
    def reserved_tokens(self) -> int:
        return self._reserved_tokens

    @property
    def active_requests(self) -> int:
        return len(self._reservations)

    async def admit(self, request_id: str, estimated_tokens: int) -> AdmissionDecision:
        if estimated_tokens > self.max_request_tokens:
            return AdmissionDecision(False, "request_token_budget_exceeded", 0.0)
        async with self._lock:
            if request_id in self._reservations:
                return AdmissionDecision(False, "duplicate_request_id", 0.0)
            if len(self._reservations) >= self.max_requests:
                return AdmissionDecision(False, "active_request_limit", 0.25)
            if self._reserved_tokens + estimated_tokens > self.max_tokens:
                return AdmissionDecision(False, "token_budget_exceeded", 0.25)
            self._reservations[request_id] = estimated_tokens
            self._reserved_tokens += estimated_tokens
            return AdmissionDecision(True)

    async def release(self, request_id: str) -> None:
        async with self._lock:
            tokens = self._reservations.pop(request_id, 0)
            self._reserved_tokens = max(0, self._reserved_tokens - tokens)
