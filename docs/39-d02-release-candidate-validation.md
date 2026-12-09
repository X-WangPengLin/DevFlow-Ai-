# D-02 发布候选验收

2026-12-02。V1.0 本地开发演示版可供验收，正式发布等待负责人决定。D-02 冻结核心功能，更新 README、自编演示夹具、实际架构和交付资料。

| 项目 | 本轮证据 |
|---|---|
| 完整回归 | 后端 146 项通过。D-01 锁定生产构建及隔离栈证据已通过 SHA-256 核验 |
| 本机演示 | Firefox 在 D-01 的隔离 Compose 重新登录、新建库、上传自编 Markdown、执行真实引用问答和查阅检索对照。连续诊断、核查、暂停和恢复、归档复用、Trace 与隔离采用已核验的 D-01 及 G-02/G-04/G-05 真实记录 |
| 主库 | 实查仍为 0006。G-05 备份 SHA-256 核验通过，D-01 恢复副本为 0009，0 笔所有权记录，历史库没有自动分配 |
| 备份恢复 | 隔离 D-01 合成栈转储数据库并复制原件卷，经 SHA-256 后恢复到新库，迁移与业务计数一致，从文件归档解包核对原件 |
| CI | YAML、只读权限、锁定工作流结构、Shell 与 Compose 配置通过本机核对。远端 Actions 未运行 |
| 正式评测 | 退出码 2，首题缺两位不同审核人。开发 0/50，独立试点 20 道仍有待审操作。未导入独立集与冻结 |
| 公开范围 | 路径及内容扫描、许可证清单、第三方模型与材料引用已整理。最终持有范围由负责人签核 |

实际图与执行图在 [架构](44-v1-system-architecture.md)。原始指标在 [最终技术结果](42-final-technical-results.md)。源码学习路线见 [源码学习索引](45-v1-source-learning-index.md)。

本机证据在 `data/evaluation-runs/d02/`，含 `release-candidates.tsv`、`sensitive-scan.json`、`public-summary-candidate.json`、`human-review-tasks.md`、七张浏览器截图和日志。原始运行结果保持私有。发布素材仍需负责人确认自身 LICENSE、第三方文档引用、测试数据和推送授权。未发现获得授权的第二台物理 Linux 主机，本轮未购买资源、未公开部署。

## Linux AMD64 预检

在同一台 Apple Silicon Mac 上通过 Docker 模拟 x86_64。AMD64 API 镜像使用锁定 Python 依赖完成构建，PostgreSQL 17.11 + pgvector 0.8.7 从空库迁移至 0009，初始化 Checkpointer，通过模型就绪检查。实际验证认证、真实 Embedding 与 Dense 命中；模型运行时缺失时两种 Cross-Encoder 分别明确回退到 Dense 和 RRF。Node 24 x64 可运行，Web 类型检查完成。

真实第二台机器部署 **NOT VERIFIED**。完整发布仍需核对第二台机器、远端 CI、公开许可及审核门禁。

AMD64 前端锁定安装、TypeScript 检查与 Next.js 生产构建最终通过。完整模拟 Compose 启动后，Web 同源转发的 `/health/ready` 返回 200，诊断页可加载。平台依赖下载经历 npm TLS 重试，最终构建成功。日志在 `amd64-web-build.log`、`amd64-web-health.log`、`amd64-fallback.log`。

**结论 CONDITIONAL PASS。** 本地演示候选就绪，模拟兼容性已验证。公开发布等待授权及许可范围，跨机部署和正式独立评测各保留其原有待验条件。
