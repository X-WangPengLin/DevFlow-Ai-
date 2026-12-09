# G-02 · Agent Harness 持久化设计

G-02 使用 LangGraph 1.2.24 和官方 `langgraph-checkpoint-postgres` 3.2.1。Graph 继续编排 G-01 的六个节点，A-01/A-02 负责观察和候选判定。传统诊断及 G-01 的同步预览入口继续可用。持久化运行另有独立 API。 [LangGraph 持久化](https://docs.langchain.com/oss/python/langgraph/persistence) · [PostgreSQL Saver](https://pypi.org/project/langgraph-checkpoint-postgres/)

## 部署与分工

在获准变更的数据库上执行以下命令。安装和迁移账号需要对目标数据库创建 schema 的权限，以及 `agent_checkpoint` 中的 DDL 权限。受限 API 账号只需要该 schema 的 USAGE、相关表的读写权限，以及既有诊断和语料表的读取权限。

```sh
cd services/api
uv sync --locked
uv run alembic upgrade head
PYTHONPATH=src uv run python -m devflow_rag.agent_harness
```

- `0005_agent_harness` 创建 `agent_checkpoint`、`runs`、`tool_calls`。官方 `PostgresSaver.setup()` 在相同 schema 初始化并跟踪其自己的迁移版本。该步骤显式执行，可重复运行。正常 API 不自动执行 DDL。
- 每次运行有独立 `run_id` 和 LangGraph `thread_id`。同一案例的多个运行各有各的线程。尝试占有同一运行时生成新的 `attempt_id`，`case_id` 和 `turn_id` 固定在创建时。
- 运行记录保存预算、固定截止时间、库与案例归属、原件证据及结构化历史的起始引用。单次输入最多 4000 字符，作为运行过程中的临时数据保存，终态时清除。原始输入未写入官方 Checkpoint 或导出 Trace。仍应提交脱敏日志，结构化现场匹配词会进入诊断报告。
- Graph Checkpoint 包含当前结构化状态、待运行节点、有限候选片段及其来源、已核验引用、节点计数与 Trace。序列化采用非 pickle 的 JSON/MsgPack 配置并限制自定义反序列化。执行版本与 Embedding/Chat 模型名及相似度配置写入版本指纹。线程、库、案例、轮次、预算、截止时间和 Checkpoint 方向不一致时拒绝继续。升级若改变状态语义，应更新执行版本并让旧运行先完成或重新创建。

## 生命周期与接口

| 状态 | 解释 |
| --- | --- |
| CREATED | 已获得运行 ID、案例预览上下文和版本，等待执行 |
| RUNNING | 当前尝试持 PostgreSQL 会话 advisory lock |
| INTERRUPTED | 用户请求在提交后的节点边界暂停，或显式单步到达边界 |
| RECOVERABLE | 原会话锁已释放，运行仍为 RUNNING。新请求核对持久化状态后标为可恢复 |
| COMPLETED | 最终 Graph 快照和单份报告已经发布 |
| FAILED | 状态版本不兼容、快照损坏或意外错误。保留可读元数据与轨迹 |

`POST /api/knowledge-bases/{base_id}/agent-runs` 创建。相同前缀的 `/{run_id}` 查询返回状态、报告、实际 Trace 与工具记录。`/{run_id}/pause` 使用最新版本号请求暂停。`/{run_id}/resume` 使用版本号开始或继续，`one_step=true` 可在下一已提交节点后暂停。执行请求同步等待，浏览器可以另外查询状态或发出暂停请求。暂停不会中止已经开始的工具；HTTP 断开也不等价于暂停。

同一数据库会话持锁贯穿整次尝试，并通过同一连接写入 Checkpoint 与工具日志。另一个恢复请求取得不到锁时返回 409。版本字段拦截过期控制请求。最终报告通过受 `run_id`、当前 `attempt_id` 和 RUNNING 状态约束的单次更新发布，重复恢复已完成运行返回原报告。报告只属于本次实验运行，不写入业务 `diagnosis_runs`；案例在运行期间更新也不会被覆盖。

## 提交窗口与预算

Graph 以 `durability="sync"` 每节点提交官方快照。应用编排使用节点边界断点，再检查暂停标志。由于工具和 Graph 快照提交是独立事务，工具日志按以下规则运行：

| 工具日志状态 | 恢复操作 |
| --- | --- |
| 不存在 | 在工具调用前写 STARTED，并扣除物理尝试预算 |
| STARTED，没有已提交结果 | 预算和期限允许时，仅再执行一次只读调用。重试也扣除预算 |
| COMMITTED | 重放该节点时复用已持久化结果或错误。未重放该节点时由快照携带结果 |
| Graph 完成，报告尚未发布 | 从最后快照发布单份报告 |

逻辑调用 ID 由 Graph 步、节点、工具及稳定参数哈希生成。数据库记录逻辑 ID、参数哈希、开始与完成时间、尝试次数、错误类型及结果。导出包含调用身份和计数，不包含原日志及参数哈希。Trace 记录已提交节点和实际重放动作；崩溃点没有形成节点 Trace 时，以工具账本和尝试生命周期为依据。

默认 20 步、3 次实际检索、8 次实际工具调用、30 秒，模型调用沿用原配置。进程退出前已预扣的工具次数不会退回。Graph 步数统计已持久化逻辑节点；重放未提交节点不会制造新逻辑节点。耗时采用创建时的 UTC 绝对截止时间，包括等待、暂停和进程退出期间，恢复不延期。有效报告仍可包含已取得的可信证据及未完成状态。

已读取的外部数据与本地提交无法成为同一原子操作。工具已经发生物理调用，却未提交结果时，恢复可能重复发起一次。数据库连接丢失时，其 advisory lock 被释放，旧进程在阻塞中的外部读取可能仍短时运行，但无法继续通过原连接发布状态。该设计依赖只读工具，暂未覆盖写操作幂等、后台队列、跨机调度、强制中止、长期 Memory 或共享部署身份授权。回退迁移会删除专用 schema；需要保留实验运行时应先备份。
