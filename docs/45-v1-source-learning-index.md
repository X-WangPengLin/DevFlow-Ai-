# V1.0 源码学习索引

沿真实请求顺序阅读。后端模块路径以下均相对仓库根目录。

| 顺序 | 路径及入口 | 追踪方式 | 面试知识点 |
|---|---|---|---|
| 1 | `services/api/src/devflow_rag/api/routes.py`、`access.py` 的 `authorize`、`ensure_owned` | 从 `apps/web/src/app/knowledge/page.tsx` 到 FastAPI，跟随知识库 ID、独立资源 ID 及原件下载 | Session Cookie、Origin、身份与资源权限 |
| 2 | `services/api/src/devflow_rag/knowledge.py` 的 `ingest`、`_locate_parts`、`search`、`answer` | 从原件到块、向量、Top-K，再回查引用；关注 PDF 页和字符区间 | Chunking、向量维度、证据溯源、拒答 |
| 3 | `services/api/src/devflow_rag/retrieval_lab.py` 的 `compare`、`bm25`、`rrf`、`guarded_rrf`，以及 `cross_encoder.py` 的 `CrossEncoder` | 跟踪同一查询的召回、融合、精排及有效模式，读 `rerank_worker.py` 的模型推理进程 | 稀疏/稠密、融合、排序与延迟取舍、真实超时 |
| 4 | `observations.py` 的 `reduce`、`diagnosis.py` 的 `report_for_observations` 和 `assess_observations`、`candidate_evidence.py` | 比较正向观察、直接反证、竞争解释、同名跨 Namespace | 规则 + RAG 分工、作用域、现场事实与一般线索 |
| 5 | `diagnosis_agent.py` 的 `compile_graph`、`invoke_tool`，以及 `agent_harness.py` 的 `advance`、`execute_attempt` | 比较路由条件、工具参数校验、重启前后 checkpoint 和工具账本 | LangGraph、Tool Calling 白名单、幂等、短期状态 |
| 6 | `diagnosis_session.py` 的 `build_graph`、`submit`、`trace` 与 `diagnosis_checks.py` 的 `plan` | 用报告选择核查题、定位人工中断再恢复 | HITL、状态机、补充观察和预算 |
| 7 | `incident_memory.py` 的 `archive`、`lookup`、`revoke` | 比较人工确认、语义索引、撤销时的在线和历史状态 | 三层 Memory、版本、数据隔离、故障相似度边界 |
| 8 | `services/api/evaluate_e01.py`、`pilot_evaluation.py` 的 `freeze_gate` | 对照开发、受控、工程及独立实验分母和门禁 | 评测泄漏、消融、指标口径、可复现性 |
| 9 | `infra/docker-compose.app.yml`、`services/api/src/devflow_rag/deployment.py`、`.github/workflows/engineering.yml` | 跟随启动依赖、迁移、就绪和锁定构建 | 运维交付、体系验证、数据持久化 |

表中未再次写出目录前缀的后端模块均位于 `services/api/src/devflow_rag/`。对应可复查指标和负结果见 [最终结果](42-final-technical-results.md)。

## V1.1 核心路径

在知识库选择 Advanced RAG 后，从 AdvancedAnswerQuery 到统一服务，跟踪改写、融合、证据包和逐结论核验。连续排查使用同一个检索入口，状态仍由 A-01/A-02 归约。每一个简历技术点的函数、调用关系和测试见 [简历源码映射](61-v11-resume-source-code-mapping.md)。
