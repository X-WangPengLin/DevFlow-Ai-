# 开发日志

## 2026-12-14 · V11-06 Advanced RAG 与逐结论核验

- 复用子块混合检索、真实精排、父块回溯、证据组装和授权摘要。主问答新增可选可信生成，诊断工具仅取据。保留实际对照、历史失败和浏览器证据。 [验收](60-v11-integrated-advanced-rag-validation-report.md)

## 2026-12-14 · V11-05 历史摘要

- 接通连续排查的可选脱敏原文、Qwen3 引用式摘要、跨重启复用与统一预算。保留指代失败和摘要引入额外 Token 的对照。见 [验收](58-v11-conversation-summary-validation-report.md)。

## 2026-12-09 · V11-04 Evidence Packing

- 新增可选证据组装问答，记录区间合并、预算丢弃、实际 Token 和引用原文。固定 Child 排名对照三种证据模式，保留未提升及拒答结果。见 [V11-04 验收](56-v11-evidence-packing-validation-report.md)。

## 2026-12-09 · V11-03 父子分块

- 增加结构感知分块、隔离索引配置、事务发布与范围校验、子块召回和去重父块回溯。真实 tokenizer 记录精排输入保留窗口，外部原文引用仍为规范文本半开区间。
- 用隔离恢复库及空库验证迁移，保留现有平面索引，Firefox 实际通过两套父子配置。评测和验证记录见 [V11-03 验收](54-v11-parent-child-validation-report.md)。

## 2026-12-09 · V11-02 Query Rewrite

- 在现有检索实验室追加可选结构化改写、范围保护、有界 Union、模型降级与 Trace 导出。隔离库从现有备份恢复，现行语料与左右分支采用一致的模型范围。
- 保存 48 道 M1 开发正例及 32 道受控样例的真实消融。两条检索链的原开发题 Top-5 均没有变化。保留失败、受控退化、延迟、Token 和真实模型记录。详见 [V11-02 验收](52-v11-query-rewrite-validation-report.md)。

## 2026-11-04 — M0 工程初始化

- 开始前：当前绝对路径 `/Users/wangpenglin/Desktop/DevFlow-Ai`，非 iCloud Drive 路径；根目录仅有原始设计 Markdown 和 PNG/SVG 架构图，无 `.git`。远端 `main` 为单次提交、仅含初始 README。
- 通过 `git init`、`fetch`、跟踪远端 `main` 接入既有历史；未覆盖原始文件、未推送。
- 原始三份资料保留在根目录，并复制到 `docs/`。原始设计提到的 `.mmd` 文件不存在。
- 环境：Node 20.13.1、pnpm 11.25.0、系统 Python 3.9.6、uv 0.12.1、uv 管理的 Python 3.12.13、Docker 29.5.3、Compose 5.1.4。Docker 服务起初未运行，随后启动 Docker Desktop。
- 实现：Next.js 首页、规划中入口、API 健康显示；FastAPI 路由、配置、CORS、异常处理；SQLAlchemy、pgvector 容器、Alembic 扩展迁移。

## 验收记录

- `uv sync --python 3.12` 成功，使用 Python 3.12.13；`uv run pytest -q`：3 passed，其中 `test_database_health_with_real_postgres` 查询真实容器。
- `./dev.sh` 启动成功；真实 HTTP 请求 `GET /health` 和 `GET /health/db` 均返回 200、`{"status":"ok"}`。
- `docker compose -f infra/docker-compose.yml up -d --wait` 成功，PostgreSQL 17.11 容器健康；使用本机 5433，避免占用现有 5432。
- `uv run alembic upgrade head` 成功；`uv run alembic current` 为 `0001_enable_vector (head)`；容器内查询到 `vector|0.8.7` 及版本表 `0001_enable_vector`。
- Alembic 离线 SQL 也已生成，但不作为在线迁移的替代证据。
- `pnpm-lock.yaml` 已生成。npm 与镜像站下载多次超时；通过下载并校验官方 Next.js 15.5.28 tarball、临时本地缓存安装完成前端依赖。最终 `package.json` 与锁文件均已恢复为可移植的 registry 依赖声明；全新目录下的冻结锁文件安装尚未复核。
- `pnpm check:web` 成功；`pnpm build:web` 成功，首页静态生成。修正 CSS `align-items` 兼容性警告后重跑构建，无该警告。
- `pnpm dev:web` 启动成功；真实 HTTP 请求首页返回 200。浏览器中确认导航、三个“规划中”入口、移动布局与“后端在线”状态。后端状态来自实际 `/health` 请求。
- Git 状态检查已执行；未跟踪内容包含开发前已有的三份原始资料及本次新增工程文件，另有 README 修改。原始资料仍在根目录。
- `git diff --check` 通过；`main` 跟踪 `origin/main`，远端最新历史仍是 `7deaa66 Initial commit`，未提交或推送。

## 2026-11-13 — M1 基础知识检索链路（进行中）

- 开发前检查：`main` 仍跟踪 `origin/main`，M0 文件尚未提交；保留全部现有修改。Docker 起初未运行，启动后 PostgreSQL 容器健康。
- 本机 Ollama 已有 `qwen3-embedding:4b` 和 `qwen3:8b`；真实 `/api/embed` 返回 2560 维向量。没有使用 API Key。
- 新增 `0002_knowledge` 在线迁移：知识库、文档和向量片段表。接口包括知识库创建/列表、Markdown/PDF 上传、文档状态与原文件、失败重试、Dense 检索和带引用回答。
- 下载 NGINX 官方 `Configuring Logging` Markdown 到 Git 忽略的 `data/samples`，来源为 `https://github.com/nginx/documentation/blob/main/content/nginx/admin-guide/monitoring/logging.md`；未将第三方全文加入仓库。
- 真实接口验证：创建知识库 ID 1；该文档上传后状态 `ready`、21 个片段。提问“NGINX 错误日志如何查看，默认路径是什么？”得到 `logs/error.log`、`/var/log/nginx/error.log` 和 `nginx -V`，引用命中原文 `Default path` 章节，相似度 0.7948。无关的量子计算机问题返回证据不足、空引用。
- 上传无效 PDF 后记录 `failed` 与解析错误；重试接口保持失败并返回错误，未伪装为成功。
- M1 尚未完成：PDF 正常文件的端到端验证、多文档来源/版本固定、约 50 道人工审核问题及检索质量基线。生成答案的事实忠实度仍需人工评审。
- 恢复开发后重新验收：`uv run pytest -q` 为 3 passed；`uv run alembic current` 为 `0002_knowledge (head)`；真实数据库现有 1 个知识库、2 条文档记录（其中一条无效 PDF 为失败样例）、21 个片段。`/health/db` 返回 200。
- 数据库端口改为仅绑定 `127.0.0.1:5433`，Compose 重建容器后数据仍在且健康。
- npm 下载再次不稳定：从官方版本对应 tarball 校验 SHA-512 后临时本地安装 Next.js 15.5.28；`pnpm check:web` 与 `pnpm build:web` 均通过，构建包含 `/knowledge`。页面 HTTP 请求返回 200。随后恢复 `package.json` 和 `pnpm-lock.yaml` 的常规 registry 声明；全新目录冻结锁文件安装仍未验证。
- 浏览器自动化打开工作台时超时，未完成点击上传/问答的浏览器交互验收；真实后端 HTTP 链路与前端构建分别验证，不将其表述为浏览器端到端联调。
- `git diff --check` 通过；原有未提交文件和 Git 历史保留，未执行 push。

