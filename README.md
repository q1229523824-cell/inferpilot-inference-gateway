# InferPilot

InferPilot 是面向公司内部算法团队和业务应用的 OpenAI 兼容推理网关。它把模型部署入口、鉴权、限流、Token 准入、请求调度、流式传输、Benchmark 和可观测性统一在一套可运行的平台中。

当前 `0.4.0` 版本定位为单机推理控制面：默认用 Mock 模型即可完成 CPU 开发和全部自动化测试，也能连接本地 Transformers 模型或独立部署的 vLLM OpenAI 服务。

## 架构

```text
商城客服 / RoundMind / 代码助手
                 │ OpenAI API
                 ▼
        FastAPI Inference Gateway
     鉴权 / 校验 / Trace / Timeout
                 │
                 ▼
       Memory / Redis Token Bucket
                 │
                 ▼
        Token Budget Estimation
                 │
                 ▼
          Admission Control
      请求数 / 单请求 / 总 Token 上限
                 │
                 ▼
       Token-aware Scheduler
  FIFO / Priority / Shortest / Aging / Fair
                 │
                 ▼
          Backend Registry
       ┌─────────┼──────────┐
       ▼         ▼          ▼
     Mock   Transformers   vLLM HTTP/SSE
                 │
                 ▼
       JSON / SSE + Usage + Trace
                 │
                 ▼
 Prometheus / Grafana / NVML / JSON Log
```

调度器控制请求何时进入 Backend，不重新实现 vLLM 的 Continuous Batching。准入控制使用 `估算输入 Token + max_tokens` 作为保护预算，不等同于精确的 KV Cache 或显存计算。

## 已实现能力

- `POST /v1/chat/completions`：OpenAI 风格 JSON 和 SSE 响应。
- `GET /v1/models`：配置化模型注册与后端状态。
- `GET /health/live`、`GET /health/ready`、`GET /metrics`；ready 响应包含调度策略、Worker 和最大等待参数。
- API Key/Bearer 鉴权、请求 ID、Trace ID、参数校验、超时和标准错误结构。
- 内存或 Redis Lua 原子 Token Bucket 限流；Redis Key 不保存明文 API Key。
- 请求 Token 预算、Admission Control、有界队列和取消传播。
- FIFO、Priority、Shortest-Token-First、带最大等待保护的 Shortest-Aging，以及按短请求配额轮转长请求的 `quota_fair`。
- `quota_fair` 默认把预计 Token 不超过 768 的请求放入短 lane，每最多执行 3 个短 lane 请求就轮转 1 个长 lane 请求；lane 内仍按预计 Token 和到达顺序调度。
- Mock、Transformers、vLLM Backend Adapter。
- vLLM 上游原生 SSE 转发、`include_usage`、真实首内容 TTFT、连接复用和下游取消。
- 短/中/长混合负载、并发矩阵、原始样本和可复现实验清单。
- Prometheus、Grafana 自动 Provisioning、哈希租户 Token、Backend 健康和 NVML GPU 指标。

## 本地快速开始

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m pytest -q
python -m inferpilot
```

默认地址为 `http://127.0.0.1:8000`，开发 Key 为 `dev-key`。

```powershell
$headers = @{ "X-API-Key" = "dev-key" }
$body = @{
  model = "mock-gpt"
  messages = @(@{ role = "user"; content = "查询订单 order-1001" })
  max_tokens = 64
  stream = $false
} | ConvertTo-Json -Depth 5

Invoke-RestMethod http://127.0.0.1:8000/v1/chat/completions `
  -Method Post -Headers $headers -ContentType "application/json" -Body $body
```

## Docker Compose

```powershell
docker compose up -d --build
docker compose ps
```

启动后：

- Gateway：`http://127.0.0.1:8000`
- Prometheus：`http://127.0.0.1:9090`
- Grafana：`http://127.0.0.1:3000`
- Redis：Compose 内部网络 `redis:6379`

Grafana 会自动加载 `InferPilot Overview` Dashboard。本地 Compose 开启了匿名 Viewer，便于演示；生产环境应关闭匿名访问并配置认证。

Windows 如果已安装 Docker Desktop 但当前终端找不到 `docker`，可以将 `C:\Program Files\Docker\Docker\resources\bin` 加入当前终端 PATH，或直接调用其中的 `docker.exe`。

