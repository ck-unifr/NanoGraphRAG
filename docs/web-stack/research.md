# Web 技术选型调研

| 属性 | 值 |
|---|---|
| 状态 | 选型已确认并落地 |
| 调研日期 | 2026-08-10 |
| 资料范围 | 官方文档、官方代码仓库、PyPI、npm、Docker 官方文档 |

## 1. 调研方法

本次调研只使用项目官方或软件包注册表的一手资料，不以博客排行作为选型依据。
观察到的最新版本只反映调研日状态，不直接等于最终依赖 pin。实施阶段仍需验证 Python、Node、
操作系统架构和传递依赖兼容性，再写入 lockfile 和镜像 digest。

候选方案按以下顺序评估：

1. 是否能直接复用现有 Python pipeline 和依赖注入边界。
2. 长任务、异常退出、重试和状态恢复是否明确。
3. 最终镜像、运行内存、容器数量和认知成本是否合理。
4. 类型、接口契约、单元测试和离线测试是否完善。
5. 项目维护状态、开源许可和官方容器是否清晰。
6. 是否有助于学习 Graph RAG，而不是被平台框架隐藏核心流程。

## 2. 项目约束

现有代码决定了技术方案不能只比较“开发速度”：

- Python 要求 `>=3.10`，核心运行依赖为空，Web 依赖必须保持可选。
- `GraphBuildPipeline` 是同步、长时间、并发调用 LLM 的批处理流程。
- `QuestionAnsweringPipeline` 是同步流程，内部包含查询分析和答案生成两类模型调用。
- JSON store 在单进程内线程安全，并使用 `fsync + os.replace` 原子发布，但不是并发数据库。
- `memory` store 无法跨 API 与 worker 进程共享。
- Neo4j 是可选 adapter，不应为了 Web 启动强制所有用户运行数据库。
- notebook 是学习材料，Web 层应展示调用结果，但不能复制 notebook 内的另一套业务实现。

## 3. 调研快照