## 2026-11-13 — M1 PDF 与浏览器验收

- 下载 Docker 官方 CLI Cheat Sheet PDF（`https://docs.docker.com/get-started/docker_cheatsheet.pdf`）到 Git 忽略的 `data/samples`，未将第三方全文加入仓库。PDF 为 1 页，pypdf 实际抽取 2938 个字符。
- 通过真实上传接口入库，状态 `ready`，切分为 3 段；数据库原有 NGINX Markdown 21 段仍在。失败 PDF 样例保留为 `failed` 状态，用于核对失败展示。
- 浏览器知识库页面显示 3 个文档状态。页面提问“如何列出本地 Docker 镜像？”返回 `docker images [1]`，引用指向 Docker PDF 第 1 页，检索相似度 0.6334；原文件接口已改为 `inline`，响应头核对为 `application/pdf`。
- 新增 8 道候选题（6 道有指定片段、2 道无答案）及最小评测脚本。真实 Top-5 检查为 6/6 找到指定片段；语料仅 2 份，且人工审核数为 0，不能将 100% 当作正式检索质量指标。无答案问题的生成拒答还需更大语料验证。
- 两份有效文档同时在库时，Kubernetes Pod 驱逐策略问题实际返回证据不足且无引用；这只覆盖该单题。
- 修改后复核：前端 TypeScript 检查与 Next.js 生产构建通过；后端 pytest 3 passed，Alembic 为 `0002_knowledge (head)`；`git diff --check` 通过。
- 下一步：扩大合法来源且版本明确的语料，人工核对约 50 道问题和稳定原文跨度，冻结测试集后再运行正式基线。

## 2026-11-13 — M1 固定来源语料扩充

- 读取 NGINX `nginx/documentation` 的 `6a3949a5536baed5c12e3c25083e66a4e566781e` 与 Docker `docker/docs` 的 `a0442378fca4987b1235614ec917b4138b5d5e5d` 提交，选取 18 份官方 Markdown。来源与提交号在 `datasets/m1-sources.json`，下载文件哈希在 `datasets/m1-corpus-manifest.json`；第三方全文仅在 Git 忽略的 `data/samples/pinned`。
- 18/18 份新增文档真实上传成功、状态 `ready`，新增 388 个片段。数据库共 20 份有效文档、412 个片段；另有 1 份此前的无效 PDF 保留 `failed` 状态。
- 后端按知识库、文件名和 SHA-256 对已就绪文档去重；重复上传原有 NGINX 文档及重复运行 18 份导入均未增加文档数。清单与本地文件哈希逐一核对 18/18 通过。
- 扩充候选题至 26 道（24 道有指定原文片段、2 道无答案）。首次检查 23/24，发现一题把 Markdown 标题当作正文片段；修正候选标注后重跑为 24/24 Top-5 命中。该集按当前语料编制，人工审核数为 0，结果不能用于宣称泛化性能。
- 在扩容语料上，关于 NGINX `Connection refused` 的真实回答引用了错误日志与调试文档；回答忠实度仍需人工核对。
- 可复现命令：后端目录运行 `uv run python import_sources.py 1`、`uv run python evaluate_m1.py 1`。

## 2026-11-13 — M1 原文位置与审核队列

- 开发前复核 `main...origin/main`、原始设计、架构图和现有上下文；保留原有未提交工作，未推送。
- 新增 `0003_source_spans` 在线迁移及回填脚本；412/412 个现有片段均获得原文字符范围。逐片读取 Git 忽略的原文件并反查内容，412/412 精确一致。新文档入库也会写入位置；检索响应增加 SHA-256、页码与偏移。
- 生成 `datasets/m1-review-queue.csv`：26 条全部 `pending`，24 正例、2 负例。正例记录来源 URL、SHA-256、页码与证据原文范围；生成脚本拒绝覆盖已有审核表。
- `evaluate_m1.py --reviewed` 要求至少 50 条审核通过且有审核人/时间，并核对来源哈希和原文范围。实际执行被正确拒绝：`Formal baseline requires 50 approved questions; found 0`。因此没有正式质量指标。
- 真实 API 候选 Top-5 再次检查为 24/24 命中，但题目按当前语料选取且无人审核，仅作开发诊断。真实 PostgreSQL `/health/db` 返回 200；`uv run alembic current` 为 `0003_source_spans (head)`；`uv run pytest -q` 为 3 passed，另有 Starlette/httpx 弃用警告。
- 尚需扩充跨产品语料、约 50 条人工审核题和生成回答忠实度审核。原文偏移仅是文本位置，不是 PDF 页面坐标；它不能代替人工确认引用所支持的结论。

## 2026-11-13 — M1 Kubernetes 1.36 语料扩充

