# M3 A-02 开发验收

2026-11-30 · **PASS（A-02 开发验收）**。本轮开始时设计、验收文档和核心功能均未落地。按 R-01 前置门禁先完成 A-02。本次不包含任何 Cross-Encoder 推理或正式质量评测。

## 真实 API 验证

使用最新代码的临时 API 8014 与现有开发知识库 1。PostgreSQL 连接设为默认只读，依赖本机真实 Ollama Embedding。提交到 `POST /api/knowledge-bases/1/diagnosis`，对返回的文档引文通过原件文本接口逐个核对哈希、页和字符跨度，并比对现场命中词在输入中的跨度。

| 输入摘要 | 实际结果 |
|---|---|
| FailedScheduling，节点不匹配 Pod node selector | 标记 `competing`，资源不足退出当前候选，保留一般文档 |
| FailedScheduling，标准事件形式 didn't match Pod's node affinity/selector | 同样为 `competing` |
| FailedScheduling，Insufficient cpu | 标记 `case_supported`，候选含现场支持 |
| FailedScheduling，enough resources | 标记 `contradicted`，资源不足退出当前候选 |
| FailedScheduling，仅状态词 | 标记 `background`，显示一般排查线索 |
| FailedScheduling，同时报告 Insufficient cpu 和 enough resources | 标记 `conflicted`，暂停资源不足建议并要求核查 |
| HTTP 502，upstream connection failed，但库中无匹配证据 | 返回 `insufficient_evidence`，未生成候选 |

六项调度检查的背景引文均来自 `kubernetes-debug-pods.md`，原件核对通过。联调还发现 `Pod node selector` 曾被误读为第二个 Pod，已修正并加入测试。

## 回归和边界

- `uv run pytest -q` 最终为 **57 passed**。专项测试覆盖中立、现场支持、选择器竞争解释、反证、冲突、推测、跨主体排名与后续更新，以及无文档的 502。整体保留 A-01 回归与旧报告兼容。
- `evaluate_m3.py --base-id 1` 通过只读 API 和临时输出目录实际运行，原有样例 **8/8**，样例未改动。此结果仅验证固定运行行为。
- 前端独立目录 `tsc --noEmit` 和 Next.js 生产构建均通过。此次未执行浏览器交互验收。
- 首次全量测试因数据库容器停止失败两项，启动原容器后通过。隔离 API 首次使用已有网络设置访问 Ollama 得到 502，显式使用本机回环及代理绕过后恢复。未调整项目环境文件。
- 现场判断采用限定规则，不证明生产根因。A-02 没有更改数据库结构、候选题、独立库或人工审核记录。M3 正式质量验收仍待完成。

## 2026-11-30 收尾复验

**PASS（核心语义、开发验收）**。上文记录首次验收状态，以下为本轮最新行为。

| 检查 | 可定位的证据 |
| --- | --- |
| 仅现场支持、一般背景、真实反证或矛盾 | `test_scheduling_evidence_is_case_specific` 参数覆盖 CPU、选择器、足够资源、仅状态、同命题冲突、假设语气；核对当前候选和现场引用位置 |
| 两项原因共存 | `test_independent_causes_and_specific_followups` 断言同一 Pod 同时保留 CPU 不足和选择器不匹配，另断言 CPU 不足可与内存有余同时成立 |
| 跨轮证据生命周期 | 同一测试断言仅状态的新轮保留最近具体证据并标记待重新核查，第三轮明确解除 CPU 不足后该原因退出当前候选 |
| 作用域和无证据降级 | `test_multi_subject_followup_only_changes_the_matching_candidate` 断言一个 Pod 的反证不改变另一个 Pod；`test_502_case_cue_does_not_invent_a_document_or_cause` 断言文档不足时不给出根因 |
| 历史报告及原文入口 | Firefox WebDriver BiDi 在独立 PostgreSQL 上操作真实页面，验证两个当前原因、仅状态时的历史提示、明确反证、同命题冲突、切换回第一版并展开引用原文。见 `data/evaluation-runs/r01-development-20261130T134737510652Z/browser-a02.png` |

现有工作区及可读附件未找到原 A-02 任务书中的 E01–E24 定义，无法可靠确认逐编号覆盖。以上列出了实际测试和断言，可在原表补齐后逐项追踪。本轮 A-02 核心验收阶段后端 58 项通过，M3 固定样例 8/8，前端类型检查与生产构建通过。正式 M3 质量验收仍待独立证据。
