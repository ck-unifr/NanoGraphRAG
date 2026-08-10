"""Composition and orchestration for graph construction and question answering."""

from __future__ import annotations

from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from nanographrag.extraction.extractor import KnowledgeExtractor
from nanographrag.graph.store import GraphStore
from nanographrag.ingestion.loader import DocumentLoader
from nanographrag.ingestion.splitter import TextSplitter
from nanographrag.llm import TransientLLMError
from nanographrag.models import Answer, ExtractionResult, TextChunk
from nanographrag.rag.generator import AnswerGenerator
from nanographrag.rag.retriever import Retriever


class GraphBuildError(RuntimeError):
    """The graph build could not produce a usable result."""


class EmptyKnowledgeGraphError(GraphBuildError):
    """Extraction succeeded but returned no entities."""


class TransientGraphBuildError(GraphBuildError):
    """Every failed extraction was caused by a retryable model failure."""


@dataclass(frozen=True)
class BuildReport:
    """Observable build outcome suitable for CLI output and monitoring."""

    document_count: int
    chunk_count: int
    successful_chunks: int
    failed_chunks: int
    entity_count: int
    relationship_count: int
    failures: tuple[str, ...] = ()


@dataclass(frozen=True)
class _ExtractionOutcome:
    result: ExtractionResult | None = None
    failure: str | None = None
    retryable: bool = False


class GraphBuildPipeline:
    """Coordinate independent modules and commit one atomic graph fragment."""

    def __init__(
        self,
        loader: DocumentLoader,
        splitter: TextSplitter,
        extractor: KnowledgeExtractor,
        graph_store: GraphStore,
        *,
        max_workers: int = 1,
        allow_partial: bool = True,
    ) -> None:
        if max_workers < 1:
            raise ValueError("max_workers must be greater than zero")
        self.loader = loader
        self.splitter = splitter
        self.extractor = extractor
        self.graph_store = graph_store
        self.max_workers = max_workers
        self.allow_partial = allow_partial

    def _extract_one(self, chunk: TextChunk) -> _ExtractionOutcome:
        try:
            return _ExtractionOutcome(result=self.extractor.extract(chunk))
        except Exception as error:  # A chunk is the pipeline's failure-isolation unit.
            return _ExtractionOutcome(
                failure=f"{chunk.id}: {type(error).__name__}: {error}",
                retryable=isinstance(error, TransientLLMError),
            )

    def _extract_all(self, chunks: Sequence[TextChunk]) -> list[_ExtractionOutcome]:
        if self.max_workers == 1:
            return [self._extract_one(chunk) for chunk in chunks]
        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            return list(executor.map(self._extract_one, chunks))

    def run(self) -> BuildReport:
        documents = self.loader.load()
        if not documents:
            raise GraphBuildError("no documents were available after loading and cleaning")
        chunks = [chunk for document in documents for chunk in self.splitter.split(document)]
        if not chunks:
            raise GraphBuildError("no text chunks were produced from the documents")

        outcomes = self._extract_all(chunks)
        results = [outcome.result for outcome in outcomes if outcome.result is not None]
        failures = tuple(outcome.failure for outcome in outcomes if outcome.failure is not None)
        if failures and (not results or not self.allow_partial):
            failure_type = (
                TransientGraphBuildError
                if all(outcome.retryable for outcome in outcomes if outcome.failure is not None)
                else GraphBuildError
            )
            raise failure_type(
                f"knowledge extraction failed ({len(failures)}/{len(chunks)}); "
                f"first error: {failures[0]}"
            )

        entities = tuple(entity for result in results for entity in result.entities)
        relationships = tuple(
            relationship for result in results for relationship in result.relationships
        )
        if not entities:
            raise EmptyKnowledgeGraphError(
                "knowledge extraction completed but produced no entities; "
                "check the source text, ontology, prompt, and model output"
            )

        combined = ExtractionResult(
            entities=entities,
            relationships=relationships,
        )
        self.graph_store.write(combined)
        statistics = self.graph_store.stats()
        return BuildReport(
            document_count=len(documents),
            chunk_count=len(chunks),
            successful_chunks=len(results),
            failed_chunks=len(failures),
            entity_count=statistics.entity_count,
            relationship_count=statistics.relationship_count,
            failures=failures,
        )


class QuestionAnsweringPipeline:
    """Compose retrieval and generation without coupling either implementation."""

    def __init__(self, retriever: Retriever, generator: AnswerGenerator) -> None:
        self.retriever = retriever
        self.generator = generator

    def ask(self, question: str) -> Answer:
        context = self.retriever.retrieve(question)
        return self.generator.generate(question, context)