- 开发前检查 `main...origin/main`、未提交改动、原始设计、项目上下文与架构图；保留原文件及 Git 历史，没有推送。
- 从 Kubernetes 官方 `kubernetes/website` 的 `release-1.36` 固定提交 `1de955ebabe7e17da1ebb4f582635491227f4157` 取得 8 篇 Markdown，记录路径、来源 URL、许可、取得日期、字节数和 SHA-256。正文留在 Git 忽略的 `data/samples/pinned`。导入脚本新增 `product_version` 上传字段，并在任何导入失败时返回非零状态。
- 8/8 篇通过真实 FastAPI 上传接口入库并标记 `ready`，产品版本为 `1.36`。数据库现有 28 份有效文档、839 个片段；逐片从原文偏移反查，839/839 内容精确一致；8 份新文档的存储文件哈希与清单一致。
- 候选题扩至 50 道（48 正例、2 负例），审核表 50 条仍全为 `pending`。原来的 Kubernetes 驱逐负例因新增文档失效，替换为当前语料未覆盖的 PostgreSQL 18 问题；两道负例真实回答均拒答且无引用。
- 真实 Top-5 候选检查为 42/48 正例命中。未命中 6 道涉及 Deployment 发布状态/扩缩容、Service EndpointSlice、Ready 状态等；题目由当前语料编制且未经人工审核，不能作为正式检索质量指标，也不应把未命中改写成命中。
- 真实 Kubernetes 问答“容器上次崩溃前的日志如何查看？”返回 `kubectl logs ${POD_NAME} -c ${CONTAINER_NAME} --previous` 并引用 `kubernetes-debug-running-pod.md`。这是 API 联调，未声称浏览器端到端验收或逐条答案忠实度审核。
- 复核 `uv run pytest -q` 为 3 passed，真实数据库 `/health/db` 可用，迁移为 `0003_source_spans (head)`。Spring Boot 官方参考文档以 AsciiDoc 为主，目前没有引入未经核对的转换内容。

## 2026-11-13 — M1 语料导入与审核队列复现

- 开发前复核 Git 状态、原始设计、上下文与架构文档；保留原有未提交文件及历史，未推送。
- 将单独上传的 NGINX logging Markdown 和 Docker CLI Cheat Sheet PDF 加入来源与哈希清单。前者从 NGINX 官方仓库已有固定提交重新下载，后者从 Docker 官方 PDF 地址重新下载；两者分别与本地原件的 SHA-256 完全一致。导入脚本现在支持清单中的官方直链与 PDF 文件类型。
- 首次重跑时本地 API 进程已退出，28 项均报告连接失败且脚本以非零状态结束；重新启动 API 后重跑，28/28 项返回 `ready`。新增启动前 API/数据库健康检查，避免服务未运行时逐项失败。重复导入后知识库仍为 28 份有效文档、839 个片段，没有重复记录。
- 审核队列生成脚本统一读取 28 份文件的清单并校验哈希；在临时目录重新生成 50 条队列，与现有队列逐字段完全一致。现有队列仍全为 `pending`，不构成正式评测基线。
- 对 6 道候选 Top-5 漏召回题扩展只读检索到 Top-50，指定证据均存在于索引中：M1-033 排名 14、M1-034 排名 16、M1-036 排名 8、M1-037 排名 8、M1-038 排名 11、M1-049 排名 19。Top-5 多次出现同一文档的其他片段；这是当前 Dense 排名与片段粒度下的观察，尚未做人工相关性复核或 M2 策略实验。

## 2026-11-17 — M1 引用原文定位

- 开发前检查 Git 状态、上下文、架构与原始总体设计；保留未提交改动，不推送。
- 新增 `GET /api/documents/{id}/text`，返回规范化 Markdown 原文或 PDF 指定页提取文本；读取时校验原件 SHA-256，页码不合法时返回 400。前端引用卡片增加“查看原文位置”，核对响应哈希及字符范围与当前引用一致后显示高亮上下文。
- 真实 API 对 NGINX logging Markdown 和 Docker CLI PDF 第 1 页分别验证：返回文本按 `source_start:source_end` 截取后与检索片段完全一致。后端 `uv run pytest -q` 为 3 passed，数据库健康；前端 TypeScript 检查与 Next.js 15.5.28 生产构建通过，`next start` 已启动。
- npm 下载不稳定导致普通 pnpm 检查尝试重新下载 Next.js；使用此前保存的官方 tarball，并核对其 SHA-512 与现有锁文件一致，临时本地安装后完成检查和构建，随后恢复原 `package.json` 与 `pnpm-lock.yaml`。浏览器自动化两次超时，新增按钮的点击流程未验证；不将接口与构建检查描述成浏览器联调。

## 2026-11-17 — M1 前端验收页

- 开发前检查 Git 状态、项目上下文、架构及原始总体设计，保留现有未提交文件。
- 新增 `/knowledge/test` 页面并从首页及知识库工作台提供入口。页面实时读取 API/数据库健康、知识库与文档状态，分别运行真实 Dense Top-5 检索和引用回答，复用原文定位卡片，并显示浏览器端耗时；示例问题不会伪装成测试结果。
- 前端 TypeScript 检查及 Next.js 生产构建通过，构建包含 `/knowledge/test`。后端 pytest 3 passed。真实 HTTP 请求：页面 200，`/health` 和 `/health/db` 均 200，当前知识库文档列表 29 条（28 ready、1 failed），Docker 问题检索返回 5 条，回答返回 1 条引用。浏览器交互尚未完成自动化验收。

## 2026-11-18 — M1 模型状态与引用校验

- 开发前复核 Git 状态、项目上下文、架构、原始设计，保留未提交改动。
- 新增 `/health/models` 读取本机 Ollama `/api/tags`；真实接口返回 `qwen3-embedding:4b`、`qwen3:8b` 均已安装。验收页增加模型状态与一键冒烟检查，逐项请求真实 Top-5、原文位置、引用回答和无证据拒答；缺少样本文件时显示跳过。
- 冒烟检查的前置真实请求暴露 Docker 问题错误引用 Kubernetes 文档的情况。后端回答现从 Dense Top-20 中筛选问题明确提及的单一产品，再取 Top-5 作为上下文；命令行回答若含 `docker`、`kubectl`、`nginx` 命令，要求命令文本出现在被引片段，否则拒答。该规则不能替代完整人工忠实度审核。
- 真实 API 复测：Docker 问题引用 `docker_cheatsheet.pdf`，NGINX 问题引用 `nginx-logging.md`，量子计算机问题拒答且无引用。另加 2 个使用模拟检索/模型输出的单元测试保护错引拒答和产品限定；这两个测试不是前后端真实联调证据。浏览器控制工具仍超时，页面点击未完成自动化验证。
- 最终复核：后端 `uv run pytest -q` 为 5 passed（含上述 2 个模拟单元测试），前端 TypeScript 与生产构建通过。按验收页一键检查的相同顺序实际请求 API，Docker PDF、NGINX Markdown、负例拒答 3 项均通过；这是 HTTP 链路验收，浏览器点击状态仍未验证。

## 2026-11-18 — 浏览器验收与人工审核入口

