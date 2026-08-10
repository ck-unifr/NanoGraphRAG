# Web 与 Docker 启动模块技术设计

| 属性 | 值 |
|---|---|
| 状态 | 已实现并验证 |
| 版本 | 1.1 |
| 日期 | 2026-08-10 |
| 依赖文档 | [需求规格](requirements.md)、[技术调研](research.md) |

## 1. 设计原则

1. **核心唯一**：Web、CLI 和 notebook 最终复用同一领域模型与 pipeline。
2. **长任务隔离**：构图由独立 worker 执行，API 只入队和查询状态。
3. **默认降权**：只有 Web 发布回环端口，内部组件不可从宿主机直接访问。
4. **可诊断启动**：模型密钥或数据集缺失不阻止诊断 UI 启动，具体操作按能力失败。
5. **一致快照**：JSON 读者只能看到旧完整图或新完整图，构图失败保留旧图。
6. **有限资源**：单 API 进程、单构图 worker、有限问答线程、有限超时和保留期。
7. **测试先行**：每个外部行为先有失败测试，外部服务均可被 fake 替换。

## 2. 总体架构

```mermaid
flowchart LR
    B[Browser] -->|127.0.0.1:8080| W[Nginx + Preact]
    W -->|same-origin /api/*| A[FastAPI API]

    A -->|sync, bounded thread| QA[QuestionAnsweringPipeline]
    A -->|enqueue / inspect| V[(Valkey)]
    V -->|RQ job| R[RQ Worker]
    R --> GB[GraphBuildPipeline]

    QA --> ES[Extraction model]
    QA --> QM[Query model]
    GB --> ES

    A -->|fresh read per request| J[(JSON graph)]
    R -->|staged atomic publish| J
    A -. optional .-> N[(External Neo4j)]
    R -. optional .-> N

    D[(Configured CSV)] --> R
```

### 2.1 容器拓扑

```mermaid
flowchart TB
    subgraph host[Host]
        P[127.0.0.1:8080]
        DATA[./data]
    end

    subgraph compose[Compose private network]
        WEB[web\nNginx]
        API[api\nFastAPI/Uvicorn]
        WORKER[worker\nRQ]
        QUEUE[queue\nValkey]
        QVOL[(queue-data)]
    end

    P --> WEB
    WEB --> API
    API --> QUEUE
    WORKER --> QUEUE
    QUEUE --> QVOL
    API -->|read-only mount| DATA
    WORKER -->|read-write mount| DATA
```

只构建两个应用镜像：

- `nanographrag-backend`：API 和 worker 共用，入口命令不同。
- `nanographrag-web`：Node builder 生成前端，Nginx runtime 提供静态资源与代理。

Valkey 使用社区官方 Alpine 镜像和 named volume，不自行构建。

## 3. 组件职责

| 组件 | 职责 | 明确不负责 |
|---|---|---|
| Nginx | 静态资源、SPA fallback、安全响应头、请求体上限、`/api/` 代理 | 认证、业务校验、任务状态 |
| Preact | 操作界面、typed API client、可取消请求、有限轮询、状态展示 | 保存 secret、决定服务端路径、执行业务逻辑 |
| FastAPI | schema 校验、错误映射、请求 ID、能力检查、用例编排、入队 | 执行构图、持久化浏览器状态、复制核心算法 |
| RQ adapter | 固定任务入队、状态规范化、结果/失败脱敏、构图互斥 | 接收任意函数或用户序列化数据 |
| Worker | 执行构图、管理 staging、发布快照、记录 job 事件 | 提供 HTTP、同时执行多个构图任务 |
| Valkey | 任务队列、job 元数据、互斥锁 | 存储知识图谱、公开网络访问 |
| 核心 package | 加载、切分、抽取、图写入、检索、答案生成 | HTTP、RQ、前端或容器知识 |

## 4. 请求流程

### 4.1 问答时序

```mermaid
sequenceDiagram
    participant U as Browser
    participant A as FastAPI
    participant S as Question service
    participant G as GraphStore
    participant L as GLM

    U->>A: POST /api/v1/questions
    A->>A: validate body + acquire semaphore
    A->>S: run in bounded thread
    S->>G: create fresh store
    S->>G: stats / retrieve
    alt graph absent or empty
        S-->>A: GRAPH_NOT_READY
    else graph ready
        S->>L: analyze query with extraction model
        S->>G: bounded neighborhood
        S->>L: generate with query model
        S-->>A: Answer + sources + context stats
    end
    S->>G: close
    A-->>U: response + X-Request-ID
```

设计约束：

