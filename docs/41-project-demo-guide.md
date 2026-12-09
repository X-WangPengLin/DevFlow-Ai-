# 5–10 分钟项目演示

在独立演示库准备可登录账号，先检查 `/health/ready`。上传自编 [演示文件](../examples/v1-demo-kubernetes.md)，不导入独立试点。

| 用时 | 实际操作 | 解说重点 |
|---|---|---|
| 1 分钟 | 登录，进入知识库，新建库，上传 Markdown，标 Kubernetes、1.36 | 等待索引状态变为已索引，指出原件与片段引用 |
| 1 分钟 | 提问 `What does Kubernetes CrashLoopBackOff indicate for a repeatedly failing container?`，展开引用 | 展示来源与证据位置 |
| 1 分钟 | 检索实验室输入同一问句，选相同库，勾选模型精排并比较 | 解释召回、融合、精排、分数不可横比。AMD64 展示实际降级 |
| 2 分钟 | 连续排查，输入 `Pod lab/demo-api CrashLoopBackOff`，按核查要求补充 `Last State: Terminated` 和下一行 `Reason: OOMKilled` | 候选从一般排查线索更新到现场支持，查看历史版本并导出 Trace |
| 1 分钟 | 切到 LangGraph 实验模式，勾选首个检查点暂停，刷新后恢复 | 对照检查点、已提交工具和运行预算 |
| 2 分钟 | 回到连续排查的报告，从长期记忆确认归档，填写现场依据、核查、适用条件和环境，等待索引可用。另开相似现象并勾选历史检索，填写同版本与环境 | 历史经验显示为独立线索。新现场证据优先。试验后可撤销档案 |
| 30 秒 | 换第二个账号，打开第一人的会话或文档链接 | 服务端拒绝并且知识库列表隔离 |

准备真实演示现场时，在第二次故障会话确认 `产品=Kubernetes`、`版本=1.36` 和环境完全一致。归档示例的核实依据应明确标注合成夹具。截图和 Trace 位置见 [D-02 验收](39-d02-release-candidate-validation.md)。