- 开发前检查 Git 工作区干净、原始设计与上下文/架构文档；本机 API、PostgreSQL 容器和旧前端服务正在运行。
- 浏览器真实点击 `/knowledge/test`：显示 API、数据库、两种模型均可用，28 份 ready 文档、839 个片段；一键检查 Docker PDF、NGINX Markdown、无证据拒答均通过。Docker 问题手动 Dense Top-5 返回 5 条，原文位置可展开；回答为 `docker images`，引用 Docker PDF。原始 Dense 首位出现 Kubernetes 片段，回答端产品限定已避免错引，但检索排序仍需后续分析。
- 新增 `/knowledge/review` 页面和 `GET/PATCH /api/evaluation/questions`。题目来自现有 CSV，正例显示哈希校验后的原文上下文；通过/退回需填写审核人并确认人工核对，通过正例时后端再次核对原件 SHA-256 与证据范围。CSV 原子写入，人工结论不会自动生成。
- 后端 `uv run pytest -q`：6 passed、1 条现有 Starlette/httpx 弃用警告。前端直接运行已安装的 TypeScript 和 Next.js：类型检查通过、生产构建通过，包含 `/knowledge/review`。`pnpm check:web` 触发缺失 Next.js 依赖重装，npm registry 下载超时；使用现有已校验的本地 Next.js 包完成检查与构建，未改锁文件。
- 浏览器打开新版审核页，显示 50 条候选题、NGINX 原文与位置，点击保存 `pending` 成功；真实 API 返回 50 条 `pending`，48 条有匹配原件，Git 中审核 CSV 无差异。人工审核数仍为 0，正式质量基线未运行。

## 2026-11-18 — M1 漏召回分析与产品约束

- 开发前复核 Git 状态、上下文、架构和原始设计，保留上一轮未提交的审核页改动；本机数据库、API、Ollama 均可用。
- 对 6 道候选漏召回题真实查询 Dense Top-50，指定证据排名依次为 M1-033 14、034 16、036 8、037 8、038 11、049 19。所有证据片段都在索引中。M1-036 标注只包含条件句，未覆盖后续排查依据，记录为人工修正项。
- Docker 镜像题未过滤时 Top-1 是 Kubernetes 快速参考，Docker PDF 指定证据第 3。现在对问题唯一明确提及的产品，在数据库排序前约束文档产品；复测 Top-1 为 Docker PDF，指定证据第 2。多产品或未提及产品的查询不加此约束。完整 50 道候选题开发检查仍为 42/48 正例 Top-5 命中、0 人工审核；不把它当正式质量指标。
- 审核页新增实时证据排名诊断，后端只读接口查询真实 Top-50、返回首次匹配排名与 Top-5 摘要；浏览器点击 M1-033 得到第 14 位与真实 Top-5 列表。真实 API 对 M1-004 返回第 2 位。后端 pytest 6 passed，前端类型检查与生产构建通过。
- 对 6 道漏召回题逐道调用真实本地模型，发现 M1-034 在仅使用 Top-5 上下文时错误回答“只扩缩容会触发 rollout”，与原文直接冲突。扩大回答上下文到 Dense Top-20 并提示优先直接证据/区分否定后，复测 M1-034 正确回答“不会”且引用第 16 位片段；M1-033/037/038 引用到指定证据。M1-036 返回较长的多引用回答，仍需人工核对；M1-049 拒答。Docker 镜像和 NGINX 日志正例仍给出正确引用，两道无答案候选题仍拒答。上述为单次真实输出，模型稳定性及完整忠实度未验收。
- 因 M1-034 曾产生相反结论，又对同题重复真实调用 2 次，均回答“不会”并引用第 16 位片段。共 3 次改动后复测均正确；这仍不能替代正式题集和跨题忠实度评审。
- 修正 M1-036 候选题的证据文本和 CSV 原文范围：从仅有“端点为空”的条件，改为核对 Service `spec.selector` 与 Pod `metadata.labels` 的原文建议；原件哈希不变，真实 Dense 排名仍为第 8 位。审核状态保持 `pending`，未代替人工批准。
- 排查 M1-049 时发现“kubectl describe 中 Ready”可指 Pod Ready 条件或容器详情中的 Ready 字段。原问法的真实生成出现拒答及引用 Pod 条件的不同输出。将候选问题明确为“kubectl describe pod 的容器详情中 Ready 字段表示什么？”，原证据仍有效，真实 Dense 排名由第 19 位变为第 7 位；单次回答引用第 7 位原文并解释就绪性探针。CSV 状态仍为 `pending`。重跑完整 50 道候选题开发检查仍为 42/48 正例 Top-5 命中，0 人工审核。

## 2026-11-18 — M1 正式验收准备与只读审查

- 开发前检查 `main...origin/main` 工作区干净；完整阅读 README、项目上下文、架构、开发日志、来源清单和 50 题 CSV。`docs/03-rag-design.md` 不存在。只新增报告并更新上下文/日志，没有修改核心检索算法、模型或候选题状态。
- 对现有库和本地原件执行只读核验：固定清单 28/28 文件字节数与 SHA-256 一致，28/28 ready 文档原件哈希一致；839/839 Chunk 的原文字符范围、页号和 2560 维向量均通过。48/48 正例题的来源 URL、哈希、页号、证据范围通过机械核验。失败样本 `invalid.pdf` 状态为 `failed`、0 Chunk。
- 真实 Dense Top-50 查询 50 题无异常；指定正例证据 42/48 进入 Top-5，其余 M1-033/034/036/037/038/049 分别排 14/16/8/8/11/7。两道负例的相似度可高于 0.35 阈值，本轮真实生成均拒答；这只覆盖两次单题请求。
- 当前库有一处来源元数据不一致：`nginx-logging.md` 的 DB `source_url` 指向未固定的 `main`，清单 URL 指向固定提交，文件哈希匹配。`kubernetes-quick-reference.md` 有两个不同位置的代码围栏 Chunk 内容相同，属于低信息重复，不是同一原文范围重复入库。代码审查还记录了文件/数据库事务一致性、无唯一去重约束和引用语义验证不足等风险。
- 本轮重新运行：后端 `uv run pytest -q` 为 6 passed（1 条 Starlette/httpx 弃用警告）；TypeScript `tsc --noEmit` 和 Next.js 生产构建通过；Alembic 为 `0003_source_spans (head)`；PostgreSQL 容器 healthy、pgvector `0.8.7`。API 启动后，Docker PDF 第 1 页和 NGINX Markdown 原文接口与候选范围一致。真实回答抽样：NGINX、Docker、Deployment 扩缩容正例有相应引用，两道负例拒答。
- `uv run python evaluate_m1.py 1 --reviewed` 按预期以非零状态拒绝：`Formal baseline requires 50 approved questions; found 0`。未生成正式质量结果。逐题初审、缺陷、测试口径和冻结建议见 `docs/06-m1-acceptance-report.md`。

