# Web 运行手册

## 1. 准备

需要 Docker Engine 或 Docker Desktop，并支持 `docker compose ... --wait`。从项目根目录执行：

```bash
cp .env.example .env
mkdir -p data/output
cp examples/ai_copyright_sample.csv data/output/ai_copyright_dataset.csv
```

在 `.env` 中至少设置：

```dotenv
GLM_API_KEY=your-key
EXTRACTION_MODEL=glm-4.7-flash
QUERY_MODEL=glm-4.7
GRAPH_BACKEND=json
```

数据集必须包含项目 CSV loader 支持的正文和来源字段。默认输入、图谱和队列数据分别位于：

```text
data/output/ai_copyright_dataset.csv
data/output/graph.json
Docker named volume: nanographrag_queue-data
```

Linux 原生 Docker 上，worker 以 UID/GID `10001:10001` 运行。若 `data/` 不可写，应优先用
ACL 授予该 UID 写权限，例如 `sudo setfacl -Rm u:10001:rwx data`，不要使用全局 `777`。
Docker Desktop 通常不需要额外处理。

## 2. 启动与停止

```bash
docker compose up --build --detach --wait
docker compose ps
```

Web 地址为 [http://127.0.0.1:8080](http://127.0.0.1:8080)，OpenAPI 文档位于
[http://127.0.0.1:8080/api/docs](http://127.0.0.1:8080/api/docs)。页面启动不要求密钥和数据
全部就绪；readiness 会显示每项能力，具体操作在缺失依赖时返回稳定错误码。

```bash
docker compose down
```

`down` 保留图谱文件和 queue volume。`docker compose down -v` 会删除任务元数据，仅应在明确
重置环境时使用。

## 3. 工作流

1. “图谱与构建”读取图谱统计和当前活动任务。
2. “构建或更新图谱”只提交服务器配置的 `WEB_BUILD_INPUT`，浏览器不能传文件路径。
3. API 获取 Valkey 互斥锁并入队；worker 串行抽取，页面按 job ID 恢复和轮询状态。
4. JSON 构建成功后原子替换 `GRAPH_FILE`；失败时旧图保持不变。
5. “图谱问答”创建最新 store，检索有限子图，再由查询模型生成回答和来源。

构图与问答会调用模型并产生费用。先用小型样例确认模型权限、配额和本体输出质量。

## 4. Web 配置

| 变量 | 默认值 | 说明 |
|---|---:|---|
| `WEB_BIND_ADDRESS` | `127.0.0.1` | 宿主机绑定地址 |
| `WEB_PORT` | `8080` | Web 唯一公开端口 |
| `WEB_BUILD_INPUT` | `data/output/ai_copyright_dataset.csv` | worker 固定输入，客户端不可覆盖 |
| `WEB_QUESTION_MAX_LENGTH` | `2000` | 问题字符上限 |
| `WEB_QUESTION_CONCURRENCY` | `2` | 单 API 进程并发问答上限 |
| `WEB_QUESTION_TIMEOUT_SECONDS` | `420` | `0.1..420` 秒；不得超过内置代理边界 |
| `BUILD_JOB_TIMEOUT_SECONDS` | `3600` | 单次构图任务超时 |
| `BUILD_JOB_RESULT_TTL_SECONDS` | `86400` | job 结果保留秒数 |
| `BUILD_LOCK_TTL_SECONDS` | `3660` | 构图锁 TTL，必须大于 job timeout |
| `BUILD_JOB_MAX_RETRIES` | `0` | 整体任务瞬时失败重试数 |
| `WEB_LOG_LEVEL` | `INFO` | API 与 worker 日志级别 |

`QUEUE_URL` 在 Compose 中固定为内部 `redis://queue:6379/0`。其余模型、分块、检索和 Neo4j
变量沿用 [`.env.example`](../../.env.example)，进程环境变量优先于文件默认值。

## 5. 运维检查

```bash
docker compose ps
docker compose logs --follow api worker
curl -fsS http://127.0.0.1:8080/api/v1/health/live
curl -sS http://127.0.0.1:8080/api/v1/health/ready
curl -fsS http://127.0.0.1:8080/api/v1/graph
```

- `live` 只判断 API 进程存活。
- `ready` 检查模型配置、队列、数据目录、构图输入和后端支持；降级时返回 `503` 及完整 checks。
- `graph` 独立报告 `absent | empty | ready | error`，不因 queue 暂时失败而隐藏旧图。

升级前先保留 `data/` 和 queue volume；镜像升级后执行 `docker compose up --build --detach --wait`。
不要横向扩展 JSON worker，否则会破坏单写者约束。

## 6. Neo4j

将 `GRAPH_BACKEND=neo4j` 并配置 `NEO4J_URI`、用户名、密码和数据库。Compose 不启动 Neo4j；
目标必须能从容器网络访问。Docker Desktop 可使用 `host.docker.internal`，Linux Compose 已映射
该主机名到 host gateway。Neo4j 构建采用 upsert，不删除已不在输入中的历史节点。

## 7. 故障排查

| 现象 | 检查 | 处理 |
|---|---|---|
| 页面无法打开 | `docker compose ps`、`web` 日志 | 检查 `WEB_PORT` 占用及 API health |
| `model_configured=false` | `.env` 的 `GLM_API_KEY` | 更新配置并重建/重启 API 与 worker |
| `build_input_available=false` | `WEB_BUILD_INPUT` 与 `data/` 挂载 | 放置 CSV，路径相对项目根目录 |
| worker 写入失败 | worker 日志、`data/` 权限 | 为 UID 10001 授予最小写权限 |
| `BUILD_ALREADY_ACTIVE` | 图谱页活动 job | 等待终态；崩溃锁会按 TTL 回收 |
| `MODEL_TIMEOUT` / upstream error | API/worker 日志、模型服务 | 检查网络、模型权限、配额和有限超时 |
| `availability=error` | `GRAPH_FILE` 格式与权限 | 保留损坏文件用于诊断，再从数据集重建 |

默认部署面向可信本机用户。公开到局域网或互联网前，必须在外部增加 TLS、认证、授权、速率
限制和审计；仅把 `WEB_BIND_ADDRESS` 改为 `0.0.0.0` 不构成安全部署。
