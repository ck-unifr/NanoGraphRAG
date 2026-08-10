"""Neo4j adapter tests verify transactions and parameterized Cypher without a server."""

from __future__ import annotations

import sys
from collections.abc import Callable, Mapping
from types import SimpleNamespace
from typing import Any

import pytest

from nanographrag.graph.neo4j_store import Neo4jGraphStore
from nanographrag.models import Entity, ExtractionResult, Relationship


class FakeResult:
    def __init__(self, records: list[Mapping[str, Any]] | None = None) -> None:
        self.records = records or []

    def __iter__(self):
        return iter(self.records)


class FakeTransaction:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Mapping[str, Any]]] = []
        self.responses: list[FakeResult] = []

    def run(self, query: str, **parameters: Any) -> FakeResult:
        self.calls.append((query, parameters))
        return self.responses.pop(0) if self.responses else FakeResult()


class FakeSession:
    def __init__(self, transaction: FakeTransaction) -> None:
        self.transaction = transaction

    def __enter__(self) -> FakeSession:
        return self

    def __exit__(self, *args: Any) -> None:
        return None

    def execute_write(self, callback: Callable[[FakeTransaction], None]) -> None:
        callback(self.transaction)

    def run(self, query: str, **parameters: Any) -> FakeResult:
        return self.transaction.run(query, **parameters)


class FakeDriver:
    def __init__(self) -> None:
        self.transaction = FakeTransaction()
        self.database: str | None = None
        self.closed = False

    def session(self, *, database: str) -> FakeSession:
        self.database = database
        return FakeSession(self.transaction)

    def close(self) -> None:
        self.closed = True


def test_neo4j_write_uses_one_transaction_and_parameters() -> None:
    driver = FakeDriver()
    store = Neo4jGraphStore(driver=driver, database="neo4j")
    entities = (
        Entity(name="OpenAI", type="组织"),
        Entity(name="Copyright Act", type="法律法规"),
    )
    result = ExtractionResult(
        entities=entities,
        relationships=(Relationship(source="OpenAI", target="Copyright Act", type="引用"),),
    )

    store.write(result)

    assert driver.database == "neo4j"
    assert len(driver.transaction.calls) == 2
    assert "UNWIND $entities" in driver.transaction.calls[0][0]
    assert driver.transaction.calls[0][1]["entities"][0]["name"] == "OpenAI"
    assert "UNWIND $relationships" in driver.transaction.calls[1][0]
    assert "OpenAI" not in driver.transaction.calls[1][0]


def test_neo4j_write_sanitizes_metadata_for_database_properties() -> None:
    driver = FakeDriver()
    store = Neo4jGraphStore(driver=driver)
    entity = Entity(
        name="OpenAI",
        type="组织",
        properties={
            "none": None,
            "tags": ["AI", "law"],
            "nested": {"country": "US"},
            "id": "must-not-overwrite",
        },
    )

    store.write(ExtractionResult(entities=(entity,)))

    properties = driver.transaction.calls[0][1]["entities"][0]["properties"]
    assert "none" not in properties
    assert "id" not in properties
    assert properties["tags"] == ["AI", "law"]
    assert properties["nested"] == '{"country": "US"}'
    assert driver.transaction.calls[0][1]["entities"][0]["source_urls"] == []
    assert "reduce" in driver.transaction.calls[0][0]


def _entity_record(entity: Entity) -> dict[str, Any]:
    return {
        "entity": {
            "id": entity.id,
            "name": entity.name,
            "entity_type": entity.type,
            "description": entity.description,
            **dict(entity.properties),
        }
    }


def test_neo4j_get_and_find_map_database_records() -> None:
    driver = FakeDriver()
    openai = Entity(name="OpenAI", type="组织", properties={"url": "https://a.test"})
    driver.transaction.responses = [
        FakeResult([_entity_record(openai)]),
        FakeResult([_entity_record(openai)]),
    ]
    store = Neo4jGraphStore(driver=driver)

    restored = store.get_entity(openai.id)
    matches = store.find_entities(["  OPENAI  "], limit=2)

    assert restored == openai
    assert matches == [openai]
    assert driver.transaction.calls[1][1] == {"terms": ["openai"], "limit": 2}


def test_neo4j_get_and_find_handle_no_candidates() -> None:
    driver = FakeDriver()
    store = Neo4jGraphStore(driver=driver)

    assert store.get_entity("missing") is None
    assert store.find_entities([" "]) == []
    with pytest.raises(ValueError, match="limit"):
        store.find_entities(["OpenAI"], limit=0)


def test_neo4j_neighborhood_maps_entities_relationships_and_truncation() -> None:
    driver = FakeDriver()
    first = Entity(name="OpenAI", type="组织")
    second = Entity(name="Copyright Act", type="法律法规")
    third = Entity(name="Court", type="政府机构")
    driver.transaction.responses = [
        FakeResult([_entity_record(first), _entity_record(second), _entity_record(third)]),
        FakeResult(
            [
                {
                    "source": first.name,
                    "target": second.name,
                    "type": "引用",
                    "description": "evidence",
                    "properties": {
                        "id": "database-id",
                        "relationship_type": "引用",
                        "url": "https://a.test",
                    },
                }
            ]
        ),
    ]
    store = Neo4jGraphStore(driver=driver)

    context = store.neighborhood([first.id], depth=2, limit=2)

    assert {entity.name for entity in context.entities} == {first.name, second.name}
    assert context.truncated is True
    assert len(context.relationships) == 1
    assert context.relationships[0].properties == {"url": "https://a.test"}
    assert "*0..2" in driver.transaction.calls[0][0]


def test_neo4j_neighborhood_validates_bounds_and_empty_results() -> None:
    driver = FakeDriver()
    store = Neo4jGraphStore(driver=driver)

    assert store.neighborhood([]).is_empty
    assert store.neighborhood(["missing"]).is_empty
    with pytest.raises(ValueError, match="depth"):
        store.neighborhood(["id"], depth=-1)
    with pytest.raises(ValueError, match="limit"):
        store.neighborhood(["id"], limit=0)


def test_neo4j_stats_and_clear() -> None:
    driver = FakeDriver()
    driver.transaction.responses = [FakeResult([{"entity_count": 3, "relationship_count": 2}])]
    store = Neo4jGraphStore(driver=driver)

    assert store.stats().entity_count == 3
    store.clear()

    assert "DETACH DELETE" in driver.transaction.calls[-1][0]


def test_neo4j_stats_defaults_to_zero() -> None:
    assert Neo4jGraphStore(driver=FakeDriver()).stats().relationship_count == 0


def test_neo4j_connect_uses_optional_driver(monkeypatch: pytest.MonkeyPatch) -> None:
    driver = FakeDriver()

    class GraphDatabase:
        @staticmethod
        def driver(uri: str, auth: tuple[str, str]) -> FakeDriver:
            assert uri == "bolt://test"
            assert auth == ("user", "password")
            return driver

    monkeypatch.setitem(sys.modules, "neo4j", SimpleNamespace(GraphDatabase=GraphDatabase))

    store = Neo4jGraphStore.connect("bolt://test", "user", "password", "custom")

    assert store.driver is driver
    assert store.database == "custom"


@pytest.mark.parametrize(
    ("driver", "database", "message"),
    [(None, "neo4j", "driver"), (FakeDriver(), "  ", "database")],
)
def test_neo4j_constructor_validates_arguments(driver, database: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        Neo4jGraphStore(driver=driver, database=database)


def test_neo4j_close_delegates_to_driver() -> None:
    driver = FakeDriver()
    store = Neo4jGraphStore(driver=driver)

    store.close()

    assert driver.closed is True