## 2026-11-18 — M1 题目证据修订

- 根据独立复核，仅修订 14 道退回题。M1-015/019/021 澄清问法，其余 11 题优先修复证据范围；M1-033/034/036/037/038 等困难题保持原样。
- 修订前完整 CSV 与候选 JSONL 保存在 `datasets/history/`；修改前后问题、原文、半开字符范围及哈希见 `docs/08-m1-question-revision.md`。未改变原件、模型或检索算法。
- 对 28 份本地原件及 50 道题重新核对哈希、来源、页码、字符范围和 CSV/JSONL 一致性。审核状态 50/50 仍为 `pending`；静态证据复核不等于人工批准。未重新运行 Dense 检索或正式评测，原先 42/48 数值只适用于旧标注。M1 仍为 NO-GO。

## 2026-11-18 — M1 修订版独立复审与 Dense 诊断

- 再次按本地 28 份原件核对全部 50 题：28/28 文件大小和 SHA-256、48/48 正例来源 URL/页号/偏移/证据、50/50 CSV 与候选 JSONL 一致。全部审核状态仍为 `pending`。
- 修订题中 13/14 已消除原退回原因，M1-015 仍把原文的“例如可安装”写成“要求安装”。原先 36 道建议有效题中另发现 M1-043 未限定只按第一个容器重启次数排序。本轮建议 48 `approved`、2 `rejected`，仅作建议，不写入 CSV。
- 用当前 Ollama 与 PostgreSQL pgvector 真实执行 50 次 Dense Top-50 查询，无异常。48 道正例指定证据 Top-1/5/10/20/50 命中 30/42/45/48/48；单个返回片段均完整覆盖标注范围。M1-033/034/036/037/038/049 名次仍为 14/16/8/8/11/7。该结果只用于开发诊断。
- `docs/09-m1-revised-review.md` 给出逐题理由、剩余两题修订建议和独立锁定测试集构建方案。未运行正式评测、未冻结题集、未修改检索或模型；M1 仍为 NO-GO。

## 2026-11-18 — M1 最后两题修订与最终静态复核

- 修改前保存 CSV/JSONL 完整快照到 `datasets/history/`。核对 NGINX 文档的 `such as apache2-utils (Debian, Ubuntu)` 和 kubectl 的 `.status.containerStatuses[0].restartCount` 后，仅改 M1-015、M1-043 的问题字段；其他 48 题和证据字段未改。
- 再次核对 28/28 原件大小与 SHA-256，48/48 正例来源/页号/字符范围/证据及 50/50 CSV/JSONL 对应；两道负例在当前语料中仍缺直接支持。全部 50 条正式审核状态保持 `pending`，没有伪造审核人或时间。
- `docs/10-m1-final-question-review.md` 给出 50 题逐题静态审核建议和前后对照；当前建议 50 题可进入人工审核，正式通过数仍为 0。本地没有新独立固定来源，未创建、冻结独立测试集，也未运行正式基线；M1 保持 NO-GO。

## 2026-11-18 — M1 人工审核归档与独立来源候选

- 开始前检查 Git 状态并阅读最终题集报告与项目上下文；保留全部未提交修改。CSV 指纹为 `bbc550742908667ae8ff5f55847dbf367dccffc4c931b6cc5cdf515f4e6611cc`，50 题均 `pending`。
- 新建 `datasets/m1-human-review-archive-index.csv`，包含 50 道题的来源/证据指纹、双人审核与冲突裁决空白栏；没有填审核人、时间或批准状态。正例原件及位置再次校验通过。
- 从官方仓库固定提交获取 3 份未在现有 28 份开发语料中的 NGINX、Docker、Kubernetes 文档及 LICENSE，保存在 Git 忽略的 `data/m1-independent-source-candidates/`；在 `datasets/m1-independent-source-candidates.json` 记录原件大小、SHA-256、固定 URL 和许可。它们只是候选来源，尚未入库或用于出题；Kubernetes 文档含需继续固定的示例引用。
- `docs/11-m1-independent-testset-preparation.md` 记录审核转录规则、独立出题、双人复核、冻结与防泄漏流程。没有运行任何新来源的 Dense/生成查询或正式评测，M1 仍为 NO-GO。

## 2026-11-18 — M1 独立来源依赖与第一批候选题

- 开始前复核 Git 状态和项目设计/上下文/独立测试集准备报告，保留原有未提交文件；旧 50 题审核 CSV SHA-256 始终为 `bbc550742908667ae8ff5f55847dbf367dccffc4c931b6cc5cdf515f4e6611cc`。
- 逐份检查 NGINX、Docker、Kubernetes 的固定官方主文。NGINX 的 3 个 `ref` 和 Docker 参考页是导航，不作为本批证据。Kubernetes 的 8 份 `code_sample` YAML、4 份属性示例与 1 份 include 从主文同一 Git 提交下载到 Git 忽略目录；全部记录原始路径、固定 URL、SHA-256、大小、许可和依赖关系于 `datasets/m1-independent-source-dependencies.json`。未固定的导航目标不用于出题。
- 新建 `datasets/m1-independent-pilot-candidates.jsonl`，含 20 道候选题（18 正例、2 负例，NGINX 6、Docker 7、Kubernetes 7）。正例有完整答案、固定版本、25 个必要证据片段及半开字符范围；负例限定在 3 份主文和 13 份固定直接依赖中缺少支持。语义比对旧 50 题未发现同一目标的直接改写，但本批的 009/010、017/018 主题接近，留待人工复核。
- 本地核验 16/16 固定原件大小与 SHA-256、18/18 正例的 25/25 原文偏移、20/20 候选审核状态。出题者已经知道开发集主题，不能称作严格盲测。完整逐题依据、依赖表和局限见 `docs/12-m1-independent-testset-pilot.md`。
- 本轮没有修改旧题/状态、导入独立语料、运行 Dense 或模型查询、执行正式评测、填写人工审核签名、冻结数据、启动 M2 或推送。M1 正式质量验收仍为 NO-GO。

