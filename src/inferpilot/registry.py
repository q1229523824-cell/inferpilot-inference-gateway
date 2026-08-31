from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from inferpilot.backend.base import InferenceBackend
from inferpilot.backend.mock import MockBackend
from inferpilot.backend.transformers import TransformersBackend
from inferpilot.backend.vllm import VLLMBackend
from inferpilot.config import Settings


class ModelConfigError(ValueError):
    """A model registry file is missing, invalid, or internally inconsistent."""


class ModelSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    backend: Literal["mock", "transformers", "vllm"]
    model_id: str | None = None
    base_url: str | None = None
    upstream_model: str | None = None
    device: str | int = "auto"
    timeout_seconds: float = Field(default=60.0, gt=0)
    delay_seconds: float = Field(default=0.005, ge=0)
    api_key_env: str | None = None

    @model_validator(mode="after")
    def validate_backend_fields(self) -> "ModelSpec":
        if self.backend == "transformers" and not self.model_id:
            raise ValueError("transformers backend requires model_id")
        if self.backend == "vllm" and not self.base_url:
            raise ValueError("vllm backend requires base_url")
        return self


class ModelRegistryDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    models: dict[str, ModelSpec]

    @model_validator(mode="after")
    def validate_models(self) -> "ModelRegistryDocument":
        if not self.models:
            raise ValueError("models must contain at least one model")
        for name in self.models:
            if not name.strip():
                raise ValueError("model names must not be blank")
        return self


def load_registry(path: str | Path) -> ModelRegistryDocument:
    registry_path = Path(path).expanduser()
    try:
        raw = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ModelConfigError(f"model registry does not exist: {registry_path}") from exc
    except (OSError, yaml.YAMLError) as exc:
        raise ModelConfigError(f"could not read model registry {registry_path}: {exc}") from exc
    try:
        return ModelRegistryDocument.model_validate(raw)
    except Exception as exc:
        raise ModelConfigError(f"invalid model registry {registry_path}: {exc}") from exc


def _backend_from_spec(name: str, spec: ModelSpec) -> InferenceBackend:
    if spec.backend == "mock":
        return MockBackend(model_name=name, delay_seconds=spec.delay_seconds)
    if spec.backend == "transformers":
        assert spec.model_id is not None
        return TransformersBackend(model_name=name, model_id=spec.model_id, device=spec.device)
    assert spec.base_url is not None
    api_key = os.getenv(spec.api_key_env) if spec.api_key_env else None
    return VLLMBackend(
        model_name=name,
        base_url=spec.base_url,
        upstream_model=spec.upstream_model or name,
        timeout_seconds=spec.timeout_seconds,
        api_key=api_key,
    )


def build_backends(settings: Settings) -> dict[str, InferenceBackend]:
    """Build the model registry while preserving the single-backend env fallback."""

    if settings.models_config_path:
        document = load_registry(settings.models_config_path)
        return {name: _backend_from_spec(name, spec) for name, spec in document.models.items()}

    if settings.backend_type == "mock":
        backend = MockBackend.from_settings(settings)
    elif settings.backend_type == "transformers":
        backend = TransformersBackend(
            model_name=settings.default_model,
            model_id=settings.transformers_model_id,
            device=settings.transformers_device,
        )
    elif settings.backend_type == "vllm":
        backend = VLLMBackend(
            model_name=settings.default_model,
            base_url=settings.vllm_base_url,
            upstream_model=settings.vllm_upstream_model or settings.default_model,
            timeout_seconds=settings.request_timeout_seconds,
            api_key=settings.vllm_api_key,
        )
    else:
        raise ModelConfigError(f"unsupported INFERPILOT_BACKEND: {settings.backend_type}")
    return {backend.model_name: backend}
