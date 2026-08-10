"""Tests for the small, dependency-free domain model."""

from __future__ import annotations

import pytest

from nanographrag.models import (
    Answer,
    Document,
    Entity,
    ExtractionResult,
    GraphContext,
    Relationship,
    TextChunk,
)


def test_document_normalizes_content_and_has_stable_id() -> None:
    first = Document(text="  Copyright evidence  ", metadata={"title": "A"})
    second = Document(text="Copyright evidence", metadata={"title": "A"})

    assert first.text == "Copyright evidence"
    assert first.id == second.id


def test_document_rejects_empty_text() -> None:
    with pytest.raises(ValueError, match="document text"):
        Document(text="  \n ")


def test_chunk_id_depends_on_document_and_position() -> None:
    first = TextChunk(text="same", document_id="doc-a", index=0)
    second = TextChunk(text="same", document_id="doc-a", index=1)

    assert first.id != second.id
    assert first.metadata == {}


@pytest.mark.parametrize("index", [-1, -10])
def test_chunk_rejects_negative_index(index: int) -> None:
    with pytest.raises(ValueError, match="index"):
        TextChunk(text="content", document_id="doc", index=index)


def test_entity_identity_is_case_and_whitespace_insensitive() -> None:
    first = Entity(name="  OpenAI ", type="组织", description="A")
    second = Entity(name="openai", type="人工智能系统", description="B")

    assert first.id == second.id
    assert first.name == "OpenAI"


def test_relationship_identity_is_deterministic() -> None:
    first = Relationship(source="OpenAI", target="Copyright Act", type="引用")
    second = Relationship(source=" openai ", target="copyright act", type="引用")

    assert first.id == second.id


def test_extraction_result_requires_relationship_endpoints() -> None:
    entity = Entity(name="OpenAI", type="组织")
    dangling = Relationship(source="OpenAI", target="Missing", type="引用")

    with pytest.raises(ValueError, match="Missing"):
        ExtractionResult(entities=(entity,), relationships=(dangling,))


def test_graph_context_formats_sorted_grounded_evidence() -> None:
    entities = (
        Entity(name="B", type="法律法规", description="law"),
        Entity(name="A", type="组织", description="company"),
    )
    relation = Relationship(source="A", target="B", type="引用", description="explicit evidence")
    context = GraphContext(entities=entities, relationships=(relation,))

    rendered = context.to_prompt_text()

    assert rendered.index("A（组织）") < rendered.index("B（法律法规）")
    assert "A --[引用]--> B" in rendered
    assert context.is_empty is False


def test_answer_exposes_sources_from_context() -> None:
    entity = Entity(
        name="OpenAI",
        type="组织",
        properties={"url": "https://example.test/a"},
    )
    context = GraphContext(entities=(entity,), relationships=())

    answer = Answer(question="What?", text="Grounded answer", context=context)

    assert answer.sources == ("https://example.test/a",)


def test_answer_combines_primary_and_accumulated_source_urls() -> None:
    entity = Entity(
        name="OpenAI",
        type="组织",
        properties={
            "url": "https://example.test/b",
            "source_urls": ["https://example.test/a", "https://example.test/b"],
        },
    )

    answer = Answer(
        question="What?",
        text="Grounded answer",
        context=GraphContext(entities=(entity,)),
    )

    assert answer.sources == (
        "https://example.test/a",
        "https://example.test/b",
    )
