# Real vLLM scheduler A/B

Baseline: `fifo`. Candidate: `fair`.
Matched repetitions: 3. Verdict: `tradeoff_shorter_requests_win_long_requests_lose`.

All percentage changes use `(candidate - baseline) / baseline`. For latency, a negative value is better; for throughput, a positive value is better.
Each concurrency pools three repetitions: 180 timed requests in total, including 60 requests per class. QPS uses total requests divided by the sum of measured run time; P95 is recalculated from pooled request samples.

| Concurrency | fifo QPS | fair QPS | QPS change | fifo overall P95 | fair overall P95 | P95 change |
|---:|---:|---:|---:|---:|---:|---:|
| 8 | 3.866 | 4.225 | +9.29% | 3127.3 ms | 4069.4 ms | +30.12% |
| 16 | 4.043 | 4.213 | +4.21% | 5085.2 ms | 7198.0 ms | +41.55% |
| 32 | 4.104 | 4.169 | +1.58% | 8835.1 ms | 10456.8 ms | +18.36% |

## P95 latency by request class

| Concurrency | Class | fifo P95 | fair P95 | Change |
|---:|---|---:|---:|---:|
| 8 | short | 1889.0 ms | 968.9 ms | -48.71% |
| 8 | medium | 2894.5 ms | 2525.3 ms | -12.75% |
| 8 | long | 3816.0 ms | 4380.0 ms | +14.78% |
| 16 | short | 3997.8 ms | 1594.2 ms | -60.12% |
| 16 | medium | 4599.2 ms | 4859.3 ms | +5.66% |
| 16 | long | 5418.4 ms | 7508.9 ms | +38.58% |
| 32 | short | 7834.4 ms | 2977.0 ms | -62.00% |
| 32 | medium | 8300.2 ms | 8461.7 ms | +1.95% |
| 32 | long | 9144.0 ms | 11190.2 ms | +22.38% |

## Interpretation

fair is effective when the objective is reducing short/medium request tail latency under a mixed backlog. It is not a global latency improvement: long requests wait longer, so the combined P95 can regress.

All raw samples, per-run summaries, workload hashes, fixed seeds, arrival-trace hashes, GPU snapshots, and Prometheus snapshots are retained next to this report.
Runs were repeated with fixed matched traces, but fifo was collected before fair instead of alternating A/B order. Results therefore remain single-GPU local evidence, not a universal production claim.
