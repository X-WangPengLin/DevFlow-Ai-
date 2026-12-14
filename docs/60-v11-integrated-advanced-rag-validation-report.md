# V11-06 Advanced RAG 业务验收

本轮在本机隔离 PostgreSQL 库和真实 Ollama、ONNX Reranker 上执行开发验收。知识首页和连续诊断维持原默认配置，Advanced RAG 由用户按需选择。正式独立质量评测门禁返回 BLOCKED，退出码为 2，原因是 M1-HOLDOUT-PILOT-001 尚缺两位不同人工审核人；正式结果为零行。

## 环境与复现

数据库使用 V11-05 的隔离克隆，迁移版本 0011，保留 28 份进入检索的开发文档和 839 个 Flat Chunk，以及已存在的父子结构。开发对照选择全库 pc-large，候选预算为 30，Top-K 为 5，标题增强与额外精排窗口关闭。生成和语义核验使用 qwen3:8b，Embedding 使用 qwen3-embedding:4b。ONNX Cross-Encoder 使用 cross-encoder/mmarco-mMiniLMv2-L12-H384-v1，revision 1427fd652930e4ba29e8149678df786c240d8825。所有测试均未升级主库。 [集成设计](59-v11-integrated-advanced-rag-design.md)

复现时按 [父子检索验证](54-v11-parent-child-validation-report.md) 在隔离库建立全库 pc-large。对于下表相同问题，依次 POST 到同知识库的 /answer 和 /advanced-answer，后者提供 profile_id。按 Trace 检查原始召回、融合、精排、父块、最终 Evidence Pack、提案、核验、引用和耗时。业务截图、逐题 JSON 与脚本留在本机 data/evaluation-runs/v11-06，包含原文片段和合成诊断会话。本文汇总可公开的验证结果。

## 12 道真实模型开发对照

| 案例 | 问题 | 稳定链路 | Advanced RAG |
| --- | --- | --- | --- |
| nginx-log | NGINX 默认错误日志的相对路径是什么？ | 回答 | 回答，4 条结论核验通过 |
| docker-ps | Docker 怎么列出运行中的容器？ | 拒答 | 模型拒答 |
| proxy | NGINX reverse proxy 在文档中有哪些用途？ | 回答 | 4 项中 1 项证据不足，整体拒答 |
| rollout | 只扩缩容 Kubernetes Deployment 会触发 rollout 吗？ | 拒答 | 2 项证据不足，整体拒答 |
| error-code | Kubernetes CrashLoopBackOff 在 kubectl 输出中属于哪个字段？ | 回答 | 模型拒答 |
| pending | Kubernetes Pod Pending 阶段可能正在拉镜像吗？ | 回答 | 回答，2 条结论核验通过 |
| evidence | 如何查看 Kubernetes hostnames Service 的 EndpointSlice，没端点时要核对什么？ | 回答 | 4 项中 3 项证据不足，整体拒答 |
| logs | 容器反复重启，Kubernetes 上次崩溃前的日志怎么看？ | 回答 | 4 项证据不足，整体拒答 |
| ready | kubectl describe pod 的容器详情中 Ready 字段表示什么？ | 回答 | 模型拒答 |
| no-evidence | NGINX 文档说明怎样修复量子计算机冷却系统吗？ | 拒答 | 模型拒答 |
| scope | Docker bridge 网络对 IPv4 与 IPv6 子网分别有什么要求？ | 回答 | 4 项中 2 项证据不足，整体拒答 |
| version | Debian 上 NGINX 基本认证示例用什么软件包？ | 回答 | 4 项中 2 项证据不足，整体拒答 |

返回可回答数为 9/12 和 2/12。两种策略均回答 nginx-log、pending，均拒答 docker-ps、rollout、no-evidence。其余 7 道从稳定链路的回答变为 Advanced 拒答。回读和精确位置核验验证引用出处，当前证据不足的裁定包含实际覆盖欠缺、模型负判和短引文未锚定。生成与核验均由 Qwen3 执行，开发样本也未做独立人工答案评分，因此不能将拒答差异直接换算为正确率或者幻觉率。保留稳定策略作为默认入口。

| 用时与 Token | 次数 | P50 | P95 |
| --- | ---: | ---: | ---: |
| 稳定 HTTP 墙钟时间 | 12 | 11.94 s | 19.47 s |
| Advanced 服务端时间 | 12 | 17.01 s | 21.94 s |
| Query Rewrite | 12 | 2.11 s | 2.35 s |
| ONNX 推理 | 12 | 0.44 s | 0.53 s |
| Qwen3 结构化生成 | 12 | 7.44 s | 10.04 s |
| Qwen3 语义核验 | 8 | 7.98 s | 9.75 s |
| 生成输入 / 输出 Token | 12 | 1052.5 / 146 | 1156 / 266 |
| 核验输入 / 输出 Token | 8 | 1155 / 202 | 1195 / 262 |

