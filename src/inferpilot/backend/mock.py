from __future__ import annotations

import asyncio

from inferpilot.backend.base import BackendResult, InferenceBackend
from inferpilot.config import Settings
from inferpilot.core.token_budget import estimate_prompt_tokens, estimate_tokens
from inferpilot.models import ChatCompletionRequest


class MockBackend(InferenceBackend):
    """Deterministic backend for local tests and gateway demonstrations."""

    name = "mock"

    def __init__(self, model_name: str = "mock-gpt", delay_seconds: float = 0.005) -> None:
        self.model_name = model_name
        self.delay_seconds = max(delay_seconds, 0.0)

    @classmethod
    def from_settings(cls, settings: Settings) -> "MockBackend":
        return cls(settings.default_model, settings.mock_delay_seconds)

    async def generate(self, request: ChatCompletionRequest) -> BackendResult:
        if self.delay_seconds:
            await asyncio.sleep(self.delay_seconds)
        last_user = next(
            (message.content for message in reversed(request.messages) if message.role == "user"),
            "",
        )
        text = f"Mock response for: {last_user or 'empty prompt'}"
        return BackendResult(
            text=text,
            prompt_tokens=estimate_prompt_tokens(request),
            completion_tokens=estimate_tokens(text),
            metadata={"deterministic": True},
        )
