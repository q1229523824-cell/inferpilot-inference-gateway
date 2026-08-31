from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from inferpilot.models import ChatCompletionRequest


class BackendUnavailable(RuntimeError):
    """The selected model backend cannot currently serve the request."""


@dataclass(frozen=True, slots=True)
class BackendResult:
    text: str
    prompt_tokens: int
    completion_tokens: int
    finish_reason: str = "stop"
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class BackendStreamChunk:
    """Backend-neutral stream event.

    Content events may arrive many times. The final event carries the finish
    reason and, when the upstream provides it, exact token usage.
    """

    content: str = ""
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    finish_reason: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class InferenceBackend(ABC):
    name: str
    model_name: str

    @abstractmethod
    async def generate(self, request: ChatCompletionRequest) -> BackendResult:
        raise NotImplementedError

    async def stream(self, request: ChatCompletionRequest) -> AsyncIterator[BackendStreamChunk]:
        """Fallback streaming contract for backends without native token streaming."""

        result = await self.generate(request)
        for token in result.text.split(" "):
            if token:
                yield BackendStreamChunk(content=f"{token} ")
        yield BackendStreamChunk(
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            finish_reason=result.finish_reason,
            metadata=result.metadata,
        )

    async def startup(self) -> None:
        """Optional expensive initialization hook, called during app startup."""

        return None

    async def health(self) -> bool:
        return True

    async def shutdown(self) -> None:
        """Optional resource cleanup hook, called during app shutdown."""

        return None

    async def metrics(self) -> dict[str, Any]:
        return {}
