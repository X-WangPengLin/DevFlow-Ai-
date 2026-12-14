# 系统架构：知识库、检索实验室与故障诊断

总体目标参见 [原始设计](DevFlow-RAG-%E9%A1%B9%E7%9B%AE%E6%80%BB%E4%BD%93%E8%AE%BE%E8%AE%A1.md) 和 [架构图 SVG](DevFlow-RAG-总体架构图.svg)。图中多数模块为后续里程碑规划，不代表 M0 已实现。原始设计提及的 `.mmd` 文件不在本次收到的资料中；保留现有 SVG 作为可编辑来源。

```text
浏览器 → Next.js 知识库工作台 → FastAPI
                                 上传 → Markdown/PDF 解析 → Chunk → Ollama Embedding
                                                        → SQLAlchemy → PostgreSQL + pgvector
                                 提问 → Ollama Embedding → Dense Top-K → Ollama 回答 + 原文引用
Alembic → PostgreSQL（vector 扩展、知识库/文档/片段表、片段原文偏移）
```

## 代码边界

- V11-05 扩展 Session Memory。授权消息和来源绑定的滚动摘要通过独立表持久存储，模型仅选择可信引用。上下文预算用于摘要、会话改写与可选证据问答。见 [设计](57-v11-conversation-summary-design.md)。
- V11-06 在知识库问答与连续诊断开放可选 Advanced RAG。两条链路共用层级混合检索与证据组装，知识问答另行生成和核验结论。见 [集成设计](59-v11-integrated-advanced-rag-design.md)。

- V11-04 在可选父子问答实验中按原件和版本合并证据区间，先放高排名 Child，再扩展 Parent。系统提示、问题、原文证据及预留输出受统一上下文预算约束。真实 Qwen3 只接收最终证据包，旧问答和默认实验沿用原路径。见 [证据组装设计](55-v11-evidence-packing-design.md)。

- V11-03 在独立 profile 持久化父块、子块及子块向量。在实验室按 profile 读取授权范围内的 Child Dense/BM25/RRF 和模型精排，用原件 SHA、文档版本与字符跨度核验并回溯 Parent。主问答、诊断和默认实验仍使用 Flat。见 [父子索引设计](53-v11-parent-child-chunking-design.md)。

- V11-02 的 [Query Rewrite](51-v11-query-rewrite-design.md) 只在检索实验室按需启用。原问题确定范围，经过核验的扩展词可单独检索或与原查询等权融合。Hybrid 精排继续使用原问题，可下载每阶段 Trace。诊断观察状态、主问答及原七路对照入口保持原有行为。

- V1.0 实际架构与源码导出的 LangGraph 图见 [实际系统架构](44-v1-system-architecture.md)。

- D-01 在 FastAPI 入口验证会话和知识库所有权，下属资源继承该范围。Compose 使用独立初始化容器、持久化原件卷和外部 Ollama。见 [部署与权限](36-deployment-and-security-design.md)。

- E-01 使用 `evaluate_e01.py` 组织评测，复用业务实现与独立试点审核门禁。运行配置、原始结果和质量口径随实验存档。见 [E-01 协议](33-e01-evaluation-protocol.md)。

- G-05 的 `incident_memory.py` 构建独立的人工确认案例版本，与业务报告和运行检查点分开。连续排查可在既有 Harness 内执行 `lookup_incidents`，将历史经验附在报告的独立区域。见 [G-05 设计](31-incident-memory-design.md)。

- G-04 的 `diagnosis_session.py` 使用持久化人工中断编排阶段 Run，`diagnosis_checks.py` 按 A-01/A-02 证据选择下一核查项。现有 Harness 继续负责工具执行和阶段预算。见 [G-04 设计](29-human-in-the-loop-diagnosis-design.md)。

- G-03 的只读工具由 `agent_reliability.py` 分类，Harness 按持久化预算、执行权和期限决定重试或停止。应用行锁串行化取消与报告发布。物理尝试及模型计数保存在 `agent_checkpoint`。参见 [G-03 设计](27-agent-harness-reliability-design.md)。

