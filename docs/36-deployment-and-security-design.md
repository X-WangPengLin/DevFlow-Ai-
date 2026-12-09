# D-01 部署与权限设计

## 部署与本机启动

Compose 使用固定摘要的 Node 24、Python 3.12.13、PostgreSQL 17/pgvector。Web 经同源转发调用内部 FastAPI。初始化容器先执行 Alembic，再调用 LangGraph 官方 PostgreSQL Saver。数据库与原件各有持续存储，API 和数据库默认仅位于 Compose 网络，Web 仅监听本机回环。正常停止保留卷。

在项目根目录创建独立部署配置，先启动宿主机 Ollama，安装所需模型。

```bash
umask 077
{
  printf 'POSTGRES_PASSWORD=%s\n' "$(openssl rand -hex 24)"
  printf '%s\n' SESSION_COOKIE_SECURE=false DEVFLOW_ORIGIN=http://localhost:3015
} > .env.delivery
export DEVFLOW_ENV_FILE="$PWD/.env.delivery"
infra/devflow.sh check
infra/devflow.sh start
infra/devflow.sh status
docker compose --env-file .env.delivery -f infra/docker-compose.app.yml exec api \
  python -m devflow_rag.deployment create-user maintainer
```

只在首次准备时创建环境文件，后续复用同一密码。浏览器访问 http://localhost:3015。停止使用 `infra/devflow.sh stop`。本机测试采用 HTTP，外部共享须设置准确的 HTTPS `DEVFLOW_ORIGIN` 并开启 Secure Cookie。使用 URL 安全的数据库密码。

原生开发沿用原 DB Compose、`uv sync --locked`、`pnpm install --frozen-lockfile`。新建隔离库并完成迁移后，在后端目录运行 `PYTHONPATH=src uv run python -m devflow_rag.deployment checkpointer`。原生账号模式使用同源转发，配置内部 API 地址 `DEVFLOW_INTERNAL_API_URL`，构建时将 `NEXT_PUBLIC_API_BASE_URL` 设为空字符串。演示模式只用于单机回环。

## 服务与模型

`/health` 表示进程存活。`/health/ready` 核对迁移、pgvector、Checkpointer 表及所选 Embedding 和生成模型是否已安装。模型列表不可用返回 503。精排若可降级，基础就绪不受影响。文件存在时标明推理尚待冒烟，避免把文件探测当作模型推理成功。

Apple Silicon 默认通过 `http://host.docker.internal:11434` 连接宿主 Ollama，使用 `qwen3-embedding:4b` 和 `qwen3:8b`。Linux 部署设置可达的 Ollama 服务地址。ARM64 使用 `INSTALL_RERANK=1` 和 `RERANK_MODEL_DIR` 注入既有固定权重和运行时，权重与 tokenizer 通过既有脚本核验哈希。AMD64 默认使用精排回退，待真实平台验证。外部模型地址必须由部署人员配置。

## 身份、权限与历史兼容

本地管理员以交互命令建号。密码使用随机盐和 scrypt。登录材料为 256 位随机会话值，数据库仅存摘要，默认八小时过期。Cookie 使用 HttpOnly、SameSite=Strict，正常 HTTPS 开启 Secure。写操作校验 Origin。密码散列并发限制为 2，共享环境仍需代理登录限速与超时。

创建知识库时同事务绑定账号。文档、下载、原文、诊断、案例、Agent Run、恢复、Trace 和 Memory 继承其知识库范围。直接使用文档或案例 ID 时会查询数据库所属，再校验授权。无权或不存在均返回 404。旧库迁移后保持未分配，正式开放前需明确映射责任人。演示身份不被自动升级。

认证审阅按账号授权角色。新独立试点审核和已确认归档保留账号 ID，撤销保留操作账号。旧操作保留自报语义。审核数据通过受保护的只读来源挂载，禁入镜像，见可选审核 Compose 配置。冻结仍走门禁 CLI，认证模式的基线由操作者在隔离环境发起。

文件名禁止路径分隔符、控制字符，Markdown 必须为 UTF-8 文本，PDF 检查文件头，上传按字节限制，原件只对拥有者下载。参数化 SQL 和 Agent 只读白名单保留。授权 Trace 仍按私有数据管理，用户上传前先脱敏；共享环境还需代理连接控制、独立备份、服务账号权限和发布审计。

参考 [OWASP 密码存储指南](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html) 与 [Docker Compose 启动顺序](https://docs.docker.com/compose/how-tos/startup-order)。
