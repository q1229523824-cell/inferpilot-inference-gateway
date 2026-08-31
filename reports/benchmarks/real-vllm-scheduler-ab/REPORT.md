# Real vLLM scheduler A/B

Baseline: `fifo`. Candidate: `shortest`.
Matched repetitions: 3. Verdict: `tradeoff_shorter_requests_win_long_requests_lose`.

All percentage changes use `(candidate - baseline) / baseline`. For latency, a negative value is better; for throughput, a positive value is better.
Each concurrency pools three repetitions: 180 timed requests in total, including 60 requests per class. QPS uses total requests divided by the sum of measured run time; P95 is recalculated from pooled request samples.

| Concurrency | fifo QPS | shortest QPS | QPS change | fifo overall P95 | shortest overall P95 | P95 change |
|---:|---:|---:|---:|---:|---:|---:|
| 8 | 3.866 | 4.183 | +8.20% | 3127.3 ms | 4359.6 ms | +39.40% |
| 16 | 4.043 | 4.168 | +3.09% | 5085.2 ms | 7978.5 ms | +56.90% |
| 32 | 4.104 | 4.368 | +6.43% | 8835.1 ms | 10620.8 ms | +20.21% |

## P95 latency by request class

| Concurrency | Class | fifo P95 | shortest P95 | Change |
|---:|---|---:|---:|---:|
| 8 | short | 1889.0 ms | 932.7 ms | -50.63% |
| 8 | medium | 2894.5 ms | 1761.3 ms | -39.15% |
| 8 | long | 3816.0 ms | 5283.1 ms | +38.45% |
| 16 | short | 3997.8 ms | 1398.8 ms | -65.01% |
| 16 | medium | 4599.2 ms | 3094.6 ms | -32.71% |
| 16 | long | 5418.4 ms | 9383.2 ms | +73.17% |
| 32 | short | 7834.4 ms | 2100.3 ms | -73.19% |
| 32 | medium | 8300.2 ms | 5369.8 ms | -35.30% |
| 32 | long | 9144.0 ms | 11122.8 ms | +21.64% |

## Interpretation

shortest is effective when the objective is reducing short/medium request tail latency under a mixed backlog. It is not a global latency improvement: long requests wait longer, so the combined P95 can regress.

All raw samples, per-run summaries, workload hashes, fixed seeds, arrival-trace hashes, GPU snapshots, and Prometheus snapshots are retained next to this report.
Runs were repeated with fixed matched traces, but fifo was collected before shortest instead of alternating A/B order. Results therefore remain single-GPU local evidence, not a universal production claim.
