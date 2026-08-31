from inferpilot.app import create_app
from inferpilot.backend.transformers import TransformersBackend
from inferpilot.config import Settings


def test_transformers_backend_is_selected_without_loading_model() -> None:
    settings = Settings(
        backend_type="transformers",
        default_model="qwen3-0.6b",
        transformers_model_id="Qwen/Qwen3-0.6B",
    )
    app = create_app(settings)
    backend = app.state.service.backends["qwen3-0.6b"]
    assert isinstance(backend, TransformersBackend)
    assert backend.model_id == "Qwen/Qwen3-0.6B"
    assert backend.device == "auto"
