# Real vLLM scheduler A/B

Baseline: `aging`. Candidate: `fair`.
Matched repetitions: 3. Verdict: `tradeoff_shorter_requests_win_long_requests_lose`.

All percentage changes use `(candidate - baseline) / baseline`. For latency, a negative value is better; for throughput, a positive value is better.
Each concurrency pools three repetitions: 180 timed requests in total, including 60 requests per class. QPS uses total requests divided by the sum of measured run time; P95 is recalculated from pooled request samples.

| Concurrency | aging QPS | fair QPS | QPS change | aging overall P95 | fair overall P95 | P95 change |
|---:|---:|---:|---:|---:|---:|---:|
| 8 | 4.209 | 4.225 | +0.38% | 3881.6 ms | 4069.4 ms | +4.84% |
| 16 | 4.244 | 4.213 | -0.73% | 5040.8 ms | 7198.0 ms | +42.80% |
| 32 | 4.280 | 4.169 | -2.59% | 9334.8 ms | 10456.8 ms | +12.02% |

## P95 latency by request class

| Concurrency | Class | aging P95 | fair P95 | Change |
|---:|---|---:|---:|---:|
| 8 | short | 1106.2 ms | 968.9 ms | -12.42% |
| 8 | medium | 2305.3 ms | 2525.3 ms | +9.54% |
| 8 | long | 4070.0 ms | 4380.0 ms | +7.62% |
| 16 | short | 3852.4 ms | 1594.2 ms | -58.62% |
| 16 | medium | 4636.1 ms | 4859.3 ms | +4.82% |
| 16 | long | 5318.3 ms | 7508.9 ms | +41.19% |
| 32 | short | 8627.4 ms | 2977.0 ms | -65.49% |
| 32 | medium | 8897.4 ms | 8461.7 ms | -4.90% |
| 32 | long | 9720.2 ms | 11190.2 ms | +15.12% |

## Interpretation

fair is effective when the objective is reducing short/medium request tail latency under a mixed backlog. It is not a global latency improvement: long requests wait longer, so the combined P95 can regress.

All raw samples, per-run summaries, workload hashes, fixed seeds, arrival-trace hashes, GPU snapshots, and Prometheus snapshots are retained next to this report.
Runs were repeated with fixed matched traces, but aging was collected before fair instead of alternating A/B order. Results therefore remain single-GPU local evidence, not a universal production claim.
