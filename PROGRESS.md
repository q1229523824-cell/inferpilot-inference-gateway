# InferPilot 进度记录

本文件是可恢复进度，按阶段追加，遇到中断时优先从这里和 `TODO.md` 继续。

## 当前状态

- 当前阶段：InferPilot 0.4.0 完成，真实 vLLM 调度 A/B/C/D 已完成
- 最后更新：2026-08-31（quota_fair 实现、真实实验与回归验收）
- 当前结论：已完成可启动、可测试、可监控、可连接真实模型后端的单机推理控制面，并用真实 GPU 数据验证 Shortest、Shortest-Aging 与 quota_fair 的收益、公平性和代价。

## 基线审计

- 工作目录：`D:\ChatGPT\ai infra`
- Git：无提交、无远程、当前分支为 `master`
- 运行时：Python 3.14.6
- 初始依赖：FastAPI、pytest、Prometheus client、uvicorn 均未安装
- 约束：先以 Mock/HTTP adapter 保证本机可测；Transformers/vLLM 作为可插拔后端，不在本机强行下载模型

## 继续执行记录

- 用户已授权安装必要工具并要求以原始 InferPilot 目标为主继续推进。
- 已安装 Docker Desktop 4.88.1 并启动 Linux Engine；已安装 Transformers 5.16.1 与 CUDA 版 PyTorch 2.13.0+cu126。
- 当前真实后端：Qwen/Qwen3-0.6B 可在 RTX 4060 Ti 8GB 上通过网关启动和推理。
- 新增 Redis Lua 原子 Token Bucket；Compose 网关通过 Redis 做共享限流，本地默认仍为 memory backend。
- 2026-08-30 已重新审计现有实现并建立持续目标；基线 13 个测试通过。

## 阶段记录

### 阶段 1：仓库审计 — 已完成

- 检查了目录、Git 状态、远程、分支和 Python 运行时。
- 确认没有已有代码或用户改动需要保留。

### 阶段 2：项目骨架 — 已完成

- [x] 写入配置、请求/响应模型、Token 预算和后端接口
- [x] 写入测试入口与开发依赖
- [x] 安装依赖并运行第一轮测试

### 阶段 3：网关与控制平面 — 已完成

- [x] FastAPI `/v1/chat/completions`、`/v1/models`、健康检查、`/metrics`
- [x] API Key / Bearer 鉴权、请求 ID、Trace ID、OpenAI 风格错误
- [x] JSON 与 SSE fallback 流式返回
- [x] Mock、Transformers lazy adapter、vLLM OpenAI HTTP adapter
- [x] Token 预算准入、有界队列、进程内 token bucket 限流
- [x] FIFO、priority、shortest-token-first 调度基线
- [x] 11 个自动化测试通过

### 阶段 4：可观测性与运行入口 — 已完成

- [x] Prometheus 指标与 Docker Compose/Prometheus 配置
- [x] Benchmark CLI
- [x] 真实 HTTP 启动验收：Uvicorn 8002 端口启动，live/ready、鉴权、JSON、SSE、metrics 全部通过
- [x] 最终 README、`.env.example` 与验收证据

### 阶段 5：真实运行链路 — 已完成

- [x] Docker Desktop 安装、Docker Engine/Compose 验证
- [x] Compose 构建并启动 InferPilot + Prometheus
- [x] Prometheus target `http://inferpilot:8000/metrics` 为 `up`
- [x] 安装 CUDA PyTorch 并验证 `torch.cuda.is_available()=True`
- [x] 启动时加载 `Qwen/Qwen3-0.6B`，ready、JSON、SSE 均通过
- [x] 完成真实模型并发 1/4/8 实验并记录数据
- [x] Redis 分布式限流基础实现与 Compose Redis 服务

### 阶段 6：配置化多模型注册与路由 — 已完成

- [x] 新增 YAML 模型注册表，支持同一网关声明 Mock、Transformers、vLLM 多种模型
- [x] 模型别名与 vLLM 上游模型 ID 解耦，支持从环境变量读取上游 API Key
- [x] 保留原有单 Backend 环境变量启动方式，并补充 vLLM 单 Backend 兼容路径
- [x] Compose 默认加载 `deploy/models.yaml`
- [x] 自动化测试增至 16 个并全部通过
- [x] Windows 系统 pytest 临时目录权限异常已通过项目内 basetemp 隔离

### 阶段 7：vLLM 原生流式链路 — 已完成

