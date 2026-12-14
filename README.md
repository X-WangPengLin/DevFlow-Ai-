# DevFlow RAG

面向研发与运维的证据驱动技术问答与故障诊断平台。V1.0 本地演示版提供原文入库、引用问答、七路检索、连续排查和人工确认案例复用。

## 功能

| 页面 | 可以做什么 |
|---|---|
| `/knowledge` | 上传 UTF-8 Markdown/PDF，查看索引状态，提问并核对原文位置 |
| `/playground` | 对照 Dense、BM25、RRF、规则重排、Dense 优先融合和两路 Cross-Encoder，导出排序、耗时及降级记录；选择已有父子索引后可试验证据组装、Token 预算及引用问答 |
| `/diagnosis` | 查看现场信号、候选原因与文档线索，逐轮补充观察，暂停恢复和导出 Trace，确认归档与撤销 |
| `/knowledge/review`、`/knowledge/pilot-review` | 各自审核开发题与独立试点。认证部署须配置审核角色并挂载授权数据 |

## 实现

Next.js 同源转发到 FastAPI。PostgreSQL/pgvector 保存文档与向量、案例和执行检查点，原件使用单独持久卷。Ollama 提供 Embedding 和生成，可选 ONNX 子进程执行 Cross-Encoder。问答默认沿 Dense 路径。检索实验室提供七路比较及可选的父子证据组装与真实 Qwen3 问答。

LangGraph 诊断先抽取并归约现场观察，再检索和核对文档证据。Harness 处理调用预算、超时、重试、取消和恢复。连续排查图在需人类核查时中断，下一条观察进入新的诊断阶段。Working Memory 保存执行状态和工具结果，Session Memory 保存现场观察及轮次，长期 Memory 保存人工确认的案例。历史经验作为单独参考展示。

认证部署使用服务端 Cookie 会话与知识库所有权检查，原件、Run、恢复、Trace、案例和 Memory 继承所属知识库授权。旧库在权限迁移后保持待分配。

[实际系统架构与 LangGraph 执行图](docs/44-v1-system-architecture.md) · [源码学习索引](docs/45-v1-source-learning-index.md)

## 快速启动

先启动宿主 Ollama 并准备模型。独立演示默认只监听本机回环。

```sh
ollama pull qwen3-embedding:4b
ollama pull qwen3:8b
umask 077
# 首次初始化独立演示库。已有 .env.delivery 时复用原配置。
test -e .env.delivery || (
  printf 'POSTGRES_PASSWORD=%s\n' "$(openssl rand -hex 24)"
  printf '%s\n' SESSION_COOKIE_SECURE=false DEVFLOW_ORIGIN=http://localhost:3015
) > .env.delivery
export DEVFLOW_ENV_FILE="$PWD/.env.delivery"
infra/devflow.sh check
infra/devflow.sh start
infra/devflow.sh status
docker compose --env-file .env.delivery -f infra/docker-compose.app.yml exec api \
  python -m devflow_rag.deployment create-user presenter
```

打开 <http://localhost:3015>。停止使用 `infra/devflow.sh stop`。模型精排缺失时按配置回退并标记实际模式。Apple Silicon 可按部署说明安装固定模型。主库迁移需要单独授权。

[5–10 分钟演示](docs/41-project-demo-guide.md) · [Linux 和备份恢复](docs/40-linux-amd64-deployment-guide.md) · [账号、模型和本地原生开发](docs/36-deployment-and-security-design.md)

实验室使用父子证据问答前，需在隔离库构建父子索引，再选择 Child-only、Parent Expansion 或 Evidence Packing。 [父子索引复现](docs/53-v11-parent-child-chunking-design.md) · [证据组装设计](docs/55-v11-evidence-packing-design.md)

LangGraph 连续排查可选择保存脱敏原始消息，启用历史摘要和预算内会话改写。摘要通过可回溯引用保留早期信息，权威观察仍由诊断状态维护。 [设计](docs/57-v11-conversation-summary-design.md) · [验收](docs/58-v11-conversation-summary-validation-report.md)

在知识库页面可明确选择 Advanced RAG，连续排查可独立选择同一父子索引检索。Qwen3 结构化结论必须通过原文与逐结论核验才会显示答案。既有默认策略保留。 [V11.1 架构](docs/59-v11-integrated-advanced-rag-design.md) · [源码与简历对应](docs/61-v11-resume-source-code-mapping.md)

## 实验摘要

- 48 道开发正例中，Dense Top-5 命中 42 道，两路 Cross-Encoder 各命中 44 道。精排带来额外延迟，且各自让两道原 Dense 命中题掉出 Top-5。
- 13 个合成诊断输入的信号集合命中为规则 13/13、仅 RAG 3/13、融合 13/13。最终目标状态命中为单轮 10/13、状态化和 LangGraph 各 13/13。
- 8 对受控 Memory 实验符合历史检索和提示预期，未观察到最终候选或核查轮次改善，额外中位耗时约 54.9 ms。
- 两个测试账号验证 9 项跨账号访问拒绝。正式独立评测仍等待真实双审与冻结。

[指标、负结果与原始证据索引](docs/42-final-technical-results.md) · [发布说明](docs/43-v1-release-notes.md)

V1.1 按技术实现和真实工程验证验收，先前题量与检索数值保留为历史参考。双人审核和独立集冻结仍是正式质量门禁。

## 已知限制

外部共享还需 TLS、限速、备份权限与账号治理。AMD64 精排默认回退，实际跨机部署和远端 Actions 待验证。开发集、合成样例和通过的工程回归各有独立口径。技术文档、评测试点材料和模型权重单独管理。

## 目录

```text
apps/web       Next.js 页面与工作台
services/api   FastAPI、检索诊断、LangGraph、迁移、测试及评测
infra          Compose、Dockerfile、启动与停止
datasets       开发和受控输入（独立试点在受控环境）
examples       自编演示文件
docs           设计、验收、部署与学习索引
```
