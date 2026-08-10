<div align="center">

# 🕸️ NanoGraphRAG

**轻量、透明、可扩展的 Graph RAG 学习与开发基座**

[![Python 3.10+](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Tests](https://img.shields.io/badge/tests-pytest-0A9EDC?logo=pytest&logoColor=white)](docs/testing.md)
[![Neo4j](https://img.shields.io/badge/Neo4j-optional-018BFF?logo=neo4j&logoColor=white)](https://neo4j.com/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

</div>

NanoGraphRAG 实现从数据采集到图谱问答的完整最小链路：文档加载、文本分块、
GLM 结构化知识抽取、图谱持久化、子图检索和有依据的答案生成。核心包没有必需的
第三方运行时依赖；外部服务通过小型协议隔离，适合学习、实验和二次开发。

```text
网页 / YouTube / CSV
        ↓
Document → TextChunk → Entity + Relationship
        ↓
内存 / JSON / Neo4j → GraphContext → Answer
```

## ✨ 特性

- **完整链路**：采集、清洗、抽取、存储、检索和生成均有可运行实现。
- **轻量默认值**：JSON 图存储无需部署数据库，写入采用原子文件替换。
- **模块解耦**：Loader、Splitter、Extractor、GraphStore、Retriever 和 Generator 可独立替换。
- **可靠边界**：稳定 ID、关系完整性校验、参数化 Cypher、有限重试和有界检索。
- **TDD 测试**：外部服务均使用注入式替身，默认测试不联网、不调用付费 API。
- **GLM 分工**：`glm-4.7-flash` 负责抽取，`glm-4.7` 负责最终回答。

## 🚀 快速开始

要求 Python 3.10 或更高版本。

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
cp .env.example .env
```

在 `.env` 中至少填写：

```dotenv
GLM_API_KEY=your-key
EXTRACTION_MODEL=glm-4.7-flash
QUERY_MODEL=glm-4.7
GRAPH_BACKEND=json
```

使用仓库内的小型示例构图并提问：

```bash
nanographrag-build --input examples/ai_copyright_sample.csv
nanographrag-ask "人工智能训练数据涉及哪些版权关系？"
```

默认图谱写入 `data/output/graph.json`。构图和问答会调用 GLM API；先使用示例和较小
的 `MAX_ARTICLES` 检查密钥、模型权限与账户额度。

## 🔎 采集数据

安装可选采集依赖并配置 `SERPAPI_KEY`：

```bash
python -m pip install -e ".[collection]"
nanographrag-collect \
  --query "AI intellectual property" \
  --query "copyright Generative AI"
nanographrag-build
```

采集结果写入 `data/output/ai_copyright_dataset.csv`。每个 URL 都保留状态；加载器只会
使用 `success`/`ok`、正文非空且 URL 不重复的记录。

## 🗄️ 使用 Neo4j

```bash
python -m pip install -e ".[neo4j]"
```

将 `.env` 的 `GRAPH_BACKEND` 改为 `neo4j`，并配置 `NEO4J_URI`、
`NEO4J_USERNAME`、`NEO4J_PASSWORD` 和 `NEO4J_DATABASE`。CLI 无需其他修改；
写入使用参数化 Cypher，并按抽取片段执行事务。

## 🧪 测试与质量检查

```bash
pytest
pytest --cov=nanographrag --cov-report=term-missing
ruff check src tests scripts
ruff format --check src tests scripts
mypy src/nanographrag
```

默认套件为离线单元测试。需要真实 GLM 或 Neo4j 的集成测试必须显式启用，详见
[测试指南](docs/testing.md)。

## ⚙️ 常用配置

| 变量 | 默认值 | 用途 |
|---|---:|---|
| `EXTRACTION_MODEL` | `glm-4.7-flash` | 实体、关系和查询实体抽取 |
| `QUERY_MODEL` | `glm-4.7` | 最终答案生成 |
| `GRAPH_BACKEND` | `json` | `memory`、`json` 或 `neo4j` |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | `1200` / `200` | 字符分块窗口 |
| `MAX_WORKERS` | `4` | 抽取并发数 |
| `RETRIEVAL_DEPTH` | `1` | 子图扩展深度 |
| `MAX_CONTEXT_ENTITIES` | `50` | 单次回答的实体上限 |

完整变量和说明见 [.env.example](.env.example)。进程环境变量优先于 `.env`。

## 📂 结构

```text
src/nanographrag/
├── collection.py          # 搜索、正文/字幕提取与 CSV 导出
├── ingestion/             # CSV/文本加载与分块
├── extraction/            # 本体、Prompt 与结构化抽取
├── graph/                 # 内存、JSON、Neo4j 图存储
├── rag/                   # 查询实体分析、子图检索与答案生成
├── models.py              # 框架无关的领域模型
├── llm.py                 # OpenAI 兼容 GLM 客户端
├── pipeline.py            # 构图与问答流程编排
├── application.py         # 适配器组合工厂
└── cli.py                 # 命令行入口
```

两个 notebook 保留为可逐步学习的实验实现，生产模块与其数据契约和领域本体一致。
设计边界见[架构文档](docs/architecture.md)，自定义数据源、模型、图存储或检索方式见
[扩展指南](docs/extending.md)。

## 📄 License

[MIT](LICENSE)