| 项目 | 调研日观察版本 | 许可 | 与本项目相关的官方信息 |
|---|---:|---|---|
| [FastAPI](https://pypi.org/project/fastapi/) | 0.141.1 | MIT | Python `>=3.10`；内置 OpenAPI；官方提供 Docker 和 TestClient 指南 |
| [Litestar](https://pypi.org/project/litestar/) | 2.24.0 | MIT | ASGI、类型化 API、OpenAPI，能力完整 |
| [Streamlit](https://pypi.org/project/streamlit/) | 1.61.1 | Apache-2.0 | 面向 Python 数据应用的快速交互式 UI |
| [Gradio](https://pypi.org/project/gradio/) | 6.22.0 | Apache-2.0 | 面向模型 demo 的 Interface、Blocks 和 ChatInterface |
| [Chainlit](https://pypi.org/project/chainlit/) | 2.11.1 | Apache-2.0 | 面向对话式 AI；官方 README 说明自 2025-05-01 起由社区维护 |
| [Preact](https://www.npmjs.com/package/preact) | 10.29.8 | MIT | React-compatible，官方说明核心约 3 kB，无直接运行依赖 |
| [Vite](https://www.npmjs.com/package/vite) | 8.2.1 | MIT | 提供 Preact TypeScript 模板；该版本要求 Node `^20.19.0` 或 `>=22.12.0` |
| [htmx](https://www.npmjs.com/package/htmx.org) | 2.0.10 | 0BSD | 通过 HTML attributes 发起 HTTP/SSE/WebSocket，依赖极少 |
| [RQ](https://pypi.org/project/rq/) | 2.10.0 | BSD-2-Clause | Redis/Valkey 后台队列；状态、注册表、超时、重试和 worker heartbeat 明确 |
| [Huey](https://pypi.org/project/huey/) | 3.3.4 | MIT | 轻量任务队列，可使用 SQLite、Redis、文件系统或内存存储 |
| [Dramatiq](https://pypi.org/project/dramatiq/) | 2.2.0 | LGPL-3.0 | 分布式任务处理，通常使用 RabbitMQ 或 Redis broker |
| [Valkey](https://github.com/valkey-io/valkey) | 实施时锁定稳定版 | BSD-3-Clause | Linux Foundation 开放社区的数据结构服务器，兼容 Redis 协议 |

## 4. 后端 API 方案

| 候选 | 优点 | 主要代价 | 结论 |
|---|---|---|---|
| **FastAPI** | 类型驱动请求校验、OpenAPI、依赖覆盖、HTTPX/TestClient 测试成熟；Python 版本与项目一致 | 引入 Starlette、Pydantic、Uvicorn；同步核心需显式移出事件循环 | **选择** |
| Flask | 稳定、简单、生态成熟 | 类型校验、统一 schema、OpenAPI 和 async 边界需要额外组合 | 不选，额外手工契约没有收益 |
| Litestar | 类型化 ASGI、依赖注入和 OpenAPI 能力完整 | 对当前规模没有相对 FastAPI 的必要优势，团队学习与示例覆盖较少 | 保留替代，不作为基线 |
| Streamlit | 全 Python、原型速度快 | UI 状态与 Python 脚本执行模型耦合，不形成清晰的独立 API/前端边界 | 不选主架构 |
| Gradio | AI demo 与聊天控件开箱即用 | 界面和服务框架耦合，定制任务状态、错误契约与运维界面约束更强 | 适合 demo，不选主架构 |
| Chainlit | 对话流程开发快 | 专用于聊天；官方已转为社区维护，未来维护承诺更弱 | 不选 |
| Open WebUI | 功能覆盖认证、RAG、插件和多模型平台 | 体量和功能远超范围；定制许可与品牌条款需要额外评审 | 不引入平台级依赖 |

FastAPI 官方 Docker 指南建议从官方 Python 基础镜像构建、先复制依赖文件利用缓存、使用
exec 形式启动命令，并在典型容器编排中保持每容器一个应用进程。这与 Compose 的服务隔离
和当前同步 Python 核心吻合。

**结论**：FastAPI 只作为 transport 和 composition 层。同步问答通过受限线程执行，长时间构图
交给独立 worker。Pydantic schema 不进入 `models.py`。

## 5. 前端方案

| 候选 | 运行体量 | 模块边界 | 测试与类型 | 结论 |
|---|---|---|---|---|
| **Preact + TypeScript + Vite** | 小 | 独立静态应用，通过 OpenAPI 调用 API | TypeScript strict、Vitest 和 Testing Library | **选择** |
| React + TypeScript + Vite | 中 | 清晰 | 工具最成熟 | 能力超出当前小型界面，运行体量更大 |
| htmx + 服务端模板 | 最小 | 页面渲染与后端耦合 | 可测，但契约通常偏 HTML fragment | 适合单体，不符合前后端独立目标 |
| Streamlit/Gradio 前端 | 框架决定 | 与 Python 运行时耦合 | 框架测试和定制边界较强 | 同后端结论，不选 |

Vite 官方模板直接支持 `preact-ts`，生产构建可在多阶段镜像的 Node 阶段完成。最终镜像只保留
静态文件和 Nginx，不携带 Node、npm cache 或源码。Preact 的 API 与 React 接近，后续组件生态
不足时可评估切换，但 P0 不需要路由器或大型状态管理库。

**结论**：使用 Preact hooks 和小型 typed API client。问答与图谱状态使用两个视图，不引入
Redux、UI component suite 或运行时 CSS framework。

## 6. 长任务与队列方案

### 6.1 为什么不能使用 API BackgroundTasks

FastAPI `BackgroundTasks` 与 API 进程同生命周期，适合请求结束后的轻量工作。构图可能持续数分钟，
包含并发外部调用和文件发布。API 容器重启会失去进程内任务，无法提供可靠排队、任务 ID、重试、
heartbeat 和失败注册表，因此不符合需求。

### 6.2 候选对比

| 候选 | 额外服务 | 任务状态与恢复 | 复杂度 | 结论 |
|---|---:|---|---|---|
| **RQ + Valkey** | 1 | queued/started/finished/failed registry、heartbeat、timeout、retry、result TTL | 低到中 | **选择** |
| Huey + SQLite | 0 | 轻量、支持 retry/result/lock；单文件部署简单 | 最低 | crash 恢复和多进程运维可见性不如 RQ 明确 |
| Huey + Redis/Valkey | 1 | 比 SQLite 更适合多进程 | 中 | 相同服务成本下，RQ 的状态模型更直接 |
| Dramatiq + broker | 1 | 成熟的 actor、retry 和中间件 | 中到高 | 当前只有一种长任务，能力和 LGPL 评审成本无必要 |

RQ 官方文档明确支持 Redis `>=5` 或 Valkey `>=7.2`，并提供 Queue、Job、Worker、Execution、Result
概念以及 retry。Valkey 采用 BSD-3-Clause，由 Linux Foundation 开放社区维护，并提供社区维护的
官方容器镜像。相比 SQLite 队列，多一个约 20 MiB 级 Alpine 容器换来更清楚的跨进程状态、
heartbeat、注册表和后续扩展路径，符合“可靠优先、仍然轻量”的目标。

RQ 默认任务序列化涉及 Python pickle。pickle 不适用于不可信输入，因此设计必须满足：

- API 与 worker 显式使用 `JSONSerializer`，队列中不保存 pickle payload。
- Valkey 只在内部网络监听，不发布端口。
- API 不接受函数名、模块名、序列化对象或任意任务参数。
- API 只 enqueue 固定服务端函数和已验证的原始值，当前构图任务甚至不需要客户端 payload。
- API 返回的失败内容经过映射和脱敏，不直接暴露 RQ traceback。

**结论**：选择 RQ + Valkey。Huey + SQLite 是最小容器数备选；只有在明确接受较弱的任务运维
语义时才切换。

## 7. 静态服务、代理与编排

| 方案 | 评价 | 结论 |
|---|---|---|
| Nginx 提供静态资源并代理 `/api/` | 成熟、运行镜像小、同源、职责清晰 | **选择** |
| FastAPI 同时提供静态资源 | 少一个服务，但混合前端发布与 API 生命周期 | 不选 |
| 单容器 supervisor 启动前后端和 worker | 表面容器少，但健康、日志、重启和资源边界混合 | 不选 |

Docker 官方资料强调：

- 多阶段构建只把需要的产物复制到最终镜像。
- 容器应关注单一职责，避免不必要包，使用非 root 用户并锁定基础镜像。
- Compose 的短 `depends_on` 只保证启动顺序；需要等待依赖健康时必须使用 healthcheck 和
  `condition: service_healthy`。

**结论**：四个服务、两个应用镜像。`api` 与 `worker` 复用后端镜像，`web` 使用前端生产镜像，
`queue` 使用 Valkey 官方 Alpine 镜像。只有 `web` 发布回环地址端口。

## 8. 图存储方案

| 后端 | Web 适用性 | 并发约束 | 决策 |
|---|---|---|---|
| JSON | 本地学习和小数据默认 | 一个构图 worker；API 每次打开最新快照 | P0 默认 |
| Neo4j | 较大数据、数据库查询和外部部署 | 由 Neo4j 事务与实例负责 | P0 可选连接，不内置容器 |
| memory | 单进程测试和实验 | API 与 worker 不能共享 | Web 启动时拒绝 |

JSON 的目标文件原子替换只能防止读到半文件，不能解决两个 writer 的 lost update。因此方案同时
使用队列互斥和一个构图 worker。API 不长期持有 `JsonGraphStore`，否则会继续查询构造时加载的
旧内存快照。

## 9. 最终推荐

```text
Browser
  -> Nginx + Preact static assets
       -> /api/* -> FastAPI
                       -> existing Graph RAG core
                       -> JSON or external Neo4j
                       -> RQ -> Valkey -> worker -> existing build pipeline
```

推荐方案在轻量性和可靠性之间的关键取舍是：

- 使用独立 Valkey 容器，而不是进程内/SQLite background task，以换取可靠任务状态。
- 使用小型 Preact 静态前端，而不是集成式 AI 平台，以保持 API 契约和模块独立。
- 使用 Nginx 同源代理，而不是开放 API 端口和 CORS，以缩小默认攻击面。
- 保留 JSON 零数据库路径，同时明确单 writer；需要并发数据库语义时使用 Neo4j。

## 10. 重新评估触发条件

出现以下任一条件时，应重新评估而不是直接扩展当前基线：

- 需要多个构图 worker、跨主机 worker 或严格一次执行语义。
- 需要公网、多用户、配额、审计或权限隔离。
- 问答延迟需要流式返回，或同步 HTTP 超时无法接受。
- JSON 图谱规模导致每请求加载成本超过性能目标。
- 前端需要大型生态中 Preact 兼容层无法支持的组件。
- 需要任务工作流、定时调度、任务依赖图或复杂优先级。

## 11. 官方资料

### API 与界面

- [FastAPI Docker 部署](https://fastapi.tiangolo.com/deployment/docker/)
- [FastAPI 特性与 OpenAPI](https://fastapi.tiangolo.com/features/)
- [FastAPI 测试](https://fastapi.tiangolo.com/tutorial/testing/)
- [FastAPI BackgroundTasks 说明](https://fastapi.tiangolo.com/tutorial/background-tasks/)
- [Litestar 官方仓库](https://github.com/litestar-org/litestar)
- [Streamlit 官方仓库](https://github.com/streamlit/streamlit)
- [Gradio 官方仓库](https://github.com/gradio-app/gradio)
- [Chainlit 官方仓库与维护说明](https://github.com/Chainlit/chainlit)
- [Open WebUI 官方仓库](https://github.com/open-webui/open-webui)
- [Open WebUI 许可](https://github.com/open-webui/open-webui/blob/main/LICENSE)
- [Preact 官方文档](https://preactjs.com/)
- [Vite 官方指南](https://vite.dev/guide/)
- [htmx 官方文档](https://htmx.org/docs/)

### 队列与容器

- [RQ 官方文档](https://python-rq.org/)
- [RQ Job 文档](https://python-rq.org/docs/jobs/)
- [Huey 官方文档](https://huey.readthedocs.io/)
- [Dramatiq 官方文档](https://dramatiq.io/)
- [Valkey 官方仓库](https://github.com/valkey-io/valkey)
- [Valkey BSD-3-Clause 许可](https://github.com/valkey-io/valkey/blob/unstable/COPYING)
- [Valkey 官方容器仓库](https://github.com/valkey-io/valkey-container)
- [Docker 多阶段构建](https://docs.docker.com/build/building/multi-stage/)
- [Docker 构建最佳实践](https://docs.docker.com/build/building/best-practices/)
- [Compose 启动顺序与健康条件](https://docs.docker.com/compose/how-tos/startup-order/)