- `agent_harness.py` 为 G-01 Graph 提供 PostgreSQL Checkpointer 和应用侧运行表、工具账本、互斥与恢复。运行只读访问业务案例，最终实验报告单独保存。详见 [持久化设计](25-agent-harness-checkpoint-design.md)。

- `diagnosis_agent.py` 通过真实 LangGraph 编排底层诊断模块和三个只读工具，按证据及预算选择补充检索、生成报告和结束路径。A-01/A-02 继续负责业务事实和候选判定，原案例历史作为只读输入，见 [G-01 设计](23-langgraph-agent-design.md)。

- `candidate_evidence.py` 使用有限规则标注活动观察中的现场细节。候选按主体关联观察与一般文档，现场反证及冲突不会进入当前建议。参见 [A-02 设计](19-m3-candidate-evidence-design.md)。

- `diagnosis.py` 实现 M3 双通道首版。规则提取输入信号及行号，知识库通道使用预设查询和 Dense 检索。相似度及规则关键词满足条件时，返回带原文编号的候选原因和人工核查步骤。首版覆盖 Kubernetes 的反复退出、拉取镜像失败、调度失败及 HTTP 502，支持的输入信号由规则定义。
- `observations.py` 将本轮输入提取为带主体、轮次、位置与极性的观察。追加诊断按各轮事件归约，只有活动状态触发文档候选。新报告包含本轮观察、活动及非活动状态与变化记录。
- `diagnosis_cases.py` 将每轮报告作为独立快照写入 PostgreSQL。提交前核对报告版本，写入时锁定案例并再次核对。旧版 JSON 可读取并作为兼容输入，原始输入不入库。详见 [A-01 状态设计](17-m3-observation-state-design.md)。
- 诊断规则识别部分紧邻信号的中英文否定表达。缺少证据时，接口按信号提供应补充的信息。旧报告版本可继续读取。`evaluate_m3.py` 调用本地预览接口，对照合成样例并按文件哈希、页码和字符范围检查引用原文。

- `retrieval_lab.py` 提供只读策略对照。Dense 和 BM25 共享知识库、文档状态、Embedding 模型、产品与版本范围。显式产品覆盖自动识别，版本按元数据精确匹配。每路最多取 30 个候选，RRF 按片段 ID 合并，使用常数 60。规则 Rerank 取融合排名前 20 项，按关键词覆盖、相邻词对及融合得分加权重排，权重依次为 0.7、0.2 和 0.1。实验室记录阶段耗时、配置和范围指纹，现有问答仍使用 Dense。
- 选择模型精排后，`retrieval_lab.py` 对 Dense 池和 RRF 池分别调用 `cross_encoder.py`。常驻子进程用 ARM64 ONNX 对 Query–Chunk 成对推理，超时终止并回收；返回真实有效模式、分数、候选和证据定位。原 Q&A 与诊断仍走既有 Dense，详见 [R-01 设计](21-cross-encoder-rerank-design.md)。
- `evaluate_m2.py` 用开发正例的文件哈希、页码及原文范围匹配证据，导出每题结果及 Recall@K、MRR@K、阶段 P50/P95。它比对实际可检索文档与固定清单，入库失败的条目保留在知识库记录里。
- Dense 优先融合与原有四路并列展示。它复用同一批 Dense 和 BM25 候选，按 Dense 顺序保留前三个片段，再按 RRF 补充尚未出现的片段。下载记录标注每个候选来自保留或补位，批量报告列出相对 Dense 找回和丢失的题号。

- 审核日志是决定的存储来源。摘要写入失败时，已保存决定仍有效。后台评测使用本地文件锁避免重复执行，状态文件以原子替换发布。页面可重试中断的任务。

- `/knowledge/review` 使用 `/api/evaluation/simple` 读取按风险排序的 50 题。审核事件绑定题目、证据、参考答案和语料版本。全数通过后，Dense 评测脚本先校验目标知识库的文件、哈希、入库状态和 Embedding 模型，再运行评测。结束前复查知识库与审核题集。报告和逐题结果保存在本地 `data/evaluation-runs/`。

