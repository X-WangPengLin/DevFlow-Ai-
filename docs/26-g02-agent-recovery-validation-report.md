# G-02 · 持久化执行与恢复开发验收

2026-12-01。开发验收使用独立 PostgreSQL、独立 FastAPI 子进程和本机 Ollama。业务主库仅用于只读回归。A-02 原 E01–E24 的定义仍未收到，保持编号映射待补。独立质量评测继续受真人审核和冻结门禁约束。

## PostgreSQL 与故障注入

用 pgvector 容器从空库升级到 `0005_agent_harness`，再初始化官方 Saver 及其版本表。准备 Kubernetes 1.36 的两份固定原件、94 个向量片段和第二个空知识库。故障测试只在隔离的 API 子进程注入退出或等待标记。注入函数从测试启动器注册，产品 API 不接受故障选项。每个退出场景保存进程 PID、退出点和重新启动后的真实运行状态，子进程退出码为 73。

下表计数为已用 **逻辑步骤 / 实际工具尝试 / 实际检索尝试**。正常故障实验采用 120 秒窗口，E 配置 0.6 秒，产品缺省仍为 30 秒。恢复前后截止时间相同。详细剩余值和恢复 UTC 时间保存在对应 JSON。

| 实验 | 恢复前 → 最终计数 | 结果 |
| --- | --- | --- |
| A 正常 CrashLoopBackOff | 0/0/0 → 7/3/1 | 一次检索和一次原文核验，返回引用与最终报告 |
| B 检索节点和 Graph 快照都已提交后退出 | 4/2/1 → 7/3/1 | 新 API 进程从 `verify_evidence` 继续，检索仍为一次 |
| B2 检索结果已提交、Graph 节点尚未提交后退出 | 3/2/1 → 7/3/1 | 同一逻辑检索命中工具日志，实际检索一次、复用一次 |
| B3 原件核验已提交、Graph 节点尚未提交后退出 | 4/3/1 → 7/3/1 | 原件核验实际一次、复用一次 |
| C 检索结果产生、持久化前退出 | 3/2/1 → 7/4/2 | 同一逻辑调用重试一次。检索累计两次，保留一次预扣 |
| D 请求主动暂停，并发及版本保护 | 1/1/0 → 7/3/1 | 活动运行收到请求后在节点边界暂停，两次冲突分别返回 409 |
| D2 两个客户端同时恢复一个已暂停运行 | 1/1/0 → 7/3/1 | 一个取得所有权；另一请求返回 409。最终提交事件只有一个 |
| D3 最终节点已提交、报告发布前退出 | 7/3/1 → 7/3/1 | 复用最后快照，未新增节点和工具事件，只发布一次报告 |
| E 暂停后期限耗尽并重启 | 1/1/0 → 3/1/0 | 剩余 0 秒，以 `time_budget` 完成部分报告，无新检索 |
| F HTTP 502 在空库中暂停再重启 | 1/1/0 → 8/3/2 | `missing_information`，提供待补信息，零根因候选 |
| G 删除隔离测试运行的快照 | 1/1/0 → 1/1/0 | 进入 FAILED，保持尝试计数，不重新开始 |

所有成功恢复都保留原 `run_id`、`thread_id` 和对应知识库，尝试 ID 发生变化。崩溃前已提交的 Trace 前缀保持一致。用过期版本重复请求已完成的运行时，返回原报告；报告提交事件仅记录一次。故障实验无物理调用 exactly-once 保证。

## H01–H24 矩阵

测试位于 `services/api/tests/test_agent_harness.py`。下表简称对应实际 pytest 名称。A 至 G 运行的是隔离真实 PostgreSQL 和 FastAPI，其中检索与原件核验使用真实 Ollama 和本地文件。暂停调度等待由测试控制，服务异常使用真实进程退出。