- 同步核心通过 AnyIO 线程桥接运行，不能阻塞 ASGI event loop。
- 单 API 进程维护一个非阻塞并发门。门已满时立即返回 `429`，不建立无界等待队列。
- 每次请求创建并关闭 graph store。JSON 因此会重新加载 worker 最新发布的文件。
- HTTP 取消不会强行终止正在执行的 Python 线程；模型客户端超时是最终资源边界。
- 问答失败不重试完整请求，避免重复计费；模型 client 仍使用现有有限重试策略。

### 4.2 构图时序

```mermaid
sequenceDiagram
    participant U as Browser
    participant A as FastAPI
    participant V as Valkey
    participant R as RQ Worker
    participant T as Target graph

    U->>A: POST /api/v1/builds (no body)
    A->>V: SET build lock job_id NX EX ttl
    alt another active build
        A-->>U: 409 BUILD_ALREADY_ACTIVE
    else lock acquired
        A->>V: enqueue fixed build function(job_id)
        A-->>U: 202 queued + status_url
    end

    R->>V: dequeue job / heartbeat
    R->>R: validate config and configured CSV
    R->>R: extract into staging graph
    alt JSON build succeeds
        R->>T: atomic replace staging -> target
        R->>V: store sanitized BuildReport
    else build fails
        R->>R: delete staging; keep target unchanged
        R->>V: store classified failure
    end
    R->>V: release owned lock at terminal state
    U->>A: GET /api/v1/builds/{job_id}
    A->>V: normalize status/result
    A-->>U: terminal status
```

### 4.3 构图互斥

API 在生成 job UUID 后使用 Valkey 原子 `SET key job_id NX EX ttl` 获取锁：

1. enqueue 失败时只在 value 仍等于本 job ID 时删除锁。
2. worker 只处理固定 queue 和固定函数，开始后校验锁所有者并续期。
3. 成功、不可重试失败或取消进入 terminal 状态后，使用 compare-and-delete 释放锁。
4. RQ retry 等待期间锁保持；不能在每次函数异常的 `finally` 中无条件释放。
5. worker 硬退出时锁最终由 TTL 回收。TTL 必须大于 job timeout 与关闭宽限之和。
6. API 发现锁引用不存在或已 terminal 的 job 时执行受测试保护的 reconciliation。

锁只防止并发构图，不提供 exactly-once。领域 ID、staging publish 和 Neo4j upsert 保证安全重试。

## 5. JSON 与 Neo4j 一致性

### 5.1 JSON 发布协议

worker 不直接向目标 `graph.json` 构图：

1. 在目标文件同一目录生成不可预测的 staging 路径，确保后续 rename 位于同一文件系统。
2. 创建新的 `JsonGraphStore(staging_path)`，让 pipeline 构建完整新快照。
3. pipeline 成功并关闭 store 后，验证 staging 文件格式版本和实体数。
4. 将 staging 文件 `fsync`，再用 `os.replace` 发布到目标路径；支持时同步父目录。
5. 任一步失败都删除 staging，目标文件保持字节不变。

结果是读者只会打开旧文件或新文件。API 不跨请求缓存 JSON store，规避内存快照陈旧。

该 Web 语义是用配置数据集生成新的 JSON 快照。现有 CLI 的幂等 upsert 行为保持不变。

### 5.2 Neo4j 更新协议

Neo4j 使用现有 `GraphBuildPipeline` 和 `Neo4jGraphStore.write()`：所有 chunk 先完成抽取，再将组合
fragment 交给单次 store 写入。数据库 adapter 继续使用参数化 Cypher 和事务。

Neo4j P0 是 upsert，不删除数据集中已消失的历史实体。前端必须显示“构建/更新”，文档不能把它
描述为全量重建。需要 replace 语义时，应另行设计版本化图或数据库级 swap。

### 5.3 memory 后端

API 与 worker 是不同进程，memory store 无法共享且容器重启即丢失。Web 配置验证必须以
`WEB_UNSUPPORTED_GRAPH_BACKEND` 拒绝 `GRAPH_BACKEND=memory`，不做隐式降级。

## 6. API 设计

### 6.1 通用约定

- JSON 使用 UTF-8；时间使用 UTC ISO 8601。
- Pydantic schema 配置 `extra="forbid"`，未知字段返回统一校验错误。
- 所有业务响应包含 `X-Request-ID`；合法入站 ID 可沿用，否则生成 UUID。
- API 不返回绝对服务器路径、provider 原始响应、traceback 或 secret。
- 成功 payload 使用 snake_case，与 Python/OpenAPI 保持一致。
- `/api/docs` 和 `/api/openapi.json` 固定，不受前端路由影响。

### 6.2 错误 envelope

