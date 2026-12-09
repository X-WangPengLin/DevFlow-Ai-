# V11-03 父子分块开发验收

**CONDITIONAL PASS。** 隔离父子索引、真实 Child 检索与精排、父块回溯、浏览器和全量回归已验证。pc-large 的 Dense 完整跨度命中略增，但两路精排均明显退化，正式独立质量评测仍为 BLOCKED。

## 数据与边界

使用 Apple Silicon、Docker 隔离恢复库 `v1103_development`、PostgreSQL/pgvector 及本机 `qwen3-embedding:4b`。原平面 28 份文档、839 个向量仍可查询。Alembic `0010_parent_child` 在空库升级、降级到 0009 后重升，以及从既有备份恢复的 0006 副本升级，主库未执行迁移。旧文档、片段及诊断表的行指纹在两套恢复副本间一致。本备份的诊断案例表为空，不能据此核对主库当前案例或 Memory 内容。主库与真实审核文件未写入。原件核验覆盖真实 PDF 逐页和 Markdown 规范文本。版本、索引与测试证据位于本地 Git 忽略目录。
[隔离实例迁移](../data/evaluation-runs/v11-03/v1103_development-migration.log) · [空库双向迁移](../data/evaluation-runs/v11-03/v1103_empty-migration.log) · [旧表行指纹](../data/evaluation-runs/v11-03/v1103_development-legacy-fingerprint.txt)

文档结构扫描包含 27 份 Markdown、1 份 PDF、557,016 字符，按 4 字符/Token 粗估 139,254。共 457 个按页/标题划分的区段、429 个标题、1,470 个正文块、605 个代码块、419 个列表、21 个表格。Flat 的 839 个范围全部按原文本切片相等，Flat 块间重叠 0 字符。标题实际级别为 H2 186、H3 183、H4 54、H5 6。原始文件已校验 SHA-256。
[逐文档结构及六题定位](../data/evaluation-runs/v11-03/structure-audit.json)

## P01–P24 专项矩阵

| 编号 | 方法与关键断言 |
|---|---|
| P01 | `test_p01_p02_flat_unchanged_and_markdown_heading_fence` 断言旧切分输出；复核原 839 范围，浏览器操作原 Flat。 |
| P02 | 同一测试断言三级章节，围栏内注释不会生成 Markdown 标题。 |
| P03 | `test_p03_p05_p06_p10_p11_p12_parent_child_bounds_structure_and_stability` 验证父子嵌套和长度边界。 |
| P04 | `test_p04_p08_p09_p13_p15_to_p22_live_db_and_models` 真实父子索引和数据库复合外键；修改页号被拒绝。 |
| P05 | 形状测试、PDF/Markdown 页测试及全量回读的原文和内容 SHA 校验。 |
| P06 | 同配置生成同样跨度，同数据库输入构建命中相同 ID 并重用 READY。 |
| P07 | `test_p07_fingerprints_include_chunking_parameters` 比较配置指纹，三个全库 profile 分开构建与查询。 |
| P08 | 真实库 2 不可读取库 1 的 profile；API 沿用知识库授权。 |
| P09 | 子外键绑定同一来源，查询按版本/哈希/产品限制；`test_p23_span_contract_version_containment_and_parent_only` 跨版本跨度不命中。 |
| P10 | 围栏代码、伪标题和原文边界断言。 |
| P11 | 表头、分隔及行同属结构块，编号列表保持完整。 |
| P12 | 段落超限后在行/空白处分割，硬上限断言且 split 标志可见。 |
| P13 | 正常索引由本机 Qwen3 生成 2560 维向量，真实检索返回可核验证据。 |
| P14 | `test_p14_failed_vector_batch_never_publishes` 注入超时后 profile 为 failed 且没有半写入来源。此项为故障注入。 |
| P15 | 隔离 PostgreSQL 按真实余弦距离返回 Child Dense。 |
| P16 | 真实子块 BM25，在同一产品范围返回。 |
| P17 | 复用 RRF，真实结果保留两路阶段。 |
| P18 | ONNX 模型完成 Dense 和 Hybrid 精排。 |
| P19 | 真实 Child 回溯，原件、页码、版本和区间逐项核对。 |
| P20 | 重复 Parent 合并并保留对应 Child 排名，原 Child 结果各自保留。 |
| P21 | `test_p21_parent_original_and_child_hash_mismatch_stops` 注入错正文拒绝；完整数据库导出逐项原文核对。 |
| P22 | 真实 tokenizer 返回 256 位置窗口、查询/段落 Token 和保留原文字符范围。 |
| P23 | 完整覆盖与位置相交分开，错版本或页不能得分，Parent-only 独立统计。 |
| P24 | 全量回归与 V11-02、R-01、M3、E-01 门禁及 Web 构建证据见后文。 |

