from __future__ import annotations

import argparse
import json
from pathlib import Path

import httpx
import pytest

from inferpilot.app import create_app
from inferpilot.benchmark import (
    Sample,
    WorkloadCase,
    _arrival_trace_sha256,
    _scheduled_cases,
    load_workload,
    run_matrix,
    summarize,
)
from inferpilot.config import Settings


def test_load_workload_and_summary(tmp_path: Path) -> None:
    path = tmp_path / "workload.jsonl"
    path.write_text(
        json.dumps(
            {
                "name": "short",
                "seed": "测试",
                "target_input_tokens": 8,
                "max_tokens": 4,
                "priority": "high",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    cases = load_workload(path)
    assert cases[0].name == "short"
    assert len(cases[0].prompt) == 8

    samples = [
        Sample("short", 2, 10, 1, 3, 2, 4, 3, 200, None, True),
        Sample("short", 2, 30, 5, 10, 5, 4, 3, 429, "rate_limited", False),
    ]
    result = summarize(samples, elapsed_seconds=1)
    assert result["requests"] == 2
    assert result["successes"] == 1
    assert result["error_rate"] == 0.5
    assert result["error_codes"] == {"rate_limited": 1}
    assert result["output_tokens_per_second"] == 6


def test_arrival_trace_is_shuffled_and_reproducible() -> None:
    cases = [
        # Prompts are irrelevant here; names make the trace easy to inspect.
        WorkloadCase("short", "s", 1, 1),
        WorkloadCase("long", "l", 1, 1),
    ]
    first = _scheduled_cases(cases, requests_per_case=8, seed=7)
    repeated = _scheduled_cases(cases, requests_per_case=8, seed=7)
    different = _scheduled_cases(cases, requests_per_case=8, seed=8)

    assert [case.name for case in first] == [case.name for case in repeated]
    assert _arrival_trace_sha256(first) == _arrival_trace_sha256(repeated)
    assert _arrival_trace_sha256(first) != _arrival_trace_sha256(different)
    assert [case.name for case in first] != ["short"] * 8 + ["long"] * 8


@pytest.mark.asyncio
async def test_stream_benchmark_matrix_writes_reproducible_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workload = tmp_path / "workload.jsonl"
    workload.write_text(
        '{"name":"tiny","seed":"x","target_input_tokens":8,"max_tokens":4}\n',
        encoding="utf-8",
    )
    output = tmp_path / "reports"
    app = create_app(
        Settings(
            api_keys=("test-key",),
            rate_limit_per_second=100,
            rate_limit_burst=100,
            mock_delay_seconds=0,
        )
    )

    original_client = httpx.AsyncClient

    def app_client(*args, **kwargs):
        if "transport" not in kwargs:
            kwargs["transport"] = httpx.ASGITransport(app=app)
            kwargs["base_url"] = "http://gateway"
        return original_client(*args, **kwargs)

    monkeypatch.setattr("inferpilot.benchmark.httpx.AsyncClient", app_client)
    monkeypatch.setattr("inferpilot.benchmark._gpu_snapshot", lambda: [])
    args = argparse.Namespace(
        url="http://gateway/v1/chat/completions",
        metrics_url="http://gateway/metrics",
        health_url="http://gateway/health/ready",
        model="mock-gpt",
        prompt="unused",
        max_tokens=4,
        workload=str(workload),
        requests=2,
        requests_per_case=2,
        concurrency=1,
        concurrencies="1,2",
        stream=True,
        timeout=5.0,
        api_key="test-key",
        output_dir=str(output),
        run_name="fixed-run",
        variant="mock-control",
        seed=20260831,
        warmup_requests_per_case=1,
    )

    async with app.router.lifespan_context(app):
        artifact = await run_matrix(args)

    assert [item["concurrency"] for item in artifact["results"]] == [1, 2]
    assert all(item["summary"]["successes"] == 2 for item in artifact["results"])
    assert artifact["manifest"]["arrival_seed"] == 20260831
    assert artifact["manifest"]["variant"] == "mock-control"
    assert artifact["manifest"]["warmup_requests_per_case"] == 1
    assert len({item["arrival_trace_sha256"] for item in artifact["results"]}) == 1
    assert all(
        item["gateway_before"]["scheduler"]["strategy"] == "fifo"
        for item in artifact["results"]
    )
    run_dir = output / "fixed-run"
    assert (run_dir / "summary.json").is_file()
    assert len((run_dir / "samples.jsonl").read_text(encoding="utf-8").splitlines()) == 4
    assert "inferpilot_requests_total" in (run_dir / "prometheus.txt").read_text(encoding="utf-8")
