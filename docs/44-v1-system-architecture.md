# 实际系统架构

```mermaid
flowchart LR
    Web["Next.js · 知识库 / 检索实验室 / 诊断 / 审核"] --> API["FastAPI · Cookie / Origin / 知识库所有权"]
    API --> Ingest["解析 Markdown/PDF → 切分 → 记录哈希、页码和字符范围"]
    Ingest --> Store["持久原件卷"]
    Ingest --> Embed["Ollama Embedding"]
    Embed --> PG["PostgreSQL + pgvector"]
    API --> R["Dense · BM25 · RRF · 规则重排 · Dense 优先 · 两路 Cross-Encoder"]
    R --> PG
    R --> CE["可选 ONNX 子进程，预算/超时/显式回退"]
    API --> QA["默认 Dense + 引文约束"]
    QA --> PG
    QA --> Ollama["Ollama 生成"]
    API --> Adv["可选 Advanced RAG"]
    Adv --> Rewrite["查询改写 / 权威会话上下文"]
    Rewrite --> Child["Child Dense + BM25 → RRF → ONNX"]
    Child --> Pack["Parent 回溯 / Evidence Packing"]
    Pack --> Structured["Qwen3 结构化生成"]
    Structured --> Ground["逐结论核验 / 安全拒答"]
    Child --> PG
    Graph --> Child
    Session --> Summary["可选持久摘要 / 预算"]
    Summary --> Rewrite
    Summary --> PG
    API --> Diag["规则识别与现场反证 + 官方文档证据"]
    Diag --> PG
    API --> Session["连续排查图 · 适应性核查 · 人工中断"]
    Session --> Harness["Harness · 额度 / 重试 / 取消 / Trace"]
    API --> Harness
    Harness --> Graph["诊断 StateGraph · 四个只读工具"]
    Graph --> PG
    Graph --> Model["可选 Ollama Tool Calling"]
    Graph --> Memory["独立历史案例引用，仅人工确认记录可检索"]
    API --> Memory
    Memory --> PG
    Session --> PG
    API --> Review["审核角色与追加日志"]
    Review --> Gate["双人审核 / 独立语料 / 签署冻结"]
```

Working Memory 由执行状态、工具日志和 PostgreSQL Checkpoint 构成。Session Memory 保留按主体归约的观察、反证、核查及报告历史。长期 Memory 保留具备人工确认依据的案例版本，撤销不会改写旧报告。统一评测入口为 `services/api/evaluate_e01.py`。

## LangGraph 诊断子图

以下 Mermaid 来自仓库 `diagnosis_agent.describe_graph()` 的实际输出。虚线为条件边。连续排查外层在每个活动阶段调用 Harness，随后计划核查、执行人工中断并等待，经服务端验证的下一次观察启动后续阶段。

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	extract_observations(extract_observations)
	reduce_observations(reduce_observations)
	plan_retrieval(plan_retrieval)
	retrieve_knowledge(retrieve_knowledge)
	verify_evidence(verify_evidence)
	build_report(build_report)
	__end__([<p>__end__</p>]):::last
	__start__ -.-> build_report;
	__start__ -.-> extract_observations;
	extract_observations -.-> build_report;
	extract_observations -.-> reduce_observations;
	plan_retrieval -.-> build_report;
	plan_retrieval -.-> retrieve_knowledge;
	reduce_observations -.-> build_report;
	reduce_observations -.-> plan_retrieval;
	retrieve_knowledge -.-> build_report;
	retrieve_knowledge -.-> plan_retrieval;
	retrieve_knowledge -.-> verify_evidence;
	verify_evidence -.-> build_report;
	verify_evidence -.-> plan_retrieval;
	build_report --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc

```