P95 使用 nearest-rank。Advanced 共 32 次 Chat，包括 12 次改写、12 次生成和 8 次核验。每题一次 Embedding。12 次 ONNX 全部实际执行、无降级。HTTP 墙钟与服务端时间包含的范围略有不同。把 Reranker 指向未安装模型后，独立实测返回 model_not_installed、executed=false，Top-5 与实际 RRF 排序一致。过期预算、坏 JSON 和错误引用由自动化测试核验。

## 指代与截断对照

基于隔离库的原有合成会话，QR-013 至 QR-016 均取得唯一可信主体，保留原问题并附加主体，零次改写模型调用。多主体不自动选定由单元测试覆盖。这里验证的是输入来源和改写行为，未计量这些四项对应的检索质量。

| 原 Top-5 漏召回题 | 普通精排 | 尾窗精排 |
| --- | ---: | ---: |
| M1-033 | 2 | 2 |
| M1-034 | 6 | 6 |
| M1-036 | 5 | 5 |
| M1-037 | 3 | 3 |
| M1-038 | 3 | 3 |
| M1-049 | Top-10 未发现完整标注范围 | Top-10 未发现完整标注范围 |

按来源文件、原件 SHA 和 Child 完整包含标注区间匹配。实际 tokenizer 为每次窗口模式追加 6 个候选窗口，ONNX 用时约 0.42–0.45 s 变为 0.49–0.50 s。六题名次均未变化，尾窗保持可选。此对照使用 pc-large，保留历史 Flat Dense 42/48 原指标，当前表不用于推断全开发集收益。

## 两个历史生成失败

- PC-06 历史 Evidence Pack 中，“只有在进行扩缩容时才会触发 rollout”可通过旧编号校验，本次批量核验在原历史包中得到 INSUFFICIENT 并拒答。独立反证检查加入真实原文 “Other updates, such as scaling the Deployment, do not trigger a rollout.” 后得到 CONTRADICTED。此追加反证验证与历史 Pack 回放独立执行。
- V11-05 将同一个合成会话及原问题回放到新入口。最终仍拒答，其中 3 项为 SUPPORTED、1 项为 INSUFFICIENT。保留了逐项定位，未恢复完整答案。

## 本地逐题产物指纹

| 文件 | SHA-256 |
| --- | --- |
| paired.jsonl | b8a831a89da6bfaa0ff9615436aac9b39f78442370b145c4f14660862055bcab |
| historical.json | 62607323aae9799e6763849960b022f5208530be45a529b171a3bef25a34a410 |
| retrieval-check.json | 17075454dcbe6d2e862b2c8c9a5e2d9406c468b27e9d468ed940309b95117906 |

## Firefox、自动化与结论

真实 Firefox WebDriver BiDi 使用隔离会话账号和 Next.js 生产构建。知识库页完成登录、选择 Advanced RAG、真实 ONNX 精排、逐结论核验、原文高亮与 JSON 导出。连续诊断完成 FailedScheduling 的三轮观察，提交 CPU 不足及解除观察，在人工节点刷新页面恢复，看到摘要版本 1 和 2 与最终报告，并导出 Trace。每轮执行一次检索、一次 Embedding 和真实精排，诊断图的回答模型调用为 0。独立的会话摘要返回真实 Token 用量，第二版记录输入 341、输出 32、耗时 1.64 s。截图为 firefox-grounded-answer.png、firefox-diagnosis-trace.png 和 firefox-diagnosis-resumed.png。

M3 受控回归为 8/8，产物在 data/evaluation-runs/m3-controlled-20261214T014013712092Z。前端在 apps/web 执行 pnpm typecheck 和 pnpm build，均通过。后端全量 pytest 使用隔离的 D-01、G-02 PostgreSQL 测试库与临时上传目录，200 项通过，父子索引的 2 个环境依赖用例在此命令内跳过。随后在独立的 v1103_development 预构建库实跑同两项，2 项均通过。真实模型探测和门禁与自动化用例分开记录。

Evidence Pack 的保守 UTF-8 估算为 3,184–4,202，计量方法与 Ollama 实测 Token 不同。PC-06 原包批量核验耗时 4.44 s，输入 1,092 / 输出 61 Token。加入已核对反证后的确定性规则未使用 Chat。V11-05 回放耗时 19.19 s，包含三次 Chat，生成和核验输入分别为 1,239 / 942 Token。实际 Ollama 权重的 SHA-256 为 qwen3-embedding:4b 的 df5bd2e3c74cd8d069d21dc038f1b359fcdc9458fce1c99bd43c9eb1518ff907，qwen3:8b 的 500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41。

结论为 **CONDITIONAL PASS**。真实业务接入、引用回读、历史错误结论拦截和连续诊断已验证。回答覆盖退化和额外延迟需要在发布准备中复核。后续将 V11-07/V11-08 合并为综合验收与发布准备。保持双人审核和冻结要求，同时保留原默认策略与独立试点数据。
