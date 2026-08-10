"""Backend-independent graph behavior is specified against the memory store."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from nanographrag.graph.json_store import JsonGraphStore
from nanographrag.graph.store import GraphIntegrityError, InMemoryGraphStore
from nanographrag.models import Entity, ExtractionResult, Relationship


def _result() -> ExtractionResult:
    entities = (
        Entity(
            name="OpenAI",
            type="组织",
            description="AI company",
            properties={"url": "https://a.test"},
        ),
        Entity(name="Copyright Act", type="法律法规", description="Law"),
        Entity(name="Court", type="政府机构", description="Court"),
    )
    relationships = (
        Relationship(source="OpenAI", target="Copyright Act", type="引用"),
        Relationship(source="Court", target="OpenAI", type="监管"),
    )
    return ExtractionResult(entities=entities, relationships=relationships)


def test_memory_store_upserts_and_deduplicates_graph() -> None:
    store = InMemoryGraphStore()
    store.write(_result())
    store.write(_result())

    assert store.stats().entity_count == 3
    assert store.stats().relationship_count == 2


def test_memory_store_merges_richer_entity_information() -> None:
    store = InMemoryGraphStore()
    store.write(ExtractionResult(entities=(Entity(name="OpenAI", type="组织"),)))
    richer = Entity(
        name="OpenAI",
        type="组织",
        description="A substantially richer description",
        properties={"source": "article"},
    )

    store.write(ExtractionResult(entities=(richer,)))

    stored = store.get_entity(richer.id)
    assert stored is not None
    assert stored.description == "A substantially richer description"
    assert stored.properties["source"] == "article"


def test_memory_store_accumulates_entity_source_urls() -> None:
    store = InMemoryGraphStore()
    first = Entity(
        name="OpenAI",
        type="组织",
        properties={"url": "https://first.test"},
    )
    second = Entity(
        name="OpenAI",
        type="组织",
        properties={
            "url": "https://second.test",
            "source_urls": ["https://first.test"],
        },
    )

    store.write(ExtractionResult(entities=(first,)))
    store.write(ExtractionResult(entities=(second,)))

    stored = store.get_entity(first.id)
    assert stored is not None
    assert stored.properties["source_urls"] == [
        "https://first.test",
        "https://second.test",
    ]


def test_memory_store_rejects_dangling_relationship_atomically() -> None:
    store = InMemoryGraphStore()
    valid = Entity(name="OpenAI", type="组织")
    # Construction validation is intentionally bypassed to exercise the storage boundary.
    invalid = object.__new__(ExtractionResult)
    object.__setattr__(invalid, "entities", (valid,))
    object.__setattr__(
        invalid,
        "relationships",
        (Relationship(source="OpenAI", target="Missing", type="引用"),),
    )

    with pytest.raises(GraphIntegrityError, match="Missing"):
        store.write(invalid)

    assert store.stats().entity_count == 0


def test_find_entities_matches_name_inside_natural_language_question() -> None:
    store = InMemoryGraphStore()
    store.write(_result())

    matches = store.find_entities(["OpenAI 是否引用了相关法律？"], limit=2)

    assert matches[0].name == "OpenAI"


def test_neighborhood_respects_depth() -> None:
    store = InMemoryGraphStore()
    store.write(_result())
    openai = next(entity for entity in _result().entities if entity.name == "OpenAI")

    depth_zero = store.neighborhood([openai.id], depth=0)
    depth_one = store.neighborhood([openai.id], depth=1)

    assert {entity.name for entity in depth_zero.entities} == {"OpenAI"}
    assert {entity.name for entity in depth_one.entities} == {
        "OpenAI",
        "Copyright Act",
        "Court",
    }
    assert len(depth_one.relationships) == 2


def test_neighborhood_rejects_invalid_limits() -> None:
    store = InMemoryGraphStore()

    with pytest.raises(ValueError, match="depth"):
        store.neighborhood([], depth=-1)
    with pytest.raises(ValueError, match="limit"):
        store.neighborhood([], limit=0)


def test_json_store_round_trips_and_writes_valid_versioned_json(tmp_path: Path) -> None:
    graph_file = tmp_path / "nested" / "graph.json"
    store = JsonGraphStore(graph_file)
    store.write(_result())
    store.close()

    restored = JsonGraphStore(graph_file)
    payload = json.loads(graph_file.read_text(encoding="utf-8"))

    assert payload["version"] == 1
    assert restored.stats() == store.stats()
    assert restored.find_entities(["Copyright Act"])[0].type == "法律法规"


def test_json_store_reports_corrupt_file(tmp_path: Path) -> None:
    graph_file = tmp_path / "graph.json"
    graph_file.write_text("not json", encoding="utf-8")

    with pytest.raises(ValueError, match="graph file"):
        JsonGraphStore(graph_file)


def test_clear_removes_persisted_graph(tmp_path: Path) -> None:
    graph_file = tmp_path / "graph.json"
    store = JsonGraphStore(graph_file)
    store.write(_result())

    store.clear()

    assert JsonGraphStore(graph_file).stats().entity_count == 0
