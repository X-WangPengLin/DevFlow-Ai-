# Linux AMD64 部署与备份恢复

## 首次部署

准备 AMD64 Linux、Docker Engine 和 Compose v2、可用磁盘及受控 Ollama。复制经负责人确认的源码和锁文件。外部模型需已安装 `qwen3-embedding:4b`、`qwen3:8b`。在受控模型主机上核对模型标签和指纹。Linux 默认不会自动解析 Docker Desktop 的宿主别名，请在部署环境文件中设定可从容器访问的稳定 `OLLAMA_URL`。同机 Ollama 若只监听回环，容器无法经宿主桥接地址访问；应显式配置可信监听与防火墙。

按 [README](../README.md) 生成独立环境文件并启动，追加 `OLLAMA_URL`、`INSTALL_RERANK=0`、`RERANK_ALLOW_FALLBACK=true`。AMD64 不加载固定 ARM64 权重，实验室所请求的模型策略会显示实际回退排序。确保 Web 只有回环端口。共享环境在另外验收后通过 TLS 反向代理接入，`DEVFLOW_ORIGIN` 与浏览器来源完全一致，并启用 Secure Cookie。

```sh
docker compose --env-file .env.delivery -f infra/docker-compose.app.yml ps -a
curl -fsS http://localhost:3015/health
curl -fsS http://localhost:3015/health/ready
docker compose --env-file .env.delivery -f infra/docker-compose.app.yml exec api \
  python -m devflow_rag.deployment doctor
```

初始化正常应退出 0。就绪检查核对 pgvector、迁移、Checkpointer 和生成/Embedding 模型。未就绪时查看初始化和 API 日志。Linux 实机验收还需亲自完成登录、上传、引用问答、精排降级、连续诊断、跨账号拒绝和备份恢复，并记录版本与耗时。

## 备份并验证恢复

具有维护权限的操作者在维护窗口暂停应用写入。数据库转储和原件卷副本应来自同一窗口。保护审阅日志、冻结材料及本地配置的单独受控副本。下面命令从项目根目录运行，需要 Bash。

```bash
set -euo pipefail
umask 077
dc=(docker compose --env-file .env.delivery -f infra/docker-compose.app.yml)
dest="$(mktemp -d)"
"${dc[@]}" stop web api
trap '"${dc[@]}" start api web' EXIT
"${dc[@]}" exec -T db pg_dump -U devflow -d devflow -Fc > "$dest/db.dump"
"${dc[@]}" run --rm --no-deps -T api tar -C /opt/devflow/data -czf - . > "$dest/appdata.tar.gz"
(cd "$dest" && sha256sum db.dump appdata.tar.gz > SHA256SUMS && sha256sum -c SHA256SUMS)
"${dc[@]}" start api web
trap - EXIT
```

保留原文件、SHA-256 和时间记录。在新的独立 Compose 项目、新端口和空卷验证恢复，先启动该项目的数据库并等待健康。目标业务库必须为空，恢复时不自动执行迁移或初始化。用 `pg_restore --no-owner --single-transaction --exit-on-error` 导入转储，用只读校验后确认的 tar 还原文件到目标 `/opt/devflow/data`。随后核对 Alembic 版本、pgvector、原件 SHA、知识库归属、报告、Memory 与 Checkpoint，再按目标版本启动应用。复制时保持存储路径相同；跨路径需重新核对记录中的原件绝对路径。保护备份内账号与会话数据，换环境启用前注销旧会话。不要将转储还原进已有业务库。

主库 0006 升级另行审批。复验当前备份后，0007 增加会话和人工核查，0008 增加长期记忆，0009 增加认证与资源所有权。历史知识库保留未分配，负责人逐库确认归属。遇到迁移失败应保留原库及备份，在恢复副本排查，不用降级来删除业务历史。

### 可执行的隔离恢复检查

为恢复测试准备单独的 `.env.restore`，使用新密码和未占用端口。下列示例只针对新建的隔离目标。

```bash
set -euo pipefail
backup_dir="/path/to/verified-backup"
project="devflow-restore-$(date +%s)"
restore=(docker compose --env-file .env.restore -p "$project" -f infra/docker-compose.app.yml)
(cd "$backup_dir" && sha256sum -c SHA256SUMS)
"${restore[@]}" up -d --wait db
"${restore[@]}" exec -T db pg_restore -U devflow -d devflow --no-owner \
  --single-transaction --exit-on-error < "$backup_dir/db.dump"
"${restore[@]}" run --rm --no-deps -T api tar -C /opt/devflow/data -xzf - < "$backup_dir/appdata.tar.gz"
"${restore[@]}" exec -T db psql -U devflow -d devflow -c 'SELECT version_num FROM alembic_version'
"${restore[@]}" exec -T db psql -U devflow -d devflow -c "SELECT extversion FROM pg_extension WHERE extname='vector'"
"${restore[@]}" exec -T db psql -U devflow -d devflow -c 'SELECT count(*) FROM devflow_base_owners'
```

使用与备份兼容的 API 镜像执行文件恢复命令。确认归属、哈希和文件权限后才启动恢复副本。保留该项目和卷供核对，按需要使用 `stop` 停止。
