# G-01 · LangGraph 诊断开发验收

2026-11-30。**PASS（G-01 基础编排开发验收）**。覆盖固定场景、只读范围、预算、真实模型和浏览器。正式诊断质量、Checkpoint 持久化和中断恢复仍待后续验证。

## 真实运行

LangGraph 1.2.24、Python 3.12。使用隔离 PostgreSQL/pgvector 迁移到 0004，在专用库导入两份固定 Kubernetes 1.36 Markdown（94 个片段）；另建空库测试隔离。调用本机 Ollama 的 `qwen3-embedding:4b`，读取原件、校验 SHA-256 与字符范围。复用的原 28 份文档仅通过另一 API 只读验证。

| 场景 | 实际路径 | 步骤 / 工具 / 检索 / 生成模型 | 结束 |
| --- | --- | ---: | --- |
| A CrashLoopBackOff | 提取 → 归约 → 计划 → Dense → 原件核验 → 计划 → 报告 | 7 / 3 / 1 / 0 | `evidence_sufficient`，返回可复查原文 |
| B FailedScheduling | 同 A，额外验证现场选择器不匹配与一般资源线索分别标记 | 7 / 3 / 1 / 0 | `evidence_sufficient`，选择器为现场支持 |
| C HTTP 502 | 初次 Dense → 筛查 → 补充 Dense → 筛查 → 报告 | 10 / 3 / 2 / 0 | `missing_information`，有待补项，零根因候选 |
| D 同命题矛盾 | 第一次 Dense 和原件核验后交给 A-02 | 7 / 3 / 1 / 0 | `case_evidence_requires_review`，冲突候选退出 |
| E 控制步数为 1 | 直接进入报告节点 | 1 / 0 / 0 / 0 | `step_budget` |
| F 模型选补充查询 | C 的补充计划前调用一次 Qwen3；校验其结构化选择后执行 Dense | 10 / 3 / 2 / 1 | `missing_information`；模型事件被实际采用 |
| G 空知识库 | 两次 Dense 都返回空池，跳过核验节点 | 8 / 3 / 2 / 0 | `missing_information`，无其他库的引用 |
| H 历史案例预览 | 加载已保存观察，新轮明确否定，活动状态解除后直接报告 | 4 / 1 / 0 / 0 | `missing_information`，已保存轮次内容相同；跨库案例预览返回 404 |

A–E 在 Firefox WebDriver BiDi 上实际操作通过，含模式切换、报告、原文片段、JSON 下载和真实预算终止。试点人工审核页实际加载，接口返回 20 题。独立评测门禁仍返回退出码 2，首题需要两位不同的审核人。未提交任何审核决定。

## Qwen3 工具调用

本机 Ollama **0.40.19**，`qwen3:8b` 模型摘要 `500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41`，`/api/show` 报告支持 `tools`。单独 `/api/chat` 返回原生结构化 `search_knowledge` 调用，耗时约 3135 ms。再以开启一次模型调用的隔离 Agent 运行实际场景 F，合法选择通过校验并产生后续真实 Dense 请求，模型节点耗时 1333.53 ms。默认模式生成模型调用数为零。

非法名称、额外参数、未批准查询、畸形响应、次数耗尽和确定性回退用替身覆盖。实际模型联调只求证合法结构化调用和后续检索，未以真实模型试跑非法操作。

## G01–G20 矩阵

单元检查位于 `services/api/tests/test_diagnosis_agent.py`，涉及外部服务的替身仅验证行为；真实证据见上表和保存的轨迹。

| 项目 | 自动化断言与真实检查 |
| --- | --- |
| G01 图编译与运行 | `test_graph_reports_own_path_and_uses_existing_observation_engine` 编译执行，真实导出 `graph.mmd` |
| G02 输入输出状态 | 同上核验运行 UUID、库、轮次和报告结构，`test_http_schema_and_old_diagnosis_remain_separate` 核验无效输入；`test_agent_http_preserves_original_input_offsets` 核验首尾空白与行号位置 |
| G03 观察提取复用 | 同 G01，直接对照原提取器的位置 |
| G04 A-02 复用 | `test_shared_a02_subjects_competing_explanations_and_conflict`，真实 B/D |
| G05 真实检索 | A、B、C、D、F、G，使用 pgvector 与 Ollama |
| G06 真实原文 | A 比较独立原件接口返回的哈希和字符跨度，Firefox 展开片段 |
| G07 范围隔离 | `test_cross_base_document_and_case_scope` 检查跨库原件；G/H 验证空库、交叉案例拒绝 |
| G08 参数校验 | `test_tools_reject_invalid_parameters_and_names` 拒绝多余库参数和超量候选 |
| G09 非法工具 | 同上，`lookup_incidents` 拒绝 |
| G10 正常结束 | G01 测试与真实 A/B |
| G11 受控补检索 | `test_refinement_is_bounded_and_preserves_no_evidence` 和真实 C |
| G12 去重与循环边界 | 同上断言两次查询互异且停止；真实 C/G |
| G13 步数上限 | `test_budget_prevents_the_next_operation`，真实 E |
| G14 工具次数上限 | 同上、`test_budget_stop_keeps_evidence_already_verified` |
| G15 异常和超时 | `test_retrieval_error_reports_conservatively`、`test_deadline_prevents_next_tools`，错误详情不外泄 |
| G16 无虚假根因 | `test_bad_reference_does_not_become_evidence`、真实 C/G |
| G17 主体不串用 | 多主体 A-02 单测与 H 跨轮解除 |
| G18 反证和矛盾 | 多主体 A-02 单测、D/H |
| G19 Trace 顺序 | G01 测试核验顺序和事件计数，真实浏览器下载 |
| G20 传统模式 | 原接口保留结构、Firefox 切换，M3 原 8 项回归和已保存案例历史 |

## 回归与产物

- `uv run pytest -q` **88 通过**，含 A-01/A-02/R-01 和新增 21 项专项用例。TypeScript 类型检查及锁定的 Next.js 15.5.28 生产构建通过。首次临时构建把不同安装位置的 React 混在一起，预渲染失败；改用锁定 Next 配套的 React 依赖后重跑通过，项目锁文件保持原样。
- `evaluate_m3.py --base-id 1` **8/8**，受控合成验证。主问答真实 Docker 请求返回 1 条引用。R-01 通过真实模型重跑 48 道开发正例，七路 Top-5/Top-10 和六道漏题排名与原 R-01 一致，零降级。
- `data/evaluation-runs/g01-20261130/` 保存 `graph.mmd`、A–H 的逐场景 `trace-*.json`、`ollama-tool-probe.json`、浏览器 A–E 与审核页截图、从实际下载取得的 `firefox-export.json` 和测试、构建日志。
- `data/evaluation-runs/m3-controlled-20261130T140133109925Z/` 保存 M3 真实受控回归；`data/evaluation-runs/r01-development-20261130T140133732631Z/` 保存 R-01 七路回归。
- 旧 A-02 原始 E01–E24 的定义仍待负责人提供。G01–G20 矩阵只记录本轮有实际依据的覆盖。
