# G-03 · 可靠工具执行与取消

G-03 扩展 G-02 的持久化 Harness，复用同一 LangGraph、诊断规则和检索排序。传统诊断仍为默认入口。

| 错误类别 | 判定与处理 |
| --- | --- |
| TRANSIENT | 临时连接错误、临时 DNS、HTTP 429/502/503、可恢复数据库连接或事务异常，预算内可重试 |
| TIMEOUT | Socket 超时、HTTP 504、SQLSTATE 57014 或单次期限用尽。只有 PostgreSQL 明确取消了语句时才可按策略重试 |
| INVALID_REQUEST | 参数 schema 或工具名非法，不重试 |
| PERMISSION_DENIED | 知识库范围、权限或模型查询越界，不重试 |
| INTEGRITY_ERROR | 原件哈希、页、字符范围或模型返回的用量不合约定，拒收结果 |
| PERMANENT_FAILURE | 资源缺失、模型不支持或未能识别的错误，不重试 |
| BUDGET_EXHAUSTED | 原截止时间、工具、检索、模型调用或 Token 额度不足，保留已有可信证据 |
| CANCELLED | 已提交取消请求或尝试失去执行权，阻止新工具和报告发布 |

分类依据是异常类型、HTTP 状态、SQLSTATE 或受控错误码。空检索结果属于成功。节点可发起不同查询做有界补充检索，与重试同一逻辑调用分别计数。相同原件、哈希和跨度的核验在单次运行内复用，避免重复验证同一已拒绝的来源。

## 持久化与退避

默认每逻辑调用两次实际尝试，初始退避 150 ms，指数递增并封顶 2 秒。先在行锁内核对权属和取消状态、登记尝试及资源预留，再进行 I/O。只有失败可恢复、次数有余、退避可在截止前完成且资源可用时才继续。

迁移 0006 在专用 schema 新增物理尝试表、取消标志和分类。尝试结果与下次允许时间独立于 Graph Checkpoint 持久化。恢复沿用创建时的执行配置、已用次数与绝对期限。G-02 终态记录可读。旧执行版本的非终态运行拒绝继续，可重新创建。每次外部读取由 Harness 单层策略控制，应用层客户端未设置额外重试循环。故障发生在外部读取与本地落库之间时，无法提供物理 exactly-once。

## Deadline、取消与资源边界

- 原截止时间为创建时固定的 UTC 时间，默认 30 秒，包含暂停。默认每次工具最多 8 秒，并以剩余期限为上限。退避分段检查取消。
- Ollama 与 Embedding HTTP 的 socket timeout 是底层等待限制。响应间歇到达时，整次调用可能延后到应用重新取得控制。客户端超时或收到网关 504 时，无法确认远端资源释放，停止后续工具。PostgreSQL 数据查询使用事务级 statement_timeout，SQLSTATE 57014 表示语句已取消。文件 I/O、PDF 解码和连接建立仍有协作式边界，已返回的过期结果会丢弃。
- 取消端点接收最新版本号。活动运行先显示已请求取消，在已准入工具返回或节点边界生效。待执行、暂停和可恢复运行直接进入 CANCELLED。服务退出后可以识别并结算已持久化的取消请求。
- 最终报告与取消请求竞争同一运行行锁。取消先提交时丢弃后续结果，报告先提交时取消返回 409。已取消运行拒绝恢复。重复查询或取消返回原状态。

## Chat 预算与安全

实验默认零次 Chat 调用。启用后每次只传固定提示及短查询白名单，现场原日志和检索原文不发送给模型。使用 Ollama 的 `num_ctx` 和 `num_predict` 控制上下文与输出。每次先为两方向预留，用 `prompt_eval_count` 和 `eval_count` 按实际计数结算；某方向计数缺失时，保留该方向预留并单独标注。超额响应保留实际统计，拒绝使用工具选择。此统计适用于可选 Chat，Embedding 另按次数限制。 [Ollama Chat API](https://docs.ollama.com/api/chat) · [官方上下文说明](https://docs.ollama.com/context-length)

| 环境变量 | 默认 |
| --- | ---: |
| `AGENT_TOOL_MAX_ATTEMPTS` | 2 |
| `AGENT_TOOL_TIMEOUT_SECONDS` | 8 |
| `AGENT_RETRY_DELAY_SECONDS` | 0.15 |
| `AGENT_MAX_CHAT_CALLS` | 0 |
| `AGENT_MODEL_CONTEXT_TOKENS` | 1024 |
| `AGENT_MODEL_MAX_OUTPUT_TOKENS` | 128 |
| `AGENT_MODEL_INPUT_BUDGET` | 2048 |
| `AGENT_MODEL_OUTPUT_BUDGET` | 256 |

只读工具校验名称、schema、参数、知识库、资源、预算及执行权。检索文档里的内容仅供核查。导出包含脱敏节点 Trace 与独立物理尝试账本，包括异常类别、重试与退避、限时、预算、取消、模型用量和最后状态。工具结果、模型内部推理、凭据及完整输入不会写入导出文件。