## 多模型注册

设置 `INFERPILOT_MODELS_CONFIG` 后，YAML 注册表会替代单 Backend 环境变量。Compose 默认加载 [`deploy/models.yaml`](deploy/models.yaml)。

```yaml
version: 1
models:
  mock-gpt:
    backend: mock
    delay_seconds: 0.005

  local-qwen:
    backend: transformers
    model_id: Qwen/Qwen3-0.6B
    device: auto

  qwen-vllm:
    backend: vllm
    base_url: http://host.docker.internal:8001
    upstream_model: Qwen/Qwen3-0.6B
    timeout_seconds: 60
    api_key_env: VLLM_API_KEY
```

公开模型名可以和 vLLM 的真实模型 ID 不同。`api_key_env` 只写环境变量名称，密钥不进入 YAML。

不使用 YAML 时仍可通过 `.env.example` 中的 `INFERPILOT_BACKEND=mock|transformers|vllm` 启动单模型模式。

## Transformers 后端

```powershell
python -m pip install -e ".[transformers]"
$env:INFERPILOT_BACKEND = "transformers"
$env:INFERPILOT_DEFAULT_MODEL = "qwen3-0.6b"
$env:INFERPILOT_TRANSFORMERS_MODEL_ID = "Qwen/Qwen3-0.6B"
$env:INFERPILOT_TRANSFORMERS_DEVICE = "auto"
python -m inferpilot --port 8001
```

Transformers 当前通过线程执行整次生成，之后由统一 Stream Contract 输出 fallback Chunk；它不是逐 Token 解码。真正的逐 Token 链路由 vLLM Backend 提供。

## vLLM 后端

vLLM 作为独立 Linux/WSL/CUDA 服务运行，InferPilot 通过 HTTP 连接，不要求 CPU 开发环境安装 vLLM。

上游示例：

```bash
vllm serve Qwen/Qwen3-0.6B \
  --served-model-name qwen3 \
  --host 0.0.0.0 \
  --port 8001 \
  --max-model-len 2048 \
  --max-num-seqs 4
```

注册表配置 `base_url` 和 `upstream_model` 后，InferPilot 会：

1. 复用上游 HTTP 连接池；
2. 发送 `stream=true` 和 `stream_options.include_usage=true`；
3. 解析并转发 OpenAI SSE；
4. 在首个内容 Chunk 记录真实 TTFT；
5. 将客户端断开和网关超时传播到运行中的上游请求；
6. 在结束 Chunk 返回 Token 用量、队列时间和 InferPilot Trace。

自动化测试使用可控的模拟 vLLM OpenAI 上游验证协议、内容、Usage、结束原因和取消语义。2026-08-31 已补充真实 vLLM 流式调度 A/B/C/D；原始样本与结论见 [`reports/benchmarks/real-vllm-scheduler-ab`](reports/benchmarks/real-vllm-scheduler-ab)。

## Benchmark

工作负载位于 [`benchmarks/workloads`](benchmarks/workloads)，包含：

| 类型 | 目标输入 Token | 最大输出 Token |
| --- | ---: | ---: |
| short | 128 | 64 |
| medium | 512 | 256 |
| long | 2048 | 512 |

运行混合流式并发矩阵：

```powershell
python -m inferpilot.benchmark `
  --model mock-gpt `
  --workload benchmarks/workloads/mixed.jsonl `
  --concurrencies 1,4,8,16,32 `
  --requests-per-case 8 `
  --seed 20260831 `
  --warmup-requests-per-case 2 `
  --stream `
  --output-dir reports/benchmarks
```

每次运行生成：

- `summary.json`：并发分组和按工作负载汇总；
- `samples.jsonl`：每个请求的原始结果；
- `prometheus.txt`：实验结束时的指标快照；
- Manifest：模型、URL、工作负载 SHA-256、固定随机 seed、预热数、Python、系统、Git Commit、GPU 前后快照。

混合 workload 会按固定 seed 打乱，不再按 short/medium/long 分组发送；每个并发结果保存到达序列 SHA-256，可验证不同策略使用同一请求顺序。预热请求不进入计时样本。`--variant` 与 `--health-url` 会把实验标签和网关调度配置写入结果。