```json
{
  "error": {
    "code": "GRAPH_NOT_READY",
    "message": "知识图谱尚不可用，请先完成构建。",
    "request_id": "8c91b416-293f-4ae5-88cb-5f8261f7c632",
    "retryable": false,
    "details": null
  }
}
```

`details` 只能包含白名单字段，例如活动 job ID 或字段校验位置。生产响应不包含异常类名。

### 6.3 健康检查

`GET /api/v1/health/live`

```json
{"status": "alive"}
```

- 只检查 API event loop，不访问文件、Valkey、Neo4j 或 GLM。
- Compose 的 API healthcheck 使用此端点，使配置错误时诊断 UI 仍能启动。

`GET /api/v1/health/ready`

```json
{
  "status": "ready",
  "checks": {
    "model_configured": true,
    "queue_reachable": true,
    "data_directory_readable": true,
    "build_input_available": true,
    "graph_backend_supported": true
  }
}
```

- 全部必需能力可用时返回 `200`；缺失时返回 `503` 和 `status=degraded`。
- 只检查本地配置是否存在，不向 GLM 发请求。
- 前端即使收到 `503` 也展示 checks，不跳到通用错误页。

### 6.4 图谱状态

`GET /api/v1/graph`

```json
{
  "availability": "ready",
  "backend": "json",
  "entity_count": 38,
  "relationship_count": 47,
  "active_build": {
    "job_id": "c98cf970-40f2-4ec5-b94b-60f753786481",
    "status": "running"
  }
}
```

- `availability`: `absent | empty | ready | error`。
- `active_build` 可为 `null`。旧图可查询且新任务运行时，availability 仍为 `ready`。
- 损坏 JSON 返回 `200` + `availability=error` 及安全 error code，便于状态页渲染；真正未处理的 I/O
  失败返回统一 `500`。

### 6.5 问答

`POST /api/v1/questions`

```json
{"question": "生成式 AI 训练数据涉及哪些版权风险？"}
```

成功 `200`：

```json
{
  "question": "生成式 AI 训练数据涉及哪些版权风险？",
  "answer": "...",
  "sources": ["https://example.org/source"],
  "context": {
    "entity_count": 8,
    "relationship_count": 10,
    "truncated": false
  }
}
```

| 条件 | HTTP | code | retryable |
|---|---:|---|---|
| body/长度错误 | 422 | `VALIDATION_ERROR` | false |
| model 配置缺失 | 503 | `CONFIG_NOT_READY` | false |
| 图不存在、为空或损坏 | 409 | `GRAPH_NOT_READY` | false |
| 并发门已满 | 429 | `QUESTION_CAPACITY_EXCEEDED` | true |
| provider 限流/暂时失败 | 502 | `MODEL_UPSTREAM_ERROR` | true |
| provider 超时 | 504 | `MODEL_TIMEOUT` | true |
| provider 返回无效结构 | 502 | `MODEL_INVALID_RESPONSE` | false |

### 6.6 构图

`POST /api/v1/builds` 不接受 body。成功 `202`：

```json
{
  "job_id": "c98cf970-40f2-4ec5-b94b-60f753786481",
  "status": "queued",
  "status_url": "/api/v1/builds/c98cf970-40f2-4ec5-b94b-60f753786481"
}
```

已存在活动任务返回 `409 BUILD_ALREADY_ACTIVE`，`details` 只包含 `active_job_id`。

`GET /api/v1/builds/{job_id}`：

```json
{
  "job_id": "c98cf970-40f2-4ec5-b94b-60f753786481",
  "status": "succeeded",
  "created_at": "2026-08-10T08:00:00Z",
  "started_at": "2026-08-10T08:00:02Z",
  "finished_at": "2026-08-10T08:03:12Z",
  "attempt": 1,
  "report": {
    "document_count": 20,
    "chunk_count": 51,
    "successful_chunks": 49,
    "failed_chunks": 2,
    "entity_count": 38,
    "relationship_count": 47,
    "warnings": ["2 个文本块抽取失败"]
  },
  "error": null
}
```

- RQ 内部状态统一映射为 `queued | running | succeeded | failed | canceled | unknown`。
- job 不存在或结果已过期返回 `404 BUILD_NOT_FOUND`。
- 模型临时故障在有限重试耗尽后返回 `BUILD_UPSTREAM_ERROR` 且 `retryable=true`。
- chunk 原始异常最多在服务日志中出现；API 只返回聚合、截断和脱敏 warning。

## 7. 状态模型

### 7.1 构图状态机

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> running
    queued --> canceled
    running --> queued: classified retry
    running --> succeeded
    running --> failed
    running --> canceled
    queued --> failed: queue/timeout reconciliation
    succeeded --> [*]
    failed --> [*]
    canceled --> [*]
