# V11-02 查询改写开发验收

结论为 **CONDITIONAL PASS**。真实结构化改写、固定语料消融、三策略浏览器联调与降级已完成。48 道开发正例未观察到 Top-5 提升，受控样例也有排序退化，保留实验模式和默认关闭。正式独立评测 **BLOCKED**。

## 环境与证据

- Docker Desktop 从停止状态恢复，Engine 29.5.3。独立 Compose `devflow-v1102` 的 PostgreSQL 监听回环 55432，从既有备份恢复为 `0006_agent_reliability`，pgvector 0.8.7。开发库 1 的 28 份已就绪文档及 839 个片段通过清单核对。回归专用数据库从已有 D-01 隔离环境复制 schema 和版本元数据。主库未启动迁移或写入。
- Apple Silicon、Ollama 0.40.21，Qwen3 `qwen3:8b` 及 `qwen3-embedding:4b` 使用现有本地模型。Hybrid 精排实跑 `mmarco-mMiniLMv2-L12-H384-v1` INT8 ONNX，revision `1427fd652930e4ba29e8149678df786c240d8825`。模型摘要、配置、代码和数据 SHA-256 见 [实验指纹](../data/evaluation-runs/v11-02/development/provenance.json)；模型推理与 tokenizer 截断信息在逐题 Trace。
- E-01 门禁再次以退出码 2 阻止正式评测，指出首题仍需要两名不同真实审核人，结果行 0。独立试点未进入开发实验。 [门禁原件](../data/evaluation-runs/v11-02/formal-gate/229328a683e14df7bf739ae4350b6eb2/summary.json)

## 开发消融

每路同一原问题作用域、同一批原件与版本、默认阶段候选上限 30、最终 Top-10。Hybrid 固定使用原查询进行 Cross-Encoder 精排。真相标签为 M1 标注跨度，命中按文档、SHA、页码及跨度相交。此处报告 Hit 和标注跨度 MRR，不包含严格 Recall。候选池覆盖为至少包含目标标注跨度的题数。原问题、各阶段排名、实际改写与两组真值见 [逐题 JSONL](../data/evaluation-runs/v11-02/development/traces.jsonl)，[汇总 JSON](../data/evaluation-runs/v11-02/development/summary.json)。

### 48 道既有开发正例

| 模式 | Hit@1/3/5/10 | MRR@10 | 池覆盖 | 路径 P50/P95 ms | 查询分支数 |
|---|---:|---:|---:|---:|---:|
| A Original Dense | 30/40/42/45 | 0.7363 | 48/48 | 106.8/163.0 | 48 |
| B Rewrite Dense | 30/39/42/46 | 0.7341 | 48/48 | 1136.4/1356.6 | 48 |
| C Union Dense | 30/40/42/46 | 0.7389 | 48/48 | 1136.4/1403.3 | 54 |
| D Original Hybrid + CE | 24/36/44/45 | 0.6566 | 48/48 | 571.4/674.1 | 48 |
| E Rewrite Hybrid + CE | 24/36/44/45 | 0.6531 | 48/48 | 1607.5/1803.9 | 48 |
| F Union Hybrid + CE | 25/36/44/45 | 0.6681 | 48/48 | 1607.5/1855.5 | 54 |

Hit 数以 48 为分母。A–F 六臂共享测得的分支工作，路径耗时为该臂必要阶段之和，含改写及回退时间。总请求耗时另存。Query Rewrite 的真实额外模型调用对 Rewrite 与 Union 是每题最多一次，两臂共享同一份通过或拒绝的改写结果。Union 的 6 次额外分支在表中单列。所有被评分的 Hybrid 路径均有真模型结果；回退臂复用对应原查询模型结果。单独 Rewrite 略减 MRR，Union 略增 MRR，两者都没有新增 Top-5 命中。

### 32 道受控样例

[候选数据](../datasets/v11-query-rewrite-development.jsonl) 分为八类，各四道。带 `evidence_ref` 的样例可沿原开发题定位固定官方原文。25 道进入排序统计；另 7 道只检查版本、歧义或事实保护，其中两道带版本的题未取得该特定版本专属证据。来源与原开发题有关联，因此单列，不作为独立泛化证据。

| 模式 | Hit@1/3/5/10 | MRR@10 | 池覆盖 | 路径 P50/P95 ms |
|---|---:|---:|---:|---:|
| Original Dense | 13/17/18/23 | 0.6209 | 25/25 | 109.6/140.6 |
| Rewrite Dense | 13/17/19/24 | 0.6222 | 25/25 | 976.4/1240.9 |
| Union Dense | 13/17/18/24 | 0.6272 | 25/25 | 1035.6/1240.9 |
| Original Hybrid + CE | 7/12/14/21 | 0.4281 | 25/25 | 551.9/597.9 |
| Rewrite Hybrid + CE | 8/12/17/21 | 0.4624 | 25/25 | 1424.6/1678.0 |
| Union Hybrid + CE | 6/12/14/21 | 0.4117 | 25/25 | 1492.4/1678.0 |

