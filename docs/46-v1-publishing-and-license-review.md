# V1.0 发布候选与许可审查

## 建议范围

本轮只生成路径清单和文件指纹。没有暂存、提交、推送、打包含私有内容的镜像或公开部署。

优先审阅应用源码、迁移、依赖锁、测试、CI、启动配置、自编演示文档和通用技术报告。候选列表中 HOLD 表示需要负责人明确批准及逐项核对。开发题、历史评审材料、含原文片段的验收文档、独立题、模型、备份、原始截图和 Trace 不随公开源码上传。部分早期 Markdown 含引用片段，即使原件已忽略也继续单独检查。已有历史中如出现上述路径，公开历史前另行确认。历史范围审查限当前本地 Git 引用。

## 许可边界

- Qwen3-8B 与 Qwen3-Embedding-4B 的上游模型卡标为 Apache-2.0。发布候选只列下载方式和实际运行指纹，权重不随仓库。容器内 Ollama 仍按实际拉取的模型标签核对。 [Qwen3-8B](https://huggingface.co/Qwen/Qwen3-8B) · [Qwen3-Embedding-4B](https://huggingface.co/Qwen/Qwen3-Embedding-4B)
- mMARCO Cross-Encoder 的上游模型卡标为 Apache-2.0，R-01 使用固定 ONNX 与 tokenizer 哈希。确切固定提交的许可页面未能通过网页复核，默认仅提供上游来源、固定版本和安装步骤。再分发前补核对应权重与 tokenizer 的许可证和 NOTICE。 [上游模型卡](https://huggingface.co/cross-encoder/mmarco-mMiniLMv2-L12-H384-v1/blob/517115f7dfd94877326fe7d25d1906a758bb887d/README.md)
- 开发语料中 Kubernetes 文档登记为 CC BY 4.0。Docker 与 NGINX 仓库有各自许可，且独立 PDF、第三方嵌入材料和商标需单独核对。源码候选使用自编演示文档，第三方原文只保留受控来源和哈希。 [Kubernetes 网站许可](https://github.com/kubernetes/website/blob/main/LICENSE) · [Docker 文档仓库](https://github.com/docker/docs/blob/main/LICENSE) · [NGINX 文档仓库](https://github.com/nginx/documentation/blob/main/LICENSE)
- 自动依赖清单来源于实际安装的包元数据；许可证缺失、模糊或存在多许可的条目待发布前逐项核对。若分发 OCI 镜像，应另保留操作系统与各层第三方 NOTICE。项目自身 LICENSE 由负责人明确选定，本轮未代选。

## 安全检查

校验已跟踪文件与候选状态，检查凭据样式、名称、被忽略的私有路径及 Git 历史。本轮输出路径、摘要和命中数量，不输出潜在凭据值。模式扫描只能覆盖已知格式，公开之前仍需要对实际暂存内容和 Git 历史做人工审查。

本次扫描记录 173 个本地已跟踪或未忽略文件，24 个按范围或来源暂缓。没有匹配本轮高置信凭据模式的内容或历史路径。现有 Git 历史已经包含开发题文件和历次资料，请勿把当前暂存范围当作历史公开范围。负责人应逐项签核，必要时另外准备经批准的源代码快照。

检查脚本、逐文件 SHA-256、实际 Python/Node 许可证元数据和 npm 复查输出均在本机 `data/evaluation-runs/d02/`。npm 对当前锁未报告已知漏洞。Python 与精排依赖沿用 D-01 扫描记录，锁文件与构建输入未在 D-02 变更。扫描日期和结果须随发布审核保留。
