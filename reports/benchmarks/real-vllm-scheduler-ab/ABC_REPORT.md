# Real vLLM scheduler A/B/C

Variants: `fifo`, `shortest`, `aging`. Matched repetitions: 3.

Each row pools 180 timed requests from three matched fixed arrival traces. Lower P95 is better; higher QPS is better.

| Concurrency | Variant | QPS | Overall P95 | Short P95 | Medium P95 | Long P95 | Error rate |
|---:|---|---:|---:|---:|---:|---:|---:|
| 8 | fifo | 3.866 | 3127.3 ms | 1889.0 ms | 2894.5 ms | 3816.0 ms | 0.00% |
| 8 | shortest | 4.183 | 4359.6 ms | 932.7 ms | 1761.3 ms | 5283.1 ms | 0.00% |
| 8 | aging | 4.209 | 3881.6 ms | 1106.2 ms | 2305.3 ms | 4070.0 ms | 0.00% |
| 16 | fifo | 4.043 | 5085.2 ms | 3997.8 ms | 4599.2 ms | 5418.4 ms | 0.00% |
| 16 | shortest | 4.168 | 7978.5 ms | 1398.8 ms | 3094.6 ms | 9383.2 ms | 0.00% |
| 16 | aging | 4.244 | 5040.8 ms | 3852.4 ms | 4636.1 ms | 5318.3 ms | 0.00% |
| 32 | fifo | 4.104 | 8835.1 ms | 7834.4 ms | 8300.2 ms | 9144.0 ms | 0.00% |
| 32 | shortest | 4.368 | 10620.8 ms | 2100.3 ms | 5369.8 ms | 11122.8 ms | 0.00% |
| 32 | aging | 4.280 | 9334.8 ms | 8627.4 ms | 8897.4 ms | 9720.2 ms | 0.00% |

`shortest` optimizes short-job latency but can starve long jobs. `aging` applies the same shortest-first rule until a queued request exceeds the configured maximum wait, then serves the oldest overdue request. Read the pairwise reports before selecting a production policy; there is no single best policy for every SLO.
