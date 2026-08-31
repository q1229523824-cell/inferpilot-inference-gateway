# Real vLLM scheduler A/B

Baseline: `shortest`. Candidate: `aging`.
Matched repetitions: 3. Verdict: `tradeoff_long_requests_recover_short_requests_pay`.

All percentage changes use `(candidate - baseline) / baseline`. For latency, a negative value is better; for throughput, a positive value is better.
Each concurrency pools three repetitions: 180 timed requests in total, including 60 requests per class. QPS uses total requests divided by the sum of measured run time; P95 is recalculated from pooled request samples.

| Concurrency | shortest QPS | aging QPS | QPS change | shortest overall P95 | aging overall P95 | P95 change |
|---:|---:|---:|---:|---:|---:|---:|
| 8 | 4.183 | 4.209 | +0.62% | 4359.6 ms | 3881.6 ms | -10.96% |
| 16 | 4.168 | 4.244 | +1.82% | 7978.5 ms | 5040.8 ms | -36.82% |
| 32 | 4.368 | 4.280 | -2.02% | 10620.8 ms | 9334.8 ms | -12.11% |

## P95 latency by request class

| Concurrency | Class | shortest P95 | aging P95 | Change |
|---:|---|---:|---:|---:|
| 8 | short | 932.7 ms | 1106.2 ms | +18.61% |
| 8 | medium | 1761.3 ms | 2305.3 ms | +30.89% |
| 8 | long | 5283.1 ms | 4070.0 ms | -22.96% |
| 16 | short | 1398.8 ms | 3852.4 ms | +175.40% |
| 16 | medium | 3094.6 ms | 4636.1 ms | +49.81% |
| 16 | long | 9383.2 ms | 5318.3 ms | -43.32% |
| 32 | short | 2100.3 ms | 8627.4 ms | +310.77% |
| 32 | medium | 5369.8 ms | 8897.4 ms | +65.69% |
| 32 | long | 11122.8 ms | 9720.2 ms | -12.61% |

## Interpretation

aging recovers long-request fairness, but short requests pay a latency cost. Treat it as an SLO tradeoff rather than a universal replacement.

All raw samples, per-run summaries, workload hashes, fixed seeds, arrival-trace hashes, GPU snapshots, and Prometheus snapshots are retained next to this report.
Runs were repeated with fixed matched traces, but shortest was collected before aging instead of alternating A/B order. Results therefore remain single-GPU local evidence, not a universal production claim.
