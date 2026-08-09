<div align="center">

# 🕸️ NanoGraphRAG

**A tiny and transparent Graph RAG implementation for learning and experimentation.**

轻量、透明、可扩展的 Graph RAG 学习与研究项目。

[![Python 3.9+](https://img.shields.io/badge/Python-3.9+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Neo4j](https://img.shields.io/badge/Neo4j-Graph_Database-018BFF?logo=neo4j&logoColor=white)](https://neo4j.com/)
[![Project Status](https://img.shields.io/badge/Status-Early_Development-orange)](#-roadmap)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![GitHub stars](https://img.shields.io/github/stars/ck-unifr/NanoGraphRAG?style=flat&logo=github)](https://github.com/ck-unifr/NanoGraphRAG/stargazers)

</div>

> 用尽可能少的代码，理解 Graph RAG 从文档到答案的完整链路。

NanoGraphRAG 聚焦 Graph RAG 的核心机制：**文档解析、知识抽取、图谱构建、子图检索与答案生成**。项目不追求大而全，适合作为原理学习、实验验证和二次开发的轻量基座。

## ✨ 核心特性

- 🪶 **轻量**：保持核心代码紧凑，避免不必要的抽象与依赖。
- 🔍 **透明**：抽取、检索和生成流程清晰可读，Prompt 集中管理。
- 🧩 **模块化**：数据接入、知识抽取、图谱存储和问答生成相互解耦。
- 🕸️ **图原生**：基于 Neo4j 与 Cypher 完成知识存储和子图检索。

## 🔄 核心流程

```text
📄 文档 → ✂️ 文本分块 → 🧠 实体与关系抽取 → 🕸️ 知识图谱 → 🔎 子图检索 → 💬 答案生成
```

## 📂 项目结构

```text
NanoGraphRAG/
├── data/
│   ├── input/                       # 原始文档（不提交仓库）
│   └── output/                      # 中间结果（不提交仓库）
├── scripts/
│   ├── build_graph.py               # 构建图谱入口
│   └── ask_question.py              # 检索问答入口
├── src/nanographrag/
│   ├── ingestion/                    # 文档加载与文本分块
│   ├── extraction/                   # 实体与关系抽取
│   ├── graph/
│   │   ├── store.py                 # 图存储抽象
│   │   └── neo4j_store.py           # Neo4j 适配器
│   ├── rag/                          # 图检索与答案生成
│   ├── config.py                     # 配置管理
│   ├── models.py                     # 共享领域模型
│   └── pipeline.py                   # 流程编排
├── tests/
│   ├── unit/                         # 无外部依赖的单元测试
│   └── integration/                  # Neo4j、LLM 集成测试
├── .env.example                      # 环境变量示例
├── pyproject.toml                    # 依赖与工具配置
└── README.md
```

`scripts` 仅负责启动流程，业务逻辑保留在包内；外部服务集中在适配器中，单元测试可使用替代实现，集成测试单独验证 Neo4j 与 LLM。

## 🧪 开发与测试

```bash
python -m pip install -e ".[dev,notebook]"
pytest
jupyter notebook notebooks
```

## 🚧 Roadmap

- [ ] 文档加载与文本分块
- [ ] 实体和关系结构化抽取
- [ ] Neo4j 图谱构建
- [ ] 子图检索与答案生成
- [ ] 命令行运行脚本与示例数据

## 🤝 参与贡献

欢迎通过 [Issue](https://github.com/ck-unifr/NanoGraphRAG/issues) 提交建议，或通过 Pull Request 参与改进。

## 📄 License

本项目基于 [MIT License](LICENSE) 开源。
