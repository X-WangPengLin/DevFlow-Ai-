# R-01 · Cross-Encoder 精排设计

## 模型选型

本次只下载并试跑官方 [mMARCO mMiniLMv2 L12 H384](https://huggingface.co/cross-encoder/mmarco-mMiniLMv2-L12-H384-v1)。该模型使用 15 种语言的 mMARCO 训练数据，包括中英文，支持批量输入 Query–Chunk 对。官方固定提交提供 ARM64 INT8 ONNX，模型文件约 119 MB，分词器约 17 MB，模型许可证为 Apache-2.0。生产前的跨语言效果仍需用独立题集验证。

| 候选 | 推理和部署 | 本轮证据 |
| --- | --- | --- |
| mMARCO mMiniLMv2 L12 H384 | ONNX Runtime CPU 批量分类，模型上限 512 token，本轮使用 256。Apple Silicon 可使用官方 ARM64 INT8 文件 | 实际运行与对照实验已完成 |
| BGE Reranker v2 M3 | 多语言 XLM-R 分类器，官方提供 Transformers/FlagEmbedding 批量接口与 safetensors，约 2.3 GB。Apache-2.0 | 仅查阅官方模型卡，Apple Silicon 性能及 MPS 未测 [官方说明](https://huggingface.co/BAAI/bge-reranker-v2-m3) |
| Qwen3 Reranker 0.6B | 0.6B 多语言因果模型，官方用带模板的 yes/no logits 排序，最长 32K。Apache-2.0 | 仅查阅官方模型卡，Apple Silicon 性能及 MPS 未测 [官方说明](https://huggingface.co/Qwen/Qwen3-Reranker-0.6B) |

实际设备为 Apple Silicon arm64，24 GiB 内存，安装前约 128 GiB 可用空间。Python 3.12.13、ONNX Runtime 1.32.0、tokenizers 0.23.3。推理使用 CPUExecutionProvider，无需 Ollama Rerank 接口。Dense Embedding 继续使用 Ollama 的原配置。

| 固定对象 | 值 |
| --- | --- |
| 模型提交 | `1427fd652930e4ba29e8149678df786c240d8825` |
| ARM64 ONNX SHA-256 | `1825907d6c1a9001ff78124780bbde20a614a8c3df3b63409cf3c72c6fe5c8b4` |
| tokenizer SHA-256 | `62c24cdc13d4c9952d63718d6c9fa4c287974249e16b7ade6d5a85e7bbb75626` |

## 管线与隔离

- 默认 API 提供原有 `dense`、`bm25`、`rrf`、规则 `rerank` 和 Dense 优先融合 `guarded_rrf`。检索实验室开启「模型精排」或 API 请求 `cross_encoder: true` 后，加入 `dense_cross_encoder` 和 `hybrid_cross_encoder`。问答和诊断保持既有检索入口。
- 两个模型分支分别以 Dense 池与 RRF 池前 30 项作为输入。Dense 和 BM25 各取至多 30，RRF 常数为 60。范围沿用知识库、文档状态、Embedding、产品和版本约束。每个候选保留片段 ID、文档 ID、原件、版本、页和字符位置。
- Batch 内对问题与片段成对分词，超长成对输入按配置截断，统计截断次数，引用仍使用完整原文。模型输出是相关性 logit。同分按精排前排名排序。
- 各阶段使用各自的分数，缺少该阶段的名次或分数时返回空值。页面和 JSON 包含实际策略、输入候选数、名次、分数、耗时和原文位置。`include_candidates: true` 可导出候选池与完整排序。规则分数和模型 logit 各自标识。

## 资源与降级

- FastAPI 的同步路由在线程池等待模型。每个 API 进程最多一个常驻模型子进程，同时只接纳一个精排请求。忙时即刻返回 `busy`。实验使用单 API 进程，多进程部署会按进程增加模型副本和开销。
- 使用单一截止时间覆盖冷加载、管道写入与推理等待。超时或协议异常时终止子进程并等待系统回收，再释放互斥锁。后续请求可重新启动健康子进程。空候选直接返回，记录 `empty_candidates`。
- 模型禁用、缺件、加载失败、忙、超时和非法输出均有原因字段。默认允许回退至 Dense 或 RRF 原排序。关闭回退时，失败的模型分支返回空结果，其余对照分支仍可用。响应记录 `requested_mode`、`effective_mode`、`rerank_executed`、`degraded` 和 `degradation_reason`。

## 复现

从仓库根目录执行 `bash services/api/setup_reranker.sh`。安装脚本校验固定原件哈希，在 Git 忽略目录 `data/models` 下创建独立 Python 环境。模型安装后精排可以离线推理。部署在其他架构时须提供对应模型和 Python 环境，并重做验证。

可用环境变量包括 `RERANK_ENABLED`、`RERANK_MODEL`、`RERANK_REVISION`、`RERANK_DIR`、`RERANK_PYTHON`、`RERANK_MAX_CANDIDATES`（30）、`RERANK_BATCH_SIZE`（8）、`RERANK_MAX_LENGTH`（256）、`RERANK_THREADS`（4）、`RERANK_TIMEOUT`（30 秒）和 `RERANK_ALLOW_FALLBACK`（true）。

启动现有 API 和前端后，在 `/playground` 勾选「模型精排」。在 `services/api` 执行 `uv run python evaluate_r01.py --base-id 1` 可复现七路开发集对照，指定 `--id M1-036` 可单题诊断。脚本核对实际可检索语料和开发题集版本，并保存全量排序。正式独立评测仍走原有人工审核和冻结门禁。
