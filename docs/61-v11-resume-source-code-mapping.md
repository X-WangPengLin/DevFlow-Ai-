# DevFlow RAG 简历与源码映射

## 1. 多阶段混合检索优化

- 知识库工作台调用 [answer_advanced](../services/api/src/devflow_rag/api/routes.py)，进入 [advanced_rag.answer / retrieve](../services/api/src/devflow_rag/advanced_rag.py)。 [rewrite](../services/api/src/devflow_rag/query_rewrite.py) 保留原问题。确定性指代依赖 [rewrite_question](../services/api/src/devflow_rag/conversation_summary.py) 提供的权威且唯一的主体。模糊主体回退。
- [parent_child_retrieval.compare](../services/api/src/devflow_rag/parent_child_retrieval.py) 通过同一底层知识库范围查询 PostgreSQL pgvector，再调用 [bm25 / rrf](../services/api/src/devflow_rag/retrieval_lab.py) 和 [CrossEncoder.rerank](../services/api/src/devflow_rag/cross_encoder.py)。默认原排序。窗口模式在 tokenizer 截断后只为前六个候选增加一次窗口，保留原有对照。
- [chunk_page](../services/api/src/devflow_rag/parent_child_chunking.py)、[build](../services/api/src/devflow_rag/parent_child_index.py) 管理父子片段、阶段代际及真实 Embedding。实际验证见 [V11-03](54-v11-parent-child-validation-report.md)、[V11-06](60-v11-integrated-advanced-rag-validation-report.md)。较大的 Child 在真实精排上可能退化。

## 2. 可信生成与幻觉控制

- [evidence_packing.pack](../services/api/src/devflow_rag/evidence_packing.py) 对授权来源做父回溯、核心优先、区间去重和预算限制。 [ContextLimit.assemble](../services/api/src/devflow_rag/context_budget.py) 控制模型上下文并区分估算与实际 Token。
- [Answer、Claim、Verdict、structured、verify](../services/api/src/devflow_rag/advanced_rag.py) 从真实 Qwen3 JSON Schema 输出，到 Pydantic、原件回读、显式反证规则、第二次模型核验和整体拒答。 [单元测试](../services/api/tests/test_advanced_rag.py) 覆盖错误引用、反证、原文短引文、超时及坏 JSON。真实模型判断不保证语义正确，开发验收保留假阴性与负结果。

## 3. 多轮记忆与 Agent 编排

- [conversation_summary.inspect / summarize](../services/api/src/devflow_rag/conversation_summary.py) 执行授权历史、滚动版本、原文引用与重启复用。 [diagnosis_session.build_graph / submit](../services/api/src/devflow_rag/diagnosis_session.py) 持久化人机环节的中断和恢复。Working Memory 仍用 Checkpoint 和工具账本，Long-term Memory 仍用 [incident_memory.archive / lookup / revoke](../services/api/src/devflow_rag/incident_memory.py)。
- [摘要测试](../services/api/tests/test_conversation_summary.py) 和 [会话测试](../services/api/tests/test_diagnosis_session.py) 核验引用、反证和跨重启。短历史可能因为摘要元数据增加 Token。未明确的多个主体不会自动选择。

## 4. Agent Runtime 与故障诊断

- [agent_harness.Execution、advance、execute_attempt](../services/api/src/devflow_rag/agent_harness.py) 管理执行权、事务、重试、截止时间、Checkpoint 和取消。 [diagnosis_agent.invoke_tool / verify_evidence](../services/api/src/devflow_rag/diagnosis_agent.py) 可选取用同一 Advanced RAG 检索器与证据包，继续由 [observations.reduce](../services/api/src/devflow_rag/observations.py) 和 [diagnosis.assess_observations](../services/api/src/devflow_rag/diagnosis.py) 维护现场与候选状态。诊断不发起两次问答 Chat。
- [Harness 回归](../services/api/tests/test_agent_harness.py)、[资源权限](../services/api/tests/test_deployment_access.py) 及 [业务验收](60-v11-integrated-advanced-rag-validation-report.md) 支持工程记录。工具物理执行可能在未提交窗口重试，语义质量及独立集评测仍受双人审核和冻结门禁约束。