QR-025 的 Dense 由 14 升到 5。Hybrid Rewrite 分别找回 QR-006、025、028，Hybrid Union 找回 QR-006，却让 QR-009 由第 4 降至第 6，且 MRR 下滑。QR-009 在三个模式下目标均进精排池、未发生配对截断；证据排序变化与融合后的竞争候选有关。开发集消融使用的完整序列不改题、不改原件。

### 改写保留率与真实开销

| 数据 | 请求 | 模型调用 | 采用 | 回退或沿用 | 改写 P50/P95 ms | 实际输入/输出 Token |
|---|---:|---:|---:|---:|---:|---:|
| M1 开发正例 | 48 | 48 | 6（12.5%） | 42（87.5%） | 1032.4/1231.4 | 6697 / 1552 |
| 受控样例 | 32 | 26 | 10（31.25%） | 22（68.75%） | 882.8/1163.8 | 3798 / 777 |

80 条中 16 条采用，全部逐字保留原查询；其余安全使用原文。结果为 52 条无有效改写、6 条无可靠指代、6 条无授权术语。受控单主体 4 条只有 QR-014 真实消解成功，另 3 条因术语失败触发守卫，说明模型能够完成该动作，当前覆盖有限。开发题 M1-040 也触发同一保护。正式批次的模型加载计量最大 7.88 ms，属于暖模型运行。隔离联调初版的首次冷加载观察为 3351.59 ms，改写 4707.92 ms。样本仅一条，不纳入暖机分位数。浏览器成功 Trace 中，Union 的实际用量为输入 152、输出 31 Token，改写 801.93 ms。

## 六道历史漏召回题

每格为 `Dense/BM25/RRF/Hybrid 精排` 排名，横线表示对应池中无目标。三种模式均覆盖目标，各题原始查询与实际改写见逐题 Trace。六个标注范围都完整落在一块中，见 [原文跨度与片段覆盖检查](../data/evaluation-runs/v11-02/six-target-spans.json)。

| 题号 | Original | Rewrite | Union | 实际改写或诊断 |
|---|---|---|---|---|
| M1-033 | 14/—/26/2 | 7/12/5/2 | 8/23/10/2 | 追加 `rollout status`，提升召回/融合名次，最终精排第 2 不变。目标配对有截断。 |
| M1-034 | 16/16/9/4 | 16/16/9/4 | 16/16/9/4 | 保留“只扩缩容”问法并沿用原文。精排提前至第 4，目标配对有截断。 |
| M1-036 | 8/5/6/13 | 8/5/6/13 | 8/5/6/13 | 原目标始终进入候选池，精排后移至 13，目标配对有截断。原因仍需对照完整输入与相近主题排序。 |
| M1-037 | 8/1/3/4 | 8/1/3/4 | 8/1/3/4 | 词法已把指定命令提到第 1，未改写，目标配对有截断。 |
| M1-038 | 11/4/3/3 | 11/4/3/3 | 11/4/3/3 | 融合保留示例标签跨度，未改写，目标配对有截断。 |
| M1-049 | 7/—/19/12 | 7/—/19/12 | 7/—/19/12 | 目标仍在前 30，未改写且目标配对未截断，排序损失不能归因于目标截断。 |

ONNX tokenizer 记录的是目标所在 Query–Chunk 配对是否被截断，无法单凭该标记判定具体答案文本是否被截掉。历史报告还包含不同的 Dense + CE 对照，本轮只比较任务指定六臂。

## Q01–Q24 专项测试矩阵

单测使用 stub 只构造协议和异常输入；真实模型和 HTTP 证据单列。测试定义见 [专项测试](../services/api/tests/test_query_rewrite.py)，专项回归含原 R-01 两个测试文件共 36 项通过。