- [x] 定义包含内容、Token 用量、结束原因和元数据的统一流事件
- [x] 复用 vLLM HTTP 连接池并解析上游 OpenAI SSE
- [x] 将公开模型别名转换为真实上游模型 ID，并支持上游 Bearer Key
- [x] 网关在调度和准入控制内转发流，首个内容 Chunk 计算真实 TTFT
- [x] 客户端关闭或网关超时时取消运行中的 Backend，并释放 Admission Token
- [x] 修复流任务取消导致 Scheduler Worker 退出的问题
- [x] 模拟 vLLM 上游验证内容、`include_usage`、结束原因、用量和 `[DONE]`
- [x] 自动化测试增至 18 个并全部通过；额外以 RuntimeWarning 为错误验证流资源正确关闭

### 阶段 8：Benchmark 证据链 — 已完成

- [x] 定义短、中、长与混合 JSONL 工作负载文件
- [x] 支持并发矩阵、流式/非流式请求和 JSON/JSONL 结果制品
- [x] 采集成功率、错误码、E2E、TTFT、TPOT、Token 吞吐和队列延迟
- [x] 保存 Python、系统、Git、工作负载 SHA-256、GPU 前后快照和 Prometheus 快照
- [x] 本地真实 HTTP Mock 验收：混合负载、并发 1/4，共 12/12 成功
- [x] 验收制品位于 `reports/benchmarks/local-mock-acceptance/`；仅证明管线，不作为模型性能
- [x] 自动化测试增至 20 个并全部通过

### 阶段 9：可观测性与 Grafana — 已完成

- [x] 增加流式 TPOT、下游取消、Backend 健康和哈希租户 Token 指标
- [x] 使用 NVML 采集 GPU 可用性、显存总量/已用量和利用率；CPU/容器无 GPU 时安全降级
- [x] 新增 Grafana 自动 Provisioning 与 8 个核心面板
- [x] 安装 `nvidia-ml-py` 并在宿主机真实读取 RTX 4060 Ti 指标
- [x] Compose 重新构建并启动 Gateway、Redis、Prometheus、Grafana
- [x] Gateway ready，Prometheus target `up`，Grafana 数据库 `ok` 且 Dashboard 可搜索
- [x] 自动化测试增至 21 个并全部通过

### 阶段 10：全量回归与文档收口 — 已完成

- [x] 检查真实 vLLM 环境；因 GPU 正被独立 ToolAlign SFT 进程占用，未终止用户进程或伪造本轮性能数据
- [x] 使用模拟 OpenAI SSE 上游完成 vLLM 协议、Usage、错误和取消传播的端到端自动化验收
- [x] 更新 README 架构、模型注册、vLLM、Benchmark、监控、验收证据与真实性边界
- [x] 增加 Ruff 质量检查并修复全部导入/未使用项
- [x] 执行最终测试、编译、依赖、格式、Compose 和 HTTP 验收

### 阶段 11：真实 vLLM 调度 A/B — 已完成

- [x] 复用 RTX 4060 Ti 上运行的 vLLM 0.28.0 与 `toolalign-sft-v3`，验证直连推理和真实 Token 用量
- [x] 新增适配 `max_model_len=2048` 的真实混合 workload；校准 prompt tokens 为约 86/320/739
- [x] Benchmark 增加固定 shuffle seed、非计时预热和到达序列 SHA-256，避免分组顺序污染 A/B
- [x] FIFO/Shortest 各完成 3 轮，并发 8/16/32；共 1080 个计时请求，1080/1080 成功
- [x] 新增可复用 A/B 聚合器，校验 manifest 与到达序列，再从合并原始样本计算 QPS 和 P95
- [x] Shortest 将 short P95 降低 50.63%–73.19%、medium P95 降低 32.71%–39.15%，QPS 提升 3.09%–8.20%
- [x] 同时确认 long P95 上升 21.64%–73.17%、整体 P95 上升 20.21%–56.90%；结论记录为调度取舍，不宣称全局优化
- [x] 原始样本、Prometheus 快照、GPU 快照、聚合 JSON、报告与实验限制均保存到 `reports/benchmarks/real-vllm-scheduler-ab/`

### 阶段 12：Shortest-Aging 五步扩展 — 已完成

