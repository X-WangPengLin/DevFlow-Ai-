# V11-06 业务 Advanced RAG 与可信生成

普通知识工作台默认使用稳定引用问答。用户可选择已就绪的父子索引，走带授权的 Advanced RAG。连续诊断可选用同一 profile，在现有 Harness 的知识检索工具使用检索和证据组装，最终诊断仍由 A-01/A-02 计算。 [统一服务](../services/api/src/devflow_rag/advanced_rag.py) · [诊断工具](../services/api/src/devflow_rag/diagnosis_agent.py)

## 调用与资源

1. 原问题保留用于范围识别和精排。Query Rewrite 可关闭。会话中仅在权威状态与近期消息或已核验摘要共同指向唯一主体时，确定性附加主体。保留原文的否定、命令及版本。
2. 一次 Embedding 查 Child Dense，与同范围 BM25 执行 RRF，最多 30 个候选。完整路径只调用所需的 Hybrid 精排，在 ONNX 不可用时按配置回退。可选窗口从实际 tokenizer 的 passage 保留边界开始，允许最多 64 字符重叠，对前六个被截断候选各追加一次窗口推理。以两次分数最大值排序。标题增强默认关闭，实际输入截断和窗口分数在 Trace 记录。
3. Child 回溯经 SHA、同库版本及原文核对的 Parent，Evidence Packing 先保留核心 Child，再预算扩展自然边界。同一原文重叠去重。模型读取最终证据包。
4. 问答路径使用 55 秒请求期限、两个并发槽、最多一次改写、一次生成、一次批量核验。阻塞模型调用按剩余期限设置超时，SQL 语句及精排 worker 也设置期限。模型运行仍可能有调度或取消延迟。诊断只运行检索与组装，继承所在 Harness 的期限、重试、取消、工具额度和 Trace。

## 结构化生成与拒答

Qwen3 通过 Ollama 的 format JSON Schema 生成可回答性、分项结论、未决问题及核查建议。Pydantic 检查字段和形状，重复结论 ID、越界引用、非法或截断输出均拒答。短证据 ID 映射到此次 Pack 中的稳定原文。未经核验的建议字段仅存审计提案。 [Ollama Structured Outputs](https://docs.ollama.com/capabilities/structured-outputs)

逐结论检查包括引用入包、原件回读、确定性否定规则和独立 Qwen3 批量语义核验。核验只读本次合法证据，SUPPORTED 须从引用中定位精确文本。明确反证返回 CONTRADICTED，缺乏支撑或语义校验失败返回 INSUFFICIENT，失效引用返回 INVALID_CITATION。默认任一结论失败即整体拒答。模型判断仍可能漏掉语义错误，开发验收不能作为独立准确率。

## 业务边界

连续诊断报告继续使用现有候选与观察 Schema。混合分数保留在检索 Trace，A-02 仍用 Dense 余弦分数进行阈值判断。检索 profile 通过知识库授权并逐代匹配原件和模型。阶段、预算、拒答及原文分别呈现。原 Flat、原件和摘要数据无需迁移。