[专项测试源码](../services/api/tests/test_parent_child.py) · [专项实测日志](../data/evaluation-runs/v11-03/specialty.log)

## 六道历史漏召回题

原 Flat 的六处标注分别落入一个平面范围和一个自然结构块。M1-033 在章节列表的命令行内，M1-037 在有命令与输出的代码块内，另四道为正文段落。M1-036、037、038 位于同一 EndpointSlices 排查章节，对相邻主题鲁棒性有诊断意义。Flat 既有标题与新的章节路径均可定位。此核查未发现标注证据需要跨原平面片段，因此分块导致漏题尚未证实。是否发生配对截断，以及目标字符是否超出实际保留边界，在模型逐题 Trace 中单列。

## 独立评测门禁

E-01 正式入口退出 2，要求 `M1-HOLDOUT-PILOT-001` 有两名不同的真实审核人，结果行数为 0。本轮只使用 48 道原开发正例和 24 条受控开发题，原独立试点无新导入、选参或重标。 [门禁状态原件](../data/evaluation-runs/v11-03/formal-gate/66a0b99dc2a343ee90fe02fa7f3c245a/summary.json)

## 浏览器与构建

Firefox WebDriver BiDi 从 Flat 发起真实查询，切换父子索引，实查 pc-small 与 pc-medium，查看 Child 精排前后排名、分数、章节、Parent 原文、字符范围和 tokenizer 截断，再下载真实 Trace。通过 P-B01–P-B11。TypeScript 检查和 Next.js 15.5.29 生产构建通过。M3 受控回归 8/8。首轮全量后端与索引构建同机并发，4 项诊断会话用例失败后中断，包含短时限场景；该批次不算全量通过。索引与消融结束后，使用全新隔离测试夹具串行重跑，**177 项通过，0 失败，0 跳过**，用时 91.29 秒。该次执行已包含 V11-02/R-01、A-01/A-02、G-01 至 G-05、安全门禁和本轮两个真实 PostgreSQL/模型用例。
[浏览器操作记录](../data/evaluation-runs/v11-03/firefox.log) · [Flat 截图](../data/evaluation-runs/v11-03/firefox-flat.png) · [父块截图](../data/evaluation-runs/v11-03/firefox-parent.png) · [Medium 对照截图](../data/evaluation-runs/v11-03/firefox-medium.png) · [Firefox 下载](../data/evaluation-runs/v11-03/downloads/devflow-retrieval-trace.json) · [TypeScript](../data/evaluation-runs/v11-03/web-types.log) · [生产构建](../data/evaluation-runs/v11-03/web-build.log) · [M3](../data/evaluation-runs/m3-controlled-20261209T115748201415Z/report.md) · [并发首轮回归](../data/evaluation-runs/v11-03/backend-first.log) · [串行全量回归](../data/evaluation-runs/v11-03/backend.log)

## 建库与存储

| 配置 | Parent | Child / 向量 | 父 P50/P95/最大字符 | 子 P50/P95/最大字符 | 子范围重叠 | Embedding 请求 | 构建秒 |
|---|---:|---:|---|---|---:|---:|---:|
| pc-small | 555 | 1438 | 867/1985/2044 | 410/614/640 | 2.80% | 60 | 292.78 |
| pc-medium | 475 | 818 | 830/3625/4093 | 714/1139/1279 | 1.06% | 35 | 254.51 |
| pc-large | 457 | 639 | 833/3861/6102 | 830/1523/1916 | 0.55% | 27 | 249.58 |

