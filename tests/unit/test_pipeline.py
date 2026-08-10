"""Pipeline tests focus on orchestration, failure isolation, and module contracts."""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from nanographrag.graph.store import InMemoryGraphStore
from nanographrag.ingestion.splitter import SlidingWindowTextSplitter
from nanographrag.llm import TransientLLMError
from nanographrag.models import (
    Answer,
    Document,
    Entity,
    ExtractionResult,
    GraphContext,
    Relationship,
    TextChunk,
)
from nanographrag.pipeline import (
    EmptyKnowledgeGraphError,
    GraphBuildError,
    GraphBuildPipeline,
    QuestionAnsweringPipeline,
    TransientGraphBuildError,
)


class StaticLoader:
    def __init__(self, documents: Sequence[Document]) -> None:
        self.documents = list(documents)

    def load(self) -> list[Document]:
        return list(self.documents)


class ScenarioExtractor:
    def extract(self, chunk: TextChunk) -> ExtractionResult:
        if "FAIL" in chunk.text:
            raise RuntimeError("model unavailable")
        if "EMPTY" in chunk.text:
            return ExtractionResult()
        entities = (
            Entity(name="OpenAI", type="组织", properties=chunk.metadata),
            Entity(name="Copyright Act", type="法律法规"),
        )
        return ExtractionResult(
            entities=entities,
            relationships=(Relationship(source="OpenAI", target="Copyright Act", type="引用"),),
        )


def _pipeline(documents: Sequence[Document], **kwargs) -> GraphBuildPipeline:
    return GraphBuildPipeline(
        loader=StaticLoader(documents),
        splitter=SlidingWindowTextSplitter(chunk_size=100, chunk_overlap=0),
        extractor=ScenarioExtractor(),
        graph_store=InMemoryGraphStore(),
        **kwargs,
    )


def test_build_pipeline_reports_successful_graph() -> None:
    pipeline = _pipeline([Document(text="SUCCESS", metadata={"title": "A"})])

    report = pipeline.run()

    assert report.document_count == 1
    assert report.chunk_count == 1
    assert report.successful_chunks == 1
    assert report.failed_chunks == 0
    assert report.entity_count == 2
    assert report.relationship_count == 1


def test_build_pipeline_preserves_success_when_one_chunk_fails() -> None:
    pipeline = _pipeline([Document(text="FAIL"), Document(text="SUCCESS")])

    report = pipeline.run()

    assert report.successful_chunks == 1
    assert report.failed_chunks == 1
    assert "model unavailable" in report.failures[0]


def test_build_pipeline_can_fail_fast_without_writing_partial_graph() -> None:
    store = InMemoryGraphStore()
    pipeline = GraphBuildPipeline(
        loader=StaticLoader([Document(text="SUCCESS"), Document(text="FAIL")]),
        splitter=SlidingWindowTextSplitter(chunk_size=100, chunk_overlap=0),
        extractor=ScenarioExtractor(),
        graph_store=store,
        allow_partial=False,
    )

    with pytest.raises(GraphBuildError, match="model unavailable"):
        pipeline.run()

    assert store.stats().entity_count == 0


def test_build_pipeline_reports_all_extraction_failures() -> None:
    pipeline = _pipeline([Document(text="FAIL"), Document(text="FAIL AGAIN")])

    with pytest.raises(GraphBuildError, match="2/2"):
        pipeline.run()


def test_build_pipeline_preserves_retryable_all_chunk_failure() -> None:
    class TransientExtractor:
        def extract(self, chunk: TextChunk) -> ExtractionResult:
            del chunk
            raise TransientLLMError("provider unavailable")

    pipeline = GraphBuildPipeline(
        loader=StaticLoader([Document(text="first"), Document(text="second")]),
        splitter=SlidingWindowTextSplitter(chunk_size=100, chunk_overlap=0),
        extractor=TransientExtractor(),
        graph_store=InMemoryGraphStore(),
    )

    with pytest.raises(TransientGraphBuildError, match="2/2"):
        pipeline.run()


def test_build_pipeline_distinguishes_successful_empty_extraction() -> None:
    pipeline = _pipeline([Document(text="EMPTY")])

    with pytest.raises(EmptyKnowledgeGraphError, match="no entities"):
        pipeline.run()


def test_build_pipeline_rejects_empty_input() -> None:
    pipeline = _pipeline([])

    with pytest.raises(GraphBuildError, match="no documents"):
        pipeline.run()


class StaticRetriever:
    def retrieve(self, question: str) -> GraphContext:
        return GraphContext(entities=(Entity(name=question, type="概念"),))


class StaticGenerator:
    def generate(self, question: str, context: GraphContext) -> Answer:
        return Answer(question=question, text=context.entities[0].name, context=context)


def test_question_pipeline_composes_retriever_and_generator() -> None:
    pipeline = QuestionAnsweringPipeline(StaticRetriever(), StaticGenerator())

    assert pipeline.ask("copyright").text == "copyright"