- [x] 实现 `shortest_aging`：未超时任务按预计 Token 排序，超过最大等待时间后优先执行最老任务
- [x] 新增 `INFERPILOT_SCHEDULER_MAX_WAIT_SECONDS`，并在 ready/Benchmark 快照中记录策略、Worker 和阈值
- [x] 防饥饿单元测试通过；真实 1/2/3 秒 Pilot 后选择 2 秒进入完整实验
- [x] Aging 完成 3 轮、并发 8/16/32、共 540/540 成功；A/B/C 总计 1620/1620 成功
- [x] 新增通用成对比较与 A/B/C 矩阵聚合；所有 variant 的固定 seed 和到达序列哈希匹配
- [x] Aging 相比 Shortest 将 long P95 降低 12.61%–43.32%，但 short P95 上升 18.61%–310.77%
- [x] Aging 相比 FIFO 只在并发 16 接近延迟持平；并发 32 P95 仍回退约 6%–10%，因此定位为公平性保护而非全局优化

### 阶段 13：Token 配额轮转与真实 vLLM A/B/C/D — 已完成

- [x] 实现 `quota_fair`：预计 Token 不超过 768 的请求进入短 lane，最多连续执行 3 个短 lane 请求后轮转 1 个长 lane 请求；lane 内继续按 Token 和到达顺序调度
- [x] 增加 `INFERPILOT_FAIR_SHORT_TOKEN_THRESHOLD`、`INFERPILOT_FAIR_SHORT_QUOTA` 配置，并在 `/health/ready` 与 Benchmark manifest 记录调度快照
- [x] 补充配额轮转顺序测试和队列清空后的 fairness streak 状态隔离，确保不同实验/请求批次不互相污染
- [x] quota_fair Mock 控制验收：固定混合 workload、并发 4，6/6 成功；真实 vLLM 三轮、并发 8/16/32，共 540/540 成功
- [x] A/B/C/D 总计 2160/2160 真实流式请求成功；生成四策略绝对指标、Fair vs FIFO/Shortest/Aging 三组 pairwise 报告
- [x] 真实结果显示 Fair 是可解释的中间策略：相比 Shortest 在并发 8/16 将 long P95 降低 17.09%/19.98%，相比 Aging 则明显改善 short P95，但不构成全局最优

## 最终验收

- `python -m pytest -q`：27 passed；仅有 pytest-asyncio 在 Python 3.14 下的第三方弃用警告
- `python -m ruff check src tests`：通过
- `python -m compileall -q src tests`：通过
- `python -m pip check`：通过
- `git diff --check`：通过
- Compose 配置可解析；0.2.0 阶段已真实构建并启动 Redis、Prometheus、Grafana；0.4.0 当前源码已启动并返回 ready、版本、Fair 参数和 vLLM Backend 状态
- Compose 最新验收：网关 healthy/ready；JSON 与 SSE 含 Usage/Meta；Prometheus target `up`；Grafana Dashboard 已加载
- Redis 限流验收：80 个并发请求得到 40 个 200、40 个 `rate_limited`
- 本地 Mock HTTP benchmark：16 requests / concurrency 4，16 successes，QPS 和 P50/P95/P99/TTFT/queue 结果已由 CLI 输出；这些是网关验收数据，不是模型/GPU性能结论
- 新 Benchmark 管线验收：混合短/中/长负载、并发 1/4，共 12/12 成功，JSON/JSONL/Prometheus 制品完整
- 真实 Qwen 实验：8 requests、并发 1/4/8 均 8 successes；并发 8 时 P95 延迟 9569 ms、P95 排队 8544 ms，证明单 Worker 排队瓶颈
- GPU：`torch 2.13.0+cu126`、CUDA 12.6、`torch.cuda.is_available()=True`、设备 RTX 4060 Ti；运行时一次显存快照 7397/8188 MiB

## 当前完成边界

- 0.4.0 核心目标已完成：可启动、可测、可监控、可接 Mock/Transformers/vLLM，支持 vLLM 原生 SSE、防饥饿调度与 Token 配额轮转。
- 已完成 Redis 共享限流、多模型注册、真实 Qwen GPU 验收、可复现 Benchmark、NVML 和 Grafana。
- 已有单卡真实 vLLM 调度 A/B/C/D，但证据只适用于当前 RTX 4060 Ti、模型、workload 和参数；不外推为多卡或生产集群结论。
- 未实现 SGLang、多 Worker、DCGM 集群指标或 Kubernetes；这些保留为 P2 扩展。

## 验收证据

后续继续区分“固定自动化测试”“本地启动验收”“真实模型压测”；下一阶段从 `TODO.md` 的 Transformers/vLLM 对比与多模型队列扩展开始。
