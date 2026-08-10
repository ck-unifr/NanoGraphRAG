"""Console interfaces for collection, graph construction, and graph question answering."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from nanographrag.application import create_graph_store, create_llm_client
from nanographrag.collection import (
    CollectionPipeline,
    SerpApiSearchProvider,
    TrafilaturaArticleFetcher,
    YouTubeTranscriptFetcher,
    write_dataset,
)
from nanographrag.config import AppConfig, ConfigurationError, find_project_root
from nanographrag.extraction.extractor import LLMKnowledgeExtractor
from nanographrag.ingestion.loader import CsvDocumentLoader
from nanographrag.ingestion.splitter import SlidingWindowTextSplitter
from nanographrag.pipeline import GraphBuildPipeline, QuestionAnsweringPipeline
from nanographrag.rag.generator import GroundedAnswerGenerator
from nanographrag.rag.retriever import GraphRetriever, LLMQueryAnalyzer

DEFAULT_QUERIES = ("AI intellectual property", "copyright Generative AI")


def _positive_int(value: str) -> int:
    parsed = int(value)
    if parsed < 1:
        raise argparse.ArgumentTypeError("value must be greater than zero")
    return parsed


def _non_negative_float(value: str) -> float:
    parsed = float(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError("value must not be negative")
    return parsed


def _config(env_file: str | None) -> AppConfig:
    root = find_project_root()
    selected_env = Path(env_file).resolve() if env_file else root / ".env"
    return AppConfig.from_env(env_file=selected_env, project_root=root)


def _path(root: Path, value: str | None, default: str) -> Path:
    selected = Path(value or default).expanduser()
    return selected if selected.is_absolute() else (root / selected).resolve()


def _report_error(error: Exception) -> int:
    print(f"错误：{error}", file=sys.stderr)
    return 2


def _collect_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nanographrag-collect",
        description="搜索并提取 GraphRAG 数据集。",
    )
    parser.add_argument(
        "--query",
        action="append",
        dest="queries",
        help="搜索主题；可重复传入。默认使用 AI 版权主题。",
    )
    parser.add_argument("--output", help="输出 CSV 路径。")
    parser.add_argument("--limit", type=_positive_int, help="每个主题的文章数量上限。")
    parser.add_argument("--workers", type=_positive_int, help="内容抓取并发数。")
    parser.add_argument(
        "--delay",
        type=_non_negative_float,
        default=1.0,
        help="每篇文章抓取前的延迟秒数（默认 1）。",
    )
    parser.add_argument("--env-file", help="环境配置文件路径（默认项目根目录 .env）。")
    return parser


def collect_main(argv: Sequence[str] | None = None) -> int:
    args = _collect_parser().parse_args(argv)
    try:
        config = _config(args.env_file)
        config.collection.validate()
        output = _path(
            config.project_root,
            args.output,
            "data/output/ai_copyright_dataset.csv",
        )
        pipeline = CollectionPipeline(
            search_provider=SerpApiSearchProvider(config.collection.serpapi_key),
            article_fetcher=TrafilaturaArticleFetcher(args.delay),
            video_fetcher=YouTubeTranscriptFetcher(),
            max_workers=args.workers or config.collection.max_workers,
        )
        items = pipeline.collect(
            args.queries or DEFAULT_QUERIES,
            results_per_query=args.limit or config.collection.max_results_per_query,
        )
        write_dataset(items, output)
        successful = sum(item.status in {"success", "ok"} for item in items)
        print(f"采集完成：有效内容 {successful}/{len(items)}，数据集 {output}")
        return 0
    except (ConfigurationError, FileNotFoundError, ValueError, RuntimeError) as error:
        return _report_error(error)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nanographrag-build",
        description="从清洗后的 CSV 构建并持久化知识图谱。",
    )
    parser.add_argument("--input", help="输入 CSV 路径。")
    parser.add_argument("--limit", type=_positive_int, help="最多处理的有效文档数。")
    parser.add_argument("--chunk-size", type=_positive_int, help="文本块字符数。")
    parser.add_argument("--chunk-overlap", type=int, help="相邻文本块重叠字符数。")
    parser.add_argument("--workers", type=_positive_int, help="知识抽取并发数。")
    parser.add_argument("--backend", choices=("memory", "json", "neo4j"), help="图存储后端。")
    parser.add_argument("--graph-file", help="JSON 图谱路径，仅 JSON 后端使用。")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="任一文本块抽取失败时放弃整个批次。",
    )
    parser.add_argument("--env-file", help="环境配置文件路径（默认项目根目录 .env）。")
    return parser


def build_main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    store = None
    try:
        config = _config(args.env_file)
        input_file = _path(
            config.project_root,
            args.input,
            "data/output/ai_copyright_dataset.csv",
        )
        graph_file = (
            _path(config.project_root, args.graph_file, "data/output/graph.json")
            if args.graph_file
            else None
        )
        chunk_size = args.chunk_size or config.pipeline.chunk_size
        chunk_overlap = (
            args.chunk_overlap if args.chunk_overlap is not None else config.pipeline.chunk_overlap
        )
        store = create_graph_store(
            config,
            backend=args.backend,
            graph_file=graph_file,
        )
        pipeline = GraphBuildPipeline(
            loader=CsvDocumentLoader(
                input_file,
                limit=args.limit or config.pipeline.max_articles,
            ),
            splitter=SlidingWindowTextSplitter(
                chunk_size=chunk_size,
                chunk_overlap=chunk_overlap,
            ),
            extractor=LLMKnowledgeExtractor(
                create_llm_client(config, purpose="extraction"),
                max_relationships=config.pipeline.max_relationships_per_chunk,
            ),
            graph_store=store,
            max_workers=args.workers or config.pipeline.max_workers,
            allow_partial=not args.strict,
        )
        report = pipeline.run()
        print(
            "构图完成："
            f"文档 {report.document_count}，文本块 {report.chunk_count}，"
            f"实体 {report.entity_count}，关系 {report.relationship_count}"
        )
        if report.failures:
            print(
                f"警告：{report.failed_chunks} 个文本块抽取失败；首个错误：{report.failures[0]}",
                file=sys.stderr,
            )
        return 0
    except (ConfigurationError, FileNotFoundError, ValueError, RuntimeError) as error:
        return _report_error(error)
    finally:
        if store is not None:
            store.close()


def _ask_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nanographrag-ask",
        description="检索知识图谱并使用 GLM 生成有依据的答案。",
    )
    parser.add_argument("question", nargs="?", help="要查询的问题；省略时交互输入。")
    parser.add_argument("--backend", choices=("memory", "json", "neo4j"), help="图存储后端。")
    parser.add_argument("--graph-file", help="JSON 图谱路径，仅 JSON 后端使用。")
    parser.add_argument("--depth", type=int, help="子图扩展深度。")
    parser.add_argument("--top-k", type=_positive_int, help="最多使用的种子实体数。")
    parser.add_argument("--context-limit", type=_positive_int, help="上下文实体上限。")
    parser.add_argument("--env-file", help="环境配置文件路径（默认项目根目录 .env）。")
    return parser


def ask_main(argv: Sequence[str] | None = None) -> int:
    args = _ask_parser().parse_args(argv)
    store = None
    try:
        config = _config(args.env_file)
        question = (args.question or input("问题：")).strip()
        if not question:
            raise ValueError("问题不能为空")
        graph_file = (
            _path(config.project_root, args.graph_file, "data/output/graph.json")
            if args.graph_file
            else None
        )
        store = create_graph_store(
            config,
            backend=args.backend,
            graph_file=graph_file,
        )
        statistics = store.stats()
        if statistics.entity_count == 0:
            raise RuntimeError("图谱为空，请先运行 nanographrag-build")
        extraction_client = create_llm_client(config, purpose="extraction")
        query_client = create_llm_client(config, purpose="query")
        pipeline = QuestionAnsweringPipeline(
            retriever=GraphRetriever(
                graph_store=store,
                analyzer=LLMQueryAnalyzer(extraction_client),
                top_k_entities=args.top_k or config.graph.top_k_entities,
                depth=(args.depth if args.depth is not None else config.graph.retrieval_depth),
                context_limit=args.context_limit or config.graph.max_context_entities,
            ),
            generator=GroundedAnswerGenerator(query_client),
        )
        answer = pipeline.ask(question)
        print(answer.text)
        if answer.sources:
            print("\n来源：")
            for source in answer.sources:
                print(f"- {source}")
        return 0
    except (ConfigurationError, FileNotFoundError, ValueError, RuntimeError) as error:
        return _report_error(error)
    finally:
        if store is not None:
            store.close()
