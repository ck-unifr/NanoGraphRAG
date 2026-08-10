<p align="center">
  <img src="docs/assets/nanographrag-logo.svg" alt="NanoGraphRAG Logo" width="132">
</p>

<h1 align="center">NanoGraphRAG</h1>

<p align="center">
  一个轻量、透明、可运行的 Graph RAG 学习与实践项目
</p>

<p align="center">
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white" alt="Python 3.10+"></a>
  <a href="docs/testing.md"><img src="https://img.shields.io/badge/tests-pytest-0A9EDC?logo=pytest&logoColor=white" alt="pytest"></a>
  <a href="https://neo4j.com/"><img src="https://img.shields.io/badge/Neo4j-optional-018BFF?logo=neo4j&logoColor=white" alt="Neo4j optional"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-F5C518.svg" alt="MIT License"></a>
</p>

NanoGraphRAG 展示一个简单 Graph RAG 系统如何从原始内容逐步构建知识图谱，并围绕问题
检索局部子图、生成带来源的答案。项目同时提供 CLI、Notebook、Web 工作台和 Docker 运行方式，
适合学习核心原理、验证方案和进行小型应用开发。

项目保持核心流程显式可见：默认测试不联网、不调用付费服务；模型、数据源和图存储均可替换。

## 🧠 Graph RAG 是什么

传统 RAG 主要从文本块中寻找与问题语义相近的内容。Graph RAG 先把文本中的实体和关系组织成图，
查询时从相关实体出发检索局部关系网络，再让模型根据这个证据子图回答。

| 对比项 | 传统 RAG | 本项目的 Graph RAG |
|---|---|---|
| 基本检索单元 | 文本块 | 实体、关系和局部子图 |
| 适合的问题 | 内容相似性与事实定位 | 多实体关系、关联路径与结构化证据 |
| 提供给模型的上下文 | 相关文本片段 | 有边界的图证据及其来源 |
| 可解释性 | 查看命中的文本 | 查看种子实体、关系路径和来源 |

本项目实现的是**实体中心的局部 Graph RAG**：

```text
索引：原始内容 -> 文档 -> 文本块 -> 实体与关系 -> 知识图谱
查询：用户问题 -> 种子实体 -> 局部子图 -> 证据上下文 -> 答案与来源
```

向量召回、社区摘要和全局图检索不属于默认流程，可作为后续扩展。完整原理、算法伪代码、
设计取舍和从 0 到 1 的搭建步骤见 [Graph RAG 设计说明](docs/graphrag-design.md)。

## 🧱 项目架构

```mermaid
flowchart LR
    subgraph Indexing[离线索引]
        Source[原始内容] --> Ingest[清洗与分块]
        Ingest --> Extract[知识抽取]
        Extract --> Graph[(知识图谱)]
    end

    subgraph Querying[在线查询]
        Question[用户问题] --> Analyze[问题解析]
        Analyze --> Retrieve[局部子图检索]
        Graph --> Retrieve
        Retrieve --> Context[证据上下文]
        Context --> Answer[答案与来源]
    end
```

### 模块职责

| 图标 | 模块 | 主要职责 | 阶段输出 |
|---:|---|---|---|
| 📥 | 数据采集 | 搜索、抓取、清洗和去重公开内容；该阶段可跳过 | 标准化数据集 |
| ✂️ | 数据摄取 | 校验输入，保留来源信息，并按重叠窗口切分长文档 | 可追踪文本块 |
| 🧩 | 知识抽取 | 按领域本体识别实体与关系，校验模型的结构化结果 | 图数据片段 |
| 🕸️ | 图存储 | 校验关系端点，合并重复知识并持久化图数据 | 一致的知识图谱 |
| 🔎 | 图检索 | 从问题定位种子实体，按深度和数量限制扩展邻域 | 有边界的证据子图 |
| 💬 | 答案生成 | 仅依据证据子图组织回答，并汇总实际使用的来源 | 答案、来源与上下文 |
| 🖥️ | 应用接口 | 通过命令行、Notebook、HTTP API 和 Web 界面提供完整工作流 | 可交互用例 |
| ⚙️ | 运行支撑 | 管理配置、异步构图、容器编排、健康检查和错误边界 | 稳定运行环境 |
| 🧪 | 质量保障 | 用单元、集成和端到端测试验证模块契约与完整流程 | 可重复的质量结果 |

模块通过稳定的数据契约连接。采集、抽取、存储、检索和生成可以独立替换；上游只提供数据，
下游只依赖契约，不需要了解其他模块的内部实现。系统架构、运行边界和失败策略见
[架构说明](docs/architecture.md)。

### 设计边界

- JSON 图存储适合学习、演示和小型本地数据；Neo4j 适合并发访问和更大的图谱。
- 构图结果为空属于索引阶段错误，不会延迟到可视化或问答阶段才暴露。
- 检索结果为空时直接返回“信息不足”，避免模型脱离证据作答。
- 所有答案来源都从实际检索到的子图派生，便于检查回答依据。

## 🚀 快速开始（Quick Start）

### 1. 准备项目

要求 Git、Docker Engine 或 Docker Desktop，并确保 Docker Compose v2 可用。

```bash
git clone https://github.com/ck-unifr/NanoGraphRAG.git
cd NanoGraphRAG
cp .env.example .env
mkdir -p data/output
cp examples/ai_copyright_sample.csv data/output/ai_copyright_dataset.csv
```

