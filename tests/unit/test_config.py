"""Configuration tests keep environment handling predictable and secret-safe."""

from __future__ import annotations

from pathlib import Path

import pytest

from nanographrag.config import AppConfig, ConfigurationError, find_project_root


def test_find_project_root_walks_upward(tmp_path: Path) -> None:
    root = tmp_path / "project"
    nested = root / "notebooks" / "examples"
    nested.mkdir(parents=True)
    (root / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")

    assert find_project_root(nested) == root


def test_from_env_uses_process_values_before_dotenv(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "GLM_API_KEY=file-key\nEXTRACTION_MODEL=file-extractor\nGRAPH_BACKEND=memory\n",
        encoding="utf-8",
    )

    config = AppConfig.from_env(
        env={"GLM_API_KEY": "process-key", "QUERY_MODEL": "query-model"},
        env_file=env_file,
        project_root=tmp_path,
    )

    assert config.llm.api_key == "process-key"
    assert config.llm.extraction_model == "file-extractor"
    assert config.llm.query_model == "query-model"
    assert config.graph.backend == "memory"


def test_from_env_parses_quotes_export_and_inline_comments(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "export GLM_API_KEY='secret value'\nGLM_API_BASE=\"https://example.test/v1/\" # endpoint\n",
        encoding="utf-8",
    )

    config = AppConfig.from_env(env={}, env_file=env_file, project_root=tmp_path)

    assert config.llm.api_key == "secret value"
    assert config.llm.api_base == "https://example.test/v1/"


def test_defaults_match_notebook_glm_configuration(tmp_path: Path) -> None:
    config = AppConfig.from_env(env={}, env_file=None, project_root=tmp_path)

    assert config.llm.extraction_model == "glm-4.7-flash"
    assert config.llm.query_model == "glm-4.7"
    assert config.graph.backend == "json"
    assert config.graph.file == tmp_path / "data" / "output" / "graph.json"


def test_llm_validation_reports_missing_key_without_leaking_values(tmp_path: Path) -> None:
    config = AppConfig.from_env(env={}, env_file=None, project_root=tmp_path)

    with pytest.raises(ConfigurationError, match="GLM_API_KEY"):
        config.llm.validate()


def test_neo4j_backend_requires_password(tmp_path: Path) -> None:
    config = AppConfig.from_env(
        env={"GRAPH_BACKEND": "neo4j"}, env_file=None, project_root=tmp_path
    )

    with pytest.raises(ConfigurationError, match="NEO4J_PASSWORD"):
        config.validate_graph_backend()


def test_invalid_numeric_configuration_has_actionable_name(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="CHUNK_SIZE"):
        AppConfig.from_env(
            env={"CHUNK_SIZE": "not-an-integer"},
            env_file=None,
            project_root=tmp_path,
        )