```

`unknown` 是 adapter 对无法识别/不一致状态的保守映射，不是正常业务迁移。出现时记录告警，且不能
释放另一个 job 持有的锁。

### 7.2 前端状态

- 初始加载：并行获取 readiness 与 graph；每个区域独立显示失败。
- 问答：`idle -> submitting -> success | error`，新请求取消旧的浏览器 fetch。
- 构图：`idle -> creating -> queued/running -> succeeded/failed/canceled`。
- 活动任务每 2 秒轮询，后台页面降低频率；terminal、unmount 和 abort 时清理 timer。
- 网络断开使用有限退避，不改变服务端 job 状态；恢复后按 job ID 继续查询。

## 8. 配置设计

现有变量保持不变。新增变量由 `AppConfig.from_env()` 在组合边界解析，业务模块不调用
`os.environ`。

| 变量 | 默认值 | 所有者 | 校验/说明 |
|---|---|---|---|
| `WEB_BIND_ADDRESS` | `127.0.0.1` | Compose | 只用于宿主端口映射 |
| `WEB_PORT` | `8080` | Compose | `1..65535` |
| `WEB_BUILD_INPUT` | `data/output/ai_copyright_dataset.csv` | worker | 仅 operator 配置，客户端不可覆盖 |
| `WEB_QUESTION_MAX_LENGTH` | `2000` | API | 正整数 |
| `WEB_QUESTION_CONCURRENCY` | `2` | API | 正整数；单 API 进程内生效 |
| `WEB_QUESTION_TIMEOUT_SECONDS` | `420` | API | `0.1..420` 秒；代理为 430 秒，保留响应收尾余量 |
| `QUEUE_URL` | `redis://queue:6379/0` | API/worker | 日志中必须脱敏 |
| `BUILD_JOB_TIMEOUT_SECONDS` | `3600` | worker | 正整数 |
| `BUILD_JOB_RESULT_TTL_SECONDS` | `86400` | queue adapter | 非负整数；0 表示按明确策略处理，不隐式永久保存 |
| `BUILD_LOCK_TTL_SECONDS` | `3660` | queue adapter | 必须大于 job timeout + shutdown grace |
| `BUILD_JOB_MAX_RETRIES` | `0` | queue adapter | 全任务重试默认关闭；模型内部已有有限重试 |
| `WEB_LOG_LEVEL` | `INFO` | API/worker | 枚举校验 |

`.env.example` 只放安全默认值和空 secret。前端不读取 `.env`，API base 固定使用相对路径 `/api`。

## 9. Docker 设计

### 9.1 后端镜像

多阶段 `docker/backend.Dockerfile`：

1. 使用已验证且锁 digest 的 `python:3.12-slim` builder。
2. 先复制 `pyproject.toml`、lock/constraint 和构建元数据，再安装构建依赖，利用 layer cache。
3. 构建 wheel，并使用锁定约束安装 `.[web]` 到隔离前缀。
4. runtime 从干净的同系列 slim 镜像开始，只复制运行依赖和 wheel 产物。
5. 创建固定非 root UID/GID，工作目录 `/app`，使用 exec-form command。
6. 不复制 `.env`、tests、notebooks、`.git`、本地 data、cache 或编译工具。

API 命令使用一个 Uvicorn worker。worker 使用同一镜像运行一个 RQ worker，Compose 不允许在 JSON
模式下 scale worker。

### 9.2 前端镜像

`docker/frontend.Dockerfile`：

1. 锁 digest 的 Node LTS builder，先复制 `package.json` 和 lockfile，执行 `npm ci`。
2. 复制前端源码，执行 typecheck/test 之外的 production build；CI 在镜像构建前单独运行测试。
3. 最终阶段使用锁定 Nginx Alpine 镜像，只复制 `dist/` 和受版本控制的 `nginx.conf`。
4. 调整 Nginx 为非 root 监听容器内高位端口，并为必要临时目录提供 tmpfs 或可写目录。

Nginx 至少配置 CSP、`X-Content-Type-Options`、`Referrer-Policy`、静态资源 immutable cache、
`index.html` no-cache、API proxy timeout 和小请求体上限。

### 9.3 Compose

| 服务 | 端口 | 挂载 | 依赖 |
|---|---|---|---|
| `web` | `${WEB_BIND_ADDRESS}:${WEB_PORT}:8080` | 无业务数据 | API live/healthy |
| `api` | 仅内部 8000 | `./data:/app/data:ro` | queue started；队列异常允许降级启动 |
| `worker` | 无 | `./data:/app/data:rw` | queue healthy |
| `queue` | 仅内部 6379 | `queue-data` named volume | 无 |