## 2026-11-19 — M1 试点候选题冻结前复核

- 开始前检查 Git 状态，读取项目上下文、开发日志、docs/11/12、候选 JSONL、来源/依赖清单和原始设计；保留既有未提交工作。
- 重新阅读 3 份主文、13 份直接依赖和许可证，复算 16/16 原件、3/3 LICENSE 的大小及 SHA-256，25/25 处正例证据偏移准确；Kubernetes 正文中的 8 份 YAML 样例、4 份属性文件、1 份 include 均有同提交固定原件。两道负例仅在该 16 文件有限语料中缺乏直接依据。
- 独立语义复核建议：17 题可交真实双人审核、008 退回（“停止超过 24 小时”强于原文）、014/015 待补固定示例的证据连接范围。009/010 考不同 Docker 命令但答案相关；017/018 考 `optional` 与非 `optional` 的不同结果；未发现与旧 50 题直接同答案目标的改写，仍不能排除出题者了解开发题带来的偏差。
- 新增 `datasets/m1-independent-pilot-archive-inventory.json`，列出 3 主文、13 依赖、3 LICENSE 的提交/原路径/字节数/哈希，以及三个元数据文件哈希；`archive_created=false`、`freeze_approved=false`。报告见 `docs/13-m1-independent-pilot-review.md`。未打包原件、未形成双人审核记录或冻结版本。
- 旧开发 50 题和新 20 题仍均为 `pending`；未导入新语料、查询 Dense/模型、执行正式评测、启动 M2 或推送。M1 保持 NO-GO。

## 2026-11-19 — 独立试点三题修订与人工审核表

- 开始前检查 Git 与 `docs/13`；保存修订前试点 JSONL 和归档预清单快照到 `datasets/history/`，旧 JSONL SHA-256 为 `dc9b7276f491a2b1e28b698b455c5f002c954ddbd54360fd4fe9731ec01fdc43`。
- 只修改试点 008 的问题字段，避免把 `until=24h` 误说成“停止状态已持续 24 小时”；为 014 增补原件中的 `--from-env-file` 创建命令证据；将 015 的 DEP-001 证据扩为包含 `metadata.name` 和键值的完整 YAML。逐行对照确认其他 17 题完全未变；这三题新证据的原件 SHA-256 与字符范围均核对通过。当前试点 JSONL SHA-256 为 `1534518382ae80751bc27b096efa25eb2263c2576b966a649f07a0dbfabfa664`，归档预清单的题集元数据哈希已同步。
- 现有 `/knowledge/review` 页面只读取旧 `m1-review-queue.csv`，不能审核本试点题。生成 `docs/14-m1-pilot-human-review-sheet.md`，逐题展示问题、标准答案、完整原文证据与空白批准/退回/待定选项，供两位真人分别填写。`docs/13` 改为指向修订前快照，保留历史判断。旧 50 题 CSV SHA-256 仍为 `bbc550742908667ae8ff5f55847dbf367dccffc4c931b6cc5cdf515f4e6611cc`。
- 所有正式审核状态保持 `pending`；未代签、未导入新语料、未运行 Dense/模型或基线、未冻结、未启动 M2、未推送。

## 2026-11-19 — M1 独立试点审核、离线归档与门禁工程

- 修复 `docs/14-m1-pilot-human-review-sheet.md` 中 001 的误勾选；20 题 JSONL、旧 50 题状态均未自动批准。新增 `/knowledge/pilot-review` 页面和 `/api/pilot/questions` 审核接口，展示问题、标准答案、全部标注证据和固定来源；本人输入姓名、阶段、决定和理由。事件写入 Git 忽略的追加式哈希链，第二审核人须与负责人不同，第二审核前历史接口不公开负责人结论；分歧另由第三人裁决。当前无账号认证，身份仍须在正式冻结时人工核验。
- 以现有 19 文件预清单制作 `data/archives/m1-independent-pilot-sources.tar.gz`，包含 16 份固定原件、3 份 LICENSE、数据元文件和标准库离线校验脚本。解包逐文件 SHA-256 校验成功；包 SHA-256 为 `548c86072ea33eb8ef20f429dc516ba7640c017814bdbce229d080b5dc61ca68`，外部记录见 `datasets/m1-independent-offline-archive.json`。未冻结。
- 在真实 PostgreSQL 中创建空知识库 `M1 Independent Pilot — isolated`，本机 ID 2、0 文档。新增独立 `pilot_evaluation.py`：20 题与多证据跨度读取、全证据覆盖排名、负例拒答、逐题记录及模型/检索/代码/题集/归档指纹。未来的导入命令只接受空独立库并在双人审核前拒绝；正式评测还要求人工签署的冻结清单。实际门禁检查以退出码 2 拒绝：`Two distinct human reviews are required: M1-HOLDOUT-PILOT-001`，没有触发检索或模型。
- 后端 `uv run pytest -q` 为 11 passed（1 条现有 Starlette/httpx 弃用警告）；前端 TypeScript 与 Next.js 15.5.28 生产构建通过并包含新页面。离线解包校验为 24 个文件，其中 19 个是固定原件/许可证。未导入独立语料、运行正式检索/模型问答、生成质量指标、启动 M2 或推送 GitHub。M1 仍为 NO-GO。
# 2026-11-20 · 旧 50 题审核工具

- 新增 `services/api/m1_candidate_audit.py` 与 `docs/15-m1-candidate-audit.md`，实际核验 28 份固定原件、50 题 CSV/JSONL 对照、48 题原文位置及两道负例空证据字段；机械失败 0。逐题证据和上下文已输出；36 题带人工重点核对提示，14 题为普通人工核对。提示是规则，不是语义批准。
- 六道历史 Dense Top-5 漏召回题保留在报告优先位置，原排名来自 `docs/09-m1-revised-review.md`；未执行新检索。
- 人工审核 CLI 追加式记录 `approve` / `reject` / `needs_revision`、姓名、审核来源、理由、时间及版本；没有代填任何决定。正式 `evaluate_m1.py --reviewed` 改用当前版本日志门禁，50 题未审全时拒绝执行。未运行正式基线、未修改原题/模型/检索算法、未推送。
- `uv run pytest -q`：13 passed，另有 1 条既有 Starlette/httpx 弃用警告。真实本地门禁执行返回“没有人工审核记录，正式基线禁止执行”；确认 50 题 CSV 状态仍全为 `pending`，本地人工事件日志尚不存在。正式检索及模型评测未运行。

