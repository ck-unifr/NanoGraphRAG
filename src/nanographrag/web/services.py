"""Framework-independent Web use cases and status values."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol

from nanographrag.application import create_graph_store, create_llm_client
from nanographrag.config import AppConfig, ConfigurationError
from nanographrag.graph.store import GraphStore
from nanographrag.llm import CompletionClient
from nanographrag.pipeline import QuestionAnsweringPipeline
from nanographrag.rag.generator import GroundedAnswerGenerator
from nanographrag.rag.retriever import GraphRetriever, LLMQueryAnalyzer

BuildStatus = Literal["queued", "running", "succeeded", "failed", "canceled", "unknown"]
GraphAvailability = Literal["absent", "empty", "ready", "error"]
ReadinessStatus = Literal["ready", "degraded"]


@dataclass(frozen=True)
class ActiveBuild:
    job_id: str
    status: BuildStatus


@dataclass(frozen=True)
class ReadinessChecks:
    model_configured: bool
    queue_reachable: bool
    data_directory_readable: bool
    build_input_available: bool
    graph_backend_supported: bool


@dataclass(frozen=True)
class ReadinessResult:
    status: ReadinessStatus
    checks: ReadinessChecks


@dataclass(frozen=True)
class GraphStatus:
    availability: GraphAvailability
    backend: str
    entity_count: int
    relationship_count: int
    active_build: ActiveBuild | None = None
    error_code: str | None = None


@dataclass(frozen=True)
class QuestionContext:
    entity_count: int
    relationship_count: int
    truncated: bool


@dataclass(frozen=True)
class QuestionResult:
    question: str
    answer: str
    sources: tuple[str, ...]
    context: QuestionContext


class GraphNotReadyError(RuntimeError):
    """A question cannot run until a non-empty graph is available."""


class GraphUnavailableError(RuntimeError):
    """The configured graph backend could not be read."""


class QueueState(Protocol):
    """Small queue view needed by health and graph status use cases."""

    def ping(self) -> bool:
        """Return whether the queue server responds."""

    def active_build(self) -> ActiveBuild | None:
        """Return the one active graph build, if any."""


class ReadinessProvider(Protocol):
    def check(self) -> ReadinessResult:
        """Return capability checks without contacting the model provider."""


class GraphStatusProvider(Protocol):
    def get(self) -> GraphStatus:
        """Return graph availability independently from build activity."""


class QuestionProvider(Protocol):
    def ask(self, question: str) -> QuestionResult:
        """Answer one question using a fresh graph-store view."""


class CompletionClientFactory(Protocol):
    def __call__(self, config: AppConfig, *, purpose: str) -> CompletionClient:
        """Create the model client assigned to one pipeline role."""


class ReadinessService:
    def __init__(self, config: AppConfig, queue: QueueState) -> None:
        self.config = config
        self.queue = queue

    def _model_configured(self) -> bool:
        try:
            self.config.llm.validate()
        except ConfigurationError:
            return False
        return True

    def _queue_reachable(self) -> bool:
        try:
            return self.queue.ping()
        except Exception:  # Queue drivers expose several connection exception types.
            return False

    def _graph_backend_supported(self) -> bool:
        if self.config.graph.backend not in {"json", "neo4j"}:
            return False
        try:
            self.config.validate_graph_backend()
        except ConfigurationError:
            return False
        return True

    def check(self) -> ReadinessResult:
        data_directory = self.config.web.build_input.parent
        checks = ReadinessChecks(
            model_configured=self._model_configured(),
            queue_reachable=self._queue_reachable(),
            data_directory_readable=(
                data_directory.is_dir() and os.access(data_directory, os.R_OK)
            ),
            build_input_available=self.config.web.build_input.is_file(),
            graph_backend_supported=self._graph_backend_supported(),
        )
        ready = all(
            (
                checks.model_configured,
                checks.queue_reachable,
                checks.data_directory_readable,
                checks.build_input_available,
                checks.graph_backend_supported,
            )
        )
        return ReadinessResult(status="ready" if ready else "degraded", checks=checks)


class GraphStatusService:
    def __init__(
        self,
        config: AppConfig,
        queue: QueueState,
        *,
        store_factory: Callable[[AppConfig], GraphStore] = create_graph_store,
    ) -> None:
        self.config = config
        self.queue = queue
        self.store_factory = store_factory

    def _active_build(self) -> ActiveBuild | None:
        try:
            return self.queue.active_build()
        except Exception:  # Read-only graph status remains useful when the queue is down.
            return None

    def _result(
        self,
        availability: GraphAvailability,
        *,
        entity_count: int = 0,
        relationship_count: int = 0,
        error_code: str | None = None,
    ) -> GraphStatus:
        return GraphStatus(
            availability=availability,
            backend=self.config.graph.backend,
            entity_count=entity_count,
            relationship_count=relationship_count,
            active_build=self._active_build(),
            error_code=error_code,
        )

    def get(self) -> GraphStatus:
        if self.config.graph.backend == "memory":
            return self._result("error", error_code="WEB_UNSUPPORTED_GRAPH_BACKEND")
        if self.config.graph.backend == "json" and not self.config.graph.file.exists():
            return self._result("absent")

        store: GraphStore | None = None
        try:
            store = self.store_factory(self.config)
            statistics = store.stats()
        except ValueError:
            return self._result("error", error_code="GRAPH_FILE_INVALID")
        except (ConfigurationError, OSError):
            return self._result("error", error_code="GRAPH_UNAVAILABLE")
        except Exception:
            if self.config.graph.backend == "neo4j":
                return self._result("error", error_code="GRAPH_BACKEND_UNAVAILABLE")
            raise
        finally:
            if store is not None:
                store.close()

        availability: GraphAvailability = "ready" if statistics.entity_count > 0 else "empty"
        return self._result(
            availability,
            entity_count=statistics.entity_count,
            relationship_count=statistics.relationship_count,
        )


class QuestionService:
    """Compose the existing retrieval and generation pipeline for HTTP use."""

    def __init__(
        self,
        config: AppConfig,
        *,
        store_factory: Callable[[AppConfig], GraphStore] = create_graph_store,
        client_factory: CompletionClientFactory = create_llm_client,
    ) -> None:
        self.config = config
        self.store_factory = store_factory
        self.client_factory = client_factory

    def ask(self, question: str) -> QuestionResult:
        question = question.strip()
        if not question:
            raise ValueError("question must not be empty")
        self.config.llm.validate()

        try:
            store = self.store_factory(self.config)
        except ValueError as error:
            raise GraphNotReadyError("graph is not readable") from error
        except OSError as error:
            raise GraphUnavailableError("graph backend is unavailable") from error

        try:
            try:
                statistics = store.stats()
            except Exception as error:
                raise GraphUnavailableError("graph backend is unavailable") from error
            if statistics.entity_count == 0:
                raise GraphNotReadyError("graph is absent or empty")

            extraction_client = self.client_factory(self.config, purpose="extraction")
            query_client = self.client_factory(self.config, purpose="query")
            pipeline = QuestionAnsweringPipeline(
                retriever=GraphRetriever(
                    graph_store=store,
                    analyzer=LLMQueryAnalyzer(extraction_client),
                    top_k_entities=self.config.graph.top_k_entities,
                    depth=self.config.graph.retrieval_depth,
                    context_limit=self.config.graph.max_context_entities,
                ),
                generator=GroundedAnswerGenerator(query_client),
            )
            answer = pipeline.ask(question)
            return QuestionResult(
                question=answer.question,
                answer=answer.text,
                sources=answer.sources,
                context=QuestionContext(
                    entity_count=len(answer.context.entities),
                    relationship_count=len(answer.context.relationships),
                    truncated=answer.context.truncated,
                ),
            )
        finally:
            store.close()
