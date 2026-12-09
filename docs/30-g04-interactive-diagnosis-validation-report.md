# G-04 · 交互式诊断开发验收

2026-12-01。多轮排查、人工中断、并发、重启及浏览器均使用隔离库。主库 0006 用于只读回归。

## Ollama 收尾

独立 Ollama 0.40.19 实例绑定到 11436，使用 Qwen3 8B，单并发。

| 实验 | 客户端与服务端观测 |
| --- | --- |
| 流式读取三段后断开 | 开始读取流式响应约 46 ms 后断开，独立 runner 日志出现 `cancel task` 和 `slot release`。断开后模型仍在 `/api/ps` 中，后继任务约 228 ms 内完成 |
| 非流式 150 ms 超时后关闭连接 | 实测 151.4 ms 超时，服务端随后出现任务取消和槽位释放，下一独立任务约 170.3 ms 完成 |
| 资源与重试 | 两次实验均有任务槽位释放证据，模型权重仍可能驻留。共享端点目前没有 Harness 可消费的逐请求释放确认，保留 G-03 对未知上游超时的保守策略 |

日志来自独立实例。 [Ollama 模型进程接口](https://docs.ollama.com/api/ps)

## 多轮故障和 Firefox

| 场景 | 收敛结果 |
| --- | --- |
| CrashLoopBackOff | 第一问是 Reason 和 Exit Code。超过首阶段 2 秒期限并重启 API 后，恢复同一会话和 Thread。补充 `Reason: OOMKilled` 后，OOM 终止成为首位现场支持候选，下一问聚焦内存用量与限制 |
| FailedScheduling | `Insufficient cpu` 使资源候选变为现场支持，下一问核对资源当前状态。随后 `CPU is now sufficient` 使其转为 contradicted。旧观察及报告保持可读。同轮矛盾的核查优先级为 0 |
| ImagePullBackOff | 分别提交 `unauthorized`、`manifest unknown` 和 `dial tcp: i/o timeout`，按认证授权、镜像或标签缺失、网络和 DNS 分支 |

Firefox 实际点击通过启动、等待、刷新后读取同一会话、提交 OOM 观察、显示内存核查、切换第 1 轮、展开原文和下载跨轮 Trace。也点击了 FailedScheduling 的冲突核查、跳过和取消，刷新后仍可读取取消终态。导出包含外层人工中断 Checkpoint 与两轮真实 Harness 工具事件。

## K01–K24

以下为 `services/api/tests/test_diagnosis_session.py` 的实际测试名和断言。会话专项使用独立 API 进程、真实 PostgreSQL、Ollama 和固定原件。

| 项目 | 测试与核验 |
| --- | --- |
| K01 | `test_wait_survives_real_service_restart_and_active_deadline`，Checkpoint 中存在实际等待 ID |
| K02 | 同 K01，重新读取同一等待状态及报告 |
| K03 | 同 K01，原 API 进程结束后用新 PID 读取持久化状态 |
| K04 | 同 K01，恢复同一 Thread，追加一份新报告 |
| K05 | 同 K01，同 ID 同内容重放保持结果，改内容和消费旧核查返回 409 |
| K06 | `test_scope_concurrent_input_and_case_history_remain_isolated`，并发只消费一次 |
| K07 | `test_phase_limit_expiry_and_user_cancel_are_enforced`，过期提交返回 409 |
| K08 | 同 K06，其他案例的核查项无法提交，既有历史完整 |
| K09 | 同 K06，跨库读取返回 404，错 Pod 返回 422。原主体无命名空间时，同名 Pod 可补充命名空间 |
| K10 | 同 K01，人工等待超过先前 2 秒期限可开始第二阶段 |
| K11 | K01 与 K07，阶段预算冻结，会话累积额度到达后停止 |
| K12 | 同 K07，真实时钟到期不可继续 |
| K13 | 同 K01，确认 OOM 后聚焦内存，未重复问 Reason |
| K14 | `test_scheduling_conflict_and_current_cpu_counterevidence`，冲突优先级 0 |
| K15 | K01 与 `test_image_pull_branches_use_current_event`，具体现场支持候选排在首位 |
| K16 | 同 K14，反证后候选转为 contradicted，保留先前现场记录 |
| K17 | `test_skip_unknown_and_no_evidence_do_not_produce_false_cause`，推测性 OOM 不作现场支持 |
| K18 | 同 K17，跳过无新 Run，不再提交同一核查 |
| K19 | 同 K07，达到阶段上限后关闭 |
| K20 | 同 K07，取消后不能提交，恢复不会续跑 |
| K21 | K01、K06、K14 与 Firefox，历史报告和原件引用可查 |
| K22 | 同 K17，空库 HTTP 502 无根因候选 |
| K23 | `test_accepted_input_recovers_after_process_exits_inside_phase`，实际进程退出后恢复同一阶段 Run |
| K24 | 后端全量、真实 M3 及 Cross-Encoder 冒烟 |

原 A-02 的 E01–E24 定义仍待提供。正式独立评测等待双人审核与冻结。

## 回归与产物

- 全量后端 **133 项通过**，含 A-01/A-02、G-01/G-02/G-03 和 9 项实际 G-04 会话测试。TypeScript 和 Next.js 15.5.28 生产构建通过。主库只读 M3 **8/8**，R-01 实测七路返回及两条真实 Cross-Encoder 精排。
- 迁移 0007 在空隔离库和从日常 0006 只读导出的隔离副本上实测。既有知识库、文档、片段、案例、历史及 Harness 运行的内容指纹一致。主库保留 0006。
- `data/evaluation-runs/g04-20261201/` 包含 Ollama 脱敏输入探测、隔离日志、三类逐轮报告、真实 API 重启记录、失败注入、核查计划、Firefox 截图及真实下载的 `firefox-trace.json`。M3 受控报告在 `data/evaluation-runs/m3-controlled-20261201T060849865757Z/`。
- 下一阶段只优先推进 G-05 的人工确认案例协议。将现场核查已确认的结论与来源、适用主体和确认人一起保留，再验证相似案例检索的使用边界。