- Valkey 开启持久化配置，Compose `down` 不删除 named volume；只有明确执行 `down -v` 才删除。
- 服务使用 `restart: unless-stopped`，drop 不需要的 capabilities，并设置 `no-new-privileges`。
- 能兼容的服务使用 read-only root filesystem 和 tmpfs；所有约束必须通过真实镜像测试，不能只写配置。
- API healthcheck 使用 live；worker/queue/web 各有无外网依赖的本地 healthcheck。
- Compose 不包含真实 secret 默认值，不使用 `latest` tag。

## 10. 后端模块边界

建议新增以下轻量 package：

```text
src/nanographrag/web/
├── __init__.py          # package boundary only
├── api.py               # versioned routes; no business implementation
├── app.py               # app factory, lifespan, middleware, handlers
├── dependencies.py      # request/service composition and test overrides
├── errors.py            # stable error codes and safe mapping
├── jobs.py              # RQ/Valkey adapter, lock and status normalization
├── schemas.py           # Pydantic request/response transport models
├── services.py          # question, graph status and build use cases
└── tasks.py             # importable fixed RQ task and JSON staging publish
```

规则：

- route 只做 HTTP 映射；service 返回 typed result 或 domain-specific web error。
- `jobs.py` 隔离 RQ，使 service 单元测试使用 in-memory fake queue，而不是 mock 深层 RQ internals。
- `tasks.py` 复用 `GraphBuildPipeline`；不调用 CLI main，也不解析 argparse。
- app factory 接收显式 settings/services，生产入口才读取 `.env`。
- optional Web 依赖未安装时，导入 `nanographrag` 和运行现有 CLI 不触发 FastAPI/RQ import。

## 11. 前端模块边界

```text
frontend/
├── package.json
├── package-lock.json
├── tsconfig.json
├── vite.config.ts
├── vitest.config.ts
├── index.html
└── src/
    ├── app.tsx
    ├── main.tsx
    ├── api/client.ts
    ├── api/types.ts
    ├── components/StatusView.tsx
    ├── components/QuestionView.tsx
    ├── components/BuildStatus.tsx
    ├── hooks/useBuildPolling.ts
    ├── styles.css
    └── test/setup.ts
```

不在 P0 引入 router、全局状态库、组件套件或 CSS framework。OpenAPI schema 生成/校验
`api/types.ts`，API client 统一处理 request ID、非 2xx、无效 JSON、abort 和网络错误。

## 12. 文件影响清单

以下清单记录本设计对应的实际变更边界。

### 12.1 新增

| 路径 | 用途 |
|---|---|
| `compose.yaml` | 四服务编排、网络、volume、healthcheck 和安全约束 |
| `.dockerignore` | 排除 secret、VCS、cache、测试输出、notebook 和本地数据 |
| `docker/backend.Dockerfile` | API/worker 可复现多阶段镜像 |
| `docker/frontend.Dockerfile` | Preact build + Nginx runtime |
| `docker/nginx.conf` | 静态缓存、安全头和 `/api` 代理 |
| `docker/requirements-web.lock` | Docker 后端传递依赖锁定约束 |
| `src/nanographrag/web/*` | Web transport、用例、队列 adapter 和 worker task |
| `frontend/*` | 独立 Preact/TypeScript 应用与测试 |
| `tests/unit/web/*` | 后端 Web 单元测试 |
| `tests/integration/test_web_queue.py` | 真实 Valkey/RQ 生命周期测试，显式 opt-in |
| `tests/e2e/test_docker_stack.py` | Compose health、静态资源和 API 冒烟，显式 opt-in |
| `.github/workflows/ci.yml` | 无 secret 单元检查、前端 build、镜像 build 和本地冒烟 |

### 12.2 修改

| 路径 | 变更 | 回归控制 |
|---|---|---|
| `pyproject.toml` | 新增 `web` extra、API/worker entry point、test marker | core dependencies 继续为空；package/CLI 测试 |
| `src/nanographrag/config.py` | typed Web/Job settings 与跨字段校验 | 先扩展 config table tests；保留全部默认值 |
| `src/nanographrag/application.py` | 只在确有复用价值时增加 Web composition helper | 现有 factory 和 CLI 行为测试不变 |
| `.env.example` | 增加分组后的安全 Web/queue 默认值 | secret 保持空值 |
| `README.md` | 增加 Docker 快速启动和 Web 文档入口 | 不删除现有本地/CLI/notebook 指南 |
| `docs/architecture.md` | 补充 Web adapter 与容器视图 | 现有核心架构仍为主线 |
| `docs/testing.md` | 增加前端、契约、Docker 测试命令 | 默认 unit 不依赖 Docker/网络 |
| `docs/extending.md` | 说明新增 API/任务/前端 DTO 的扩展边界 | 保持现有 Protocol 扩展方式 |
| `CONTRIBUTING.md` | 增加 Web 质量门和 lockfile 更新规则 | 现有贡献流程不删改 |

