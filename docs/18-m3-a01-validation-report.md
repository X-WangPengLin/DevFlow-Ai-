# M3 A-01 验收报告

日期 2026-11-26。结论 **PASS（A-01 开发验收）**。范围为固定规则的观察状态、隔离案例持久化及真实浏览器交互。生产诊断质量和 M3 正式验收另行处理。

## 原始缺陷与修复

先在原实现的案例 API 测试中加入 `No CrashLoopBackOff`。运行 `uv run pytest -q tests/test_diagnosis.py`，测试失败，实际信号仍包含 CrashLoopBackOff，预期只留下未涉及的 HTTP 502。改为按观察重放，否定只撤销同一作用域与信号。当前测试通过并验证第一轮快照完全不变。

## T01—T20 结果

表中所列为预期及本次实际结果。单测入口为 [规则及状态矩阵](../services/api/tests/test_observation_state.py) 和 [案例 API 测试](../services/api/tests/test_diagnosis.py)。T19 使用真实 Ollama、PostgreSQL 与原件 API。

| 编号 | 输入或动作 | 预期与实际关键断言 | 结果 |
|---|---|---|---|
| T01 | Pod A 出现 CrashLoopBackOff | A 活动，第一轮记录激活 | PASS |
| T02 | 对活动 A 提交“不再出现” | A 从活动到已否定，观察属于第 2 轮 | PASS |
| T03 | 同一 A 否定后提交“再次出现” | A 重新激活；英文 again 同样成立 | PASS |
| T04 | A、B 都有同信号，否定 A | 仅 A 已否定，B 仍活动 | PASS |
| T05 | prod/a 与 dev/a 同名，否定 prod/a | 两个键独立，dev/a 仍活动 | PASS |
| T06 | “是否出现？”与 “Is Pod A in …?” | 不产生活动状态，原因 question | PASS |
| T07 | 已确认 A 活动，随后“可能”或 may | 保留第 1 轮活动状态，推测进入待核查 | PASS |
| T08 | 两个 Pod 后提交无主体否定 | 不撤销任一 Pod，记为作用域歧义；同名不同 Namespace 的歧义另测 | PASS |
| T09 | 活动后补充 CPU 利用率 | 原信号仍活动，无状态变化 | PASS |
| T10 | 同一或不同轮重复肯定 | 历史可有多条观察，当前只有一个状态 | PASS |
| T11 | 同轮无时序的肯定和否定 | CONFLICTED，保留两个观察 ID，暂停用作活动依据 | PASS |
| T12 | 否定最后一个候选支持主体 | 对该信号不再调用检索，候选退出 | PASS |
| T13 | 否定后重新肯定 | 再次执行同一规则检索，候选恢复 | PASS |
| T14 | A、B 支持同一候选，撤销 A | 候选仍在，支持列表只剩 B | PASS |
| T15 | 追加后再读取旧报告 | 隔离 API 返回与第 1 轮存储完全一致，浏览器旧版显示两个原候选 | PASS |
| T16 | 注入隔离库的旧 JSON，没有主体或字符范围 | 原 JSON 原样返回，兼容种子保留轮次和行号，不填造位置；追加否定成功 | PASS |
| T17 | 同一旧版本重复提交，以及两请求并发提交 | SQLite 测试与真实 PG 均拒绝过期版本；真实并发得到 201、409，仅一条新快照 | PASS |
| T18 | 现库输入 HTTP/1.1 502，缺匹配资料 | 识别信号，不生成候选，有待补信息 | PASS |
| T19 | 原有 M3-001 至 M3-008，未修改样例 | 真实只读 API **8/8**，检验信号行号、证据不足与原文范围 | PASS |
| T20 | “没有出现/不再出现”及 “has no/is no longer in” | 中英文得到同样的撤销状态 | PASS |

额外测试涵盖单一主体继承、无主体历史快照、历史描述和文档示例；矩阵中的命中词与字符范围逐项与输入切片比较。

## 真实隔离三轮

独立的临时 PostgreSQL/pgvector 容器，从零执行 `uv run alembic upgrade head`，`current` 为 `0004_diagnosis_cases (head)`。使用独立原件目录及 API 8013。在隔离库实际入库 `kubernetes-pod-lifecycle.md` 78 个片段，`kubernetes-debug-pods.md` 16 个片段，使用本机 Ollama。以 `POST /api/knowledge-bases/1/diagnosis-cases` 创建，再依次用 `POST /api/diagnosis-cases/{id}/runs` 提交期望版本 1、2。

| 轮次 | 输入 | 实际结果 |
|---|---|---|
| 1 | Pod A 出现 CrashLoopBackOff，Pod B 出现 ImagePullBackOff。 | A、B 均活动，两个候选分别引用 lifecycle、debug-pods。观察 1:1、1:2。 |
| 2 | Pod A 不再出现 CrashLoopBackOff。 | A 已否定，观察 2:1，CrashLoopBackOff 候选退出。B 仍为第 1 轮活动，保留原类型候选。 |
| 3 | Pod A 再次出现 CrashLoopBackOff。 | A 恢复活动，观察 3:1 并重新取得依据。B 保持活动。 |

轮次、行号及命中词跨度与原输入一致。读回版本顺序为 3、2、1，第 1 版与最初返回一致。停止并重新启动隔离 API，沿用隔离数据库与文件目录，三个快照解码后完全一致。另外用隔离库中的旧格式案例并发追加，同一版本仅成功写入一次。没有新增迁移或升级主库。

## 浏览器和完整回归

- Codex 内置浏览器两次连接超时，Safari WebDriver 因远程自动化未开启拒绝握手。随后使用本机 **Headless Firefox WebDriver BiDi**，独立浏览器 profile，前端 3013 连接隔离 API 8013。真实浏览器指针点击保存和两次重新诊断，然后切回报告版本 1，断言界面依次呈现 2、1、2 个候选、活动到否定再恢复的变化、历史标识及完整三个版本。无页面错误提示。浏览器验收通过。
- `cd services/api && uv run pytest -q`：**47 passed**，已有 Starlette/httpx 弃用提示 1 条。
- 从前端临时拷贝运行 `node node_modules/typescript/bin/tsc --noEmit` 与 `NEXT_PUBLIC_API_BASE_URL=http://localhost:8013 node node_modules/next/dist/bin/next build`，均退出 0，Next.js 15.5.28，构建 10/10。
- `evaluate_m3.py --base-id 1` 连接运行当前代码且 PostgreSQL 默认只读的独立 API 8014。临时输出 8/8，样例 SHA-256 `ada42a15ef5abf846d8f4bbbf370b65c55b0c69d7fa34ee236a5ee0bcff5d5c0`。正式评测与人工审核未运行。Git 差异空白检查通过。

## 局限与下一步

首版只识别有限的显式 Pod、Namespace、邻近否定和时序词。复杂指代及细粒度控制器、容器、请求主体仍需填写明确上下文。证据检索与排序沿用原实现。下一任务 A-02，进一步区分通用背景、案例直接支持与反证，并据此排序候选。M3 正式效果验收仍待完成。
