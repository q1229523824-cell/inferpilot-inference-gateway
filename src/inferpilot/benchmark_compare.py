from __future__ import annotations

import argparse
import json
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

from inferpilot.benchmark import Sample, summarize


def _percent_change(baseline: float, candidate: float) -> float | None:
    if baseline == 0:
        return None
    return round((candidate - baseline) / baseline * 100, 3)


def _load_runs(root: Path, variant: str) -> dict[str, tuple[dict[str, Any], list[Sample]]]:
    runs: dict[str, tuple[dict[str, Any], list[Sample]]] = {}
    for run_dir in sorted(root.glob(f"{variant}-r*")):
        if not run_dir.is_dir():
            continue
        suffix = run_dir.name.removeprefix(f"{variant}-")
        artifact = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
        samples = [
            Sample(**json.loads(line))
            for line in (run_dir / "samples.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        runs[suffix] = (artifact, samples)
    if not runs:
        raise ValueError(f"no runs found for variant={variant!r} under {root}")
    return runs


def _result_by_concurrency(artifact: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {int(item["concurrency"]): item for item in artifact["results"]}


def _validate_pair(
    baseline_name: str,
    candidate_name: str,
    baseline_runs: dict[str, tuple[dict[str, Any], list[Sample]]],
    candidate_runs: dict[str, tuple[dict[str, Any], list[Sample]]],
) -> list[dict[str, Any]]:
    if baseline_runs.keys() != candidate_runs.keys():
        raise ValueError("baseline and candidate repetition IDs do not match")

    checks: list[dict[str, Any]] = []
    manifest_keys = (
        "model",
        "stream",
        "concurrencies",
        "requests_per_case",
        "workload_sha256",
        "warmup_requests_per_case",
    )
    for repetition in baseline_runs:
        baseline_artifact = baseline_runs[repetition][0]
        candidate_artifact = candidate_runs[repetition][0]
        baseline_manifest = baseline_artifact["manifest"]
        candidate_manifest = candidate_artifact["manifest"]
        mismatches = [
            key
            for key in manifest_keys
            if baseline_manifest.get(key) != candidate_manifest.get(key)
        ]
        if mismatches:
            raise ValueError(f"manifest mismatch in {repetition}: {', '.join(mismatches)}")

        baseline_results = _result_by_concurrency(baseline_artifact)
        candidate_results = _result_by_concurrency(candidate_artifact)
        if baseline_results.keys() != candidate_results.keys():
            raise ValueError(f"concurrency mismatch in {repetition}")
        for concurrency in baseline_results:
            baseline_hash = baseline_results[concurrency].get("arrival_trace_sha256")
            candidate_hash = candidate_results[concurrency].get("arrival_trace_sha256")
            if not baseline_hash or baseline_hash != candidate_hash:
                raise ValueError(
                    f"arrival trace mismatch in {repetition} at concurrency={concurrency}"
                )
            checks.append(
                {
                    "repetition": repetition,
                    "concurrency": concurrency,
                    "arrival_trace_sha256": baseline_hash,
                    "matched": True,
                }
            )
    return checks


def _aggregate_variant(
    runs: dict[str, tuple[dict[str, Any], list[Sample]]]
) -> dict[int, dict[str, Any]]:
    samples_by_concurrency: dict[int, list[Sample]] = defaultdict(list)
    elapsed_by_concurrency: dict[int, float] = defaultdict(float)
    run_p95_by_concurrency: dict[int, list[float]] = defaultdict(list)
    for artifact, samples in runs.values():
        for sample in samples:
            samples_by_concurrency[sample.concurrency].append(sample)
        for concurrency, item in _result_by_concurrency(artifact).items():
            elapsed_by_concurrency[concurrency] += float(item["summary"]["elapsed_seconds"])
            run_p95_by_concurrency[concurrency].append(float(item["summary"]["latency_p95_ms"]))

    aggregated: dict[int, dict[str, Any]] = {}
    for concurrency, samples in sorted(samples_by_concurrency.items()):
        summary = summarize(samples, elapsed_by_concurrency[concurrency])
        run_p95 = run_p95_by_concurrency[concurrency]
        aggregated[concurrency] = {
            "run_count": len(run_p95),
            "sample_count": len(samples),
            "run_latency_p95_mean_ms": round(statistics.mean(run_p95), 3),
            "run_latency_p95_stdev_ms": round(statistics.stdev(run_p95), 3)
            if len(run_p95) > 1
            else 0.0,
            "summary": summary,
        }
    return aggregated


def compare_runs(root: str | Path, baseline: str, candidate: str) -> dict[str, Any]:
    root_path = Path(root)
    baseline_runs = _load_runs(root_path, baseline)
    candidate_runs = _load_runs(root_path, candidate)
    trace_checks = _validate_pair(baseline, candidate, baseline_runs, candidate_runs)
    baseline_aggregate = _aggregate_variant(baseline_runs)
    candidate_aggregate = _aggregate_variant(candidate_runs)

    comparisons: list[dict[str, Any]] = []
    for concurrency in baseline_aggregate:
        baseline_summary = baseline_aggregate[concurrency]["summary"]
        candidate_summary = candidate_aggregate[concurrency]["summary"]
        by_case: dict[str, Any] = {}
        for case in baseline_summary["by_case"]:
            baseline_case = baseline_summary["by_case"][case]
            candidate_case = candidate_summary["by_case"][case]
            by_case[case] = {
                "baseline_latency_p95_ms": baseline_case["latency_p95_ms"],
                "candidate_latency_p95_ms": candidate_case["latency_p95_ms"],
                "latency_p95_change_percent": _percent_change(
                    baseline_case["latency_p95_ms"], candidate_case["latency_p95_ms"]
                ),
                "baseline_queue_p95_ms": baseline_case["queue_p95_ms"],
                "candidate_queue_p95_ms": candidate_case["queue_p95_ms"],
                "queue_p95_change_percent": _percent_change(
                    baseline_case["queue_p95_ms"], candidate_case["queue_p95_ms"]
                ),
                "baseline_ttft_p95_ms": baseline_case["ttft_p95_ms"],
                "candidate_ttft_p95_ms": candidate_case["ttft_p95_ms"],
                "ttft_p95_change_percent": _percent_change(
                    baseline_case["ttft_p95_ms"], candidate_case["ttft_p95_ms"]
                ),
            }
        comparisons.append(
            {
                "concurrency": concurrency,
                "baseline_qps": baseline_summary["qps"],
                "candidate_qps": candidate_summary["qps"],
                "qps_change_percent": _percent_change(
                    baseline_summary["qps"], candidate_summary["qps"]
                ),
                "baseline_output_tokens_per_second": baseline_summary[
                    "output_tokens_per_second"
                ],
                "candidate_output_tokens_per_second": candidate_summary[
                    "output_tokens_per_second"
                ],
                "output_tokens_per_second_change_percent": _percent_change(
                    baseline_summary["output_tokens_per_second"],
                    candidate_summary["output_tokens_per_second"],
                ),
                "baseline_latency_p95_ms": baseline_summary["latency_p95_ms"],
                "candidate_latency_p95_ms": candidate_summary["latency_p95_ms"],
                "latency_p95_change_percent": _percent_change(
                    baseline_summary["latency_p95_ms"], candidate_summary["latency_p95_ms"]
                ),
                "baseline_error_rate": baseline_summary["error_rate"],
                "candidate_error_rate": candidate_summary["error_rate"],
                "by_case": by_case,
            }
        )

    short_changes = [item["by_case"]["short"]["latency_p95_change_percent"] for item in comparisons]
    long_changes = [item["by_case"]["long"]["latency_p95_change_percent"] for item in comparisons]
    verdict = (
        "tradeoff_shorter_requests_win_long_requests_lose"
        if all(change is not None and change < 0 for change in short_changes)
        and all(change is not None and change > 0 for change in long_changes)
        else (
            "tradeoff_long_requests_recover_short_requests_pay"
            if all(change is not None and change > 0 for change in short_changes)
            and all(change is not None and change < 0 for change in long_changes)
            else (
                "candidate_improves_short_and_long"
                if all(change is not None and change < 0 for change in short_changes)
                and all(change is not None and change < 0 for change in long_changes)
                else "mixed_or_inconclusive"
            )
        )
    )
    return {
        "baseline": baseline,
        "candidate": candidate,
        "root": str(root_path),
        "matched_repetitions": sorted(baseline_runs),
        "trace_checks": trace_checks,
        "baseline_aggregate": {str(key): value for key, value in baseline_aggregate.items()},
        "candidate_aggregate": {str(key): value for key, value in candidate_aggregate.items()},
        "comparisons": comparisons,
        "verdict": verdict,
        "change_formula": "(candidate - baseline) / baseline * 100%; negative latency is better",
    }


def render_markdown(result: dict[str, Any]) -> str:
    baseline_label = result["baseline"].replace("_", "-")
    candidate_label = result["candidate"].replace("_", "-")
    lines = [
        "# Real vLLM scheduler A/B",
        "",
        f"Baseline: `{result['baseline']}`. Candidate: `{result['candidate']}`.",
        f"Matched repetitions: {len(result['matched_repetitions'])}. Verdict: `{result['verdict']}`.",
        "",
        "All percentage changes use `(candidate - baseline) / baseline`. "
        "For latency, a negative value is better; for throughput, a positive value is better.",
        "Each concurrency pools three repetitions: 180 timed requests in total, including "
        "60 requests per class. QPS uses total requests divided by the sum of measured run time; "
        "P95 is recalculated from pooled request samples.",
        "",
        f"| Concurrency | {baseline_label} QPS | {candidate_label} QPS | QPS change | "
        f"{baseline_label} overall P95 | {candidate_label} overall P95 | P95 change |",
        "|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for item in result["comparisons"]:
        lines.append(
            f"| {item['concurrency']} | {item['baseline_qps']:.3f} | "
            f"{item['candidate_qps']:.3f} | {item['qps_change_percent']:+.2f}% | "
            f"{item['baseline_latency_p95_ms']:.1f} ms | "
            f"{item['candidate_latency_p95_ms']:.1f} ms | "
            f"{item['latency_p95_change_percent']:+.2f}% |"
        )
    lines.extend(
        [
            "",
            "## P95 latency by request class",
            "",
            f"| Concurrency | Class | {baseline_label} P95 | {candidate_label} P95 | Change |",
            "|---:|---|---:|---:|---:|",
        ]
    )
    for item in result["comparisons"]:
        case_order = [
            case for case in ("short", "medium", "long") if case in item["by_case"]
        ]
        case_order.extend(sorted(set(item["by_case"]) - set(case_order)))
        for case in case_order:
            case_result = item["by_case"][case]
            lines.append(
                f"| {item['concurrency']} | {case} | "
                f"{case_result['baseline_latency_p95_ms']:.1f} ms | "
                f"{case_result['candidate_latency_p95_ms']:.1f} ms | "
                f"{case_result['latency_p95_change_percent']:+.2f}% |"
            )
    lines.extend(
        [
            "",
            "## Interpretation",
            "",
            _interpretation(result, candidate_label),
            "",
            "All raw samples, per-run summaries, workload hashes, fixed seeds, arrival-trace hashes, "
            "GPU snapshots, and Prometheus snapshots are retained next to this report.",
            f"Runs were repeated with fixed matched traces, but {baseline_label} was collected "
            f"before {candidate_label} instead of alternating A/B order. Results therefore remain "
            "single-GPU local evidence, "
            "not a universal production claim.",
            "",
        ]
    )
    return "\n".join(lines)


def _interpretation(result: dict[str, Any], candidate_label: str) -> str:
    if result["verdict"] == "tradeoff_shorter_requests_win_long_requests_lose":
        return (
            f"{candidate_label} is effective when the objective is reducing short/medium request "
            "tail latency under a mixed backlog. It is not a global latency improvement: long "
            "requests wait longer, so the combined P95 can regress."
        )
    if result["verdict"] == "tradeoff_long_requests_recover_short_requests_pay":
        return (
            f"{candidate_label} recovers long-request fairness, but short requests pay a latency "
            "cost. Treat it as an SLO tradeoff rather than a universal replacement."
        )
    if result["verdict"] == "candidate_improves_short_and_long":
        return (
            f"{candidate_label} improves both short and long request P95 in every tested concurrency. "
            "The claim remains scoped to this workload and hardware."
        )
    return (
        f"{candidate_label} has mixed results across request classes or concurrencies; this run does "
        "not establish a global improvement."
    )


def compare_variants(root: str | Path, variants: list[str]) -> dict[str, Any]:
    if len(variants) < 2:
        raise ValueError("at least two variants are required")
    root_path = Path(root)
    runs_by_variant = {variant: _load_runs(root_path, variant) for variant in variants}
    reference = variants[0]
    trace_checks: dict[str, list[dict[str, Any]]] = {}
    for variant in variants[1:]:
        trace_checks[variant] = _validate_pair(
            reference,
            variant,
            runs_by_variant[reference],
            runs_by_variant[variant],
        )
    aggregates = {
        variant: _aggregate_variant(runs_by_variant[variant]) for variant in variants
    }
    rows: list[dict[str, Any]] = []
    for concurrency in aggregates[reference]:
        for variant in variants:
            summary = aggregates[variant][concurrency]["summary"]
            rows.append(
                {
                    "concurrency": concurrency,
                    "variant": variant,
                    "qps": summary["qps"],
                    "overall_latency_p95_ms": summary["latency_p95_ms"],
                    "short_latency_p95_ms": summary["by_case"]["short"]["latency_p95_ms"],
                    "medium_latency_p95_ms": summary["by_case"]["medium"]["latency_p95_ms"],
                    "long_latency_p95_ms": summary["by_case"]["long"]["latency_p95_ms"],
                    "error_rate": summary["error_rate"],
                }
            )
    return {
        "root": str(root_path),
        "variants": variants,
        "reference_variant": reference,
        "matched_repetitions": sorted(runs_by_variant[reference]),
        "trace_checks": trace_checks,
        "aggregates": {
            variant: {str(key): value for key, value in aggregate.items()}
            for variant, aggregate in aggregates.items()
        },
        "rows": rows,
    }


def render_matrix_markdown(result: dict[str, Any]) -> str:
    lines = [
        "# Real vLLM scheduler comparison matrix",
        "",
        f"Variants: {', '.join(f'`{variant}`' for variant in result['variants'])}. "
        f"Matched repetitions: {len(result['matched_repetitions'])}.",
        "",
        "Each row pools 180 timed requests from three matched fixed arrival traces. "
        "Lower P95 is better; higher QPS is better.",
        "",
        "| Concurrency | Variant | QPS | Overall P95 | Short P95 | Medium P95 | Long P95 | Error rate |",
        "|---:|---|---:|---:|---:|---:|---:|---:|",
    ]
    for row in result["rows"]:
        lines.append(
            f"| {row['concurrency']} | {row['variant']} | {row['qps']:.3f} | "
            f"{row['overall_latency_p95_ms']:.1f} ms | {row['short_latency_p95_ms']:.1f} ms | "
            f"{row['medium_latency_p95_ms']:.1f} ms | {row['long_latency_p95_ms']:.1f} ms | "
            f"{row['error_rate']:.2%} |"
        )
    lines.extend(
        [
            "",
            "`shortest` optimizes short-job latency but can starve long jobs. `aging` applies the "
            "same shortest-first rule until a queued request exceeds the configured maximum wait, "
            "then serves the oldest overdue request. `quota_fair` rotates to the long lane after "
            "the configured short-lane quota. Read the pairwise reports before selecting a "
            "production policy; there is no single best policy for every SLO.",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare reproducible InferPilot benchmark runs")
    parser.add_argument("--root", required=True)
    parser.add_argument("--baseline", default="fifo")
    parser.add_argument("--candidate", default="shortest")
    parser.add_argument("--json-output", default="comparison.json")
    parser.add_argument("--markdown-output", default="REPORT.md")
    parser.add_argument("--variants", help="Comma-separated variants for a comparison matrix")
    args = parser.parse_args()

    root = Path(args.root)
    if args.variants:
        variants = [value.strip() for value in args.variants.split(",") if value.strip()]
        result = compare_variants(root, variants)
        (root / args.json_output).write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (root / args.markdown_output).write_text(
            render_matrix_markdown(result), encoding="utf-8"
        )
        print(json.dumps({"variants": variants, "rows": result["rows"]}, indent=2))
        return

    result = compare_runs(root, args.baseline, args.candidate)
    (root / args.json_output).write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (root / args.markdown_output).write_text(render_markdown(result), encoding="utf-8")
    print(json.dumps({"verdict": result["verdict"], "comparisons": result["comparisons"]}, indent=2))


if __name__ == "__main__":
    main()