| 编号 | 测试与关键断言 | 结果 |
| --- | --- | --- |
| H01 | `test_postgres_setup_and_completed_run`，官方迁移、快照、写入和 blob 表存在 | PASS |
| H02 | 同上，写入后重新读取 checkpoint 与诊断报告、核验结果引用 | PASS |
| H03 | `test_case_and_library_scope_and_no_evidence_after_recovery`，不同 run 使用独立 thread，另一 run 状态保持 CREATED | PASS |
| H04 | 同上，独立案例 ID 与执行绑定，业务历史隔离 | PASS |
| H05 | 同上，跨库读取和创建返回 404，空库回不出其他库引用；真实 HTTP 跨库暂停和恢复也返回 404 | PASS |
| H06 | `test_postgres_setup_and_completed_run`，最终 COMPLETED，报告持久可读 | PASS |
| H07 | `test_live_pause_and_concurrent_resume_are_exclusive`，真实活动运行请求暂停后在节点边界更新状态 | PASS |
| H08 | `test_process_exit_resume_reuses_checkpoint_and_tool_journal[B-checkpoint-kill]`，从下一核验节点继续 | PASS |
| H09 | 同上，进程退出码 73，更换 PID 重启服务并继续同一线程 | PASS |
| H10 | 同一参数化测试的 B/B2，原检索实际一次，B2 账本复用一次 | PASS |
| H11 | 同一参数化测试的 B3，原件核验一次、复用一次 | PASS |
| H12 | 同一参数化测试的 C，提交前中断后同一逻辑调用实际执行两次 | PASS |
| H13 | 同一参数化测试的 B，节点计数 4 → 7、剩余预算按原上限计算 | PASS |
| H14 | 同一参数化测试的 B/C，已用检索次数不回滚，真正重试才增 | PASS |
| H15 | 同一参数化测试的 B/C，实际工具次数不回滚，恢复后继续扣减 | PASS |
| H16 | `test_two_concurrent_resumes_of_interrupted_run`，两个同版本恢复只有一个执行；B 的重复恢复结果相同 | PASS |
| H17 | `test_restart_does_not_reset_expired_budget`，服务重启后无剩余时间，也无新检索 | PASS |
| H18 | `test_two_concurrent_resumes_of_interrupted_run`，恢复竞态返回一个 409 | PASS |
| H19 | `test_live_pause_and_concurrent_resume_are_exclusive`，重复恢复报告相同，只有一次提交事件；`test_final_checkpoint_survives_exit_before_report_commit` 验证最终快照后的退出窗口 | PASS |
| H20 | `test_missing_checkpoint_fails_safely_without_restarting`，删除试验快照后失败、未重跑工具 | PASS |
| H21 | `test_case_and_library_scope_and_no_evidence_after_recovery`，恢复旧预览不覆盖后来追加的业务报告 | PASS |
| H22 | `test_process_exit_resume_reuses_checkpoint_and_tool_journal`，Trace 原前缀保持，恢复位置和新尝试可查 | PASS |
| H23 | A-01/A-02 单元回归、真实 M3 受控回归 8/8 和案例更新验证 | PASS |
| H24 | G-01 专项 21 项含在全量测试，传统诊断真实回归，七路检索模型冒烟 | PASS |

## 工程回归与证据

- 后端 `uv run pytest -xq` **99 项通过**，含以显式隔离库参数启用的 11 个测试实例。前端 TypeScript 与 Next.js 15.5.28 生产构建通过。
- `evaluate_m3.py --base-id 1` 在只读开发库验证 **8/8**。G-02 未修改检索排序模块，R-01 复测对同一真实查询返回七路结果，两条模型精排实际执行。主问答 Docker 样例仍有引用。
- `data/evaluation-runs/g02-20261130/` 保存故障点、真实进程日志、Checkpoint ID、运行 Trace、工具尝试数、前端构建和后端测试。完整 M3 回归在 `data/evaluation-runs/m3-controlled-20261130T141632736490Z/`。

## Firefox 真实交互

Firefox WebDriver BiDi 操作隔离环境的生产构建。选择 LangGraph 实验模式和「在首个检查点暂停」，提交 CrashLoopBackOff。页面显示检查点、下一节点和已消耗的 1 步、1 次工具。刷新页面后从数据库重新读取同一 Run ID，点击「恢复运行」得到 7 步、3 次工具、1 次检索的报告。展开原文片段，并点击实际下载按钮捕获 JSON，确认同一 Run ID 下包含两次执行尝试和一次最终报告提交。

截图及导出文件见 `data/evaluation-runs/g02-20261130/firefox-paused.png`、`firefox-resumed.png`、`firefox-export.json`、`firefox.log`。

## 复跑方式

在隔离 PostgreSQL 上完成 0005 和官方 Saver 初始化，然后为库 ID 1 创建名为 `G02 Kubernetes fixture` 的知识库并导入 `kubernetes-debug-pods.md`、`kubernetes-pod-lifecycle.md`，为 ID 2 创建 `G02 Empty fixture`。两个 ID 和名称避免误对主库执行测试。确认 Ollama 和隔离文件存储可用后，在 `services/api` 设置 `G02_TEST_DATABASE_URL`、`STORAGE_DIR`，运行 `uv run pytest -q tests/test_agent_harness.py`。可指定 `G02_ARTIFACT_DIR` 收集证据。默认全量测试会跳过需显式隔离库的用例。

主库实际保持 `0004_diagnosis_cases`。本轮迁移和 Saver 版本 9 仅作用于隔离库。业务部署之前须获准执行上述步骤。
