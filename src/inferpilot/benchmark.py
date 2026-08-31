from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import platform
import random
import statistics
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx


@dataclass(frozen=True, slots=True)
class WorkloadCase:
    name: str
    prompt: str
    target_input_tokens: int
    max_tokens: int
    priority: str = "normal"


@dataclass(frozen=True, slots=True)
class Sample:
    case: str
    concurrency: int
    latency_ms: float
    queue_time_ms: float | None
    ttft_ms: float | None
    tpot_ms: float | None
    prompt_tokens: int
    completion_tokens: int
    status_code: int
    error_code: str | None
    ok: bool


def _build_prompt(seed: str, target_input_tokens: int) -> str:
    """Build deterministic CJK-heavy text close to the gateway token heuristic."""

    if target_input_tokens <= 0:
        return seed
    unit = seed.strip() or "推理性能测试"
    repeats = (target_input_tokens // len(unit)) + 1
    return (unit * repeats)[:target_input_tokens]


def load_workload(path: str | Path) -> list[WorkloadCase]:
    workload_path = Path(path)
    cases: list[WorkloadCase] = []
    for line_number, line in enumerate(workload_path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        try:
            raw = json.loads(line)
            name = str(raw["name"])
            target = int(raw["target_input_tokens"])
            max_tokens = int(raw["max_tokens"])
            priority = str(raw.get("priority", "normal"))
            prompt = str(raw.get("prompt") or _build_prompt(str(raw.get("seed", name)), target))
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise ValueError(f"invalid workload line {line_number} in {workload_path}: {exc}") from exc
        if not name or target < 1 or max_tokens < 1 or priority not in {"low", "normal", "high"}:
            raise ValueError(f"invalid workload values on line {line_number} in {workload_path}")
        cases.append(WorkloadCase(name, prompt, target, max_tokens, priority))
    if not cases:
        raise ValueError(f"workload has no cases: {workload_path}")
    return cases


def _percentile(values: list[float], percentile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, round((percentile / 100) * (len(ordered) - 1)))
    return ordered[index]


def _usage(body: dict[str, Any]) -> tuple[int, int]:
    usage = body.get("usage") or {}
    try:
        return int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))
    except (TypeError, ValueError):
        return 0, 0


def _error_code(body: dict[str, Any], status_code: int) -> str | None:
    error = body.get("error") or {}
    if isinstance(error, dict) and error.get("code"):
        return str(error["code"])
    return None if 200 <= status_code < 300 else f"http_{status_code}"


async def _one_json(
    client: httpx.AsyncClient,
    url: str,
    model: str,
    case: WorkloadCase,
    api_key: str,
    concurrency: int,
) -> Sample:
    started = time.perf_counter()
    try:
        response = await client.post(
            url,
            headers={"X-API-Key": api_key},
            json={
                "model": model,
                "messages": [{"role": "user", "content": case.prompt}],
                "max_tokens": case.max_tokens,
                "priority": case.priority,
                "stream": False,
            },
        )
        latency_ms = (time.perf_counter() - started) * 1000
        try:
            body = response.json()
        except ValueError:
            body = {}
        prompt_tokens, completion_tokens = _usage(body)
        meta = body.get("inferpilot") or {}
        queue = _optional_float(meta.get("queue_time_ms"))
        ttft = _optional_float(meta.get("ttft_ms"))
        return Sample(
            case=case.name,
            concurrency=concurrency,
            latency_ms=latency_ms,
            queue_time_ms=queue,
            ttft_ms=ttft,
            tpot_ms=None,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            status_code=response.status_code,
            error_code=_error_code(body, response.status_code),
            ok=response.is_success,
        )
    except httpx.HTTPError as exc:
        return _transport_error(case, concurrency, started, exc)


