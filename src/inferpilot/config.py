from __future__ import annotations

import os
from dataclasses import dataclass


def _as_bool(value: str, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True, slots=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 8000
    api_keys: tuple[str, ...] = ("dev-key",)
    default_model: str = "mock-gpt"
    backend_type: str = "mock"
    models_config_path: str | None = None
    transformers_model_id: str = "Qwen/Qwen3-0.6B"
    transformers_device: str = "auto"
    vllm_base_url: str = "http://127.0.0.1:8001"
    vllm_upstream_model: str | None = None
    vllm_api_key: str | None = None
    scheduler_strategy: str = "fifo"
    scheduler_workers: int = 1
    scheduler_max_queue: int = 64
    scheduler_max_wait_seconds: float = 2.0
    scheduler_fair_short_token_threshold: int = 768
    scheduler_fair_short_quota: int = 3
    admission_max_tokens: int = 32_768
    admission_max_request_tokens: int = 8_192
    admission_max_requests: int = 64
    rate_limit_per_second: float = 20.0
    rate_limit_burst: int = 40
    rate_limit_backend: str = "memory"
    redis_url: str = "redis://127.0.0.1:6379/0"
    request_timeout_seconds: float = 30.0
    mock_delay_seconds: float = 0.005

    @classmethod
    def from_env(cls) -> "Settings":
        defaults = cls()
        raw_keys = os.getenv("INFERPILOT_API_KEYS", "dev-key")
        keys = tuple(key.strip() for key in raw_keys.split(",") if key.strip())
        return cls(
            host=os.getenv("INFERPILOT_HOST", defaults.host),
            port=int(os.getenv("INFERPILOT_PORT", str(defaults.port))),
            api_keys=keys,
            default_model=os.getenv("INFERPILOT_DEFAULT_MODEL", defaults.default_model),
            backend_type=os.getenv("INFERPILOT_BACKEND", defaults.backend_type),
            models_config_path=os.getenv("INFERPILOT_MODELS_CONFIG") or None,
            transformers_model_id=os.getenv(
                "INFERPILOT_TRANSFORMERS_MODEL_ID", defaults.transformers_model_id
            ),
            transformers_device=os.getenv("INFERPILOT_TRANSFORMERS_DEVICE", defaults.transformers_device),
            vllm_base_url=os.getenv("INFERPILOT_VLLM_BASE_URL", defaults.vllm_base_url),
            vllm_upstream_model=os.getenv("INFERPILOT_VLLM_UPSTREAM_MODEL") or None,
            vllm_api_key=os.getenv("INFERPILOT_VLLM_API_KEY") or None,
            scheduler_strategy=os.getenv("INFERPILOT_SCHEDULER", defaults.scheduler_strategy),
            scheduler_workers=int(os.getenv("INFERPILOT_WORKERS", str(defaults.scheduler_workers))),
            scheduler_max_queue=int(os.getenv("INFERPILOT_MAX_QUEUE", str(defaults.scheduler_max_queue))),
            scheduler_max_wait_seconds=float(
                os.getenv(
                    "INFERPILOT_SCHEDULER_MAX_WAIT_SECONDS",
                    str(defaults.scheduler_max_wait_seconds),
                )
            ),
            scheduler_fair_short_token_threshold=int(
                os.getenv(
                    "INFERPILOT_FAIR_SHORT_TOKEN_THRESHOLD",
                    str(defaults.scheduler_fair_short_token_threshold),
                )
            ),
            scheduler_fair_short_quota=int(
                os.getenv(
                    "INFERPILOT_FAIR_SHORT_QUOTA",
                    str(defaults.scheduler_fair_short_quota),
                )
            ),
            admission_max_tokens=int(os.getenv("INFERPILOT_MAX_ADMISSION_TOKENS", str(defaults.admission_max_tokens))),
            admission_max_request_tokens=int(
                os.getenv("INFERPILOT_MAX_REQUEST_TOKENS", str(defaults.admission_max_request_tokens))
            ),
            admission_max_requests=int(os.getenv("INFERPILOT_MAX_REQUESTS", str(defaults.admission_max_requests))),
            rate_limit_per_second=float(os.getenv("INFERPILOT_RATE_PER_SECOND", str(defaults.rate_limit_per_second))),
            rate_limit_burst=int(os.getenv("INFERPILOT_RATE_BURST", str(defaults.rate_limit_burst))),
            rate_limit_backend=os.getenv("INFERPILOT_RATE_LIMIT_BACKEND", defaults.rate_limit_backend),
            redis_url=os.getenv("INFERPILOT_REDIS_URL", defaults.redis_url),
            request_timeout_seconds=float(
                os.getenv("INFERPILOT_REQUEST_TIMEOUT_SECONDS", str(defaults.request_timeout_seconds))
            ),
            mock_delay_seconds=float(os.getenv("INFERPILOT_MOCK_DELAY_SECONDS", str(defaults.mock_delay_seconds))),
        )
