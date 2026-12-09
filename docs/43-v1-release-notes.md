# DevFlow RAG V1.0 本地开发演示版 · 发布候选

日期 2026-12-02。

候选包括可登录的知识库与引用问答、七路检索对照、证据驱动双通道故障诊断、LangGraph 持久化执行、人工核查、案例归档复用、隔离评测入口和本机 Compose。此阶段冻结核心功能，后续变更由发布决策和验证缺口驱动。

从 [README](../README.md) 启动，使用 [自编演示夹具](../examples/v1-demo-kubernetes.md) 复现，[源码索引](45-v1-source-learning-index.md) 按调用链组织。评测结果见 [最终技术结果](42-final-technical-results.md)，运维见 [Linux 指南](40-linux-amd64-deployment-guide.md)。

正式评测等待真实双人审核、裁决（如需要）和冻结。远端 GitHub Actions、共享网络安全和第二台机器实机验证待完成。现有主库未获迁移批准，历史数据归属需要负责人确认。没有创建发布标签，也没有向公开仓库分发代码、材料或镜像。
