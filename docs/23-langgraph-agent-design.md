# G-01 · LangGraph 状态化诊断

## 入口与边界

Python 3.12 上锁定 LangGraph 1.2.24。使用 `StateGraph`、`add_conditional_edges`、`compile` 和 `invoke`。可从 `GET /api/diagnosis-agent/graph` 导出当前编排器的 Mermaid 图。[LangGraph 官方 Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api)

打开 `/diagnosis`，在「诊断模式」选择「LangGraph 实验模式」。`POST /api/knowledge-bases/{base_id}/diagnosis-agent` 接收 2–4000 字符的 `observation` 和可选的 `case_id`。选择案例后从同一知识库读取最新已保存轮次，沿用 A-01 的结构化历史并预览下一轮。传统模式仍使用原诊断 API 保存和追加报告。Agent 请求只读，无迁移、持久化或恢复点。

## 状态与流程

| 状态来源 | 数据与生命周期 |
| --- | --- |
| Graph 单次执行 | `run_id`、库 ID、案例 ID、轮次、内存中的本轮输入、检索计划、临时候选、已核验证据、预算、错误、轨迹和结束原因 |
| A-01/A-02 | 提取本轮观察、归约活动观察和主体、评估现场支持/反证/冲突。通过现有函数计算，派生状态与报告由图传递 |
| 案例与历史报告 | 继续由 `diagnosis_cases` 和既有数据库表管理。Agent 预览读取结构化观察，历史报告继续按原快照返回 |

| 节点 | 内容 |
| --- | --- |
| `extract_observations` | 调用 `analyze_logs` 读本轮输入和受信历史，复用原诊断提取函数 |
| `reduce_observations` | 调用 A-01 归约函数，投影活动信号 |
| `plan_retrieval` | 依据活动信号和已核验证据选 Dense 查询。优先覆盖每个尚缺证据的信号，仍不足才选该信号的一条预置补充查询 |
| `retrieve_knowledge` | 执行真实 Dense Top-10。有候选则进入核验，空池直接回到计划节点 |
| `verify_evidence` | 复用原证据匹配，从通过的候选中核对哈希、页和原文跨度。取得可验证证据或候选耗尽后重新计划 |
| `build_report` | 使用已核验证据调用原报告组装与 A-02 评估，给出现场状态、候选、引用与需要补充的信息，然后结束 |

图在每个转移检查时间和剩余步骤，预算不足时走报告节点；末步预留给报告。标准化后的查询在单次运行内去重。没有活动信号直接到报告，无 Dense 调用。确认失败、模型异常或候选不足时保留已核验证据。若 A-02 发现真实反证或冲突导致候选退出，报告要求人工核查。

## 工具接口与范围

三个工具均有 Pydantic 输入校验及响应模型。外部 API 接受观察和可选案例，工具参数和所属库由图控制。

| 工具 | 输入 | 输出与限制 |
| --- | --- | --- |
| `analyze_logs` | 2–4000 字符，主体和轮次来自服务端上下文 | 原规则识别的观察、轮次、主体和输入字符位置 |
| `search_knowledge` | 受控查询、可选产品和最多十条候选 | 真实 Dense 片段，含文档及片段 ID、来源、版本、哈希、页、范围和分数 |
| `get_document_evidence` | 已召回候选的文档 UUID、页、SHA-256、半开范围和匹配文本 | 仅当前知识库的文档；基于原文件校验并返回真实原文。缺少偏移的旧片段不会作为可核验引用 |

原件读取使用本地存储，工具没有任意 URL 参数。Dense 使用现有配置的 Embedding。诊断实验默认不会调用生成模型。现场信息通过现有 A-01/A-02 的规则处理。

## 预算、模型辅助和轨迹

- 默认 20 步、3 次检索、8 次工具调用、30 秒、0 次生成模型调用。环境变量为 `AGENT_MAX_STEPS`、`AGENT_MAX_RETRIEVALS`、`AGENT_MAX_TOOLS`、`AGENT_TIMEOUT_SECONDS`、`AGENT_MAX_CHAT_CALLS`。配置只由服务端读取。
- 时间预算在节点和每次 I/O 工具前检查。Agent 专用 Dense 调用把剩余时间传给 Ollama HTTP 和事务局部 SQL `statement_timeout`。模型选择每次 HTTP 最多 5 秒。同步的文件读取、PDF 解析和数据库连接准备依赖协作式边界，当前没有跨进程强制终止。
- 显式设置 `AGENT_MAX_CHAT_CALLS=1` 或 `2` 可启用模型补充查询选择。通过 Ollama `/api/chat` 传输限定枚举。服务端校验单次合法工具调用、参数结构和候选列表成员，并在真正检索前再次核对预算。异常与非法响应回退到确定性选择。模型只收到预置技术查询，不接收原始日志、知识库内容或凭据。[Ollama Tool Calling](https://docs.ollama.com/capabilities/tool-calling)
- Trace 来自真实执行，按开始顺序记录 UTC 起止时间、耗时、节点、工具或模型事件、路由原因、计数、剩余预算和错误类型。节点耗时包含其子事件，聚合时应避免重复计算。页面可下载不包含诊断报告或原始输入的 JSON。图在进程内按请求执行，未接入外部追踪或 LangGraph Checkpoint。
