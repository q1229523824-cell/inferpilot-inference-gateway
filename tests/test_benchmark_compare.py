from __future__ import annotations

import json
import statistics
from dataclasses import asdict
from pathlib import Path

import pytest

from inferpilot.benchmark import Sample
from inferpilot.benchmark_compare import (
    compare_runs,
    compare_variants,
    render_markdown,
    render_matrix_markdown,
)


def _write_run(root: Path, name: str, trace: str, latencies: tuple[float, float]) -> None:
    run_dir = root / name
    run_dir.mkdir()
    samples = [
        Sample("short", 8, latencies[0], 1, 2, 1, 8, 4, 200, None, True),
        Sample(
            "medium",
            8,
            statistics.mean(latencies),
            1.5,
            2.5,
            1,
            12,
            6,
            200,
            None,
            True,
        ),
        Sample("long", 8, latencies[1], 2, 3, 1, 16, 8, 200, None, True),
    ]
    artifact = {
        "manifest": {
            "model": "model",
            "stream": True,
            "concurrencies": [8],
            "requests_per_case": 1,
            "workload_sha256": "workload",
            "warmup_requests_per_case": 1,
        },
        "results": [
            {
                "concurrency": 8,
                "arrival_trace_sha256": trace,
                "summary": {"elapsed_seconds": 1, "latency_p95_ms": max(latencies)},
            }
        ],
    }
    (run_dir / "summary.json").write_text(json.dumps(artifact), encoding="utf-8")
    (run_dir / "samples.jsonl").write_text(
        "\n".join(json.dumps(asdict(sample)) for sample in samples) + "\n", encoding="utf-8"
    )


def test_compare_runs_reports_scheduler_tradeoff(tmp_path: Path) -> None:
    _write_run(tmp_path, "fifo-r1", "same-trace", (100, 200))
    _write_run(tmp_path, "shortest-r1", "same-trace", (50, 300))

    result = compare_runs(tmp_path, "fifo", "shortest")

    assert result["verdict"] == "tradeoff_shorter_requests_win_long_requests_lose"
    assert result["comparisons"][0]["by_case"]["short"]["latency_p95_change_percent"] == -50
    assert "not a global latency improvement" in render_markdown(result)


def test_compare_runs_rejects_unmatched_arrival_trace(tmp_path: Path) -> None:
    _write_run(tmp_path, "fifo-r1", "first", (100, 200))
    _write_run(tmp_path, "shortest-r1", "different", (50, 300))

    with pytest.raises(ValueError, match="arrival trace mismatch"):
        compare_runs(tmp_path, "fifo", "shortest")


def test_compare_variants_builds_matrix(tmp_path: Path) -> None:
    _write_run(tmp_path, "fifo-r1", "same", (100, 200))
    _write_run(tmp_path, "shortest-r1", "same", (50, 300))
    _write_run(tmp_path, "aging-r1", "same", (80, 220))

    result = compare_variants(tmp_path, ["fifo", "shortest", "aging"])

    assert len(result["rows"]) == 3
    assert {row["variant"] for row in result["rows"]} == {"fifo", "shortest", "aging"}
    assert "scheduler comparison matrix" in render_matrix_markdown(result)