### 12.3 不修改

- `models.py` 的领域对象不引入 Pydantic 或 RQ 类型。
- `pipeline.py` 的公开构图/问答行为不为 HTTP 特化。
- notebook 不承担运行时 Web 依赖。
- `notes.md` 和用户本地 `.env` 不读取、不修改、不提交。

## 13. TDD 方案

### 13.1 测试层次

```text
大量：纯单元测试（config, service, schema, errors, polling, UI states）
适量：adapter/contract 集成测试（FastAPI, RQ+Valkey, JSON publish）
少量：Docker Compose 冒烟（build, health, proxy, persistence）
可选：真实 GLM / Neo4j（沿用 opt-in）
```

每一功能切片遵循：先提交/运行失败测试，确认失败原因正确；实现最小行为；运行焦点测试；重构；
运行所属模块和全量回归。禁止先实现整个模块后补快照式测试。

### 13.2 后端单元测试矩阵

| 区域 | 必测正常场景 | 必测异常与边界 |
|---|---|---|
| config | 默认值、env 覆盖、相对路径、Web JSON/Neo4j | 非法 int/URL/log level、memory、lock TTL 不足、空 queue URL |
| app factory | routes、OpenAPI、lifespan、dependency override | 可选依赖边界、startup/close 失败、未知异常安全映射 |
| request ID | 生成、合法 ID 透传、日志关联 | 超长/非法 ID 替换、错误响应仍带 ID |
| readiness | 全部 ready、各 capability 独立报告 | key 缺失、queue down、目录不可读、input 缺失、unsupported backend |
| graph status | JSON/Neo4j ready 与计数、active build 并存 | absent、empty、损坏版本、malformed JSON、权限错误、store close |
| question schema | 合法中英文、边界长度 | 空白、超长、额外字段、错误 content type、超大 body |
| question service | 答案、来源去重、context 计数、fresh store | no graph、empty context、provider 限流/超时/无效 JSON、close 异常 |
| capacity | 许可并发、完成后归还 permit | 同时请求超限、客户端取消后后台线程结束前仍占 permit、异常后最终释放 |
| build enqueue | 202、固定函数/queue、TTL 与 job ID | 并发重复、enqueue 失败释放、queue down、恶意 body/路径不可注入 |
| lock | acquire、owned renew/release、terminal reconcile | 非 owner release、TTL 到期、stale/missing/unknown job、竞态双请求 |
| status mapping | RQ 全部已知状态、report 映射 | job 过期、未知状态、traceback 脱敏、损坏 result |
| retry classifier | 临时网络/限流可重试 | validation/config/empty graph/permission 不重试、次数耗尽 |
| JSON staging | 成功发布、旧/新快照、清理 staging | load/extract/write/fsync/replace 各阶段失败，目标字节不变 |
| task | BuildReport success/partial success、resource close | no docs/no chunks/all fail/empty graph/timeout/cancel/close failure |
| error envelope | 每个稳定 code/status/retryable | FastAPI 422、404、method not allowed、unexpected 500 无泄漏 |

使用 fake clock、fake queue、fake graph store 和 fake completion client。单元测试禁止 sleep、网络和真实
subprocess；并发测试使用 barrier/event 确定顺序，避免概率性竞态测试。

### 13.3 前端测试矩阵

| 区域 | 场景 |
|---|---|
| API client | 2xx、统一错误、非 JSON、malformed JSON、network error、abort、request ID |
| 初始状态 | ready、degraded、graph absent/empty/ready/error、一个请求失败不遮蔽另一区域 |
| 问答 | 输入校验、提交禁用、成功、来源有/无、truncated、409、429、502、504、重试操作 |
| 构图 | 创建 202、重复 409、queued/running/succeeded/partial/failed/canceled/not found |
| polling | 立即恢复、固定间隔、有限 backoff、terminal 停止、unmount/abort/hidden 清理 |
| 可访问性 | label、键盘顺序、focus、button name、ARIA live、错误关联、链接安全属性 |
| 响应式布局 | 360 px 与桌面宽度下文本不溢出、控件不重叠、状态值换行 |

UI 测试断言用户可见行为和 API contract，不绑定内部 hook 实现。视觉布局在实现后使用浏览器截图检查，
但像素快照不替代语义测试。

### 13.4 集成与 E2E