- `services/api/m1_candidate_audit.py`：旧 50 题的离线原件/标注核验、按风险排序的 Markdown 报告和独立于旧 CSV 状态的追加式人工审核事件。事件保存在 Git 忽略的 `data/` 下，哈希链及题集/题目版本用于防止静默覆盖或改题后沿用旧批准；`evaluate_m1.py --reviewed` 用此门禁。语义提示不能代替人工审核，六道漏召回排名来自历史报告而非新查询。

- `apps/web/src/app`：首页、知识库工作台和 `/knowledge/test` M1 验收页；`components/health-status.tsx`：真实 API 状态读取。验收页复用引用卡片，直接读取现有健康、文档、Dense 检索和回答接口。
- `/knowledge/review`：M1 人工审核工作台，读取版本化 CSV 候选题，调用原文接口展示证据上下文，保存人工审核状态、审核人和备注。
- `services/api/src/devflow_rag/api`：路由；`core/config.py`：环境配置；`core/database.py`：连接与基础会话；`main.py`：应用、中间件与异常处理。
- `services/api/src/devflow_rag/knowledge.py`：入库、切分、向量化、检索与回答。
- `GET /api/documents/{id}/text`：从保留原件读取规范化 Markdown 文本或指定 PDF 页文本，并核对原件哈希；引用卡片按片段偏移核对后高亮上下文。
- `GET /health/models`：检查 Ollama 已安装模型；验收页一键检查调用真实检索、回答和原文接口。回答链路对明确提及的单一产品只使用对应产品片段，并对常见命令进行引用文本核对。
- Dense 检索对问题中唯一明确提及且知识库中存在的产品先做数据库过滤，再按向量距离取 Top-K；多产品或未提及产品的问题保持跨产品检索。审核页的 `GET /api/evaluation/questions/{id}/retrieval?base_id=...` 只读查询真实 Top-50，报告候选证据排名和 Top-5 片段，用于开发诊断。
- 用户检索及候选 Recall@5 仍按 Dense Top-5；回答链路为寻找直接证据读取 Dense Top-20，并在返回引用前检查引用编号与常见命令文本。它不能自动验证所有自然语言结论，生成忠实度需人工审核。
- `services/api/alembic`：扩展与知识表迁移；`infra/docker-compose.yml`：本地数据库。
- `services/api/src/devflow_rag/review_queue.py`：读取和原子更新旧 `datasets/m1-review-queue.csv`，供本机页面展示；它的状态不满足新版正式基线门禁。正式准入以独立追加式人工审核事件为准，避免旧 CSV 直接修改后被误当批准。
- `/knowledge/pilot-review` 与 `/api/pilot/questions`：独立试点题专用人工审核。`pilot_review.py` 在 Git 忽略目录追加哈希链事件，按题目版本区分负责人、第二审核人和裁决；当前姓名由本人输入，尚无账号认证。`pilot_evaluation.py` 使用独立空知识库及审核/归档/冻结门禁，后续才允许导入和评测，未改变现有 Dense 算法。

## 未来演进

M1 基础链路已实现，浏览器中已验证 PDF 的页码引用；`datasets/m1-sources.json` 记录全部 28 份 NGINX、Docker、Kubernetes 官方资料，`datasets/m1-corpus-manifest.json` 固定文件哈希。27 份 Markdown 使用仓库固定提交，Docker PDF 使用官方 URL 加文件哈希。导入脚本先检查本地 API 与数据库，再下载、核对哈希并通过真实上传接口入库；重复运行复用已有文档。Kubernetes 8 篇取自 `release-1.36` 的固定提交，入库时携带产品版本。`0003_source_spans` 与回填脚本使片段带原文偏移，检索响应包含文件哈希、页码和偏移；偏移指向规范化 Markdown 文本或 pypdf 提取的 PDF 页内文本，不等于 PDF 版面坐标。`datasets/m1-review-queue.csv` 保存 50 道待审核问题的原文证据位置；正式评测脚本拒绝少于 50 道审核通过的题。Spring Boot 官方参考资料主要为 AsciiDoc，本阶段尚未入库。仍需人工标注和正式质量评测。M2 增加 BM25/RRF/Rerank 和实验台；M3 增加双通道诊断；M4 完善评测、权限与可观测性。按需求增添代码模块，不预建空包。
