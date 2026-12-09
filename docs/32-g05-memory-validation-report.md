# G-05 长期故障记忆开发验收

2026-12-01，使用 macOS arm64、Python 3.12、隔离 PostgreSQL/pgvector、共享本地 Ollama 和 Firefox BiDi。现场案例与确认人均为标有 TEST 的隔离夹具。正式独立评测仍等待两名真实审核人及冻结。

## 测试矩阵

专项测试都通过真实隔离 PostgreSQL 与 API 进程运行。正常索引和检索使用真实 Embedding。故障测试使用关闭的本地端口及仅转发真实 Embedding POST 的本地故障代理。

| 场景 | 测试及观察 |
|---|---|
| L01 | 全量 Harness 回归，既有持久化、预算及恢复通过 |
| L02 | 全量诊断会话回归，等待、核查、历史保持通过 |
| L03 | A，普通诊断没有可复用案例 |
| L04 | A，填写人、时间及确认状态由隔离 API 保存 |
| L05 | A，缺失现场依据或处理效果验证、未脱敏均获拒绝 |
| L06 | A，重复请求返回同一案例，修改载荷重放得到 409 |
| L07 | A，报告版本、会话、原文字符跨度和 SHA-256 可定位 |
| L08 | A，撤销、修订前后的诊断历史一致 |
| L09 | A，真实 Embedding 索引 READY，有 Ollama 模型指纹 |
| L10 | C，本地不可达时索引 FAILED，恢复连通后重试成功 |
| L11 | A，真实相似会话命中同一断言的案例 |
| L12 | B，两个知识库分别归档，重启后只返回各自案例 |
| L13 | B，不同版本和环境过滤，缺失版本标注且不附核查提示 |
| L14 | A，草稿 UNINDEXED，查询不返回 |
| L15 | A，撤销后残留向量仍为 READY，下一次查询排除 |
| L16 | A，修订保留旧载荷，默认查询只返回有效版本 |
| L17 | A，历史 OOM 经验出现时，当前无现场支持的 OOM 判断 |
| L18 | A，新观察记录非零退出时保留现场证据，重启次数 0 时现场反证优先 |
| L19 | A 及 Firefox，案例来源和官方证据各自独立 |
| L20 | A、C，Trace 统计知识库与记忆调用，额度耗尽时跳过记忆 |
| L21 | C，代理故障归类写入 Trace，原有现场报告及文档证据保留 |
| L22 | B，两个服务进程 PID 不同，重启后仍可检索且档案逐字段一致 |
| L23 | B，包含伪工具指令的历史文本未触发写入或额外工具 |
| L24 | 全量后端、M3、七路检索与前端回归 |

A 对应 `test_confirm_replay_reuse_counterevidence_revise_revoke`，B 对应 `test_scope_restart_and_untrusted_archive`，C 对应 `test_index_failure_and_lookup_error_preserve_current_report`。代码见 [专项测试](../services/api/tests/test_incident_memory.py)。

## 实测与迁移

- 后端执行 `uv run pytest -q --tb=short`，注入隔离库、独立上传目录及 localhost Ollama，136 项通过。M3 执行 `uv run python evaluate_m3.py --base-id 1`，只读主库受控回归 8/8。七路检索冒烟中两路 Cross-Encoder 实际执行，均无降级。
- 使用锁定 Next.js 15.5.28 执行 `tsc --noEmit` 和生产构建，均通过。
- 真实相似故障在隔离库得到余弦相关性 0.7364095385，使用 `qwen3-embedding:4b`，模型指纹 `df5bd2e3c74cd8d069d21dc038f1b359fcdc9458fce1c99bd43c9eb1518ff907`。可追溯到原报告第 2 版。样例输入、结果与 Trace 在 `g05-A-B-C-D.json`。双知识库与重启见 `g05-E-F.json`，索引故障与额度见 `g05-index-failure.json`。
- 备份 `data/backups/devflow-before-g05-20261201-142537.dump` 及同名 `.sha256` 已核验。主库恢复副本依次执行 0007 和 0008。知识库、文档、片段、案例、报告和 Harness 共 11 张既有表的行数与内容指纹一致，审核关联文件的 SHA-256 一致。主库仍在 0006，实际升级需负责人明确授权。
- 正式评测门禁仍阻塞于 M1-HOLDOUT-PILOT-001 双人审核，未生成正式指标。

脱敏运行文件保存在 `data/evaluation-runs/g05-20261201/`。M3 逐题证据保存在 `data/evaluation-runs/m3-controlled-20261201T063459876218Z/`。

## Firefox 实测

Firefox 161.0 通过 WebDriver BiDi 在锁定版本前端实际操作。完成两轮 CrashLoopBackOff 核查，切换第 1、2 轮报告后归档第 2 轮。展开确认依据，检查报告版本链接与指纹，新开相似会话验证匹配结果和核查提示，再实际下载跨轮 Trace。撤销后，旧报告仍显示该版本的撤销状态，新会话的检索结果排除该案例。

- `firefox-confirmed.png` 归档成功、来源与索引状态
- `firefox-reused.png` 历史案例、适用条件和当前证据分区
- `firefox-revoked-history.png` 历史引用的当前撤销状态
- `firefox-after-revoke.png` 新会话不再返回撤销案例
- `firefox-trace.json` 页面实际下载的跨轮 Trace，含 `lookup_incidents` 物理调用
- `firefox-check.py`、`firefox-result.log` 操作脚本与结果

## 结论

**PASS，G-05 开发验收通过。** 企业身份与生产部署待独立验收。下一轮唯一推荐 E-01 综合质量评测。独立数据须先完成双人审核和冻结，测试案例不能预先进入长期记忆。
