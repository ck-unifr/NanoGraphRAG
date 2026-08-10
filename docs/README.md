# 项目文档

本目录按主题组织当前行为、运行方法和决策依据。README 提供最短入口，专题文档保存实现约束，
避免把运维步骤与设计推导混在一起。

## 当前系统

| 文档 | 内容 |
|---|---|
| [架构](architecture.md) | 模块边界、领域约束、失败语义和存储选择 |
| [扩展指南](extending.md) | 新增加载器、模型、图存储和检索策略的方法 |
| [测试指南](testing.md) | 本地检查、TDD 流程和可选集成测试 |

## Web 与 Docker 启动模块

| 文档 | 内容 |
|---|---|
| [模块入口](web-stack/README.md) | 已实现范围、组件基线和文档导航 |
| [运行手册](web-stack/operations.md) | Docker 启动、配置、运维和故障排查 |
| [需求规格](web-stack/requirements.md) | 目标、功能与非功能需求、验收标准 |
| [技术调研](web-stack/research.md) | 官方资料、候选方案对比和选型依据 |
| [技术设计](web-stack/technical-design.md) | 架构、接口、文件影响、TDD、风险和实施步骤 |