两篇试构建先验证 48 父、132 子和真实向量，6 次请求用时 30.89 秒。全库三个配置的平均父长度分别为 988.3、1155.1、1200.6 字符，平均子长度为 391.8、677.3、863.0 字符。完整保存于单一 Child 的代码块分别为 580/605、595/605、599/605；表格为 6/21、15/21、16/21；列表为 405/419、417/419、417/419。所有配置均满足硬上限，分别有 232、53、32 个 Child 含超长结构裁切痕迹。

向量载荷分别为 14.05、7.99、6.24 MiB。三套配置加两篇试构建的父子相关 PostgreSQL 表合计 41.62 MiB，既有 Flat 表约 11.05 MiB，两者都包含相应表、索引与 TOAST 的磁盘口径。真实构建时间受当时机器负载影响。全部 READY 代际的 **3027 条父子关联**已独立回读，核对原件 SHA、页、父子边界和内容摘要。构建中失败的故障注入 profile 没有发布来源或向量。
[小组](../data/evaluation-runs/v11-03/pc-small-build.json) · [中组](../data/evaluation-runs/v11-03/pc-medium-build.json) · [大组](../data/evaluation-runs/v11-03/pc-large-build.json) · [实际存储和结构完整性](../data/evaluation-runs/v11-03/storage.json) · [父子关联清单](../data/evaluation-runs/v11-03/parent-child-relations.jsonl)

## 48 道开发正例第一阶段

| Dense 方案 | Child/Flat Hit@5 | 首个完整跨度 MRR@10 | 候选命中 | 回溯 Parent 覆盖@5 | 标注相交 Hit@5 |
|---|---:|---:|---:|---:|---:|
| Flat | 42/48 | 0.7363 | 48/48 | — | 42/48 |
| pc-small | 41/48 | 0.7346 | 46/48 | 44/48 | 43/48 |
| pc-medium | 42/48 | 0.7080 | 47/48 | 43/48 | 42/48 |
| pc-large | 43/48 | 0.7436 | 48/48 | 45/48 | 43/48 |

候选池上限 30，结果保留 Top-10 并用前五计算覆盖。单个结果需完整包含标注区间才计严格命中，历史相交口径仅作对照。pc-small 的相交 43 次有 2 次只命中部分证据。三组仅父块新增有效覆盖分别为 3、1、2 道，已与 Child 各自记账。按预先固定的 Hit@5 优先、MRR 次之规则选中 **pc-large** 进入下一阶段。数据库排序阶段 P50 分别为 Flat 14.0 ms，pc-small 10.3 ms，pc-medium 8.0 ms，pc-large 7.7 ms，查询向量共享且回溯另计；这不是端到端延迟。
[第一阶段汇总](../data/evaluation-runs/v11-03/experiment/dense-summary.json) · [Dense 逐题](../data/evaluation-runs/v11-03/experiment/dense.jsonl)

## 代表配置的真实精排

| 48 道开发正例 | Child/Flat Hit@5 | MRR@10 | 候选命中 | Parent 覆盖@5 | 目标在 tokenizer 保留范围外 | 精排阶段 P50/P95 ms |
|---|---:|---:|---:|---:|---:|---:|
| Flat Dense + CE | 44/48 | 0.6736 | 48/48 | — | 1/48 | 418.9/428.4 |
| Flat Hybrid + CE | 44/48 | 0.6566 | 48/48 | — | 1/48 | 421.3/431.8 |
| pc-large Child Dense + CE | 39/48 | 0.5885 | 48/48 | 41/48 | 9/48 | 425.0/433.2 |
| pc-large Child Hybrid + CE | 39/48 | 0.5776 | 48/48 | 41/48 | 9/48 | 426.2/434.9 |

每种模式均在实际候选内调用带指纹的 INT8 ONNX，窗口 256，未更换模型。表中截断按真实保留的 passage 字符边界核查完整目标区间，目标末端或起点超出已保留边界即计一次。该计量比“输入对曾截断”更具体，仍不能单独推断模型决策的因果。较长 Child 保留了更多段落及结构，也使本批次目标证据更容易落在精排输入后部。两路精排造成实质性排名退化，即使回溯 Parent 也只恢复至 41/48。

### 原六题真实精排