| 编号 | 核验方法 | 结果与边界 |
|---|---|---|
| Q01 | `test_q01_legacy_route_leaves_rewrite_off`；Firefox Original | 旧路由返回原策略，关闭时无改写调用。 |
| Q02 | 真实 Qwen3 / Firefox Union 及 74 个模型响应 | schema 校验后采用 16 条。Firefox 真实输出保留术语、模型计数与排名。 |
| Q03 | `test_q03_q04_q05_q07_q08_q09_q11_original_constraints_verbatim`；QR-001 | 技术缩写扩展为 Kubernetes。 |
| Q04 | 同一参数化测试；QR-006 | 中英文混合，保留原 Deployment/rollout status。 |
| Q05 | 同一参数化测试；QR-009/010 | 口语扩展，结果有改善及退化。 |
| Q06 | `test_q06_q10_q22_reference_current_scoped_subject_only`；QR-013–016 | 单元通过，真实 1/4 成功，另外三题安全回退。 |
| Q07 | 原文保留参数化；`test_q07_q09_q10_q12_unverified_facts_and_partial_code_refused` | 错误码保持，拦截插入或截取伪码。 |
| Q08 | 原文保留参数化；实际实验记录 | 产品原文保持，数据库范围由原查询与显式筛选决定。 |
| Q09 | 原文保留及未验证事实参数化；QR-019/020 | 版本逐字保留，版本效果未计入排序。 |
| Q10 | 单主体测试与 Q19/Q20/Q23；QR-014/031 | 仅允许已核验主体；冲突显式范围直接回退。 |
| Q11 | 原文保留参数化；QR-025–028 | 原有反证与否定条件完整保留。 |
| Q12 | 未验证事实参数化；六条真实 `unverified_term` | 阻止未授权新增内容进入检索。 |
| Q13 | `test_q13_ambiguity_never_guesses`；QR-029–032 | 缺少或混淆指代明确回退。 |
| Q14 | `test_q14_q17_q18_invalid_empty_unchanged_output` | JSON、类型或字段不合法时沿用原文。 |
| Q15 | `test_q15_q16_single_request_fallback` | 模型客户端超时分类与一次降级通过。未故意挂住实际 Ollama 来模拟超时。 |
| Q16 | 同一参数化及 Firefox 缺失模型联调 | 真 Ollama 缺模型响应后执行 Original。 |
| Q17 | 空或无效输出参数化 | 空响应回退。 |
| Q18 | 无变化参数化及 `test_q18_rewrite_fallback_runs_original_once` | 只检索一次。 |
| Q19 | `test_q19_q20_q23_union_ranks_same_scope_and_original_rerank` 与真实下载 | 去重、双来源排名配对可核验。 |
| Q20 | 同一测试及实测 | 分支、联合和精排候选限制有效。 |
| Q21 | `test_q21_input_budget_and_admission` 及真实 Token Trace | 超预算/忙时不调用，真实暖机请求回传 Token。 |
| Q22 | 单主体测试及只读入口 | 活动主体为只读投影，原始观察及报告未改变。 |
| Q23 | Union 测试、真实下载及 80 行逐题 Trace | 两路排名、候选数、精排和降级可复核。 |
| Q24 | 完整后端、M3、E-01、TypeScript、生产构建 | 见下节，既有权限和门禁压力场景均由当前源码验证。 |

## 浏览器与回归

Firefox WebDriver BiDi 操作了 Original、Rewrite 与 Union。展开结果并读取批量指标，通过浏览器下载实际 JSON 验证两路召回去重。使用隔离 API 的不存在模型标签验证 Ollama 实际报错后回退。首次联调发现跨源凭证参数与本地 CORS 配置不匹配，恢复原请求凭证行为后重建并通过。
[Firefox 操作日志](../data/evaluation-runs/v11-02/firefox.log) · [Original](../data/evaluation-runs/v11-02/firefox-original.png) · [Rewrite](../data/evaluation-runs/v11-02/firefox-rewrite.png) · [Union](../data/evaluation-runs/v11-02/firefox-union.png) · [降级](../data/evaluation-runs/v11-02/firefox-fallback.png) · [实际下载](../data/evaluation-runs/v11-02/firefox-downloads/devflow-retrieval-trace.json)

M3 受控回归 8/8，沿用原始合成用例与证据偏移检查。TypeScript 检查和 Next.js 15.5.29 生产构建通过。全量后端的首次执行 167 通过、2 失败，分别因测试库仅恢复了 schema、缺少已迁移版本行，以及 G-05 测试夹具需要 canonical 文档 URL。修正隔离 fixture 后重新执行完整后端，**169 项通过，0 失败，0 跳过**，用时 86.40 秒。 [后端日志](../data/evaluation-runs/v11-02/backend.log) · [首轮 fixture 日志](../data/evaluation-runs/v11-02/backend-fixture-first-run.log) · [M3](../data/evaluation-runs/m3-controlled-20261209T113711365581Z/report.md) · [TypeScript](../data/evaluation-runs/v11-02/web-types.log) · [构建](../data/evaluation-runs/v11-02/web-build.log)

## 运行与后续

在隔离恢复库上以 `PYTHONPATH=src` 从 `services/api` 运行 `python evaluate_v11_query_rewrite.py --base-id 1 --output <全新目录>`。脚本前后核对语料清单、模型摘要和样例指纹。如要重复浏览器验收，可使用本地 [Firefox BiDi 脚本](../data/evaluation-runs/v11-02/firefox-check.py)。

保持改写默认关闭。下一项仅推荐 V11-03 隔离父子索引和尺寸对照。六道历史漏召回题完整标注均已落在一块，父子索引的首要收益应着眼于经预先定义的跨段、多证据与截断场景，现有结果未证明父块扩展会解决这六道题。
