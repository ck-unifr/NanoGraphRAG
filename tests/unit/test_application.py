"""Tests for the dependency-composition boundary used by command-line tools."""

from __future__ import annotations

from pathlib import Path

import pytest

from nanographrag.application import create_graph_store, create_llm_client
from nanographrag.config import AppConfig, ConfigurationError
from nanographrag.graph.json_store import JsonGraphStore
from nanographrag.graph.store import InMemoryGraphStore


def _config(tmp_path: Path, **values: str) -> AppConfig:
    return AppConfig.from_env(
        env={"GLM_API_KEY": "test-key", **values},
        env_file=None,
        project_root=tmp_path,
    )


def test_create_graph_store_selects_zero_infrastructure_backends(tmp_path: Path) -> None:
    config = _config(tmp_path)

    memory = create_graph_store(config, backend="memory")
    persisted = create_graph_store(config, backend="json", graph_file=tmp_path / "custom.json")

    assert isinstance(memory, InMemoryGraphStore)
    assert isinstance(persisted, JsonGraphStore)
    assert persisted.path == tmp_path / "custom.json"


def test_create_graph_store_rejects_unknown_override(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="backend"):
        create_graph_store(_config(tmp_path), backend="unknown")


def test_create_llm_client_uses_purpose_specific_model(tmp_path: Path) -> None:
    config = _config(
        tmp_path,
        EXTRACTION_MODEL="extract-model",
        QUERY_MODEL="query-model",
    )

    extraction = create_llm_client(config, purpose="extraction")
    query = create_llm_client(config, purpose="query")

    assert extraction.model == "extract-model"
    assert query.model == "query-model"


def test_create_llm_client_rejects_unknown_purpose(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="purpose"):
        create_llm_client(_config(tmp_path), purpose="summary")
