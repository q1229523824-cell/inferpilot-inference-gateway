from __future__ import annotations

from pathlib import Path

import pytest

from inferpilot.backend.mock import MockBackend
from inferpilot.backend.transformers import TransformersBackend
from inferpilot.backend.vllm import VLLMBackend
from inferpilot.config import Settings
from inferpilot.registry import ModelConfigError, build_backends, load_registry


def test_yaml_registry_builds_multiple_backend_types(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("UPSTREAM_SECRET", "secret-value")
    registry = tmp_path / "models.yaml"
    registry.write_text(
        """
version: 1
models:
  demo:
    backend: mock
    delay_seconds: 0
  local-qwen:
    backend: transformers
    model_id: Qwen/Qwen3-0.6B
    device: cpu
  remote-qwen:
    backend: vllm
    base_url: http://vllm:8000
    upstream_model: Qwen/Qwen3-0.6B
    api_key_env: UPSTREAM_SECRET
""".strip(),
        encoding="utf-8",
    )

    backends = build_backends(Settings(models_config_path=str(registry)))

    assert isinstance(backends["demo"], MockBackend)
    assert isinstance(backends["local-qwen"], TransformersBackend)
    assert isinstance(backends["remote-qwen"], VLLMBackend)
    remote = backends["remote-qwen"]
    assert remote.upstream_model == "Qwen/Qwen3-0.6B"
    assert remote.api_key == "secret-value"


def test_registry_rejects_missing_backend_fields(tmp_path: Path) -> None:
    registry = tmp_path / "invalid.yaml"
    registry.write_text("version: 1\nmodels:\n  broken:\n    backend: vllm\n", encoding="utf-8")

    with pytest.raises(ModelConfigError, match="requires base_url"):
        load_registry(registry)


def test_legacy_vllm_env_settings_still_build_one_backend() -> None:
    backends = build_backends(
        Settings(
            backend_type="vllm",
            default_model="public-alias",
            vllm_base_url="http://127.0.0.1:9000",
            vllm_upstream_model="real-model",
        )
    )

    backend = backends["public-alias"]
    assert isinstance(backend, VLLMBackend)
    assert backend.upstream_model == "real-model"
