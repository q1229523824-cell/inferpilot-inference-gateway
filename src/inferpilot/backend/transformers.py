from __future__ import annotations

import asyncio
from typing import Any

from inferpilot.backend.base import BackendResult, BackendUnavailable, InferenceBackend
from inferpilot.core.token_budget import estimate_tokens
from inferpilot.models import ChatCompletionRequest


class TransformersBackend(InferenceBackend):
    """Lazy local Transformers adapter.

    Loading is deliberately lazy so importing InferPilot remains CPU/test friendly.
    The optional `[transformers]` extra is required only when this adapter is used.
    """

    name = "transformers"

    def __init__(
        self,
        model_name: str,
        model_id: str,
        device: str | int = "auto",
        max_input_chars: int = 32_000,
    ) -> None:
        self.model_name = model_name
        self.model_id = model_id
        self.device = device
        self.max_input_chars = max_input_chars
        self._pipeline: Any | None = None
        self._load_error: str | None = None

    def _load_sync(self) -> None:
        try:
            from transformers import pipeline

            resolved_device: str | int = self.device
            if resolved_device == "auto":
                import torch

                resolved_device = 0 if torch.cuda.is_available() else -1
            self._pipeline = pipeline("text-generation", model=self.model_id, device=resolved_device)
        except Exception as exc:  # dependency and model-download errors need one stable API error
            self._load_error = str(exc)
            raise BackendUnavailable(
                f"Transformers backend could not load {self.model_id}: {exc}"
            ) from exc

    @staticmethod
    def _plain_prompt(request: ChatCompletionRequest, limit: int) -> str:
        prompt = "\n".join(f"{message.role}: {message.content or ''}" for message in request.messages)
        return prompt[-limit:]

    def _prompt(self, request: ChatCompletionRequest) -> str:
        assert self._pipeline is not None
        tokenizer = getattr(self._pipeline, "tokenizer", None)
        messages = [message.model_dump(exclude_none=True) for message in request.messages]
        if tokenizer is not None and hasattr(tokenizer, "apply_chat_template"):
            try:
                prompt = tokenizer.apply_chat_template(
                    messages, tokenize=False, add_generation_prompt=True, enable_thinking=False
                )
            except (TypeError, ValueError):
                prompt = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
            return prompt[-self.max_input_chars :]
        return self._plain_prompt(request, self.max_input_chars)

    def _count_tokens(self, text: str) -> int:
        tokenizer = getattr(self._pipeline, "tokenizer", None)
        if tokenizer is None:
            return estimate_tokens(text)
        try:
            return max(1, len(tokenizer(text, add_special_tokens=False)["input_ids"]))
        except Exception:
            return estimate_tokens(text)

    async def startup(self) -> None:
        if self._pipeline is None:
            await asyncio.to_thread(self._load_sync)

    async def generate(self, request: ChatCompletionRequest) -> BackendResult:
        if self._pipeline is None:
            await asyncio.to_thread(self._load_sync)
        assert self._pipeline is not None
        prompt = self._prompt(request)

        def run_generation() -> list[dict[str, Any]]:
            from transformers import GenerationConfig

            generation_kwargs: dict[str, Any] = {
                "generation_config": GenerationConfig(
                    max_length=self._count_tokens(prompt) + request.max_tokens,
                    do_sample=request.temperature > 0,
                    # Neutral sampling values prevent model-level Qwen defaults
                    # from producing "ignored flag" warnings during greedy decode.
                    temperature=request.temperature if request.temperature > 0 else 1.0,
                    top_p=1.0,
                    top_k=50,
                ),
                "return_full_text": False,
                "clean_up_tokenization_spaces": False,
            }
            return self._pipeline(prompt, **generation_kwargs)

        try:
            outputs = await asyncio.to_thread(run_generation)
        except Exception as exc:
            raise BackendUnavailable(f"Transformers generation failed: {exc}") from exc
        text = str(outputs[0].get("generated_text", "")) if outputs else ""
        return BackendResult(
            text=text,
            prompt_tokens=self._count_tokens(prompt),
            completion_tokens=self._count_tokens(text),
        )

    async def health(self) -> bool:
        return self._pipeline is not None and self._load_error is None
