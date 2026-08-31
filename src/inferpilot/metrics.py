from __future__ import annotations

import time
from typing import Any

from prometheus_client import (
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)


class _GpuMonitor:
    """Best-effort NVML sampler; CPU-only hosts remain healthy with availability=0."""

    def __init__(self, registry: CollectorRegistry) -> None:
        self.available = Gauge(
            "inferpilot_gpu_available",
            "Whether NVML GPU metrics are currently available",
            registry=registry,
        )
        self.memory_total = Gauge(
            "inferpilot_gpu_memory_total_bytes",
            "Total GPU memory",
            ["gpu", "name"],
            registry=registry,
        )
        self.memory_used = Gauge(
            "inferpilot_gpu_memory_used_bytes",
            "Used GPU memory",
            ["gpu", "name"],
            registry=registry,
        )
        self.utilization = Gauge(
            "inferpilot_gpu_utilization_ratio",
            "GPU utilization from zero to one",
            ["gpu", "name"],
            registry=registry,
        )
        self._nvml: Any | None = None
        self._last_refresh = 0.0
        try:
            import pynvml

            pynvml.nvmlInit()
            self._nvml = pynvml
            self.available.set(1)
        except Exception:
            self.available.set(0)

    def refresh(self, min_interval_seconds: float = 5.0) -> None:
        now = time.monotonic()
        if now - self._last_refresh < min_interval_seconds:
            return
        self._last_refresh = now
        if self._nvml is None:
            self.available.set(0)
            return
        try:
            count = self._nvml.nvmlDeviceGetCount()
            for index in range(count):
                handle = self._nvml.nvmlDeviceGetHandleByIndex(index)
                raw_name = self._nvml.nvmlDeviceGetName(handle)
                name = raw_name.decode() if isinstance(raw_name, bytes) else str(raw_name)
                memory = self._nvml.nvmlDeviceGetMemoryInfo(handle)
                utilization = self._nvml.nvmlDeviceGetUtilizationRates(handle)
                labels = {"gpu": str(index), "name": name}
                self.memory_total.labels(**labels).set(memory.total)
                self.memory_used.labels(**labels).set(memory.used)
                self.utilization.labels(**labels).set(utilization.gpu / 100)
            self.available.set(1)
        except Exception:
            self.available.set(0)


class Metrics:
    def __init__(self) -> None:
        self.registry = CollectorRegistry(auto_describe=True)
        self.requests = Counter(
            "inferpilot_requests_total", "Total gateway requests", ["model", "status"], registry=self.registry
        )
        self.request_latency = Histogram(
            "inferpilot_request_latency_seconds", "End-to-end request latency", ["model"], registry=self.registry
        )
        self.ttft = Histogram(
            "inferpilot_ttft_seconds", "Time to first token or complete fallback", ["model"], registry=self.registry
        )
        self.tpot = Histogram(
            "inferpilot_tpot_seconds",
            "Mean time per output token after the first streamed token",
            ["model"],
            registry=self.registry,
        )
        self.queue_time = Histogram(
            "inferpilot_queue_time_seconds", "Time waiting for a scheduler worker", ["model"], registry=self.registry
        )
        self.tokens = Counter(
            "inferpilot_tokens_total", "Estimated or backend-reported tokens", ["model", "kind"], registry=self.registry
        )
        self.tenant_tokens = Counter(
            "inferpilot_tenant_tokens_total",
            "Backend-reported tokens by hashed tenant identifier",
            ["tenant", "model", "kind"],
            registry=self.registry,
        )
        self.stream_cancellations = Counter(
            "inferpilot_stream_cancellations_total",
            "Streaming requests cancelled by a downstream client",
            ["model"],
            registry=self.registry,
        )
        self.backend_ready = Gauge(
            "inferpilot_backend_ready",
            "Backend health by registered model",
            ["model", "backend"],
            registry=self.registry,
        )
        self.queue_size = Gauge("inferpilot_queue_size", "Current scheduler queue size", registry=self.registry)
        self.in_flight = Gauge("inferpilot_in_flight_requests", "Requests executing in a backend", registry=self.registry)
        self.reserved_tokens = Gauge(
            "inferpilot_reserved_tokens", "Admission-control token reservations", registry=self.registry
        )
        self._gpu = _GpuMonitor(self.registry)

    def refresh(self, queue_size: int, in_flight: int, reserved_tokens: int) -> None:
        self.queue_size.set(queue_size)
        self.in_flight.set(in_flight)
        self.reserved_tokens.set(reserved_tokens)
        self._gpu.refresh()

    def record_tenant_tokens(self, tenant: str, model: str, prompt: int, completion: int) -> None:
        self.tenant_tokens.labels(tenant, model, "prompt").inc(prompt)
        self.tenant_tokens.labels(tenant, model, "completion").inc(completion)

    def set_backend_health(self, model: str, backend: str, ready: bool) -> None:
        self.backend_ready.labels(model, backend).set(1 if ready else 0)

    def render(self) -> bytes:
        return generate_latest(self.registry)