指标包括成功率、错误码、QPS、输出 tokens/s、E2E P50/P95/P99、Queue P95、TTFT P95 和 TPOT P95。流式 TTFT 由 Benchmark 客户端观察首个内容 Chunk；TPOT 为首 Token 后的平均每 Token 时间。

[`reports/benchmarks/local-mock-acceptance`](reports/benchmarks/local-mock-acceptance) 是真实 HTTP 管线验收：混合负载、并发 1/4，共 12/12 成功。Mock 的延迟、Token 吞吐和 TPOT 不代表模型或 vLLM 性能。

## Prometheus 与 Grafana

主要指标：

- `inferpilot_requests_total{model,status}`
- `inferpilot_request_latency_seconds`
- `inferpilot_ttft_seconds`
- `inferpilot_tpot_seconds`
- `inferpilot_queue_time_seconds`
- `inferpilot_tokens_total{model,kind}`
- `inferpilot_tenant_tokens_total{tenant,model,kind}`
- `inferpilot_backend_ready{model,backend}`
- `inferpilot_queue_size`、`inferpilot_in_flight_requests`、`inferpilot_reserved_tokens`
- `inferpilot_gpu_memory_total_bytes`、`inferpilot_gpu_memory_used_bytes`
- `inferpilot_gpu_utilization_ratio`

租户标签是 API Key 的截断 SHA-256，不暴露密钥。NVML 不可用时 `inferpilot_gpu_available` 为 `0`，服务不会因此启动失败。默认 CPU Compose 没有 GPU Passthrough，因此宿主机直接运行可看到 NVML GPU 数据，而容器显示不可用是预期行为。

## 真实 vLLM 调度 A/B/C/D

环境为 RTX 4060 Ti 8GB、vLLM 0.28.0、Qwen3-0.6B + `toolalign-sft-v3` LoRA、`max_model_len=2048`、`max_num_seqs=4`；InferPilot 使用 4 个调度 Worker。短/中/长请求的真实 prompt tokens 约为 86/320/739，最大输出为 32/96/192。

FIFO、Shortest、Shortest-Aging、`quota_fair` 各跑 3 个固定 seed、并发 8/16/32，每个并发每类 20 个计时请求；总计 2160 个真实流式请求，全部成功。以下 P95 从每个策略、每个并发的 180 个合并原始样本重新计算。Fair 配置为预计 Token 阈值 768、短 lane 配额 3：

| 并发 | 策略 | QPS | short P95 | medium P95 | long P95 | 整体 P95 |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 8 | FIFO | 3.866 | 1889 ms | 2894 ms | 3816 ms | 3127 ms |
| 8 | Shortest | 4.183 | 933 ms | 1761 ms | 5283 ms | 4360 ms |
| 8 | Aging 2s | 4.209 | 1106 ms | 2305 ms | 4070 ms | 3882 ms |
| 8 | Fair 768/3 | 4.225 | 969 ms | 2525 ms | 4380 ms | 4069 ms |
| 16 | FIFO | 4.043 | 3998 ms | 4599 ms | 5418 ms | 5085 ms |
| 16 | Shortest | 4.168 | 1399 ms | 3095 ms | 9383 ms | 7979 ms |
| 16 | Aging 2s | 4.244 | 3852 ms | 4636 ms | 5318 ms | 5041 ms |
| 16 | Fair 768/3 | 4.213 | 1594 ms | 4859 ms | 7509 ms | 7198 ms |
| 32 | FIFO | 4.104 | 7834 ms | 8300 ms | 9144 ms | 8835 ms |
| 32 | Shortest | 4.368 | 2100 ms | 5370 ms | 11123 ms | 10621 ms |
| 32 | Aging 2s | 4.280 | 8627 ms | 8897 ms | 9720 ms | 9335 ms |
| 32 | Fair 768/3 | 4.169 | 2977 ms | 8462 ms | 11190 ms | 10457 ms |

结论不是“某一个策略全面胜出”：