async def _one_stream(
    client: httpx.AsyncClient,
    url: str,
    model: str,
    case: WorkloadCase,
    api_key: str,
    concurrency: int,
) -> Sample:
    started = time.perf_counter()
    first_content_at: float | None = None
    prompt_tokens = 0
    completion_tokens = 0
    queue_time: float | None = None
    error_code: str | None = None
    status_code = 0
    try:
        async with client.stream(
            "POST",
            url,
            headers={"X-API-Key": api_key},
            json={
                "model": model,
                "messages": [{"role": "user", "content": case.prompt}],
                "max_tokens": case.max_tokens,
                "priority": case.priority,
                "stream": True,
            },
        ) as response:
            status_code = response.status_code
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                raw = line[5:].strip()
                if not raw or raw == "[DONE]":
                    continue
                try:
                    body = json.loads(raw)
                except json.JSONDecodeError:
                    error_code = "invalid_sse_json"
                    continue
                if body.get("error"):
                    error_code = _error_code(body, status_code) or "stream_error"
                    continue
                for choice in body.get("choices") or []:
                    content = (choice.get("delta") or {}).get("content") or ""
                    if content and first_content_at is None:
                        first_content_at = time.perf_counter()
                current_prompt, current_completion = _usage(body)
                prompt_tokens = current_prompt or prompt_tokens
                completion_tokens = current_completion or completion_tokens
                meta = body.get("inferpilot") or {}
                queue_value = _optional_float(meta.get("queue_time_ms"))
                queue_time = queue_value if queue_value is not None else queue_time
        finished = time.perf_counter()
        latency_ms = (finished - started) * 1000
        ttft_ms = ((first_content_at or finished) - started) * 1000
        tpot_ms = (
            max(0.0, latency_ms - ttft_ms) / (completion_tokens - 1)
            if completion_tokens > 1
            else None
        )
        ok = 200 <= status_code < 300 and error_code is None
        return Sample(
            case=case.name,
            concurrency=concurrency,
            latency_ms=latency_ms,
            queue_time_ms=queue_time,
            ttft_ms=ttft_ms,
            tpot_ms=tpot_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            status_code=status_code,
            error_code=error_code or (None if ok else f"http_{status_code}"),
            ok=ok,
        )
    except httpx.HTTPError as exc:
        return _transport_error(case, concurrency, started, exc)


def _transport_error(case: WorkloadCase, concurrency: int, started: float, exc: Exception) -> Sample:
    return Sample(
        case=case.name,
        concurrency=concurrency,
        latency_ms=(time.perf_counter() - started) * 1000,
        queue_time_ms=None,
        ttft_ms=None,
        tpot_ms=None,
        prompt_tokens=0,
        completion_tokens=0,
        status_code=0,
        error_code=f"transport_{type(exc).__name__}",
        ok=False,
    )


