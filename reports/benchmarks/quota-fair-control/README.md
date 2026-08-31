# quota_fair 控制验收

这是配额轮转调度器的本地 Mock HTTP 验收制品，不用于声称模型性能。

- workload：`real-vllm-mixed.jsonl`
- 并发：4
- 计时请求：短/中/长各 2 个，共 6 个
- 调度器：`quota_fair`
- 配置：预计 Token 阈值 768，短 lane 配额 3
- 结果：6/6 成功，错误率 0%

`summary.json` 保存了请求级原始样本、到达序列哈希、网关 ready 快照和 Prometheus 快照。真实模型结论见 [`../real-vllm-scheduler-ab`](../real-vllm-scheduler-ab)。
