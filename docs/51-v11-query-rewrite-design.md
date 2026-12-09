# V11-02 Query Rewrite 设计

检索实验室提供可选查询改写入口。`/playground` 的实验开关默认关闭，既有七路比较继续通过原接口执行。主问答和诊断默认检索沿用既有入口。

## 请求及权限

`POST /api/knowledge-bases/{base_id}/query-rewrite-comparison` 接受 `question`、`strategy`（`original/rewrite/union`）、`top_k`、`product`、`product_version`、`cross_encoder` 和可选 `case_id`。复用已有知识库所有者鉴权。诊断案例必须属于该知识库，案例只读读取最新报告。多轮指代只选择报告的单一活动主体、主体类型及命名空间。缺少主体、多个主体或者题干另有显式作用域时沿用原查询。报告中的候选原因、旧的反证和原始历史日志不传给模型。改写出口不会写入 Observation State 或任何诊断报告。

## 模型契约与事实保护

[`query_rewrite.py`](../services/api/src/devflow_rag/query_rewrite.py) 复用 Ollama `/api/chat`。用 Pydantic 生成 JSON schema 放入 `format`，收到响应后再次调用 `model_validate_json`。Ollama 侧 schema 负责结构约束，应用侧独立核验允许的术语和引用。模型响应只有 `status`、`terms`、`reference_ids`，服务端产出原查询、实际改写、校验状态、扩展词、已消解 ID、失败码、模型、计量和耗时。 [Ollama 结构化输出说明](https://docs.ollama.com/capabilities/structured-outputs) · [Ollama Chat API](https://docs.ollama.com/api/chat)

第一版采用增量式改写。追加内容仅来自与原问题匹配的有限术语，以及服务端核验的唯一指代。Qwen 决定适用术语、是否扩展及是否选用给定指代。模型没有自由撰写故障事实的权限。查询开头逐字保留产品、版本、命名空间、错误码、条件、否定和不确定措辞。比如容器反复重启可附加 `container restart`，如果用户没有报告 OOMKilled，模型建议加入该错误码也会被拒绝。追加词用于检索，语义仍可能因权重变化而偏移，因此实验还要测错误提高或降低排名的情况。现有术语表覆盖常见中英文混合问法和缩写有限集。

## 三路检索

| 策略 | 实际步骤 |
|---|---|
| Original | 跳过改写，按原查询召回。 |
| Rewrite | 校验通过后按增量查询召回，否则按原查询召回一次。 |
| Union | 分别以原查询和改写召回，先在 Dense 和 BM25 各自路内去重、融合，再执行 Dense/BM25 的既有 RRF。改写失败时复用 Original。 |

[`query_retrieval.py`](../services/api/src/devflow_rag/query_retrieval.py) 固定使用原查询识别产品，所有分支共享库、产品、版本和模型范围。跨查询合并按 `(document_id, chunk_id)` 去重，原查询与改写等权，每个出现的名次贡献 `1 / (60 + rank)`，同分按 chunk ID 排序。每路、融合后及精排池使用统一上限，默认 30。Cross-Encoder 只用原查询与候选片段配对，保留原始检索意图。Trace 记录两个查询的原始 Dense/BM25、跨查询排名、合并候选、融合池、精排结果、是否截断及降级。

## 预算、降级与运行

实验请求改写最多调用一次，无自动重试。默认 2,048 模型上下文、160 生成上限、8 秒 HTTP 超时、单服务进程一个改写槽，忙时立即回退。应用用输入 UTF-8 字节数加固定开销做保守准入，实际 Token 从 Ollama 返回值读取。连接超时使用既有客户端，Ollama 负责服务端取消；本轮没有证明流式极端慢读下的绝对截止或跨进程全局限流。默认实验服务开放 opt-in 路由，环境变量 `QUERY_REWRITE_ENABLED=false` 可让请求直接降级。可选变量为 `QUERY_REWRITE_MODEL`、`QUERY_REWRITE_TIMEOUT`、`QUERY_REWRITE_CONTEXT_TOKENS` 和 `QUERY_REWRITE_OUTPUT_TOKENS`。运营日志记录状态，用户显式下载 Trace 时包含该次查询和返回的证据。

预算不足、无法消解指代、模型故障、响应非法、输出空或语义动作无效时使用原查询。相同改写不会触发第二路召回。当前模型会在部分场景提出未授权扩展词，被程序拦截后没有进入检索。多轮能力只覆盖可通过已有案例显式关联的单主体，用例与真实成功率见 [专项验收](52-v11-query-rewrite-validation-report.md)。
