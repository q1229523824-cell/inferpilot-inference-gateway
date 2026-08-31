from __future__ import annotations

import math

from inferpilot.models import ChatCompletionRequest


def estimate_tokens(text: str) -> int:
    """A deterministic, conservative tokenizer-free estimate for admission control.

    It is intentionally not presented as model-token accounting. CJK characters are
    counted individually; runs of non-whitespace Latin text are approximated at four
    characters per token.
    """

    if not text:
        return 1
    tokens = 0
    latin_run = 0
    for char in text:
        if ord(char) > 127:
            if latin_run:
                tokens += math.ceil(latin_run / 4)
                latin_run = 0
            tokens += 1
        elif char.isspace():
            if latin_run:
                tokens += math.ceil(latin_run / 4)
                latin_run = 0
        else:
            latin_run += 1
    if latin_run:
        tokens += math.ceil(latin_run / 4)
    return max(tokens, 1)


def estimate_prompt_tokens(request: ChatCompletionRequest) -> int:
    return sum(estimate_tokens(f"{message.role}: {message.content or ''}") for message in request.messages)


def estimate_request_tokens(request: ChatCompletionRequest) -> int:
    return estimate_prompt_tokens(request) + request.max_tokens