1. 启动隔离 Valkey，验证真实 RQ enqueue、worker、result、retry、failure registry 和 TTL。
2. 两个并发 HTTP build 请求验证 Valkey 原子互斥，不使用 fake lock。
3. worker 发布 JSON 时并发循环读取，断言每次都可解析且只出现旧/新 checksum。
4. worker 成功后同一 API 进程的新请求读到新图，不需要 reload。
5. `docker compose config --quiet` 验证变量和 service graph。
6. 构建两个镜像，检查容器用户非 root、secret 不在 layer/context、Node 不在 Web runtime。
7. 无 GLM key 启动 Compose，验证 web、live、degraded readiness、graph status 和 proxy。
8. 通过 app factory 注入 fake model 完成离线构图/问答 workflow；生产入口和镜像不包含 fake 开关。
9. Compose restart 后验证 graph 与 queue volume 持久；测试结束不误删开发者已有 volume。

真实 GLM 和 Neo4j 继续使用现有环境开关，不能成为普通 PR 的必需条件。

### 13.5 质量门

```bash
pytest
pytest --cov=nanographrag --cov-report=term-missing
ruff check src tests scripts
ruff format --check src tests scripts
mypy src/nanographrag

npm ci --prefix frontend
npm run lint --prefix frontend
npm run typecheck --prefix frontend
npm test --prefix frontend
npm run build --prefix frontend

docker compose config --quiet
docker compose build
RUN_DOCKER_INTEGRATION=1 pytest -m docker tests/e2e/test_docker_stack.py
```

实现时按实际 package scripts 校正命令。所有命令必须记录真实结果，不能以静态检查替代镜像启动。

## 14. 实施顺序

### 阶段 0：基线

- 记录当前工作区状态，不覆盖已有 README/notebook/test 修改。
- 运行现有全量 unit、coverage、Ruff、mypy，区分基线问题与新增回归。
- 再次核验依赖版本、许可、基础镜像支持架构和 digest。

### 阶段 1：配置与 API 骨架

- 先写 Web/Job config 失败测试和 app factory/health contract 测试。
- 实现可选 `web` extra、typed config、统一错误和 request ID。
- 运行所有现有 config/application/CLI 测试，确认 core install 未引入依赖。

### 阶段 2：只读状态与问答

- 先覆盖 graph 状态、fresh JSON store、并发门和 provider 错误。
- 实现 graph/question services 与 routes。
- 执行 API contract、pipeline、store 和 CLI 回归。

### 阶段 3：队列与构图

- 先用 fake 写 enqueue/lock/status/staging 测试，再用真实 Valkey 写集成测试。
- 实现固定 task、RQ adapter、互斥、JSON staging 和 Neo4j update 路径。
- 注入每个失败点验证旧图不变、资源关闭和锁回收。

### 阶段 4：前端

- 先写 API client 与状态组件测试，再实现 Preact 界面。
- 生成/验证 OpenAPI 类型，完成可访问性和响应式检查。
- 运行 production build 并记录资源预算。

### 阶段 5：Docker 与文档

- 先写 Compose config/health 冒烟，再完成多阶段镜像和代理配置。
- 验证非 root、权限、信号、持久化、回环绑定、secret 排除和 amd64/arm64 构建能力。
- 更新 README、架构、测试、扩展和贡献文档。

### 阶段 6：最终验证与代码审查

- 运行全部质量门、Docker workflow 和已有可选测试的默认 skip 检查。
- 按本设计的风险表进行 bug/security/reliability review。
- 只在无高/严重问题且验收项均有证据时标记完成。

## 15. 风险登记

