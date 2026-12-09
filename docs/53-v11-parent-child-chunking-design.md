# V11-03 父子分块与层级检索设计

## 索引与原文

旧 `documents`、`chunks` 与 Vector(2560) 保留，现有问答、诊断、七路实验和 Query Rewrite 默认继续查询平面索引。新 profile 由知识库、名称、配置、文档快照和 Embedding 摘要生成确定 ID。声明同一组输入的重复构建重用现有 READY 索引；变更原件、配置或模型会产生新 ID。由 CLI 明确输入目标库名、知识库 ID 和预设。构建先记 BUILDING，advisory lock 防止同代并发，所有源、父、子、向量及 READY 在同一事务发布。失败回滚该代索引内容并记录失败。外部进程退出时锁释放，可重试相同代。

关系为 `pc_profiles → pc_sources → pc_parents → pc_children`。来源存文档 ID、版本、产品、原件 SHA。子块复合外键绑定父 ID、来源、页及父范围，检查子区间在父区间内。父和子都存原文与 SHA；每次实验回溯核验当前授权文档、版本及原件，逐页验证父块，逐子块验证父内原文。Markdown 采用统一换行后字符位置，PDF 沿用 pypdf 页文本，页内半开区间；Markdown 内部页为 0，API 返回 null。没有跨页父块。源的前置 YAML 纳入结构审计但排除检索。

## 文档结构审计

原语料结构总量、逐件统计、长度分布和六道历史漏题的原始定位见 [结构审计](../data/evaluation-runs/v11-03/structure-audit.json)。既有 839 个 Flat 子区间逐项可回读，六道历史漏题的指定证据各自落在一个平面片段内。

## 分块及预算

先顺序扫描标题层级，屏蔽 fenced code 内的伪标题，再把正文拆成标题、段落、列表、表格和代码结构。同小章节内自然边界优先，父保持连续原文，子在目标附近选择边界。长度超过硬上限时先按行和空白分割，必要时字符硬切并记录 split。相邻段落能在不超过上限时共享有限尾部；列表、表格和代码边界保留时不为了重叠而截断。标题和路径可以作为 Embedding 文本前缀，原文及定位独立。预设使用 Unicode 字符预算，约 4 个字符折算 1 Token 只用于长度规划，实际精排计数来自 tokenizer。

| 预设 | 父最大字符 | 子目标 / 硬上限字符 | 重叠上限字符 |
|---|---:|---:|---:|
| pc-small | 2048 | 512 / 640 | 64 |
| pc-medium | 4096 | 1024 / 1280 | 79 |
| pc-large | 6144 | 1536 / 1920 | 79 |

子块存实际 Qwen3 Embedding。实验使用 pgvector cosine distance 的精确限定范围查询。BM25 对相同知识库、产品、版本和 profile 范围执行。RRF 复用现有常数，最终池上限 30。独立的标题精排开关允许 ONNX Cross-Encoder 对比原文子块与标题前缀子块。Worker 可输出配对截断、真实字符起止及 Query/Passage 截断前后长度。原装 R-01 七路请求不启用额外计数处理。 [pgvector](https://github.com/pgvector/pgvector) · [Tokenizer Encoding](https://huggingface.co/docs/tokenizers/api/encoding)

## 实验前固定的口径

目标采用已核验题目的文档 ID、版本、原件 SHA、PDF 页和字符区间。Child Hit 需要单个命中包含至少一个必要标注区间的完整跨度。Parent Coverage 单独按回溯后的完整区间评价。Multi-span 需要 Top-K 的 Child 或 Parent 集合分别覆盖全部必要区间，每个区间须被其中一个结果完整包含。MRR@10 按首个直接命中。候选池覆盖统一以 Top-30 组池判断；这是标注跨度指标。附录可保留与历史相同的相交口径，但不得合并结论。24 条受控样例的每个目标链接旧开发标注，需按真实证据复核。与旧数据有关联，评价为开发诊断。

第一阶段使用 48 正例比较四组 Dense。代表 profile 按同口径 Hit@5 最大选取，若并列，先比较 MRR@10，再选子块数量少的一组。第二阶段比较 Flat 与代表 profile 的 Dense+CE、Hybrid+CE；受控样例额外检查标题精排开关。候选量和 Top-K 一致，Query Rewrite 不参与。适用性能只针对固定语料和本机。

## 运行边界

预构建管理仅 CLI，检索通过已有 API 所有者鉴权，老库未安装迁移时仍可继续访问 Flat。源指纹发生改变的代际不能检索。暂不启动后台持续构建、向量近似索引、父块 LLM 组装和生成预算管理。本轮仅在独立恢复库与空库迁移测试，不向主库写入。

## 隔离复现

切换到 `services/api`，连接经确认的隔离 PostgreSQL 并使用现有 Qwen3 Embedding 和 ONNX 进程。先验证数据库名与备份，再运行 Alembic。下面以本轮策略和知识库编号为例。

```bash
PYTHONPATH=src uv run alembic upgrade head
PYTHONPATH=src uv run python -m devflow_rag.parent_child_index --confirm-database v1103_development --base-id 1 --profile pc-small --document kubernetes-debug-service.md --document docker-bridge.md
PYTHONPATH=src uv run python -m devflow_rag.parent_child_index --confirm-database v1103_development --base-id 1 --profile pc-small
PYTHONPATH=src uv run python evaluate_v11_parent_child.py --base-id 1 --output ../../data/evaluation-runs/v11-03-reproduction
```

消融前按相同命令为 pc-medium 和 pc-large 建全库代际，输出目录选择一个尚不存在的位置。仅需使用旧功能时，浏览器选择 Flat；应用不会因访问页面自动创建索引。