def _optional_float(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def summarize(samples: list[Sample], elapsed_seconds: float, *, include_cases: bool = True) -> dict[str, Any]:
    latencies = [sample.latency_ms for sample in samples]
    queue_times = [sample.queue_time_ms for sample in samples if sample.queue_time_ms is not None]
    ttft_times = [sample.ttft_ms for sample in samples if sample.ttft_ms is not None]
    tpot_times = [sample.tpot_ms for sample in samples if sample.tpot_ms is not None]
    errors: dict[str, int] = {}
    for sample in samples:
        if sample.error_code:
            errors[sample.error_code] = errors.get(sample.error_code, 0) + 1
    result: dict[str, Any] = {
        "requests": len(samples),
        "successes": sum(sample.ok for sample in samples),
        "errors": sum(not sample.ok for sample in samples),
        "error_rate": round(sum(not sample.ok for sample in samples) / len(samples), 6) if samples else 0.0,
        "error_codes": errors,
        "elapsed_seconds": round(elapsed_seconds, 4),
        "qps": round(len(samples) / elapsed_seconds, 3) if elapsed_seconds else 0.0,
        "output_tokens_per_second": round(
            sum(sample.completion_tokens for sample in samples) / elapsed_seconds, 3
        ) if elapsed_seconds else 0.0,
        "latency_p50_ms": round(_percentile(latencies, 50), 3),
        "latency_p95_ms": round(_percentile(latencies, 95), 3),
        "latency_p99_ms": round(_percentile(latencies, 99), 3),
        "queue_p95_ms": round(_percentile(queue_times, 95), 3),
        "ttft_p95_ms": round(_percentile(ttft_times, 95), 3),
        "tpot_p95_ms": round(_percentile(tpot_times, 95), 3) if tpot_times else None,
        "latency_mean_ms": round(statistics.mean(latencies), 3) if latencies else 0.0,
        "prompt_tokens": sum(sample.prompt_tokens for sample in samples),
        "completion_tokens": sum(sample.completion_tokens for sample in samples),
    }
    cases = sorted({sample.case for sample in samples})
    result["by_case"] = {
        case: summarize(
            [sample for sample in samples if sample.case == case],
            elapsed_seconds,
            include_cases=False,
        )
        for case in cases
    } if include_cases and len(cases) > 1 else {}
    return result


def _scheduled_cases(
    cases: list[WorkloadCase], requests_per_case: int, seed: int
) -> list[WorkloadCase]:
    scheduled = [case for case in cases for _ in range(requests_per_case)]
    random.Random(seed).shuffle(scheduled)
    return scheduled


def _arrival_trace_sha256(cases: list[WorkloadCase]) -> str:
    trace = json.dumps([case.name for case in cases], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(trace.encode("utf-8")).hexdigest()


async def run_scenario(
    *,
    url: str,
    model: str,
    cases: list[WorkloadCase],
    requests_per_case: int,
    concurrency: int,
    timeout: float,
    api_key: str,
    stream: bool,
    seed: int = 20260831,
    warmup_requests_per_case: int = 0,
) -> tuple[dict[str, Any], list[Sample]]:
    if requests_per_case < 1 or concurrency < 1 or warmup_requests_per_case < 0:
        raise ValueError(
            "requests_per_case and concurrency must be positive; warmup must be non-negative"
        )
    scheduled_cases = _scheduled_cases(cases, requests_per_case, seed)
    warmup_cases = _scheduled_cases(cases, warmup_requests_per_case, seed - 1)
    samples: list[Sample] = []
    limits = httpx.Limits(max_connections=concurrency, max_keepalive_connections=concurrency)
    async with httpx.AsyncClient(limits=limits, timeout=timeout) as client:
        one = _one_stream if stream else _one_json
        for case in warmup_cases:
            warmup = await one(client, url, model, case, api_key, 1)
            if not warmup.ok:
                raise RuntimeError(
                    f"warmup failed for case={case.name}: "
                    f"status={warmup.status_code} error={warmup.error_code}"
                )

        semaphore = asyncio.Semaphore(concurrency)

        async def bounded(case: WorkloadCase) -> None:
            async with semaphore:
                samples.append(await one(client, url, model, case, api_key, concurrency))

        started = time.perf_counter()
        await asyncio.gather(*(bounded(case) for case in scheduled_cases))
        elapsed = time.perf_counter() - started
    return summarize(samples, elapsed), samples


async def run_matrix(args: argparse.Namespace) -> dict[str, Any]:
    workload_path = Path(args.workload) if args.workload else None
    if workload_path:
        cases = load_workload(workload_path)
    else:
        cases = [
            WorkloadCase(
                name="custom",
                prompt=args.prompt,
                target_input_tokens=max(1, len(args.prompt)),
                max_tokens=args.max_tokens,
            )
        ]
    concurrencies = _parse_concurrencies(args.concurrencies, args.concurrency)
    requests_per_case = args.requests_per_case
    if requests_per_case is None:
        requests_per_case = max(1, args.requests // len(cases))
    seed = getattr(args, "seed", 20260831)
    warmup_requests_per_case = getattr(args, "warmup_requests_per_case", 0)
    scheduled_cases = _scheduled_cases(cases, requests_per_case, seed)

    run_id = args.run_name or datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    manifest = _manifest(args, run_id, workload_path, cases, concurrencies, requests_per_case)
    results: list[dict[str, Any]] = []
    all_samples: list[Sample] = []
    for concurrency in concurrencies:
        gpu_before = _gpu_snapshot()
        gateway_before = await _json_snapshot(
            getattr(args, "health_url", None), args.api_key
        )
        summary, samples = await run_scenario(
            url=args.url,
            model=args.model,
            cases=cases,
            requests_per_case=requests_per_case,
            concurrency=concurrency,
            timeout=args.timeout,
            api_key=args.api_key,
            stream=args.stream,
            seed=seed,
            warmup_requests_per_case=warmup_requests_per_case,
        )
        results.append(
            {
                "concurrency": concurrency,
                "arrival_seed": seed,
                "arrival_trace_sha256": _arrival_trace_sha256(scheduled_cases),
                "summary": summary,
                "gpu_before": gpu_before,
                "gpu_after": _gpu_snapshot(),
                "gateway_before": gateway_before,
                "gateway_after": await _json_snapshot(
                    getattr(args, "health_url", None), args.api_key
                ),
            }
        )
        all_samples.extend(samples)

    artifact = {"manifest": manifest, "results": results}
    if args.output_dir:
        artifact["artifact_dir"] = str(
            await _write_artifacts(Path(args.output_dir), run_id, artifact, all_samples, args.metrics_url)
        )
    return artifact


async def run(args: argparse.Namespace) -> dict[str, Any]:
    """Backward-compatible entry point used by earlier local commands."""

    defaults = {
        "concurrencies": None,
        "requests_per_case": None,
        "workload": None,
        "stream": False,
        "run_name": None,
        "output_dir": None,
        "metrics_url": None,
        "health_url": None,
        "variant": None,
        "seed": 20260831,
        "warmup_requests_per_case": 0,
    }
    for name, value in defaults.items():
        if not hasattr(args, name):
            setattr(args, name, value)
    artifact = await run_matrix(args)
    if len(artifact["results"]) == 1 and not args.workload and not args.output_dir:
        return artifact["results"][0]["summary"]
    return artifact


def _parse_concurrencies(raw: str | None, fallback: int) -> list[int]:
    if not raw:
        return [fallback]
    values = [int(value.strip()) for value in raw.split(",") if value.strip()]
    if not values or any(value < 1 for value in values):
        raise ValueError("concurrencies must be positive comma-separated integers")
    return list(dict.fromkeys(values))


def _manifest(
    args: argparse.Namespace,
    run_id: str,
    workload_path: Path | None,
    cases: list[WorkloadCase],
    concurrencies: list[int],
    requests_per_case: int,
) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "created_at": datetime.now(UTC).isoformat(),
        "url": args.url,
        "health_url": getattr(args, "health_url", None),
        "model": args.model,
        "variant": getattr(args, "variant", None),
        "stream": args.stream,
        "concurrencies": concurrencies,
        "requests_per_case": requests_per_case,
        "arrival_seed": getattr(args, "seed", 20260831),
        "warmup_requests_per_case": getattr(args, "warmup_requests_per_case", 0),
        "timeout_seconds": args.timeout,
        "workload": str(workload_path) if workload_path else None,
        "workload_sha256": _sha256(workload_path) if workload_path else None,
        "cases": [asdict(case) | {"prompt": "<recorded in workload or generated deterministically>"} for case in cases],
        "git_commit": _git_commit(),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
    }


async def _write_artifacts(
    output_root: Path,
    run_id: str,
    artifact: dict[str, Any],
    samples: list[Sample],
    metrics_url: str | None,
) -> Path:
    run_dir = output_root / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    (run_dir / "summary.json").write_text(
        json.dumps(artifact, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    with (run_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for sample in samples:
            handle.write(json.dumps(asdict(sample), ensure_ascii=False) + "\n")
    if metrics_url:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(metrics_url)
                response.raise_for_status()
            (run_dir / "prometheus.txt").write_text(response.text, encoding="utf-8")
        except httpx.HTTPError as exc:
            (run_dir / "prometheus-error.txt").write_text(str(exc), encoding="utf-8")
    return run_dir


async def _json_snapshot(url: str | None, api_key: str) -> dict[str, Any] | None:
    if not url:
        return None
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(url, headers={"X-API-Key": api_key})
            response.raise_for_status()
            body = response.json()
        return body if isinstance(body, dict) else {"value": body}
    except (httpx.HTTPError, ValueError) as exc:
        return {"snapshot_error": str(exc)}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _git_commit() -> str | None:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
            timeout=2,
        )
        return result.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def _gpu_snapshot() -> list[dict[str, Any]]:
    try:
        result = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total,memory.used,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    snapshots: list[dict[str, Any]] = []
    for line in result.stdout.splitlines():
        fields = [field.strip() for field in line.split(",")]
        if len(fields) != 4:
            continue
        snapshots.append(
            {
                "name": fields[0],
                "memory_total_mib": _optional_float(fields[1]),
                "memory_used_mib": _optional_float(fields[2]),
                "utilization_percent": _optional_float(fields[3]),
            }
        )
    return snapshots


def main() -> None:
    parser = argparse.ArgumentParser(description="Run reproducible InferPilot HTTP benchmark matrices")
    parser.add_argument("--url", default="http://127.0.0.1:8000/v1/chat/completions")
    parser.add_argument("--metrics-url", default="http://127.0.0.1:8000/metrics")
    parser.add_argument("--health-url", default="http://127.0.0.1:8000/health/ready")
    parser.add_argument("--model", default="mock-gpt")
    parser.add_argument("--prompt", default="hello inferpilot")
    parser.add_argument("--max-tokens", type=int, default=64)
    parser.add_argument("--workload", help="JSONL workload definition")
    parser.add_argument("--requests", type=int, default=32, help="Legacy total requests for a custom case")
    parser.add_argument("--requests-per-case", type=int)
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--concurrencies", help="Comma-separated matrix such as 1,4,8,16,32")
    parser.add_argument("--stream", action="store_true", help="Measure client-observed TTFT and TPOT from SSE")
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--api-key", default="dev-key")
    parser.add_argument("--output-dir", default="reports/benchmarks")
    parser.add_argument("--run-name", help="Stable artifact directory name; defaults to a UTC timestamp")
    parser.add_argument("--variant", help="Experiment variant label recorded in the manifest")
    parser.add_argument("--seed", type=int, default=20260831, help="Fixed arrival-order seed")
    parser.add_argument(
        "--warmup-requests-per-case",
        type=int,
        default=0,
        help="Untimed warm-up requests for each workload case",
    )
    args = parser.parse_args()
    print(json.dumps(asyncio.run(run_matrix(args)), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