| ID | 风险 | 严重度 | 可能性 | 控制与验证 |
|---|---|---:|---:|---|
| R-01 | 两个 JSON writer 造成 lost update | 高 | 中 | 单 worker + Valkey 原子锁；并发入队集成测试 |
| R-02 | API 长期持有 JSON store，构图后仍读旧图 | 高 | 高 | 每请求新 store；同进程更新可见性测试 |
| R-03 | 构图占用 API 或阻塞 event loop | 高 | 高 | RQ 隔离；问答线程桥接；event loop 响应测试 |
| R-04 | worker crash 留下永久构图锁 | 高 | 中 | owner token、TTL、heartbeat/reconcile；故障注入测试 |
| R-05 | RQ pickle 接收不可信负载导致代码执行 | 严重 | 低 | 队列内网、固定函数、无用户 args、端口不发布；API fuzz 测试 |
| R-06 | `.env` 或 key 进入镜像/前端/日志 | 严重 | 中 | `.dockerignore`、runtime injection、日志过滤、image/history/grep 检查 |
| R-07 | 无认证服务被公开到网络 | 严重 | 中 | 默认 loopback；文档警告；Compose 端口断言 |
| R-08 | Linux bind mount UID 导致 worker 无法发布图 | 高 | 中 | 非 root 固定 UID、启动前权限检查、Linux/desktop 冒烟文档 |
| R-09 | 超时与重试叠加造成长等待和重复费用 | 高 | 中 | 跨字段 timeout 校验、默认全 job retry=0、测试调用次数 |
| R-10 | partial extraction 被误显示为完全成功 | 中 | 高 | report/warnings 显示 failed chunks；前端 partial 测试 |
| R-11 | 图已发布但 job terminal metadata 写入失败 | 中 | 低 | 图状态独立于 job；幂等重试与 reconcile；commit-point 故障测试 |
| R-12 | OpenAPI 与前端 DTO 漂移 | 高 | 中 | schema 生成/差异检查；CI contract gate |
| R-13 | 基础镜像或传递依赖不可复现/有漏洞 | 高 | 中 | 版本+digest、lock、最小 runtime、定期升级 PR |
| R-14 | Web 使用 memory backend 导致空图或数据分裂 | 高 | 中 | 配置 fail fast；config/API 测试 |
| R-15 | Valkey volume 损坏或 job 过期导致历史丢失 | 中 | 低 | 持久化、有限 TTL、明确 404；图谱不依赖 queue 存储 |
| R-16 | JSON replace 与 Neo4j upsert 语义被混淆 | 中 | 中 | API/UI 使用“构建/更新”；backend contract 测试和文档 |
| R-17 | 来源 URL 被当作 HTML 注入 | 高 | 低 | 文本渲染、URL 校验、CSP、安全链接属性；前端恶意值测试 |
| R-18 | 轮询 timer 泄漏或形成请求风暴 | 中 | 中 | AbortController、清理、退避、后台降频；fake timer 测试 |
| R-19 | Web 依赖破坏 core 的零依赖安装 | 高 | 中 | optional extra、lazy import、无 extra package/CLI 回归测试 |
| R-20 | JSON 每请求加载在大图上性能退化 | 中 | 中 | 状态性能测量、文档阈值；超阈值迁移 Neo4j |
| R-21 | 未来开放网页采集引入 SSRF | 严重 | 低/P0 无 | P0 不提供接口；后续单独威胁建模 |

## 16. 最终代码审查清单

审查按严重度先报告问题，重点检查：

- 是否存在绕过构图锁、非 owner 解锁、锁 TTL 小于任务 timeout 的路径。
- staging 与目标是否同文件系统；所有异常分支是否关闭 store、删除 staging、保留旧图。
- API 是否在任何 module global 中缓存 JSON store、queue secret 或可变 AppConfig。
- 所有同步 I/O 是否离开 event loop；并发门在取消和异常后是否释放。
- RQ 是否只 enqueue 固定 importable function；用户输入是否可能进入 pickle 或服务器路径。
- provider、RQ、Neo4j 和 Python 异常是否被安全映射，日志和响应是否可能泄露 secret。
- 容器是否实际以非 root 运行；read-only/tmpfs/healthcheck 是否与镜像真实路径兼容。
- `depends_on` 是否使用正确健康语义，且 queue 故障不会阻止诊断 UI。
- Nginx 是否只绑定预期宿主地址，API/Valkey 是否意外 publish，CORS 是否无意放开。
- 前端是否安全处理 URL、错误 body、快速重复点击、卸载和网络恢复。
- OpenAPI、前端 types、README 命令和 Compose 实际行为是否一致。
- 核心 optional dependency、CLI 参数、图格式和 notebook 测试是否存在回归。
- 测试是否真正覆盖失败点和竞态，而不是只覆盖 happy path 或 mock 自身行为。

## 17. 回滚与兼容策略

- Web 是 optional extra 和新增 entry point；回滚镜像/Compose 不要求修改现有图格式。
- JSON 发布继续使用 version 1 payload，CLI 可直接读取 Web 构建的图。
- 部署升级前不自动 clear 图谱，不执行不可逆 migration。
- 回滚时保留 `./data` 与 queue named volume；不要使用 `docker compose down -v`。
- 若新 Web 栈故障，现有 CLI 仍可直接使用相同 `.env` 和图文件。
- 依赖/基础镜像升级单独提交，便于定位并回滚，不与业务功能混合。

## 18. 已确认决定

以下决定已于 2026-08-10 确认：

1. 使用 FastAPI、Preact/Vite、Nginx、RQ 和 Valkey。
2. P0 不含采集、上传、图可视化、认证和内置 Neo4j。
3. 默认仅本机访问；公网部署模板不是本次交付。
4. JSON 使用单 worker 和 staging replace；Neo4j 保留 upsert。

实现保持上述边界；后续改变公开网络、任务并发或图谱发布语义时必须重新评审。
