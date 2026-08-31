# InferPilot TODO

## P0：必须完成

- [x] OpenAI 兼容 `/v1/chat/completions`
- [x] API Key 鉴权、请求校验、模型路由
- [x] 非流式和 SSE 流式响应
- [x] Mock backend + Transformers/vLLM 可插拔 adapter
- [x] Token 预算准入控制与有界队列
- [x] FIFO、priority、shortest-token-first 调度基线
- [x] 健康检查、结构化日志、Prometheus 指标
- [x] Benchmark CLI、Docker Compose、README、测试

## P1：0.2.0 已完成

- [x] Redis 分布式限流/租户配额基础：Lua 原子 Token Bucket；租户维度可继续扩展
- [x] YAML 多模型注册表与 Mock/Transformers/vLLM 配置化路由
- [x] 真正的上游 token-by-token vLLM SSE 转发、用量回传与取消传播
- [x] Benchmark 短/中/长混合负载、并发矩阵与可复现结果制品
- [x] 单机 NVML GPU 指标
- [x] Grafana dashboard JSON 与自动 Provisioning

## P1.5：0.3.0 已完成

- [x] Shortest-Aging 与可配置最大等待时间
- [x] health/Benchmark 制品记录调度策略、Worker 与最大等待参数
- [x] 1/2/3 秒真实 vLLM 选参 Pilot
- [x] FIFO/Shortest/Aging 三策略、三并发、三轮真实 A/B/C 与成对报告

## P2：0.4.0 已完成 / 后续扩展

- [x] 用真实 vLLM 重跑 FIFO/Shortest 流式 Benchmark，保留固定到达序列、原始样本和 A/B 报告
- [x] 实现 `quota_fair` 长短 lane 配额轮转，配置阈值与短请求配额，并补齐单元测试
- [x] 用同一 workload、固定 seed 和输出参数完成 FIFO/Shortest/Aging/Fair 四策略真实 vLLM 对比
- [x] 保存 Fair 三轮原始样本、A/B/C/D 聚合和三组 pairwise 报告
- [ ] 使用同一 workload 和输出参数形成 Transformers/vLLM 对比报告
- [ ] SGLang adapter
- [ ] 每模型独立队列、容量与租户 Token 配额
- [ ] 多 Gateway/多 Worker 注册、心跳和负载路由
- [ ] 集群 DCGM 指标、Kubernetes 和自动扩缩容
- [ ] Prefix Cache、`max_num_seqs`、上下文长度和准入策略实验矩阵

## 真实性边界

- 本地 Mock 测试只能证明网关协议、队列和控制逻辑。
- 没有 GPU/模型权重时，不宣称真实 vLLM 吞吐或 GPU 指标。
- Benchmark 中的 P95/P99 只在真实运行数据产生后写入 README。