在 `.env` 中至少配置：

```dotenv
GLM_API_KEY=your-key
EXTRACTION_MODEL=glm-4.7-flash
QUERY_MODEL=glm-4.7
GRAPH_BACKEND=json
```

真实构图和问答会调用模型服务并产生费用。没有 API Key 时仍可打开 Web 诊断界面，但不能执行
构图和问答。

### 2. Docker 一键启动（推荐）

```bash
docker compose up --build --detach --wait
curl -fsS http://127.0.0.1:8080/api/v1/health/live
```

启动完成后访问：

- Web 工作台：<http://127.0.0.1:8080>
- API 文档：<http://127.0.0.1:8080/api/docs>

查看日志或停止服务：

```bash
docker compose logs --follow api worker
docker compose down
```

`docker compose down` 会保留本地数据。运行配置、Neo4j 接入和故障排查见
[Web 运行手册](docs/web-stack/operations.md)。

### 3. 仅运行 Python CLI

CLI 适合按顺序观察“构图 -> 提问”流程，不需要前端和任务队列。

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e .

nanographrag-build --input examples/ai_copyright_sample.csv
nanographrag-ask "人工智能训练数据涉及哪些版权关系？"
```

Windows PowerShell 使用 `.venv\Scripts\Activate.ps1` 激活环境。默认图谱保存在
`data/output/graph.json`。

### 4. 本地启动完整开发环境

要求 Python 3.10+、Node.js 22.13+ 和本地可访问的 Valkey/Redis。

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev,web]"
npm ci --prefix frontend
docker run --detach --rm \
  --name nanographrag-local-queue \
  --publish 127.0.0.1:6379:6379 \
  valkey/valkey:9.0.5-alpine3.24
```

将 `.env` 中的队列地址设为 `QUEUE_URL=redis://127.0.0.1:6379/0`，然后分别启动：

```bash
# 终端 A
nanographrag-api

# 终端 B
nanographrag-worker

# 终端 C
npm run dev --prefix frontend
```

访问 <http://127.0.0.1:5173>。结束开发后停止三个进程，并执行
`docker stop nanographrag-local-queue`。

## 📖 从 Notebook 学习

```bash
python -m pip install -e ".[notebook,collection]"
jupyter lab
```

建议按以下顺序学习：

1. 阅读 [Graph RAG 设计说明](docs/graphrag-design.md)，建立索引和查询的整体认识。
2. 运行 [数据采集 Notebook](notebooks/scrape_info.ipynb)，观察公开内容如何变成标准数据集。
3. 运行 [Graph RAG Notebook](notebooks/graphrag_ai_copyright.ipynb)，逐步观察分块、抽取、构图、检索、问答和交互式图谱。
4. 修改本体、检索深度或问题，对比图结构和答案证据的变化。

Notebook 用于展示中间结果，应用模块用于提供可复用、可测试的同一条流程。

## ⚙️ 常用配置

完整清单和注释见 [配置模板](.env.example)。进程环境变量优先于 `.env`。

| 配置 | 默认值 | 作用 |
|---|---:|---|
| `EXTRACTION_MODEL` | `glm-4.7-flash` | 实体、关系和问题实体抽取 |
| `QUERY_MODEL` | `glm-4.7` | 最终答案生成 |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | `1200` / `200` | 文本块大小与跨块上下文 |
| `GRAPH_BACKEND` | `json` | 选择内存、JSON 或 Neo4j 图存储 |
| `TOP_K_ENTITIES` | `5` | 查询种子实体上限 |
| `RETRIEVAL_DEPTH` | `1` | 子图扩展跳数 |
| `MAX_CONTEXT_ENTITIES` | `50` | 回答上下文的实体上限 |
| `WEB_BUILD_INPUT` | 示例数据集路径 | Web 构图任务的固定输入 |

采集真实数据还需设置 `SERPAPI_KEY` 并安装采集依赖：

```bash
python -m pip install -e ".[collection]"
nanographrag-collect --query "AI copyright" --query "generative AI training data"
nanographrag-build
```

## 🧪 测试与质量

项目采用 TDD：先用测试描述可观察行为，再实现最小变更，最后执行完整质量检查。

```bash
pytest
pytest --cov=nanographrag --cov-report=term-missing
ruff check src tests scripts
ruff format --check src tests scripts
mypy src/nanographrag
npm run contract:check --prefix frontend
npm run test:coverage --prefix frontend
npm run build --prefix frontend
docker compose config --quiet
```

默认单元测试不访问网络、数据库或付费模型。测试层次、覆盖率要求和可选集成测试见
[测试指南](docs/testing.md)。

## 📚 文档导航

| 图标 | 文档 | 适合解决的问题 |
|---:|---|---|
| 🧠 | [Graph RAG 设计说明](docs/graphrag-design.md) | Graph RAG 的原理、算法与从 0 到 1 搭建方法 |
| 🧱 | [架构说明](docs/architecture.md) | 项目模块、依赖方向、数据契约和失败边界 |
| 🧩 | [扩展指南](docs/extending.md) | 如何替换数据源、模型、图存储或检索策略 |
| 🚀 | [Web 运行手册](docs/web-stack/operations.md) | 启动、配置、健康检查和故障排查 |
| 🧪 | [测试指南](docs/testing.md) | TDD 工作流、质量门和集成测试 |
| 🗂️ | [文档索引](docs/README.md) | 查看全部项目文档 |

## License

[MIT](LICENSE)