| 题号 | Flat → Large Dense 排名 | Flat → Large Hybrid + CE 排名 | Large tokenizer passage 保留量 | Large 目标是否超界 |
|---|---:|---:|---:|---|
| M1-033 | 14 → 5 | 2 → 2 | 237/401 Token | 否 |
| M1-034 | 16 → 20 | 4 → 6 | 234/473 Token | 否 |
| M1-036 | 8 → 1 | 13 → 5 | 146/146 Token | 否 |
| M1-037 | 8 → 3 | 4 → 3 | 238/407 Token | 是 |
| M1-038 | 11 → 24 | 3 → 3 | 237/407 Token | 否 |
| M1-049 | 7 → 1 | 12 → 17 | 234/363 Token | 是 |

这六题在 Flat 和 Large 的比较池均保留了目标跨度。Large 的 M1-037 虽在输入窗口外仍得到靠前排名，表明精排能把同主题片段提前，不能据此证明其看到了答案。M1-049 在 Large Dense 排第 1，但精排后两路都到第 17；该配置的 Dense + CE 前五所回溯的父块仍覆盖原文。M1-034 未发生目标跨度截断，排名仍后移。退化不能统一归因于截断。
[精排与回溯逐题 Trace](../data/evaluation-runs/v11-03/experiment/rerank.jsonl)

## 24 道受控开发题与父块回溯

[受控开发样例](../datasets/v11-parent-child-development.jsonl) 按标题、跨段、代码、多证据、截断和相邻章节分六类，各四条。逐题采用既有官方文档标注，实验记录已解析为文档 ID、文件 SHA、当前版本、页和半开证据范围。24 道中有 8 道要求多个区间。亲自人工审核的数量仍为零。

| 配置 | Child/Flat Hit@5 | MRR@10 | Child+Parent 任一跨度覆盖@5 | 多跨度全覆盖 Child → Child+Parent | 实际目标超界 |
|---|---:|---:|---:|---:|---:|
| Flat Dense + CE | 22/24 | 0.7858 | — | 5/8 → — | 1/24 |
| Flat Hybrid + CE | 23/24 | 0.7535 | — | 4/8 → — | 1/24 |
| pc-large Child Dense + CE | 18/24 | 0.5807 | 19/24 | 2/8 → 3/8 | 8/24 |
| pc-large Child Hybrid + CE | 18/24 | 0.5875 | 20/24 | 2/8 → 3/8 | 8/24 |
| pc-large + 标题 Dense + CE | 19/24 | 0.5629 | 21/24 | 3/8 → 4/8 | 8/24 |
| pc-large + 标题 Hybrid + CE | 17/24 | 0.5661 | 20/24 | 3/8 → 4/8 | 8/24 |

Child+Parent 使用同一份前五 Child 排名，仅比较扩展后包含的原文区间。因为父范围包含对应子范围，集合覆盖等于去重父块覆盖。没有把 Parent 恢复的证据计入 Child 排名。标题前缀帮助部分多跨度题，但两个模式 MRR 均下降，故标题增强精排保持关闭。受控多证据绝对结果仍未超过 Flat Dense + CE 的 5/8。这是开发诊断数据。
[精排汇总](../data/evaluation-runs/v11-03/experiment/rerank-summary.json) · [实验代码、语料与模型指纹](../data/evaluation-runs/v11-03/experiment/provenance.json)

## 取舍与下一阶段

保留原默认策略。推荐 **pc-large 仅作为 Dense 与父块证据扩展的代表实验配置**，继续保留 Flat + CE 为精排对照。pc-small 比较能保留更多细粒度选择，但本批 2 道只有相交、向量开销最大。pc-medium 的向量数接近 Flat，完整保留 15/21 个表格，开发 MRR 低于 Flat。当前只精排比较了规则选出的 pc-large，缺少 pc-small/medium 精排证据，无法外推所有父子尺寸的效果。比较只对固定本地语料成立，尚未进行外部独立质量验收。

下一轮唯一推荐 **V11-04 Evidence Packing**。固定获选 Child 和原有排名，对照 Child-only、受限父块扩展及证据组装，按覆盖、预算、原文映射和实际证据使用验证。保持 256 精排窗口下的截断证据可见。V11-02 的改写覆盖及额外开销留到 V11-06 联合优化。
