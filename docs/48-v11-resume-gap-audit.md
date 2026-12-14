# V11-01 简历需求与 V1.0 基线审计

本文件保留 V1.0 历史审计。V11-06 最新技术实现、测试及限制见 [V1.1 简历源码映射](61-v11-resume-source-code-mapping.md)。

审计日期为 2026-12-09。V11-01 记录当前实现、工程验证和质量证据。简历要求的 300 道人工题、Recall@5 95% 和 MRR@10 0.91 仍是目标。

## 简历需求映射

实现列描述当前代码范围，验证列对应所列工程证据。历史真实运行、单元回归和正式独立评测的证据等级各自标出。以下所有源码路径都指当前工作区。

| # | 要求 | 实现 | 验证 | 源码与证据 |
|---|---|---|---|---|
| 1 | BM25 + Dense 双路召回 | IMPLEMENTED | VERIFIED | [`retrieval_lab.compare`](../services/api/src/devflow_rag/retrieval_lab.py#L104) 同一已过滤语料范围计算 BM25 与 Dense。R-01 有真实开发集逐题输出。 |
| 2 | RRF | IMPLEMENTED | VERIFIED | [`rrf` 和 `guarded_rrf`](../services/api/src/devflow_rag/retrieval_lab.py#L58) 执行排名融合与 Dense 保护策略。R-01 记录真实收益和损失。 |
| 3 | Cross-Encoder Rerank | IMPLEMENTED | VERIFIED | [`CrossEncoder`](../services/api/src/devflow_rag/cross_encoder.py#L22) 使用独立进程推理。实验室支持 Dense/RRF 后精排与显式降级。R-01 历史真实 ONNX 推理，本轮复核模型文件哈希和测试。 |
| 4 | 通用 Query Rewrite | NOT IMPLEMENTED | NOT VERIFIED | [`choose_refinement` / `refinement_request`](../services/api/src/devflow_rag/diagnosis_agent.py#L293) 只允许诊断从给定检索模板中选择，无法自由改写知识问答、多轮指代或联合召回。 |
| 5 | Parent-Child Chunking | NOT IMPLEMENTED | NOT VERIFIED | [`Chunk`、`_chunks`、`_locate_parts`](../services/api/src/devflow_rag/knowledge.py#L45) 存储平面片段及章节和字符定位，缺少父块结构、关系与子索引配置。已离线核查平面基线。 |
| 6 | Parent-Child Evidence Packing | NOT IMPLEMENTED | NOT VERIFIED | [`answer`](../services/api/src/devflow_rag/knowledge.py#L345) 直接组装平面检索片段。缺少父块回溯、同版本跨度合并、Token 限额组装和组装选取轨迹。 |
| 7 | Qwen3 证据约束生成 | PARTIAL | VERIFIED | `answer` 调用可配置 Ollama 聊天模型，提示限定英文原件证据并对部分输出拒答。D-02 有历史同机端到端验证，本轮验证边界测试与本机模型标签；完整 V1.1 管线和逐结论证据支持待验。 |
| 8 | 问答模型结构化输出 | PARTIAL | NOT VERIFIED | API 统一返回 `answer/citations/answerable`，但 `answer` 读取自由文本并解析编号。诊断模板选择已有结构化工具输入校验，未覆盖知识问答生成 schema。 |
| 9 | 引用校验与原文定位 | PARTIAL | VERIFIED | `_locate_parts` 定位原文，`answer` 校验编号与部分命令前缀。诊断 [`verify_evidence`](../services/api/src/devflow_rag/diagnosis_agent.py#L375) 还核验证据。已验证字符定位与现有保护规则，逐结论语义蕴含仍需人工评估。 |
| 10 | 历史对话摘要 | NOT IMPLEMENTED | NOT VERIFIED | [`phase_report` / `build_graph`](../services/api/src/devflow_rag/diagnosis_session.py#L45) 已管理会话状态与报告，缺少早期对话的 Token 触发压缩、独立摘要版本和可追溯持久化。 |
| 11 | Token 预算及上下文管理 | PARTIAL | VERIFIED | [`execution_budget`](../services/api/src/devflow_rag/diagnosis_agent.py#L470) 与 [`model_usage` / `reliability_policy`](../services/api/src/devflow_rag/agent_harness.py#L112) 管理诊断运行与模型预算。知识问答仍按固定片段数拼接，没有共享 Token 预算的证据和历史配额。 |
| 12 | LangGraph State / Checkpoint | IMPLEMENTED | VERIFIED | [`compile_graph`](../services/api/src/devflow_rag/diagnosis_agent.py#L448)、[`saver`](../services/api/src/devflow_rag/agent_harness.py#L41) 和 [`execute_attempt`](../services/api/src/devflow_rag/agent_harness.py#L545) 对应持久化状态与节点恢复。G-02/G-03 历史真实故障窗口及 D-02 回归可复核。 |
| 13 | 多轮连续追问与诊断恢复 | IMPLEMENTED | VERIFIED | 诊断 [`drive`、`submit`](../services/api/src/devflow_rag/diagnosis_session.py#L195) 基于核查项接收现场观察并沿会话重算；Harness `advance` 恢复执行。G-04/E-01 有受控验证。通用知识问答的多轮指代是 #4/#10 的缺口。 |
| 14 | Agent Harness 可靠执行 | IMPLEMENTED | VERIFIED | [`Execution`、`pause`、`cancel`、`advance`](../services/api/src/devflow_rag/agent_harness.py#L277) 实现日志复用、互斥、重试与预算。历史进程终止验证覆盖已提交结果复用；外部工具物理调用允许在未提交窗口重新执行。 |
| 15 | 日志规则与 RAG 双通道诊断 | IMPLEMENTED | VERIFIED | [`extract_observations`、`assess_observations`、`report_for_signals`](../services/api/src/devflow_rag/diagnosis.py#L51) 保持现场支持、文档线索与反证语义。E-01 受控 13 例上规则信号 13/13、RAG-only 3/13、融合 13/13，适用范围为受控样例。 |

回归索引为 [问答保护](../services/api/tests/test_answer_grounding.py)、[双路融合](../services/api/tests/test_retrieval_lab.py)、[模型与降级](../services/api/tests/test_cross_encoder.py)、[诊断](../services/api/tests/test_diagnosis.py)、[Agent](../services/api/tests/test_diagnosis_agent.py)、[Harness](../services/api/tests/test_agent_harness.py)、[持续会话](../services/api/tests/test_diagnosis_session.py)、[长期案例](../services/api/tests/test_incident_memory.py)、[评测](../services/api/tests/test_evaluate_e01.py)。历史运行参见 [R-01](22-r01-retrieval-validation-report.md)、[E-01](34-e01-quality-validation-report.md)、[D-02](39-d02-release-candidate-validation.md) 和 [最终技术结果](42-final-technical-results.md)。

## V1.0 基线快照

| 对象 | 固定记录 |
|---|---|
| Git 与代码 | HEAD `c0eb71449d22036812b06a6018ee55d31f59d8f1`，工作树已有未提交内容。以逐文件内容 SHA-256 固定 103 个工作树文件，含源文件、测试与构建/运行配置，聚合值 `0ed471a0b141c69b027225abddc740169bbd858e6f2098595c06cb36b011bbc2`。清单内对应 D-02 发布候选全部匹配。R-01 历史记录中的 `knowledge.py`、`core/config.py` 与现状有差异，历史结果按原实验版本解释。 |
| 数据库 | 主库最近一次只读实证为 `0006_agent_reliability`，D-02 隔离库已验证 `0009_local_access`。当前 Docker 不可用，实时连通性、当前版本、向量与行数未验证。 |
| Embedding 和生成 | 配置分别为 `qwen3-embedding:4b`、`qwen3:8b`。本机 Ollama 标签摘要分别为 `df5bd2e3c74cd8d069d21dc038f1b359fcdc9458fce1c99bd43c9eb1518ff907`、`500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41`。模型存在性独立于本轮推理验证。 |
| 精排 | `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1`，revision `1427fd652930e4ba29e8149678df786c240d8825`，INT8 ARM64 ONNX、CPUExecutionProvider，R-01 帧记录 30 候选、batch 8、max length 256、timeout 30 秒。模型和 tokenizer SHA-256 与历史轨迹匹配。 |
| 语料与分块 | 28 份原始文档逐份匹配清单 SHA-256。复用现行平面分块、定位逻辑离线重建 839 个跨度。现行为 Markdown 标题/段落切分及 PDF 逐页提取，字符上限 1000。完整清单记录实际文件与跨度摘要。 |
| 检索 | R-01 原配置中候选数 30、RRF k=60、BM25 k1=1.2、b=0.75、Dense 优先保护 3、规则精排 limit 20，权重为词项覆盖 0.7、邻序词对 0.2、RRF 0.1。规则精排与模型推理分别记录。 |
| 开发题和原实验 | 50 候选，48 正例、2 负例。候选版本 `e059852aaeaaa60da0b460f241c3a97cfc08d53ae4fe94877fdea19dc89549ba` 与 R-01 记录匹配。逐题原始输出和 E-01/D-02 证据的哈希随快照记录。 |
| 测试 | 历史 D-02 完整后端 146 项通过。本轮运行问答保护、检索、精排和 E-01 门禁四个模块，21 项通过。本轮未重跑完整系统及前端构建。 |

快照为本地可复核内容指纹，独立于 Git 提交、主库备份和题集冻结。原始证据、配置摘要和复核入口见 [基线清单](../data/evaluation-runs/v11-01/baseline.json)、[只读采集脚本](../data/evaluation-runs/v11-01/capture.py)、[本轮 pytest 日志](../data/evaluation-runs/v11-01/targeted-pytest.log)。运行文件在 Git 忽略目录。基线清单自身的 SHA-256 为 `0201bda6aee1a177cf9c0691e16c3df7a736476af72fb4319969e265d1277542`。每份原件的跨度摘要按原顺序计算，输入为章节、页码、起止字符和证据文本摘要。本轮从 `services/api` 执行 `.venv/bin/python -m pytest -q tests/test_answer_grounding.py tests/test_retrieval_lab.py tests/test_cross_encoder.py tests/test_evaluate_e01.py`。

Docker 连接阻塞了实时数据库核对。本轮执行 `evaluate_e01.py audit` 检查已有记录，开发题 0/50 人工批准、独立试点 20 道仍待审核。探测 `formal-pilot --base-id 2` 在审核门禁退出 2，要求 M1-HOLDOUT-PILOT-001 具有两名不同审核人的审核，无逐题运行结果。 [门禁状态原件](../data/evaluation-runs/v11-01/formal/705648a87ae7449e80fa6dfde556dabb/summary.json)

## 语料覆盖与失败案例

27 份 Markdown、1 份 PDF。Docker 10 篇/178 块，Kubernetes 8 篇/427 块，NGINX 10 篇/234 块。片段最小/中位/最大长度为 5/719/1000 字符，共 40 片无标题。一组完全相同的文本出现在 `kubernetes-quick-reference.md` 的 [6070,6077) 与 [12239,12246)，属于两个不同原文位置；现阶段保留其出处。离线重建不证明主库即时索引状态。

以下按 R-01 的 [20261130T140133732631Z 原始逐题结果](../data/evaluation-runs/r01-development-20261130T140133732631Z/traces.jsonl) 重汇总。该次记录的耗时与 R-01 文档汇总所用的另一轮运行不同。命中标准为标注目标跨度相交；候选池为该模式对应的可用候选池，MRR@10 按首次命中目标跨度计。

| 检索路径 | Top-5 | 候选池命中 | 标注跨度 MRR@10 |
|---|---:|---:|---:|
| Dense | 42/48 | 48/48 | 0.7363 |
| BM25 | 17/48 | 29/48 | 0.2191 |
| RRF | 34/48 | 48/48 | 0.5076 |
| 规则精排 | 32/48 | 47/48 | 0.4925 |
| Dense 优先融合 | 42/48 | 48/48 | 0.7356 |
| Dense + Cross-Encoder | 44/48 | 48/48 | 0.6736 |
| RRF + Cross-Encoder | 44/48 | 48/48 | 0.6566 |

RRF 补回 037/038，同时有十题移出前五。两路真实精排各补回 033/034/037/038，各新增两题漏召回，Dense 精排丢失 013/040，Hybrid 精排丢失 013/044。两路精排 Top-5 各净增两题，MRR@10 均下降。历史 P50 整段检索耗时为 Dense 92.3 ms、Dense 精排 516.3 ms、Hybrid 精排 540.1 ms。

| 题号 | Dense | BM25 | RRF | Dense 精排 | Hybrid 精排 | 下一步诊断假设 |
|---|---:|---:|---:|---:|---:|---:|---|
| M1-033 | 14 | — | 26 | 2 | 2 | 目标已在 Dense 池内，优先研究命令语义和排序。 |
| M1-034 | 16 | 16 | 9 | 3 | 4 | 精排能上移；改写需专门检验限定条件和否定语义的保留。 |
| M1-036 | 8 | 5 | 6 | 15 | 13 | 证据进入多个池却被精排后移；检查截断和跨片段上下文。 |
| M1-037 | 8 | 1 | 3 | 4 | 4 | 词项匹配有收益，改写应保留原词。 |
| M1-038 | 11 | 4 | 3 | 3 | 3 | 混合召回已改善排名；检验联合检索能否维持精确术语收益。 |
| M1-049 | 7 | — | 19 | 10 | 12 | 目标已召回，需区分主题相似片段和标准证据的范围。 |

`—` 表示历史对应候选池内未命中。排名变化可验证，表中原因是假设。六题均有 Dense 候选证据，整体重写或扩充父块无法先验消除排序损失；这些题继续保留。当前结果为开发诊断，尚无完整相关性标注和独立质量指标。
