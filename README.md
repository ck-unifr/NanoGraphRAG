# NanoGraphRAG

[![Python 3.10+](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Tests](https://img.shields.io/badge/tests-pytest-0A9EDC?logo=pytest&logoColor=white)](docs/testing.md)
[![Neo4j](https://img.shields.io/badge/Neo4j-optional-018BFF?logo=neo4j&logoColor=white)](https://neo4j.com/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

NanoGraphRAG 是一个轻量、透明、可扩展的 Graph RAG 实现。项目有两个目标：提供从
数据采集到图谱问答的完整可运行链路；通过显式的数据结构、模块边界和测试，帮助开发者
理解 Graph RAG 的构建与检索过程。

核心包仅依赖 Python 标准库。GLM、SerpAPI、网页解析和 Neo4j 都位于可替换的适配器
边界，默认测试不联网，也不调用付费服务。

## Graph RAG 核心思路

传统 RAG 通常直接检索文本块；本项目实现的是**以实体为中心的局部 Graph RAG**：先从
文本中抽取实体和关系，再根据问题定位种子实体，沿关系扩展有限深度的子图，最后让模型
仅依据该子图回答。

```text
索引阶段：原始内容 -> 文档 -> 文本块 -> 实体 + 关系 -> 知识图谱
查询阶段：问题 -> 查询实体 -> 种子实体 -> 局部子图 -> 有依据的答案
```

核心包没有实现向量召回、社区摘要和全局检索。这些能力可以通过现有协议扩展，而不会改变
数据加载、图存储或答案生成模块。

## 项目架构

### 完整数据流

```mermaid
flowchart LR
    subgraph C[数据采集]
        Search[SerpAPI 搜索] --> Hit[SearchHit]
        Hit --> Fetch[网页正文 / YouTube 字幕]
        Fetch --> CSV[标准 CSV 数据集]
    end

    subgraph I[离线构图]
        CSV --> Load[DocumentLoader]
        Text[TXT / Markdown] --> Load
        Load --> Document[Document]
        Document --> Split[TextSplitter]
        Split --> Chunk[TextChunk]
        Chunk --> Extract[KnowledgeExtractor]
        Extract --> Fragment[ExtractionResult]
        Fragment --> Store[(GraphStore)]
    end

    subgraph Q[在线问答]
        Question[Question] --> Analyze[QueryAnalyzer]
        Analyze --> Seed[种子实体]
        Seed --> Traverse[有限深度子图检索]
        Store --> Traverse
        Traverse --> Context[GraphContext]
        Context --> Generate[AnswerGenerator]
        Question --> Generate
        Generate --> Answer[Answer + Sources]
    end

    GLMFast[GLM-4.7-Flash] -.结构化抽取.-> Extract
    GLMFast -.查询实体识别.-> Analyze
    GLMQuery[GLM-4.7] -.答案生成.-> Generate
```

### 分层与依赖方向

| 层 | 职责 | 依赖规则 |
|---|---|---|
| 接口层 | `cli.py`、`scripts/` 和 notebooks 接收用户输入并展示结果 | 只负责参数和输出，不实现业务规则 |
| 应用层 | `CollectionPipeline`、`pipeline.py` 编排采集、构图和问答用例，`application.py` 组装具体实现 | 依赖领域协议，不依赖具体存储内部结构 |
| 领域层 | `models.py`、`ingestion/`、`extraction/`、`rag/` 定义数据契约和核心规则 | 不读取环境变量，不直接访问数据库或第三方 SDK |
| 基础设施层 | `llm.py`、`collection.py` 的外部适配器和 `graph/` 持久化实现 | 实现领域层声明的窄协议，可在测试中替换 |
| 配置层 | `config.py` 在程序入口统一读取并校验配置 | 进程环境变量覆盖 `.env`，业务模块接收显式参数 |

依赖始终从入口和适配器指向稳定的领域契约。`DocumentLoader`、`TextSplitter`、
`KnowledgeExtractor`、`GraphStore`、`Retriever`、`AnswerGenerator` 和
`CompletionClient` 都是小型 `Protocol`，因此每个阶段可以独立测试和替换。

### Web 与容器运行架构

```mermaid
flowchart LR
    Browser[浏览器] -->|127.0.0.1:8080| Web[Nginx + Preact]
    Web -->|同源 /api| API[FastAPI]
    API --> QA[QuestionAnsweringPipeline]
    API -->|入队与状态| Queue[(Valkey)]
    Queue --> Worker[RQ Worker]
    Worker --> Build[GraphBuildPipeline]
    QA --> Graph[(JSON / Neo4j)]
    Build -->|JSON 原子发布或 Neo4j upsert| Graph
    Dataset[(配置的 CSV)] --> Worker
```

Web 层只负责传输和用例编排。问答继续调用现有检索与生成 pipeline；构图进入独立 worker，
通过 Valkey 互斥并记录状态。JSON worker 先构建同目录 staging 文件，再用 `os.replace` 发布，
因此 API 只能读到旧完整快照或新完整快照。Compose 只发布 Nginx 的本机端口，API、worker
和 Valkey 均不暴露到宿主机。

## 工作原理

### 1. 数据采集

1. `SerpApiSearchProvider` 将搜索结果统一为 `SearchHit`。
2. `CollectionPipeline` 按 URL 去重，并发调用文章或视频抓取器。
3. 单个 URL 失败会记录状态，不会中断整个批次。
4. `write_dataset()` 输出固定字段的 UTF-8 CSV，后续加载器只接收状态成功、正文非空、
   URL 不重复的记录。

采集是可选阶段。已有 CSV、TXT 或 Markdown 数据可以直接进入构图流程。

### 2. 离线构图

1. Loader 清洗输入并生成带来源元数据的 `Document`。
2. `SlidingWindowTextSplitter` 优先在自然边界切分，并保留重叠文本和来源信息。
3. `LLMKnowledgeExtractor` 使用 `GLM-4.7-Flash` 请求结构化 JSON。
4. Extractor 校验本体类型、必填字段、关系端点和数量上限；无效结果不会进入图谱。
5. `GraphBuildPipeline` 以文本块为失败隔离单元，可并发抽取。默认保留成功结果，
   `--strict` 模式下任一文本块失败都会放弃本批次。
6. 所有成功片段合并为一个 `ExtractionResult`，再由 `GraphStore.write()` 原子写入。
7. 稳定 ID 使重复构建命中同一节点和边；本地后端保留更完整的描述，所有后端都累积来源 URL。

若全部抽取失败，或抽取成功但没有任何实体，管线会在写入前给出明确错误。因此空图谱不会
被误判为可视化或问答阶段的问题。

### 3. 在线问答

1. `LLMQueryAnalyzer` 使用快速模型从问题中提取显式实体名称。
2. `GraphRetriever` 同时使用提取结果和原始问题进行词法匹配，选出最多 `TOP_K_ENTITIES`
   个种子实体。
3. Store 从种子实体开始，按 `RETRIEVAL_DEPTH` 双向扩展关系，并用
   `MAX_CONTEXT_ENTITIES` 限制子图规模。
4. 子图被转换为确定性排序的 `GraphContext`，其中只包含实际用于回答的实体和关系。
5. 上下文为空时直接返回固定的“信息不足”答案，不调用回答模型。
6. `GroundedAnswerGenerator` 使用 `GLM-4.7`，要求模型只依据图上下文生成答案。
7. `Answer.sources` 从实体元数据中汇总并去重来源 URL，确保答案和证据使用同一上下文。

## 领域数据模型

| 类型 | 作用 | 关键约束 |
|---|---|---|
| `Document` | 一个清洗后的来源文档 | 正文非空；ID 由正文和元数据稳定生成 |
| `TextChunk` | 文档中的有序文本窗口 | 保留 `document_id`、序号和来源元数据 |
| `Entity` | 图中的命名实体 | 名称归一化；实体 ID 只由名称生成 |
| `Relationship` | 两个实体之间的有向类型关系 | 源、目标和类型非空；ID 由源、类型、目标生成 |
| `ExtractionResult` | 一个或多个文本块抽取出的图数据片段 | 每条关系的两个端点必须存在于片段实体中 |
| `GraphContext` | 一次查询实际检索到的有限子图 | 记录是否因上限被截断；可稳定渲染为模型上下文 |
| `Answer` | 最终文本及其证据 | 保存原问题和原始 `GraphContext`；来源由上下文派生 |

这些对象是无框架依赖的不可变 `dataclass`，构成所有模块之间唯一的数据契约。

## 模块说明

### 核心与应用模块

| 模块 | 功能 | 如何工作 |
|---|---|---|
| [`models.py`](src/nanographrag/models.py) | 定义全部领域对象和不变量 | 归一化名称、生成 SHA-256 稳定 ID、校验关系完整性、聚合来源，并将子图格式化为提示词证据 |
| [`config.py`](src/nanographrag/config.py) | 集中管理应用配置 | 查找项目根目录，解析 `.env`，合并环境变量，构造不可变配置对象，并对数值、路径、后端和凭据做早期校验 |
| [`llm.py`](src/nanographrag/llm.py) | 提供最小 OpenAI 兼容 GLM 客户端 | 使用标准库发送 Chat Completions 请求，支持 JSON 输出和思考模式；区分永久与瞬时错误，并对限流、网络和服务端错误指数退避重试 |
| [`pipeline.py`](src/nanographrag/pipeline.py) | 编排构图和问答用例 | `GraphBuildPipeline` 管理加载、切分、并发抽取、失败策略和单次写入；`QuestionAnsweringPipeline` 串联检索与生成 |
| [`application.py`](src/nanographrag/application.py) | 应用组合根 | 根据配置创建 memory、JSON 或 Neo4j store，并按用途为抽取与问答选择不同 GLM 模型；可选依赖只在需要时加载 |
| [`cli.py`](src/nanographrag/cli.py) | 命令行接口 | 实现 `collect`、`build`、`ask` 三个入口，负责参数覆盖、错误输出和资源关闭，业务工作委托给 pipeline |
| [`__init__.py`](src/nanographrag/__init__.py) | 定义稳定的包级 API | 暴露版本和核心领域类型；各子包的 `__init__.py` 暴露对应公共接口 |
| [`py.typed`](src/nanographrag/py.typed) | 声明类型信息可供下游使用 | 按 PEP 561 标记该包为 typed package |

### 数据采集与摄取

| 模块 | 功能 | 如何工作 |
|---|---|---|
| [`collection.py`](src/nanographrag/collection.py) | 搜索、抓取、清洗并导出数据集 | 用 `SearchProvider` 和 `ContentFetcher` 隔离外部 SDK；SerpAPI 提供候选 URL，Trafilatura 提取正文，YouTube API 合并字幕，并发抓取时保留每个 URL 的状态 |
| [`ingestion/loader.py`](src/nanographrag/ingestion/loader.py) | 将本地数据转换为 `Document` | `CsvDocumentLoader` 按状态、正文和 URL 清洗 CSV；`TextDocumentLoader` 稳定排序读取 TXT/Markdown 文件或目录 |
| [`ingestion/splitter.py`](src/nanographrag/ingestion/splitter.py) | 将文档转换为 `TextChunk` | 采用字符滑动窗口，优先选择段落和句子边界；通过 overlap 保留跨块语义，兼容中英文且不依赖 tokenizer |

### 知识抽取

| 模块 | 功能 | 如何工作 |
|---|---|---|
| [`extraction/prompts.py`](src/nanographrag/extraction/prompts.py) | 维护领域本体和提示词 | `Ontology` 是实体与关系类型的单一来源；同一组约束同时用于提示模型和校验返回值，默认本体面向 AI 版权领域 |
| [`extraction/extractor.py`](src/nanographrag/extraction/extractor.py) | 把模型 JSON 转换为可信图数据片段 | 解析结构化输出，校验类型和字段，去重实体与关系，忽略缺少端点的关系，并把文档、文本块和 URL 信息写入 provenance |

默认 AI 版权本体包含组织、人物、法律法规、法律案件、概念、政府机构和人工智能系统，
以及诉讼、监管、支持、训练使用、隶属、引用和反对等关系。修改本体时只需替换
`Ontology`，存储与问答模块无需变化。

### 图存储

| 模块 | 功能 | 如何工作 |
|---|---|---|
| [`graph/store.py`](src/nanographrag/graph/store.py) | 定义统一 `GraphStore` 协议和内存参考实现 | 提供原子 upsert、实体匹配、有限深度邻域遍历、统计和清理；写入前验证关系端点，使用锁保护进程内并发 |
| [`graph/json_store.py`](src/nanographrag/graph/json_store.py) | 提供零基础设施的持久化后端 | 启动时加载带版本号的 JSON；每次成功更新后写临时文件、`fsync`，再原子替换目标文件；持久化失败时回滚内存状态 |
| [`graph/neo4j_store.py`](src/nanographrag/graph/neo4j_store.py) | 提供可并发部署的 Neo4j 后端 | 使用参数化 Cypher 和单片段事务执行 `MERGE`；将任意元数据转换为 Neo4j 属性，并在数据库侧完成匹配和有限深度遍历 |

| 后端 | 适用场景 | 限制 |
|---|---|---|
| `memory` | 单元测试、单进程实验 | 进程结束后数据消失 |
| `json` | 学习、演示、小型本地数据集 | 不支持多进程并发写和数据库索引 |
| `neo4j` | 较大图谱、并发访问、运维查询 | 需要 Neo4j 服务和可选驱动 |

### 检索与生成

| 模块 | 功能 | 如何工作 |
|---|---|---|
| [`rag/retriever.py`](src/nanographrag/rag/retriever.py) | 将自然语言问题转换为有限图上下文 | 可选 `LLMQueryAnalyzer` 提取查询实体，store 对名称做确定性排名，然后围绕种子实体扩展指定深度的邻域 |
| [`rag/generator.py`](src/nanographrag/rag/generator.py) | 从图上下文生成有依据的答案 | 空上下文不调用模型；非空上下文以确定性文本传给回答模型，系统提示禁止使用外部知识，返回值保留完整证据子图 |

### Web 与部署模块

| 模块 | 功能 | 如何工作 |
|---|---|---|
| [`web/app.py`](src/nanographrag/web/app.py) | FastAPI 组合根与生命周期 | 安装路由、统一异常处理和请求 ID middleware；关闭进程级服务资源 |
| [`web/api.py`](src/nanographrag/web/api.py) | 版本化 HTTP 路由 | 校验 schema，将同步问答放入受限线程，并把领域错误映射为稳定状态码 |
| [`web/schemas.py`](src/nanographrag/web/schemas.py) | HTTP 数据契约 | 使用严格 Pydantic 模型拒绝额外字段；生成 OpenAPI 作为前端类型唯一来源 |
| [`web/errors.py`](src/nanographrag/web/errors.py) | 安全错误协议 | 统一输出 `code`、安全消息、request ID、可重试标记和白名单 details，不返回 traceback |
| [`web/services.py`](src/nanographrag/web/services.py) | readiness、图谱状态与问答用例 | 每次请求创建最新 store，复用核心 pipeline，并在所有路径关闭资源 |
| [`web/dependencies.py`](src/nanographrag/web/dependencies.py) | Web 依赖组装 | 集中创建 Redis、队列、图谱与问答服务；测试可注入独立 fake |
| [`web/jobs.py`](src/nanographrag/web/jobs.py) | RQ/Valkey 适配器 | 固定队列和任务函数，使用 JSON 序列化、owner-safe 锁、状态归一化和结果脱敏 |
| [`web/tasks.py`](src/nanographrag/web/tasks.py) | 构图 worker 任务 | 执行有限重试；JSON 在 staging 完整构建、校验和 `fsync` 后原子发布 |
| [`web/server.py`](src/nanographrag/web/server.py) / [`worker.py`](src/nanographrag/web/worker.py) | 生产进程入口 | 分别启动单 Uvicorn API 和单队列 RQ worker，配置仍由不可变 `AppConfig` 提供 |
| [`frontend/src/app.tsx`](frontend/src/app.tsx) | 问答与构图工作台 | 独立加载能力和图谱状态，展示答案来源、构图报告、离线与错误状态 |
| [`frontend/src/api/client.ts`](frontend/src/api/client.ts) | typed API client | 运行时验证 JSON，区分网络、协议和服务错误，并仅呈现安全 envelope |
| [`frontend/src/hooks/useBuildPolling.ts`](frontend/src/hooks/useBuildPolling.ts) | 构图状态恢复 | 恢复活动 job，后台降频，网络错误封顶退避，终态或卸载时清理请求和 timer |
| [`compose.yaml`](compose.yaml) / [`docker/`](docker) | 可复现运行环境 | 多阶段镜像、哈希依赖锁、非 root 运行、只读根文件系统、健康检查和同源代理 |

### 入口、notebook 与测试

| 路径 | 作用 |
|---|---|
| [`scripts/collect_data.py`](scripts/collect_data.py) | `nanographrag-collect` 的源码运行入口 |
| [`scripts/build_graph.py`](scripts/build_graph.py) | `nanographrag-build` 的源码运行入口 |
| [`scripts/ask_question.py`](scripts/ask_question.py) | `nanographrag-ask` 的源码运行入口 |
| [`notebooks/scrape_info.ipynb`](notebooks/scrape_info.ipynb) | 逐步展示搜索、网页正文与视频字幕采集，结果契约对应 `collection.py` |
| [`notebooks/graphrag_ai_copyright.ipynb`](notebooks/graphrag_ai_copyright.ipynb) | 逐步展示分块、图谱抽取、存储、检索、问答和交互式可视化 |
| [`tests/unit/`](tests/unit) | 隔离验证领域规则、适配器请求、错误处理和各模块边界 |
| [`tests/integration/`](tests/integration) | 按需验证真实 GLM 和 Neo4j 连接，默认跳过 |
| [`tests/e2e/`](tests/e2e) | 使用可控模型替身验证 CSV 到持久化图谱再到有依据答案的完整链路 |

## 快速开始

首次使用建议选择 **Docker 一键启动**；需要调试 API、worker 或前端时再使用 **本地源码启动**。
以下命令均在项目根目录执行。

### 公共准备

尚未获取源码时执行：

```bash
git clone https://github.com/ck-unifr/NanoGraphRAG.git
cd NanoGraphRAG
```

首次运行时创建配置和示例数据；如果 `.env` 已存在，不要覆盖：

```bash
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

没有 `GLM_API_KEY` 时仍可打开诊断界面，但构图和问答不可用。真实构图与问答会调用模型并产生费用。

### Docker 一键启动（推荐）

要求 Docker Engine 或 Docker Desktop 支持 Compose v2。构建并启动 Web、API、worker 和 Valkey：

```bash
docker compose up --build --detach --wait
```

确认容器和 API 状态：

```bash
docker compose ps
curl -fsS http://127.0.0.1:8080/api/v1/health/live
curl -sS http://127.0.0.1:8080/api/v1/health/ready
```

访问：

- Web 工作台：[http://127.0.0.1:8080](http://127.0.0.1:8080)
- OpenAPI：[http://127.0.0.1:8080/api/docs](http://127.0.0.1:8080/api/docs)

查看日志：

```bash
docker compose logs --follow api worker
```

停止服务：

```bash
docker compose down
```

`docker compose down` 会保留 `data/` 和 Valkey volume。仅在明确需要删除任务数据时使用
`docker compose down --volumes`。Linux 文件权限和故障排查见
[Web 运行手册](docs/web-stack/operations.md)。

### 本地源码启动（开发）

适用于调试和扩展模块。要求 Python 3.10+、Node.js 22.13+ 和可访问的 Valkey/Redis；Windows
建议使用 WSL2，或直接使用 Docker 一键启动。

安装 Python 与前端依赖：

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev,web]"
npm ci --prefix frontend
```

Windows PowerShell 使用 `.venv\Scripts\Activate.ps1` 激活环境。将 `.env` 中的队列地址改为：

```dotenv
QUEUE_URL=redis://127.0.0.1:6379/0
```

没有本地 Valkey/Redis 时，可启动一个只绑定回环地址的临时实例：

```bash
docker run --detach --rm \
  --name nanographrag-local-queue \
  --publish 127.0.0.1:6379:6379 \
  valkey/valkey:9.0.5-alpine3.24
```

分别在三个终端启动服务；两个 Python 终端都需要先激活 `.venv`：

```bash
# 终端 A：API，监听 8000
nanographrag-api

# 终端 B：异步构图 worker
nanographrag-worker

# 终端 C：Vite 前端，代理 /api 到 8000
npm run dev --prefix frontend
```

访问 [http://127.0.0.1:5173](http://127.0.0.1:5173)，API 文档位于
[http://127.0.0.1:8000/api/docs](http://127.0.0.1:8000/api/docs)。停止时在三个终端按
`Ctrl+C`；若使用了临时队列，再执行 `docker stop nanographrag-local-queue`。

### 仅运行 Python CLI

CLI 不需要启动前端和队列。如果尚未创建 Python 环境，执行：

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e .
```

使用小型示例构图并提问：

```bash
nanographrag-build --input examples/ai_copyright_sample.csv
nanographrag-ask "人工智能训练数据涉及哪些版权关系？"
```

默认图谱写入 `data/output/graph.json`。构图和问答都会调用 GLM API；首次运行应使用
示例数据和较小的 `MAX_ARTICLES`，确认模型权限、密钥和额度配置正确。

### 采集真实数据

```bash
python -m pip install -e ".[collection]"
nanographrag-collect \
  --query "AI intellectual property" \
  --query "copyright Generative AI"
nanographrag-build
```

该命令还需要在 `.env` 中设置 `SERPAPI_KEY`。数据集默认写入
`data/output/ai_copyright_dataset.csv`。

### 使用 Neo4j

```bash
python -m pip install -e ".[neo4j]"
```

将 `GRAPH_BACKEND` 设为 `neo4j`，再配置 `NEO4J_URI`、`NEO4J_USERNAME`、
`NEO4J_PASSWORD` 和 `NEO4J_DATABASE`。CLI 和业务管线无需修改。

### 运行 notebooks

```bash
python -m pip install -e ".[notebook,collection]"
jupyter lab
```

建议先运行 `scrape_info.ipynb` 理解数据来源和清洗，再运行
`graphrag_ai_copyright.ipynb` 观察图数据如何从文本产生并参与回答。

## 配置

[`.env.example`](.env.example) 是完整配置清单。常用控制项如下：

| 配置 | 默认值 | 影响阶段 |
|---|---:|---|
| `EXTRACTION_MODEL` | `glm-4.7-flash` | 实体、关系和查询实体抽取 |
| `QUERY_MODEL` | `glm-4.7` | 最终答案生成 |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | `1200` / `200` | 文档分块粒度和跨块上下文 |
| `MAX_RELATIONSHIPS_PER_CHUNK` | `20` | 单个文本块的关系上限 |
| `MAX_WORKERS` | `4` | 构图阶段的抽取并发数 |
| `GRAPH_BACKEND` | `json` | `memory`、`json` 或 `neo4j` |
| `TOP_K_ENTITIES` | `5` | 查询的种子实体上限 |
| `RETRIEVAL_DEPTH` | `1` | 从种子实体扩展的关系跳数 |
| `MAX_CONTEXT_ENTITIES` | `50` | 送入回答模型的实体上限 |
| `WEB_BUILD_INPUT` | `data/output/ai_copyright_dataset.csv` | Web worker 的固定构图输入 |
| `WEB_QUESTION_CONCURRENCY` | `2` | 单 API 进程允许的并发问答数 |
| `BUILD_JOB_TIMEOUT_SECONDS` | `3600` | RQ 构图任务硬超时 |

进程环境变量优先于 `.env`。所有相对路径都以项目根目录解析；配置在入口处读取一次，
不会由业务模块隐式访问。

## 学习路径

1. 阅读 `models.py`，理解 Graph RAG 各阶段交换的七个领域对象。
2. 运行 `scrape_info.ipynb`，观察非结构化来源如何变成可追踪的文档数据集。
3. 对照 `ingestion/` 与 `extraction/`，理解文本分块、本体约束和结构化抽取。
4. 使用 JSON 后端查看 `graph.json`，理解稳定 ID、实体合并、关系完整性和 provenance。
5. 运行 `graphrag_ai_copyright.ipynb`，观察交互图，并对照 `rag/` 理解种子实体和局部子图检索。
6. 阅读 `tests/e2e/test_offline_workflow.py`，查看不依赖真实外部服务的完整 Graph RAG 示例。
7. 对照 `web/services.py` 与 `web/tasks.py`，观察同步 pipeline 如何进入 HTTP 请求和异步任务。
8. 替换一个协议实现，例如自定义 Loader、本体、图存储或混合检索器，并用契约测试验证行为。

notebook 适合观察中间结果，`src/nanographrag/` 展示同一流程如何拆成可维护、可测试的
生产模块。扩展方法见[扩展指南](docs/extending.md)。

## 测试与质量

```bash
pytest
pytest --cov=nanographrag --cov-report=term-missing
ruff check src tests scripts
ruff format --check src tests scripts
mypy src/nanographrag
npm ci --prefix frontend
npm run contract:check --prefix frontend
npm run test:coverage --prefix frontend
npm run build --prefix frontend
docker compose config --quiet
```

项目按 TDD 维护：先用测试描述外部可观察行为，再实现最小变更，最后运行单元测试、端到端
测试、覆盖率、静态检查和类型检查。真实服务测试必须显式启用，具体命令和测试分层见
[测试指南](docs/testing.md)。

## 扩展原则

新增能力时实现对应 `Protocol` 并注入 pipeline，不需要修改已有业务模块。新增图后端必须
保证片段原子写入、关系完整性、检索上限和参数化查询；新增模型客户端只需实现
`CompletionClient.complete()`。详细示例见[扩展指南](docs/extending.md)，关键不变量和
失败语义见[架构设计](docs/architecture.md)。

## License

[MIT](LICENSE)
