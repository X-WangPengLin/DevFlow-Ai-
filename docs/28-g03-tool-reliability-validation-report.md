# G-03 · 工具可靠性开发验收

2026-12-01。工具故障、取消竞态与重启实验在隔离 PostgreSQL 和独立 API 进程运行。主库仅执行经授权的升级与实际功能验证。

## 主库升级与备份

配置及实际会话连接本项目 Compose 服务 infra-db-1，目标为 localhost:5433 的 devflow 库，系统标识与容器内一致。主库起初为 0004。检查 0005 和官方 Saver 初始化 SQL 后，主库升级到 0005，Saver 初始化到版本 9。0006 在隔离库验证后也已升级主库，变更限于专用 schema 的加列、状态约束和新增尝试表。

- 升级前生成 `data/backups/devflow-before-g03-20261201-091241.dump`，约 10.9 MB，权限 0600。同目录有 SHA-256 和目录清单。已在同版本的新建隔离库完整恢复，业务表指纹与原库一致。
- 升级前、恢复库及两次迁移后的业务表内容指纹一致。包含 2 个知识库、29 个文档记录、839 个片段、案例与历史表（当时均为零条）。另核对 29 份上传原件与 2 份审核文件指纹。
- 恢复先核验旁置 SHA-256，再对单独空库执行 `docker exec -i <恢复容器> pg_restore --exit-on-error --no-owner --no-privileges -U devflow -d <空恢复库> < <备份文件>`。该流程已在隔离容器实测成功。恢复归档涵盖数据库，上传原件和文件型审核仍保留在项目数据目录。 [PostgreSQL 归档格式](https://www.postgresql.org/docs/current/app-pgdump.html)

## 真实和受控故障

| 实验 | 观测 |
| --- | --- |
| A 临时错误 | HTTP 503 注入后成功转发至真实 Ollama，物理检索 2 次，重试 1 次，报告有引用 |
| B 持续临时错误 | 持续 503，同一逻辑检索两次尝试后停止 |
| C 永久错误 | 明确 404，物理检索一次，无重试；非法工具和参数在调用前拒绝 |
| D 原件完整性 | 修改隔离测试原件，核验标记 INTEGRITY_ERROR，目标原文未进入可信报告 |
| E 主动取消 | 活动检索仍在执行时先显示待取消，返回后零原件核验。暂停后可立即取消，重启后拒绝恢复。取消与最终发布的两个顺序均已验证 |
| F 重试中进程退出 | 首次 503 与下次允许时间持久化后，测试进程实际退出 73。新进程按原 Run ID、期限、已用次数继续第二次尝试 |
| G 真实模型 | Ollama Qwen3，实际发出一次带 1024 上下文和 128 生成上限的调用。响应计数用于结算；缺计数的故障对照保留预留并阻止第二次 |
| H 不可信文档 | 隔离文档和用户输入包含越权指令，工具白名单保持原范围；模拟非法模型动作被拒绝 |
| 时间窗口 | 在 HTTP 延迟下实际发生 socket 超时，后续工具不启动；退避超过总剩余时间时跳过 |

HTTP 503、404、延迟与非法模型动作由隔离网关注入。成功请求转发到真实 Ollama。进程异常以退出码、进程日志和持久化账本为依据，区别于单元替身。

## J01–J24 专项覆盖

| 编号 | 实际测试与断言 | 验证类型 |
| --- | --- | --- |
| J01 | G-02 `test_postgres_setup_and_completed_run` 正常路径三次工具 | 真实 |
| J02 | `test_http_transient_retries_once_and_then_uses_real_ollama`、`test_real_connection_refusal_then_upstream_becomes_available` 在第二次检索成功 | HTTP 与真实 socket |
| J03 | `test_persistent_failures_stop_per_logical_call[503-2-2-TRANSIENT]` 不超过两次 | 网关注入 |
| J04 | `test_tool_allowlist_and_input_fail_before_io`、H 拒绝未知工具 | 单元与网关 |
| J05 | 同 J04，非法 schema 未进入 I/O | 单元 |
| J06 | `test_classification_uses_structured_codes` 与 G-02 跨库验证 | 单元与真实 API |
| J07 | `test_tampered_original_never_becomes_trusted_evidence` | 真实隔离文件 |
| J08 | G-02 `test_case_and_library_scope_and_no_evidence_after_recovery`，空库执行两个不同查询，无故障重试 | 真实 |
| J09 | `test_timeout_not_retried_without_upstream_release` 与 `test_database_timeout_retryable_only_after_confirmed_cancellation` | 真实 HTTP 与 SQLSTATE 单元 |
| J10 | G-02 `test_restart_does_not_reset_expired_budget`，期限用尽无新工具 | 真实进程 |
| J11 | `test_insufficient_deadline_does_not_wait_entire_backoff` | 真实 HTTP |
| J12 | 场景 A，重试使工具物理计数 3 → 4 | 真实 |
| J13 | 场景 A，检索物理计数 1 → 2，逻辑调用 ID 一致 | 真实 |
| J14 | `test_process_exits_after_retry_decision_then_resumes` | 真实进程退出与重启 |
| J15 | G-02 B2/B3 `test_process_exit_resume_reuses_checkpoint_and_tool_journal` | 真实进程退出与重启 |
| J16 | `test_cancel_inflight_waits_then_stops_and_survives_restart` 取消后不启动核验 | 真实服务 |
| J17 | 同 J16，更换进程后保持取消状态且恢复 409 | 真实进程 |
| J18 | `test_cancel_after_checkpoint_wins_race_and_completed_run_is_immutable` | 真实行锁 |
| J19 | `test_real_model_caps_and_persisted_token_accounting` 与 `test_model_unknown_usage_cannot_fund_second_attempt` | 真实模型与故障注入 |
| J20 | 同 J19，请求下发生成上限，真实输出未超额度 | 真实模型 |
| J21 | `test_token_settlement_keeps_unknown_reservation_and_valid_zero` 及 G 的故障对照 | 单元与网关 |
| J22 | `test_untrusted_document_and_invalid_model_tool_cannot_expand_permissions` | 真实文档、模拟非法模型回复 |
| J23 | A/F/E 的重试、恢复和取消实际 Trace，以及 Firefox 导出 | 真实 |
| J24 | G-01 专项、G-02 回归、M3 受控回归、R-01 七路冒烟 | 全量回归 |

原 A-02 E01–E24 定义仍待负责人提供。正式独立质量评测继续受真实双人审核和冻结门禁约束。

## 实测结果与产物

- 全量后端 **124 项通过**，含真实隔离 PostgreSQL、G-02 进程恢复和 G-03 专项。类型检查及 Next.js 15.5.28 生产构建通过。M3 受控样例 **8/8**。R-01 冒烟返回七路，两条模型精排真实执行，主问答 Docker 请求返回原文引用。未修改检索排序。
- A 的独立 socket 实验先连接无人监听的本地端口，真实收到连接拒绝；开放受控网关后第二次检索成功。网关 503 实验与此分别保存。已变造原件的相同核验判定只执行一次，之后复用拒绝结果。
- 本机 Ollama 0.40.19、Qwen3 8B（当前本地部署）。合法运行返回 **167 输入、34 输出 Token**，未知响应对照保留 **1024 输入、128 输出** 预留且第二次调用未发出。实际计数与预留记录分别保存在 `g03-G-real-model.json`、`g03-G-model-budget.json`。
- Firefox 在隔离库实测从首个检查点暂停，刷新后恢复，看到 TRANSIENT、重试计数与剩余检索预算，展开原文；第二个运行在活动检索期间点取消，页面显示待生效，收到终态后刷新仍为已取消，并实际下载跨状态 Trace。主库的 3000 页面另外完成一次有引用的持久化诊断。
- `data/evaluation-runs/g03-20261201/` 保存迁移前后及恢复库指纹、备份检查记录、脱敏尝试 Trace、故障进程标记、模型用量、构建日志、Firefox 截图和导出。`data/evaluation-runs/m3-controlled-20261201T011815582150Z/` 保存 M3 逐题回归。独立试点门禁实测仍拒绝运行，首题缺少两位不同审核人。

后续优先验证 Ollama 服务端取消和资源回收。目前的 HTTP 超时、输入输出限制和取消终态可以阻止继续派发或发布结果，缺少远端推理进程已经结束的证明。
