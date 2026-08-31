from inferpilot.core.token_budget import (
    estimate_prompt_tokens,
    estimate_request_tokens,
    estimate_tokens,
)
from inferpilot.models import ChatCompletionRequest


def test_token_estimate_is_deterministic_and_nonzero() -> None:
    assert estimate_tokens("") == 1
    assert estimate_tokens("abcd") == 1
    assert estimate_tokens("中文") == 2
    assert estimate_tokens("abcd 中文") >= 3


def test_request_budget_includes_max_output_tokens() -> None:
    request = ChatCompletionRequest(
        model="mock-gpt",
        messages=[{"role": "user", "content": "hello"}],
        max_tokens=32,
    )
    assert estimate_request_tokens(request) == estimate_prompt_tokens(request) + 32
