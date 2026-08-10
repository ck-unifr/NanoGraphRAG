"""Dependency composition helpers shared by command-line entry points.

This is the only package module that decides which concrete external adapters to
instantiate. Keeping that decision here prevents backend conditionals from leaking
into ingestion, extraction, retrieval, or generation logic.
"""

from __future__ import annotations

from pathlib import Path

from nanographrag.config import AppConfig, ConfigurationError
from nanographrag.graph.json_store import JsonGraphStore
from nanographrag.graph.neo4j_store import Neo4jGraphStore
from nanographrag.graph.store import GraphStore, InMemoryGraphStore
from nanographrag.llm import OpenAICompatibleClient


def create_graph_store(
    config: AppConfig,
    *,
    backend: str | None = None,
    graph_file: Path | None = None,
) -> GraphStore:
    """Create the configured store without importing optional drivers eagerly."""

    selected = (backend or config.graph.backend).strip().lower()
    if selected == "memory":
        return InMemoryGraphStore()
    if selected == "json":
        return JsonGraphStore(graph_file or config.graph.file)
    if selected == "neo4j":
        config.neo4j.validate()
        return Neo4jGraphStore.connect(
            uri=config.neo4j.uri,
            username=config.neo4j.username,
            password=config.neo4j.password,
            database=config.neo4j.database,
        )
    raise ConfigurationError(f"unsupported graph backend: {selected}")


def create_llm_client(config: AppConfig, *, purpose: str) -> OpenAICompatibleClient:
    """Create a GLM client with the model assigned to one pipeline purpose."""

    config.llm.validate()
    if purpose == "extraction":
        model = config.llm.extraction_model
    elif purpose == "query":
        model = config.llm.query_model
    else:
        raise ValueError("LLM client purpose must be extraction or query")
    return OpenAICompatibleClient(
        api_key=config.llm.api_key,
        api_base=config.llm.api_base,
        model=model,
        timeout=config.llm.timeout_seconds,
        max_retries=config.llm.max_retries,
    )
