"""Typed, environment-backed application configuration.

Configuration is read once at the composition boundary. Business modules receive
explicit values and never access ``os.environ`` directly, which keeps tests isolated
and makes alternative deployment systems straightforward to support.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit


class ConfigurationError(ValueError):
    """Raised when a setting is missing or cannot be parsed."""


def find_project_root(start: Path | None = None) -> Path:
    """Find the nearest parent containing ``pyproject.toml``."""

    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if (candidate / "pyproject.toml").is_file():
            return candidate
    raise FileNotFoundError(f"could not find pyproject.toml from {current}; run inside the project")


def _strip_inline_comment(value: str) -> str:
    quote: str | None = None
    for index, character in enumerate(value):
        if character in {"'", '"'}:
            if quote is None:
                quote = character
            elif quote == character:
                quote = None
        elif character == "#" and quote is None:
            if index == 0 or value[index - 1].isspace():
                return value[:index].rstrip()
    return value.strip()


def read_env_file(path: Path) -> dict[str, str]:
    """Read the simple ``KEY=value`` form used by this project.

    Process environment variables are merged later and always take precedence.
    Invalid lines fail early with a line number instead of being silently ignored.
    """

    if not path.is_file():
        return {}
    values: dict[str, str] = {}
    for line_number, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            raise ConfigurationError(f"invalid .env line {line_number}: expected KEY=value")
        key, raw_value = line.split("=", 1)
        key = key.strip()
        if not key:
            raise ConfigurationError(f"invalid .env line {line_number}: empty key")
        value = _strip_inline_comment(raw_value.strip())
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key] = value
    return values


def _as_int(values: Mapping[str, str], name: str, default: int, minimum: int = 0) -> int:
    raw_value = values.get(name, str(default))
    try:
        value = int(raw_value)
    except (TypeError, ValueError) as error:
        raise ConfigurationError(f"{name} must be an integer") from error
    if value < minimum:
        raise ConfigurationError(f"{name} must be at least {minimum}")
    return value


def _as_float(values: Mapping[str, str], name: str, default: float, minimum: float = 0.0) -> float:
    raw_value = values.get(name, str(default))
    try:
        value = float(raw_value)
    except (TypeError, ValueError) as error:
        raise ConfigurationError(f"{name} must be a number") from error
    if value < minimum:
        raise ConfigurationError(f"{name} must be at least {minimum}")
    return value


def _resolve_path(root: Path, value: str) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else (root / path).resolve()


@dataclass(frozen=True)
class LLMConfig:
    """OpenAI-compatible GLM client settings."""

    api_key: str
    api_base: str
    extraction_model: str
    query_model: str
    timeout_seconds: float = 60.0
    max_retries: int = 2

    def validate(self) -> None:
        if not self.api_key:
            raise ConfigurationError("GLM_API_KEY is required for model calls")
        if not self.api_base.startswith(("http://", "https://")):
            raise ConfigurationError("GLM_API_BASE must be an HTTP(S) URL")
        if not self.extraction_model:
            raise ConfigurationError("EXTRACTION_MODEL must not be empty")
        if not self.query_model:
            raise ConfigurationError("QUERY_MODEL must not be empty")


@dataclass(frozen=True)
class PipelineConfig:
    """Small set of knobs that affect ingestion and graph construction."""

    chunk_size: int = 1200
    chunk_overlap: int = 200
    max_articles: int = 50
    max_relationships_per_chunk: int = 20
    max_workers: int = 4


@dataclass(frozen=True)
class GraphConfig:
    """Persistence and bounded retrieval settings."""

    backend: str
    file: Path
    retrieval_depth: int = 1
    top_k_entities: int = 5
    max_context_entities: int = 50


@dataclass(frozen=True)
class Neo4jConfig:
    uri: str
    username: str
    password: str
    database: str = "neo4j"

    def validate(self) -> None:
        if not self.uri:
            raise ConfigurationError("NEO4J_URI is required")
        if not self.username:
            raise ConfigurationError("NEO4J_USERNAME is required")
        if not self.password:
            raise ConfigurationError("NEO4J_PASSWORD is required for the Neo4j backend")


@dataclass(frozen=True)
class CollectionConfig:
    serpapi_key: str
    max_results_per_query: int = 10
    max_workers: int = 5

    def validate(self) -> None:
        if not self.serpapi_key:
            raise ConfigurationError("SERPAPI_KEY is required for web collection")


@dataclass(frozen=True)
class WebConfig:
    """HTTP application limits and the operator-selected build input."""

    build_input: Path
    question_max_length: int = 2000
    question_concurrency: int = 2
    question_timeout_seconds: float = 420.0
    log_level: str = "INFO"

    def validate(self) -> None:
        if self.question_timeout_seconds > 420:
            raise ConfigurationError(
                "WEB_QUESTION_TIMEOUT_SECONDS must not exceed 420 for the bundled proxy"
            )
        if self.log_level not in {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}:
            raise ConfigurationError(
                "WEB_LOG_LEVEL must be CRITICAL, ERROR, WARNING, INFO, or DEBUG"
            )


@dataclass(frozen=True)
class JobConfig:
    """RQ/Valkey connection, lifetime, and retry settings."""

    queue_url: str
    timeout_seconds: int = 3600
    result_ttl_seconds: int = 86400
    lock_ttl_seconds: int = 3660
    max_retries: int = 0

    def validate(self) -> None:
        parsed = urlsplit(self.queue_url)
        if parsed.scheme not in {"redis", "rediss"} or not parsed.hostname:
            raise ConfigurationError("QUEUE_URL must be a redis:// or rediss:// URL")
        if self.lock_ttl_seconds <= self.timeout_seconds:
            raise ConfigurationError(
                "BUILD_LOCK_TTL_SECONDS must be greater than BUILD_JOB_TIMEOUT_SECONDS"
            )


@dataclass(frozen=True)
class AppConfig:
    """Complete immutable application configuration."""

    project_root: Path
    llm: LLMConfig
    pipeline: PipelineConfig
    graph: GraphConfig
    neo4j: Neo4jConfig
    collection: CollectionConfig
    web: WebConfig
    jobs: JobConfig

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str] | None = None,
        env_file: Path | None = None,
        project_root: Path | None = None,
    ) -> AppConfig:
        """Build configuration with ``env`` overriding values from ``env_file``."""

        root = (project_root or find_project_root()).resolve()
        file_values = read_env_file(env_file) if env_file is not None else {}
        process_values = dict(os.environ if env is None else env)
        values = {**file_values, **process_values}

        chunk_size = _as_int(values, "CHUNK_SIZE", 1200, minimum=1)
        chunk_overlap = _as_int(values, "CHUNK_OVERLAP", 200, minimum=0)
        if chunk_overlap >= chunk_size:
            raise ConfigurationError("CHUNK_OVERLAP must be smaller than CHUNK_SIZE")

        backend = values.get("GRAPH_BACKEND", "json").strip().lower()
        if backend not in {"memory", "json", "neo4j"}:
            raise ConfigurationError("GRAPH_BACKEND must be memory, json, or neo4j")

        graph_file = _resolve_path(root, values.get("GRAPH_FILE", "data/output/graph.json"))
        return cls(
            project_root=root,
            llm=LLMConfig(
                api_key=values.get("GLM_API_KEY", "").strip(),
                api_base=values.get(
                    "GLM_API_BASE", "https://open.bigmodel.cn/api/paas/v4/"
                ).strip(),
                extraction_model=values.get("EXTRACTION_MODEL", "glm-4.7-flash").strip(),
                query_model=values.get("QUERY_MODEL", "glm-4.7").strip(),
                timeout_seconds=_as_float(values, "LLM_TIMEOUT_SECONDS", 60.0, minimum=0.1),
                max_retries=_as_int(values, "LLM_MAX_RETRIES", 2, minimum=0),
            ),
            pipeline=PipelineConfig(
                chunk_size=chunk_size,
                chunk_overlap=chunk_overlap,
                max_articles=_as_int(values, "MAX_ARTICLES", 50, minimum=1),
                max_relationships_per_chunk=_as_int(
                    values, "MAX_RELATIONSHIPS_PER_CHUNK", 20, minimum=1
                ),
                max_workers=_as_int(values, "MAX_WORKERS", 4, minimum=1),
            ),
            graph=GraphConfig(
                backend=backend,
                file=graph_file,
                retrieval_depth=_as_int(values, "RETRIEVAL_DEPTH", 1, minimum=0),
                top_k_entities=_as_int(values, "TOP_K_ENTITIES", 5, minimum=1),
                max_context_entities=_as_int(values, "MAX_CONTEXT_ENTITIES", 50, minimum=1),
            ),
            neo4j=Neo4jConfig(
                uri=values.get("NEO4J_URI", "bolt://localhost:7687").strip(),
                username=values.get("NEO4J_USERNAME", "neo4j").strip(),
                password=values.get("NEO4J_PASSWORD", "").strip(),
                database=values.get("NEO4J_DATABASE", "neo4j").strip(),
            ),
            collection=CollectionConfig(
                serpapi_key=values.get("SERPAPI_KEY", "").strip(),
                max_results_per_query=_as_int(values, "MAX_RESULTS_PER_QUERY", 10, minimum=1),
                max_workers=_as_int(values, "COLLECTION_MAX_WORKERS", 5, minimum=1),
            ),
            web=WebConfig(
                build_input=_resolve_path(
                    root,
                    values.get("WEB_BUILD_INPUT", "data/output/ai_copyright_dataset.csv"),
                ),
                question_max_length=_as_int(values, "WEB_QUESTION_MAX_LENGTH", 2000, minimum=1),
                question_concurrency=_as_int(values, "WEB_QUESTION_CONCURRENCY", 2, minimum=1),
                question_timeout_seconds=_as_float(
                    values, "WEB_QUESTION_TIMEOUT_SECONDS", 420.0, minimum=0.1
                ),
                log_level=values.get("WEB_LOG_LEVEL", "INFO").strip().upper(),
            ),
            jobs=JobConfig(
                queue_url=values.get("QUEUE_URL", "redis://queue:6379/0").strip(),
                timeout_seconds=_as_int(values, "BUILD_JOB_TIMEOUT_SECONDS", 3600, minimum=1),
                result_ttl_seconds=_as_int(
                    values, "BUILD_JOB_RESULT_TTL_SECONDS", 86400, minimum=0
                ),
                lock_ttl_seconds=_as_int(values, "BUILD_LOCK_TTL_SECONDS", 3660, minimum=1),
                max_retries=_as_int(values, "BUILD_JOB_MAX_RETRIES", 0, minimum=0),
            ),
        )

    def validate_graph_backend(self) -> None:
        if self.graph.backend == "neo4j":
            self.neo4j.validate()

    def validate_web(self) -> None:
        """Validate settings that only apply to the multi-process Web stack."""

        if self.graph.backend == "memory":
            raise ConfigurationError("the Web stack does not support the memory graph backend")
        self.web.validate()
        self.jobs.validate()
