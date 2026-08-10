"""Importable RQ graph-build task and crash-safe JSON snapshot publishing."""

from __future__ import annotations

import logging
import os
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from redis import Redis

from nanographrag.application import create_graph_store, create_llm_client
from nanographrag.config import AppConfig, ConfigurationError, find_project_root
from nanographrag.extraction.extractor import LLMKnowledgeExtractor
from nanographrag.graph.json_store import JsonGraphStore
from nanographrag.graph.store import GraphStore
from nanographrag.ingestion.loader import CsvDocumentLoader
from nanographrag.ingestion.splitter import SlidingWindowTextSplitter
from nanographrag.pipeline import (
    BuildReport,
    EmptyKnowledgeGraphError,
    GraphBuildError,
    GraphBuildPipeline,
    TransientGraphBuildError,
)
from nanographrag.web.jobs import BuildLock, RedisBuildLock

LOGGER = logging.getLogger("nanographrag.web.worker")


class BuildPipeline(Protocol):
    def run(self) -> BuildReport: ...


PipelineFactory = Callable[[GraphStore], BuildPipeline]
Replace = Callable[[str | Path, str | Path], None]
Build = Callable[[AppConfig], BuildReport]


def _create_pipeline(config: AppConfig, store: GraphStore) -> GraphBuildPipeline:
    return GraphBuildPipeline(
        loader=CsvDocumentLoader(
            config.web.build_input,
            limit=config.pipeline.max_articles,
        ),
        splitter=SlidingWindowTextSplitter(
            chunk_size=config.pipeline.chunk_size,
            chunk_overlap=config.pipeline.chunk_overlap,
        ),
        extractor=LLMKnowledgeExtractor(
            create_llm_client(config, purpose="extraction"),
            max_relationships=config.pipeline.max_relationships_per_chunk,
        ),
        graph_store=store,
        max_workers=config.pipeline.max_workers,
        allow_partial=True,
    )


def _sync_file(path: Path) -> None:
    with path.open("rb") as handle:
        os.fsync(handle.fileno())


def _sync_directory(path: Path) -> None:
    descriptor: int | None = None
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        os.fsync(descriptor)
    except OSError:
        LOGGER.warning("directory fsync is not supported path=%s", path)
    finally:
        if descriptor is not None:
            os.close(descriptor)


def _staging_path(target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, raw_path = tempfile.mkstemp(
        dir=target.parent,
        prefix=f".{target.name}.",
        suffix=".staging",
    )
    os.close(descriptor)
    path = Path(raw_path)
    path.unlink()
    return path


def build_graph(
    config: AppConfig,
    *,
    pipeline_factory: PipelineFactory | None = None,
    replace: Replace = os.replace,
) -> BuildReport:
    """Build one graph, publishing JSON only after a complete successful run."""

    factory = pipeline_factory or (lambda store: _create_pipeline(config, store))
    if config.graph.backend != "json":
        store = create_graph_store(config)
        try:
            return factory(store).run()
        finally:
            store.close()

    target = config.graph.file
    staging = _staging_path(target)
    store = JsonGraphStore(staging)
    try:
        report = factory(store).run()
        store.close()
        verification = JsonGraphStore(staging)
        try:
            if verification.stats().entity_count == 0:
                raise EmptyKnowledgeGraphError("staging graph contains no entities")
        finally:
            verification.close()
        _sync_file(staging)
        replace(staging, target)
        _sync_directory(target.parent)
        return report
    finally:
        store.close()
        staging.unlink(missing_ok=True)


_TASK_FAILURES: dict[str, tuple[str, bool]] = {
    "BUILD_LOCK_LOST": ("构图任务已失去执行锁。", True),
    "CONFIG_NOT_READY": ("构图配置尚未就绪。", False),
    "BUILD_INPUT_NOT_FOUND": ("构图数据集不存在。", False),
    "EMPTY_GRAPH": ("构图完成但没有生成实体。", False),
    "BUILD_FAILED": ("知识图谱构建失败。", False),
    "BUILD_UPSTREAM_ERROR": ("模型服务暂时不可用。", True),
    "BUILD_STORAGE_ERROR": ("知识图谱无法写入。", True),
    "BUILD_INTERNAL_ERROR": ("构图任务发生内部错误。", False),
}


def _failure_result(code: str, attempt: int) -> dict[str, object]:
    message, retryable = _TASK_FAILURES[code]
    return {
        "outcome": "failed",
        "attempt": attempt,
        "error": {"code": code, "message": message, "retryable": retryable},
    }


def _success_result(report: BuildReport, attempt: int) -> dict[str, object]:
    warnings = [f"{report.failed_chunks} 个文本块抽取失败"] if report.failed_chunks > 0 else []
    return {
        "outcome": "succeeded",
        "attempt": attempt,
        "report": {
            "document_count": report.document_count,
            "chunk_count": report.chunk_count,
            "successful_chunks": report.successful_chunks,
            "failed_chunks": report.failed_chunks,
            "entity_count": report.entity_count,
            "relationship_count": report.relationship_count,
            "warnings": warnings,
        },
    }


def execute_build(
    config: AppConfig,
    job_id: str,
    lock: BuildLock,
    *,
    build: Build = build_graph,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, object]:
    """Execute a bounded number of attempts and always return a safe JSON result."""

    if lock.owner() != job_id:
        return _failure_result("BUILD_LOCK_LOST", 1)

    try:
        for attempt in range(1, config.jobs.max_retries + 2):
            if not lock.refresh(job_id, config.jobs.lock_ttl_seconds):
                return _failure_result("BUILD_LOCK_LOST", attempt)
            try:
                report = build(config)
                return _success_result(report, attempt)
            except TransientGraphBuildError as error:
                if attempt <= config.jobs.max_retries:
                    LOGGER.warning(
                        "transient graph build failure job_id=%s attempt=%d type=%s",
                        job_id,
                        attempt,
                        type(error).__name__,
                    )
                    sleep(float(2 ** (attempt - 1)))
                    continue
                return _failure_result("BUILD_UPSTREAM_ERROR", attempt)
            except ConfigurationError:
                return _failure_result("CONFIG_NOT_READY", attempt)
            except FileNotFoundError:
                return _failure_result("BUILD_INPUT_NOT_FOUND", attempt)
            except EmptyKnowledgeGraphError:
                return _failure_result("EMPTY_GRAPH", attempt)
            except GraphBuildError:
                return _failure_result("BUILD_FAILED", attempt)
            except OSError:
                return _failure_result("BUILD_STORAGE_ERROR", attempt)
            except Exception as error:
                LOGGER.error(
                    "unexpected graph build failure job_id=%s type=%s",
                    job_id,
                    type(error).__name__,
                )
                return _failure_result("BUILD_INTERNAL_ERROR", attempt)
    finally:
        lock.release(job_id)

    return _failure_result("BUILD_INTERNAL_ERROR", config.jobs.max_retries + 1)


def _load_config() -> AppConfig:
    root = find_project_root()
    return AppConfig.from_env(env_file=root / ".env", project_root=root)


def run_graph_build(job_id: str) -> dict[str, object]:
    """RQ entry point. Only a server-generated job ID is deserialized."""

    config = _load_config()
    # RQ and the lock share this binary-safe connection.
    client = Redis.from_url(config.jobs.queue_url, decode_responses=False)
    try:
        return execute_build(config, job_id, RedisBuildLock(client))
    finally:
        client.close()
