# V11-04 证据组装开发验收

**CONDITIONAL PASS。** 偏移、证据选择、上下文预算和浏览器真实问答已验证。三种模式在本批次的标注覆盖持平，仍观察到带有效编号的错误结论。默认问答继续使用原策略，正式独立评测仍为 BLOCKED。

## 真实实验

固定 18 道 V11-03 受控题，每类取候选文件顺序最前的三道，含 6 道多跨度题。每题从隔离恢复库 pc-large 取同一份 Dense Top-5，然后按轮换次序执行三模式，模型均为本地 Qwen3:8b。生成窗口 8192，预留输出 256，统一证据预算 4200（保守估算）。每组均有 18 次真实请求，延迟按共享检索所需耗时加本组组装和生成计算。

| 指标 | Child-only | Parent Expansion | Evidence Packing |
|---|---:|---:|---:|
| 完整证据覆盖 | 12/18 | 12/18 | 12/18 |
| 多跨度全覆盖 | 3/6 | 3/6 | 3/6 |
| 核心 Child 关联保留 | 74/90 | 74/90 | 74/90 |
| 最终证据字符中位数 | 3538.5 | 3565 | 3581.5 |
| 实际输入 Token 中位数 | 985.5 | 985.5 | 999 |
| 实际输出 Token 中位数 | 57.5 | 57.5 | 60.5 |
| 合并时去除重复字符总量 | 286 | 12383 | 15289 |
| 组装中位耗时 | 0.43 ms | 0.65 ms | 0.78 ms |
| 完整问答 P50 / P95 | 3.12 / 9.07 s | 3.23 / 10.99 s | 3.72 / 8.42 s |
| 返回带合格编号的回答 | 15/18 | 15/18 | 15/18 |
| 引用范围覆盖全部标准跨度 | 11/18 | 11/18 | 11/18 |
| 返回引用的原件回读 | 15/15 | 15/15 | 15/15 |

重复字符为所有被接纳候选的字符数总和减去去重后的字符数，父扩展重叠核心时也计入；数字不等价于发往模型的净压缩比例。18 题规模较小，延迟分位数包含加载和运行波动。

PC-06 的三个证据包都缺少指定跨度。模型生成了与标准证据相反的扩缩容结论，并带上了通过编号检查的引用。PC-07 的包已有两处标注范围，旧规则仍拒答。PC-02 三个模式均触发生成长度限制并拒答，PC-15 同样因证据或引用规则被拒。程序回读只能证明引用的内容与位置真实，不能作为 Faithfulness 或 Answer Correctness 的人工评分。固定排名对照没有显示覆盖收益，因此保留实验开关，并将语义校验留到 V11-06。

[汇总](../data/evaluation-runs/v11-04/experiment/summary.json) · [18 题真实逐题 Trace](../data/evaluation-runs/v11-04/experiment/traces.jsonl) · [源码、模型和配置指纹](../data/evaluation-runs/v11-04/experiment/provenance.json)

## 验证证据

- 34 项集中测试通过，覆盖原路径保护、原件核验、核心优先、重复区间、跨版本拒绝、输出预留、空证据、异常回退、模型输入恰为最终 Pack、无法引用预算丢弃的证据、以及改写后的原始检索范围。真实授权边界沿用父子索引和资源权限的既有集成回归。 [集中测试](../data/evaluation-runs/v11-04/focused.log)
- 真实 PostgreSQL 上将证据上限设为 128 后安全返回 `no_evidence`，未调用模型。附带指令的自编文本通过真实 Qwen3 验证，模型按问题和有效原文返回带引用的路径，未复述注入文本要求的标记。该检查为单一受控场景。 [真实边界验证](../data/evaluation-runs/v11-04/real-protection.json)
- Firefox 从原 Flat 比较切换父子三模式，调整预算为 3900，查看实答、Child 排名、Parent 上下文、取舍记录、原文引用及实际 Token，并下载真实 JSON。 [Firefox 日志](../data/evaluation-runs/v11-04/firefox.log) · [界面截图](../data/evaluation-runs/v11-04/firefox-packed.png) · [浏览器原始下载](../data/evaluation-runs/v11-04/downloads/devflow-retrieval-trace.json)
- TypeScript、Next.js 生产构建、M3 受控回归已执行。全量后端在模型实验结束后串行执行，**186 项通过，0 失败，0 跳过**。 [类型检查](../data/evaluation-runs/v11-04/web-types.log) · [生产构建](../data/evaluation-runs/v11-04/web-build.log) · [M3 报告（8/8）](../data/evaluation-runs/m3-controlled-20261209T123603429409Z/report.md) · [全量回归](../data/evaluation-runs/v11-04/backend.log)

主库未迁移，实验采用上一轮验证的隔离父子索引。旧表指纹与 V11-03 一致，V1.0 基线快照未改动。E-01 门禁退出 2，逐题结果为 0，原因仍为缺少双人审核。提交候选的干净索引快照按 CI 无受控语料口径复测，135 通过、38 项需隔离依赖而跳过。此次提交范围为可运行源码、测试与技术文档，评测数据及原始运行产物仍由本地保存。 [门禁](../data/evaluation-runs/v11-04/formal-gate/14bc82058d454d21b31daaacf505a9a1/summary.json) · [提交快照复测](../data/evaluation-runs/v11-04/staged-backend.log) · [请求脱敏记录](../data/evaluation-runs/v11-04/requests-redacted.jsonl)下一项唯一推荐 V11-05，对授权历史进行结构摘要与版本溯源，保留 A-01 观察状态和原始报告。