- Shortest 对 short P95 的改善最大，但 long P95 明显恶化。
- Aging 相比 Shortest 将 long P95 降低 12.61%–43.32%，代价是 short P95 上升 18.61%–310.77%。
- Aging 相比 FIFO 在并发 16 基本持平并提高 QPS，但并发 32 的各类 P95 仍高约 6%–10%。固定 2 秒硬上限属于可配置公平性保护，不是全局性能优化。
- `quota_fair` 相比 Shortest 在并发 8/16 将 long P95 降低 17.09%/19.98%，同时 short P95 仅上升 3.88%/13.97%；并发 32 时 long 基本持平（+0.61%），说明配额保护在更高负载下会受到后端排队瓶颈影响。
- `quota_fair` 相比 Aging 在三档并发都显著降低 short P95（12.42%/58.62%/65.49%），但 long P95 上升 7.62%/41.19%/15.12%；它是可解释的中间策略，不是全局最优。
- 生产选择应由分类型 SLO 决定：Shortest 偏向短请求，Aging 偏向等待保护，Fair 用可配置配额控制短请求连续占用。下一步应通过真实业务流量和分模型队列继续校准阈值与配额。

- [历史 FIFO vs Shortest 报告](reports/benchmarks/real-vllm-scheduler-ab/REPORT.md)
- [历史 A/B/C 绝对指标报告](reports/benchmarks/real-vllm-scheduler-ab/ABC_REPORT.md)
- [Aging 相比 FIFO](reports/benchmarks/real-vllm-scheduler-ab/AGING_VS_FIFO.md)
- [Aging 相比 Shortest](reports/benchmarks/real-vllm-scheduler-ab/AGING_VS_SHORTEST.md)
- [Fair 相比 FIFO](reports/benchmarks/real-vllm-scheduler-ab/FAIR_VS_FIFO.md)
- [Fair 相比 Shortest](reports/benchmarks/real-vllm-scheduler-ab/FAIR_VS_SHORTEST.md)
- [Fair 相比 Aging](reports/benchmarks/real-vllm-scheduler-ab/FAIR_VS_AGING.md)
- [A/B/C/D 绝对指标报告](reports/benchmarks/real-vllm-scheduler-ab/ABCD_REPORT.md)
- [Aging 选参 Pilot](reports/benchmarks/real-vllm-scheduler-aging-pilot/README.md)
- [机器可读对比](reports/benchmarks/real-vllm-scheduler-ab/comparison.json)
- [实验环境与限制](reports/benchmarks/real-vllm-scheduler-ab/experiment-config.json)

## 已验证结果

自动化与启动验收：

- 27 个自动化测试通过；覆盖鉴权、限流、准入、防饥饿与配额轮转调度、注册表、vLLM SSE、取消、Benchmark、A/B/C/D 聚合和 Grafana 制品。
- `compileall` 和 `git diff --check` 通过。
- Compose 已实际构建并启动 Gateway、Redis、Prometheus、Grafana。
- Gateway `/health/ready` 为 `ready`；Prometheus Target 为 `up`；Grafana 数据库为 `ok` 且 Dashboard 已加载。
- Redis 过载验收：80 个并发请求得到 40 个成功和 40 个 `rate_limited`。

此前真实 Transformers 实验使用 RTX 4060 Ti 8GB、`Qwen/Qwen3-0.6B`、FIFO、单 Worker、`max_tokens=32`，每组 8 个请求：

| 并发 | 成功 | QPS | P50 | P95 | Queue P95 |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 8/8 | 0.931 | 1061 ms | 1215 ms | 0.038 ms |
| 4 | 8/8 | 0.937 | 4174 ms | 4272 ms | 3207 ms |
| 8 | 8/8 | 0.835 | 6400 ms | 9569 ms | 8544 ms |

结果说明单 Transformers Worker 在并发升高时形成明显排队；它不代表 vLLM Continuous Batching、多 Worker 或多 GPU 性能。

## 项目边界

当前已完成单机推理网关核心链路和四策略单卡真实调度评测。以下属于后续扩展，不写成已经实现：

- SGLang Adapter；
- 多 Gateway/多 Worker 注册、心跳与负载路由；
- Kubernetes、自动扩缩容和滚动发布；
- 集群级 DCGM 指标；
- Prefix Cache 命中率与 vLLM 多配置的真实对比报告。
- Transformers/vLLM 同 workload 对比报告。

可恢复进度见 [`PROGRESS.md`](PROGRESS.md)，未来事项见 [`TODO.md`](TODO.md)。
