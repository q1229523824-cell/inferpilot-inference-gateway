# Real vLLM scheduler A/B

Baseline: `shortest`. Candidate: `fair`.
Matched repetitions: 3. Verdict: `mixed_or_inconclusive`.

All percentage changes use `(candidate - baseline) / baseline`. For latency, a negative value is better; for throughput, a positive value is better.
Each concurrency pools three repetitions: 180 timed requests in total, including 60 requests per class. QPS uses total requests divided by the sum of measured run time; P95 is recalculated from pooled request samples.

| Concurrency | shortest QPS | fair QPS | QPS change | shortest overall P95 | fair overall P95 | P95 change |
|---:|---:|---:|---:|---:|---:|---:|
| 8 | 4.183 | 4.225 | +1.00% | 4359.6 ms | 4069.4 ms | -6.66% |
| 16 | 4.168 | 4.213 | +1.08% | 7978.5 ms | 7198.0 ms | -9.78% |
| 32 | 4.368 | 4.169 | -4.56% | 10620.8 ms | 10456.8 ms | -1.54% |

## P95 latency by request class

| Concurrency | Class | shortest P95 | fair P95 | Change |
|---:|---|---:|---:|---:|
| 8 | short | 932.7 ms | 968.9 ms | +3.88% |
| 8 | medium | 1761.3 ms | 2525.3 ms | +43.38% |
| 8 | long | 5283.1 ms | 4380.0 ms | -17.09% |
| 16 | short | 1398.8 ms | 1594.2 ms | +13.97% |
| 16 | medium | 3094.6 ms | 4859.3 ms | +57.03% |
| 16 | long | 9383.2 ms | 7508.9 ms | -19.98% |
| 32 | short | 2100.3 ms | 2977.0 ms | +41.74% |
| 32 | medium | 5369.8 ms | 8461.7 ms | +57.58% |
| 32 | long | 11122.8 ms | 11190.2 ms | +0.61% |

## Interpretation

fair has mixed results across request classes or concurrencies; this run does not establish a global improvement.

All raw samples, per-run summaries, workload hashes, fixed seeds, arrival-trace hashes, GPU snapshots, and Prometheus snapshots are retained next to this report.
Runs were repeated with fixed matched traces, but shortest was collected before fair instead of alternating A/B order. Results therefore remain single-GPU local evidence, not a universal production claim.
