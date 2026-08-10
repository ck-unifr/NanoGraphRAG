# Web 与 Docker 启动模块

| 属性 | 值 |
|---|---|
| 状态 | 已实现并通过验收测试 |
| 文档版本 | 1.1 |
| 日期 | 2026-08-10 |

该模块为本地学习、演示和小规模实验提供问答、图谱状态与异步构图工作台。它不复制
Graph RAG 算法：FastAPI 和 RQ worker 都组合 `src/nanographrag/` 中的现有 pipeline。

## 文档导航

| 文档 | 用途 |
|---|---|
| [运行手册](operations.md) | 准备数据、启动、配置、运维和故障排查 |
| [需求规格](requirements.md) | 目标、范围、非功能约束与验收标准 |
| [技术调研](research.md) | 候选框架、官方依据与选型结论 |
| [技术设计](technical-design.md) | API、状态机、一致性、测试矩阵与风险控制 |

## 已实现基线

| 组件 | 实现 |
|---|---|
| Web | Preact + TypeScript，由 Nginx 提供静态资源和同源 `/api/` 代理 |
| API | 单进程 FastAPI/Uvicorn，严格 schema、请求 ID、稳定错误 envelope |
| 构图 | 单 RQ worker、JSONSerializer、Valkey owner-safe 互斥锁 |
| 图存储 | JSON 原子快照为默认；外部 Neo4j 可选；Web 明确拒绝 memory |
| 编排 | `web`、`api`、`worker`、`queue` 四服务 Docker Compose |
| 网络 | 默认仅发布 `127.0.0.1:8080`，其他端口仅容器网络可见 |
| 质量 | Python/前端单测、OpenAPI 契约、真实 Valkey 集成和 Docker E2E |

首期不包含网页采集、任意文件上传、图可视化、认证、内置 TLS、内置 Neo4j 或多租户。
这些能力会改变安全或数据边界，需要独立需求和设计。
