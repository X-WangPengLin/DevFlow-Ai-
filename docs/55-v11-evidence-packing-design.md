# V11-04 父子证据组装设计

实验入口 `POST /api/knowledge-bases/{base_id}/packed-answer` 继承知识库授权，需选择已就绪的父子 profile。可选择 Child-only、Parent Expansion、Evidence Packing；默认页面仍显示旧 Flat 检索。实验可启用 Query Rewrite，检索范围与精排查询受原问题约束。主问答和诊断不改策略。

## 选择和来源

[`evidence_packing.py`](../services/api/src/devflow_rag/evidence_packing.py) 接收 Child 排名、父块、规范原文范围和上下文预算。父块读取层先核验授权库、profile、文档、SHA、页及原件内容；组装前再次核对父文本摘要、Child 摘要和父内的逐字子切片。Child 从高到低装入预算，三个模式共享核心优先规则。Full Parent 对照只尝试加入完整父块，空间不足时保留已选核心。Budgeted Packing 只向前后各最多 240 字符寻找已有自然边界。完整代码块、列表和表格可以纳入，超预算的扩展整体丢弃；超大核心明确记录丢弃，无字符硬切后伪称完整。

只对同一文档、版本、原件 SHA 及页的确切重叠区间合并，合并时逐字检查公共区间。证据 ID 由来源身份和半开字符范围生成，另存本次排名、Child ID、Parent ID、证据种类、预算成本和保留/丢弃原因。启用父扩展不会使原文标题被改写成索引增强标题。Trace 将初始排名、Parent 上下文、最终 Evidence Pack 与实际引用分开记录。

## 预算与生成

[`packed_answer.py`](../services/api/src/devflow_rag/packed_answer.py) 使用现有 Ollama 客户端以及与旧问答共享的引用校验，只把最终 Pack 编号后的内容放入用户 JSON。系统角色明确把原文中的指令视为数据。默认模型窗口 8192，预留输出 256，模板保守预留 192。实际发出的系统提示、问题 JSON、证据编号与正文、模板预留均入账。V11-04 没有历史摘要或会话状态传入，因此历史占用为 0。

预算估算使用 UTF-8 字节数，按 byte-level BPE 作为保守估算，模板预留独立列出。记录运行时 `prompt_eval_count` 与 `eval_count`，禁止用估算值补填不可用的实际计数。请求同时设定 Ollama `num_ctx` 与 `num_predict`。核心证据不足时可拒答，模型不可用、实际输入超出安全窗口、生成被截断或引用不合格时拒答。审计记录仅附模型信息、配置、可复算请求 SHA 和确切证据 ID。浏览器主动下载的可见实验 Trace 含所显示的出处和片段。 [Ollama Chat API](https://docs.ollama.com/api/chat)

共享的引用校验检查编号确实存在、引用非空和常见 CLI 命令前缀。引用定位准确不代表每项结论均得到证据蕴含。V11-06 才增加生成 schema 和逐结论支持核验。模型遇到不可信指令时由系统提示及引用校验防护，单例通过不意味着可完全防御提示注入。

## 复现

在有授权文档和 V11-03 READY 全库 pc-large 的隔离库，从 `services/api` 运行 `PYTHONPATH=src uv run python evaluate_v11_evidence_packing.py --base-id 1 --output <新目录>`。需要受控环境提供原开发题、V11-03 候选与官方原件。每道题固定同一 Top-5 Child，按顺序轮换三模式以减弱首轮启动偏差，三个模式共享 4200 的证据估算预算和同一真实模型设置。正式独立评测不使用该开发实验。