# 2026-11-24 · 50 题审核页面简化

- 复用旧 50 题自动核验和追加式人工事件记录；新增 50 条独立参考答案说明，页面只显示问题、答案、官方来源、原文与自动检查结论。按风险排序，三按钮立即保存并恢复进度，中文审核摘要由后端生成。
- 全部当前版本题目经真实人工通过后，自动导出开发诊断题集并在后台生成 Dense Top-5 中文基线报告及逐题结果；未审核时门禁拒绝。未改变原始候选 CSV/JSONL、检索算法或模型，未写入人工批准。该基线只代表开发诊断集，独立试点仍须双人审核与冻结。
- 后端 `uv run pytest -q` 为 14 passed（1 条既有 Starlette/httpx 警告）；前端 TypeScript 与 Next.js 生产构建通过。真实本地 HTTP 验证审核页 200、50 题接口 200（0/50 已审）、中文进度报告 200，未审核基线报告返回 409。浏览器自动化连续超时，未完成点击交互验收；本轮未运行正式基线。

## 2026-11-26 · 审核版本与基线报告

- 将参考答案纳入审核版本。旧版决定保留在审核日志，只有当前版本决定计入准入。导出的题目标明已经人工通过。
- 开发基线核对目标库与固定语料，结束前复核题集与知识库，输出报告和逐题结果路径。后端通过 17 项测试，新增的基线结果测试使用隔离数据和模拟检索。真实基线待审核完成。
- 补齐审核和基线恢复流程。审核决定写入日志后，即使生成摘要失败，页面也会确认决定已保存。后台评测使用工作区文件锁，状态及导出文件通过临时文件替换发布。评测中断或输出文件缺失时，已审完的用户可以在页面重试。后端 19 项测试通过，恢复测试使用隔离的记录和模拟评测。

## M2 · 检索实验室首版

- 按总体架构图实现 BM25、RRF 和检索对照页。用现有 PostgreSQL 和 Ollama 实测知识库 1，查询 `Kubernetes kubectl rollout status 怎么用？`。范围内有 427 个片段，三种策略均返回 5 条，首条均来自 `kubernetes-deployment.md`。Dense 前 5 条片段 ID 与原检索接口一致，未知知识库和无效展示数量分别返回 404 和 422。
- 后端 21 项测试和 Next.js 生产构建通过。此次真实查询用于功能联调，正式质量基线仍待审核，Rerank、版本过滤和批量消融报告待开发。

## 2026-11-26 · M2 四路对照与批量报告

- 实验室新增产品及版本筛选、规则 Rerank、JSON 下载。用真实库验证 Kubernetes 1.36 四路各返回五条且版本一致，不存在的版本返回空结果。实验室 HTTP 200，后端 22 项测试与前端生产构建通过。
- 批量对照利用固定清单核对 28 份就绪文档。现有库还有一份入库失败且无可检索片段的 `invalid.pdf`，M2 对照只计就绪文档，M1 的严格清单核验规则照旧。
- 对 48 道开发正例执行真实检索。Top-5 的命中数为 Dense 42、BM25 17、RRF 34、规则 Rerank 32，详细结果在 `data/evaluation-runs/m2-development-20261126T035521891852Z/`。融合和重排在本次开发样本中未达到 Dense 表现，默认问答继续使用 Dense。独立测试集仍待审核。

## 2026-11-26 · Dense 优先融合

- 逐题比对发现等权 RRF 相对 Dense 找回两题、丢失十题，六道失去的证据原本排在首位。实验室新增保留 Dense 前三的融合策略，保留原有对照口径。
- 通过真实 PostgreSQL 和 Ollama 重跑 48 道开发正例。新策略命中 42/48，与 Dense 持平。找回 M1-037，丢失 M1-013。MRR@5 为 0.727，对照 Dense 为 0.728。完整结果见 `data/evaluation-runs/m2-development-20261126T061322950912Z/`。
- 后端 23 项测试通过，Next.js 生产构建通过，本地实验室页面 HTTP 200。结果用于开发诊断。

## M3 · 双通道故障诊断首版

- 新增 `/diagnosis` 和 `POST /api/knowledge-bases/{base_id}/diagnosis`。先标出输入信号，再按预设查询寻找文档。候选原因及人工核查步骤带证据编号。缺少原文时返回证据不足，原始输入不传入检索模型。
- 真实库联调：CrashLoopBackOff 引用 `kubernetes-pod-lifecycle.md`，ImagePullBackOff 与 FailedScheduling 引用 `kubernetes-debug-pods.md`。HTTP 502 在当前开发库缺少证据，空隔离库及无已知信号的描述同样返回证据不足。未知知识库返回 404。
- 后端 24 项测试通过，Next.js 生产构建通过。本地诊断页 HTTP 200，使用页面对应的 API 再次验证 CrashLoopBackOff 带证据返回。

## M3 · 诊断案例与报告历史

- 新增案例与报告版本迁移。页面可保存案例、追加脱敏现象并切换旧报告。每版保留当时的证据和信号，原始输入不入库。
- 本地 PostgreSQL 完成 `0004_diagnosis_cases` 升级。通过真实 API 保存案例，追加第二次诊断，重读两个版本并确认过期版本提交返回 409。测试案例已清理。
- 后端 25 项测试通过，Next.js 生产构建通过。正式受控故障效果评估待完成。

## M3 · 受控诊断回归

- 增加中英文明显否定表达的识别，证据不足时按信号显示建议补充的信息。规则范围限于已定义的信号和紧邻否定表达。
- 使用 `datasets/m3-controlled-cases.jsonl` 对真实 PostgreSQL、Ollama 和原件文本接口运行回归，8/8 通过。场景含三类 Kubernetes 故障、HTTP 502 证据不足、无信号、否定及混合信号。检查信号行号、引用关联和原文范围。报告在 `data/evaluation-runs/m3-controlled-20261126T063234933339Z/`。
- 后端 25 项测试与前端生产构建通过。历史版本与过期提交由现有案例测试覆盖。

## M3 · A-01 多轮观察状态

- 先复现追加明确否定仍保留旧信号的缺陷，再实现按 Pod 和 Namespace 重放历史观察。通过明确否定、复发、歧义和冲突测试。兼容旧报告，无新增迁移。
- 隔离 PostgreSQL 三轮、重启、旧格式快照及并发更新验证通过。Headless Firefox 实际点击完成三轮与历史切换。后端 47 项和现有 M3 8 个回归通过，前端类型检查与构建通过。记录见 [A-01 验收报告](18-m3-a01-validation-report.md)。

