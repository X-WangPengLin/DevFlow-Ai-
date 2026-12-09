# D-01 工程化验收

## 实测环境

2026-12-01，Apple Silicon Mac，Docker Desktop Engine 29.5.3、Compose 5.1.4。应用目标 PostgreSQL 17、pgvector 0.8.7、Python 3.12.13、Next.js 15.5.29。宿主 Ollama 使用 qwen3-embedding:4b 和 qwen3:8b。实验使用新 Compose 项目、新数据库和独立源码目录。用户为临时合成测试账号。

## 专项矩阵

| 检查 | 验证方式与结果 |
|---|---|
| 空库与全迁移 | 新库从 0001 到 0009，pgvector 可查询 |
| 可重复初始化 | 两次初始化，Alembic 第二次无迁移，Checkpointer setup 再次成功 |
| 容器连接 | PostgreSQL healthy，初始化退出 0，FastAPI healthy，容器请求到宿主 Ollama |
| 启动就绪 | 存活 200。缺生成模型时综合就绪 503；真实模型已安装时就绪 200 |
| 旧库兼容 | 0008 恢复副本升 0009，11 张既有表的指纹一致，新所有权记录为 0 |
| 数据保留 | 实际容器 API 重启后，账号、文档、案例记忆及 Checkpoint 仍可读取 |
| 认证 | HTTPS 测试传输下的 HttpOnly、Secure Cookie、密码错误拒绝、会话过期和退出撤销均通过 |
| 资源隔离 | 两个真实测试账号。另一账号直接访问知识库文档、下载、原文、案例、Agent 恢复、会话及 Trace、Memory 读取和撤销均返回 404 |
| 来源校验 | 错误 Origin 写操作 403，认证身份覆盖归档表单中的伪造姓名 |
| 审核保护 | 非审核账号 403、认证账号冒用其他审核角色 403、认证模式旧 CSV 写入口 403，E-01 正式门禁退出码 2 |
| 上传 | 路径分隔符、非法扩展、伪装 PDF、非文本 Markdown 拒绝；过大的请求声明 413 |
| Agent 工具 | 前置核验、历史工具调用、Checkpoint 暂停恢复及不可信输入防护由全量回归和实测 Trace 支持 |
| CI | 工作流 YAML、Compose 配置、锁定依赖的容器类型检查及 Next.js 生产构建在本机通过，远端运行仍待授权发布 |

## 真实端到端

- 隔离容器 FastAPI 连接真实宿主模型。两账号认证后启用经授权的知识库，上传 1 份固定 Kubernetes 文档，生成 78 个真实向量片段。Dense 检索命中，七路对照两路 Cross-Encoder 都在 Linux ARM64 容器执行，推理分别约 511 ms 和 476 ms。Qwen3 返回可回查的引用回答。
- 真实 LangGraph 执行历史可暂停恢复。连续诊断输入 OOM 观察之后，使用认证身份确认并归档。新故障会话检索到该历史案例，余弦相似度约 0.732。API 导出真实 Trace 且新账号跨范围访问被拒绝。
- 实际 Firefox 完成登录、连续排查、历史复用及 Trace 下载，退出后以另一账号打开原会话链接和下载请求均被拒。浏览器分别在原生和完整 Compose 栈通过。完整 Compose 仅发布 Web 端口 3016，API 与数据库保留在容器网络。

## 主库、质量门禁与依赖

日常库为 `0006_agent_reliability`，官方 Checkpointer 已初始化。既有 G-05 备份 SHA-256 通过校验，0007 和 0008 的历史恢复可行。D-01 仅在副本和空库验证 0009。当前尚无主库升级授权。

后端全量 146 项通过，含四项 D-01 专测。只读恢复库 M3 合成回归 8/8，R-01 七路必要冒烟真实通过。正式试点门禁阻塞于 M1-HOLDOUT-PILOT-001 缺两位不同审核人，未生成正式指标。

初次 npm 扫描发现 2 项高危与 5 项中危。更新 Next.js 至 15.5.29 和 PostCSS 至 8.5.23 后，针对新锁文件复查为 0。pip-audit 本轮在 60 个 Python 运行时依赖、20 个精排依赖中均无已知告警。扫描结论限所用漏洞数据库和本轮依赖版本。已跟踪及 Git 历史常见密钥模式未发现候选，发布前仍需逐文件确认许可和隐私边界。

原始成果保存在 `data/evaluation-runs/d01/`。其中 `compose-api-result.json` 与 `compose-api-trace.json` 记录真实容器 API 调用，`firefox-result.log` 与截屏记录浏览器操作，`release-candidate-paths.txt` 包含当前待提交路径供负责人复查。


## 交付状态

**CONDITIONAL PASS。** 同机独立目录的完整 Compose 已构建并启动，真实浏览器与核心链路已跑通。构建过程中先排除了宿主构建缓存误入镜像的问题，npm 注册表出现 TLS 重置，重试后锁定安装、类型检查及构建通过。证据见 `compose-web-clean.log`、`compose-final-ps.log`、`compose-ready.json` 和 `compose-firefox-result.log`。

第二台机器复现、AMD64 实测、远端 Actions 和共享网络 TLS 验收仍待完成。直接对外共享前，应同时验证网关对未知长度上传的请求总量限制和登录请求限速。下一轮唯一推荐第二台机器按发布候选执行从零部署。
