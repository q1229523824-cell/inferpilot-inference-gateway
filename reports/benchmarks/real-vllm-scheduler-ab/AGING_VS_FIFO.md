# Real vLLM scheduler A/B

Baseline: `fifo`. Candidate: `aging`.
Matched repetitions: 3. Verdict: `mixed_or_inconclusive`.

All percentage changes use `(candidate - baseline) / baseline`. For latency, a negative value is better; for throughput, a positive value is better.
Each concurrency pools three repetitions: 180 timed requests in total, including 60 requests per class. QPS uses total requests divided by the sum of measured run time; P95 is recalculated from pooled request samples.

| Concurrency | fifo QPS | aging QPS | QPS change | fifo overall P95 | aging overall P95 | P95 change |
|---:|---:|---:|---:|---:|---:|---:|
| 8 | 3.866 | 4.209 | +8.87% | 3127.3 ms | 3881.6 ms | +24.12% |
| 16 | 4.043 | 4.244 | +4.97% | 5085.2 ms | 5040.8 ms | -0.87% |
| 32 | 4.104 | 4.280 | +4.29% | 8835.1 ms | 9334.8 ms | +5.66% |

## P95 latency by request class

| Concurrency | Class | fifo P95 | aging P95 | Change |
|---:|---|---:|---:|---:|
| 8 | short | 1889.0 ms | 1106.2 ms | -41.44% |
| 8 | medium | 2894.5 ms | 2305.3 ms | -20.36% |
| 8 | long | 3816.0 ms | 4070.0 ms | +6.66% |
| 16 | short | 3997.8 ms | 3852.4 ms | -3.64% |
| 16 | medium | 4599.2 ms | 4636.1 ms | +0.80% |
| 16 | long | 5418.4 ms | 5318.3 ms | -1.85% |
| 32 | short | 7834.4 ms | 8627.4 ms | +10.12% |
| 32 | medium | 8300.2 ms | 8897.4 ms | +7.20% |
| 32 | long | 9144.0 ms | 9720.2 ms | +6.30% |

## Interpretation

aging has mixed results across request classes or concurrencies; this run does not establish a global improvement.

All raw samples, per-run summaries, workload hashes, fixed seeds, arrival-trace hashes, GPU snapshots, and Prometheus snapshots are retained next to this report.
Runs were repeated with fixed matched traces, but fifo was collected before aging instead of alternating A/B order. Results therefore remain single-GPU local evidence, not a universal production claim.