## 2026-11-30 · M3 A-02 候选证据约束

- 现场观察与通用文档分别标注。现有规则候选按主体评估现场支持、冲突及反证。节点选择器不匹配时资源不足退出当前候选。
- 后端 57 项、前端类型和生产构建通过。真实只读 API 验证调度与 502，原有 M3 回归 8/8。详见 [验收记录](20-m3-a02-validation-report.md)。

## 2026-11-30 · A-02 收尾与 R-01

- A-02 按命题区分独立原因与真实反证。新轮只上报相同状态时，保留最近具体观察作为待核查线索。Firefox 在隔离 PostgreSQL 中验证原因共存、证据生命周期、冲突、历史报告和原文；受控回归 8/8。原 E01–E24 定义在当前工作区及可读附件中缺失，见 [A-02 收尾验收](20-m3-a02-validation-report.md) 的实际测试映射。
- 检索实验室接通 ARM64 INT8 Cross-Encoder，支持候选预算、批量、同步线程等待及子进程超时回收。完成 48 道真实开发对照，Dense Top-5 为 42/48，两种精排均 44/48，推理请求 P50 约 406–408 ms；分别丢失两道原 Dense 命中。Firefox 验证七路结果及 JSON 导出。最终后端 67 项测试通过，TypeScript 和 Next.js 生产构建通过，见 [R-01 验证](22-r01-retrieval-validation-report.md)。
- 独立评测的真实人工审核和冻结门禁继续有效。原 50 题、独立试点和默认问答与诊断策略未据本轮数据调整。

## 2026-11-30 · G-01 LangGraph 基础编排

- 锁定 LangGraph 1.2.24，在原诊断页增加独立实验模式。图复用 A-01/A-02，编排只读观察提取、Dense 检索和原件核验，按证据、执行预算和去重结果决定补检索或结束。支持读取现有案例并预览下一轮，保留已保存的报告。
- 真实隔离库与 Firefox A–E 验收通过，Qwen3/Ollama 实际结构化工具选择通过白名单验证。后端 88 通过、前端类型与生产构建通过、M3 8/8、R-01 48 道开发正例七路回归一致。详见 [G-01 验收](24-g01-agent-validation-report.md)。
- 人工审核入口可读，独立门禁仍阻塞。A-02 原始 E01–E24 定义待负责人提供。

## 2026-12-01 · G-02 Agent Harness

- 增加迁移 0005、官方 PostgreSQL Saver 初始化、运行身份、尝试和工具账本。持久化各节点执行边界，允许浏览器主动暂停与继续。预算采用固定截止时间，提交前退出的只读工具最多重试一次并扣减物理尝试次数。
- 隔离环境复验正常执行、已提交后退出、提交前窗口、并发恢复、时间耗尽和无证据收尾。已提交的检索和核验无需重新执行。后端全量 99 项、M3 受控 8/8、TypeScript 和生产构建通过。见 [G-02 验收](26-g02-agent-recovery-validation-report.md)。

## 2026-12-01 · G-03 可靠工具执行

- 核实本地 Compose 主库身份，备份并在隔离 PostgreSQL 完整恢复。主库先升到 0005、初始化 Saver 版本 9，再经隔离验证升至 0006。文档、知识库、片段及案例历史行内容指纹一致，上传原件及审核文件也已核对。
- Harness 加入结构化异常分类、持久化物理尝试与退避、行锁取消、Chat 上下文和生成预算。任务重启沿用原期限和预算；客户端超时不代表远端任务已停止，应用收尾时丢弃过期结果。
- 实际 Firefox 验证暂停、恢复、重试、原文引用、活动取消及刷新重读终态，并从页面下载真实 Trace。主库页面、M3 与七路检索冒烟已验证。见 [G-03 验收](28-g03-tool-reliability-validation-report.md)。

## 2026-12-01 · G-04 Human-in-the-loop

- 官方 PostgreSQL Saver 持久化真实人工等待。同一 Thread 接受核查后调用 LangGraph 恢复，活动阶段继续使用原 Harness。场景覆盖 OOM、调度资源反证和镜像拉取分支。
- 隔离运行验证重复与并发提交、过期、预算、取消、跨库范围以及进程退出后的恢复。Firefox 实际完成等待、补充、历史报告、原文引用和跨轮 Trace 导出。
- Ollama 独立实例验证任务取消与推理槽位释放。G-04 的 0007 在隔离库验证，主库维持 0006。详见 [G-04 验收](30-g04-interactive-diagnosis-validation-report.md)。

## 2026-12-01 · G-05 长期故障记忆

- 加入人工确认档案、真实 Embedding、作用域检索、撤销和版本历史。全量后端 136 项通过，M3 受控回归 8/8，锁定版前端类型和生产构建通过。
- 本地备份及隔离恢复迁移通过，既有数据指纹一致。正式评测门禁等待双人审核与冻结，主库升级等待明确授权。见 [G-05 验收](32-g05-memory-validation-report.md)。
- Firefox 实际验证报告切换、填写确认、归档、相似案例复用、撤销状态、下一会话排除和 Trace 下载。下一轮推荐 E-01。

## 2026-12-01 · E-01 综合质量评测

- 统一入口支持开发检索与生成、受控诊断与 Agent、Memory 配对、历史可靠性证据及独立试点门禁。正式试点仍缺双审和冻结。
- Memory 的八组隔离受控对照满足当前行为预期，未改善最终候选或核查轮次。开发样例、自动回归和正式独立质量分开报告。见 [E-01 实测](34-e01-quality-validation-report.md)。

## 2026-12-01 · D-01 工程交付与安全

- 加入会话登录、知识库所有权、关联资源隔离、依赖就绪、Compose 服务和轻量 CI。
- 146 项后端回归通过，独立 Docker API 与真实模型、Firefox 和跨账号拒绝均已验证。主库保持 0006，正式评测仍等待审核和冻结。见 [验收记录](37-d01-engineering-validation-report.md)。

## 2026-12-02 · D-02 V1.0 本地演示候选

- 最终后端回归 146 项；真实浏览器完成自编文档上传、引用问答和检索对照。核验独立恢复、主库版本及评测门禁。
- 补齐 README、系统执行图、发布候选验收、Linux 指南、演示、指标及学习索引。核心功能从此冻结，等待负责人发布决策。
