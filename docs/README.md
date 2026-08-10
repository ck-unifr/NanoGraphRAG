# 📚 NanoGraphRAG 文档

文档按“理解原理 → 运行项目 → 扩展与验证”组织。第一次使用建议先阅读 Graph RAG 设计说明，
再按 README 的 Quick Start 运行示例。

## 核心文档

| 图标 | 文档 | 内容 |
|---:|---|---|
| 🧠 | [Graph RAG 设计说明](graphrag-design.md) | 基础原理、完整数据流、算法伪代码、设计取舍和从 0 到 1 搭建步骤 |
| 🧱 | [架构说明](architecture.md) | 模块职责、依赖方向、运行拓扑、一致性和失败边界 |
| 🚀 | [项目 README](../README.md) | 项目介绍、Quick Start、常用配置和学习入口 |
| 🧩 | [扩展指南](extending.md) | 扩展数据源、本体、模型、存储、检索和应用接口的规则 |
| 🧪 | [测试指南](testing.md) | TDD 流程、质量门、覆盖率和可选集成测试 |

## Web 与 Docker

| 图标 | 文档 | 内容 |
|---:|---|---|
| 🗺️ | [模块导航](web-stack/README.md) | Web 与 Docker 模块范围及专题文档入口 |
| 🛠️ | [运行手册](web-stack/operations.md) | Docker 启停、配置、健康检查、Neo4j 和故障排查 |
| ✅ | [需求规格](web-stack/requirements.md) | 功能、非功能需求和验收标准 |
| 🔬 | [技术调研](web-stack/research.md) | 候选方案、选型依据和重新评估条件 |
| 📐 | [技术设计](web-stack/technical-design.md) | 接口、状态、测试、风险和兼容策略的工程记录 |

## 推荐阅读顺序

1. [Graph RAG 设计说明](graphrag-design.md)
2. [项目 README](../README.md) 的 Quick Start
3. 数据采集与 Graph RAG 两个 Notebook
4. [架构说明](architecture.md)
5. [测试指南](testing.md) 与 [扩展指南](extending.md)

仅部署或排查 Web 服务时，可直接使用 [Web 运行手册](web-stack/operations.md)。
