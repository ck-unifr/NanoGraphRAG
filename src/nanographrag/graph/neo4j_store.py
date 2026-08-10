"""Neo4j adapter implementing the backend-independent graph contract."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from nanographrag.graph.store import GraphStats
from nanographrag.models import (
    Entity,
    ExtractionResult,
    GraphContext,
    Relationship,
    source_urls,
)

_WRITE_ENTITIES = """
UNWIND $entities AS entity
MERGE (node:Entity {id: entity.id})
SET node.name = entity.name,
    node.entity_type = entity.type,
    node.description = entity.description
SET node += entity.properties
SET node.source_urls = reduce(
    accumulated = coalesce(node.source_urls, []),
    url IN entity.source_urls |
    CASE WHEN url IN accumulated THEN accumulated ELSE accumulated + [url] END
)
""".strip()

_WRITE_RELATIONSHIPS = """
UNWIND $relationships AS relationship
MATCH (source:Entity {id: relationship.source_id})
MATCH (target:Entity {id: relationship.target_id})
MERGE (source)-[edge:RELATED {id: relationship.id}]->(target)
SET edge.relationship_type = relationship.type,
    edge.description = relationship.description
SET edge += relationship.properties
SET edge.source_urls = reduce(
    accumulated = coalesce(edge.source_urls, []),
    url IN relationship.source_urls |
    CASE WHEN url IN accumulated THEN accumulated ELSE accumulated + [url] END
)
""".strip()


def _neo4j_properties(properties: Mapping[str, Any]) -> dict[str, Any]:
    """Convert arbitrary metadata to property values accepted by Neo4j."""

    clean: dict[str, Any] = {}
    for key, value in properties.items():
        if value is None:
            continue
        if isinstance(value, (str, int, float, bool)):
            clean[str(key)] = value
        elif isinstance(value, (list, tuple)) and all(
            isinstance(item, (str, int, float, bool)) for item in value
        ):
            clean[str(key)] = list(value)
        else:
            clean[str(key)] = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    return clean


def _entity_payload(entity: Entity) -> dict[str, Any]:
    reserved = {"id", "name", "entity_type", "description", "source_urls"}
    return {
        "id": entity.id,
        "name": entity.name,
        "type": entity.type,
        "description": entity.description,
        "source_urls": list(source_urls(entity.properties)),
        "properties": {
            key: value
            for key, value in _neo4j_properties(entity.properties).items()
            if key not in reserved
        },
    }


def _relationship_payload(relationship: Relationship) -> dict[str, Any]:
    reserved = {"id", "relationship_type", "description", "source_urls"}
    return {
        "id": relationship.id,
        "source_id": relationship.source_id,
        "target_id": relationship.target_id,
        "type": relationship.type,
        "description": relationship.description,
        "source_urls": list(source_urls(relationship.properties)),
        "properties": {
            key: value
            for key, value in _neo4j_properties(relationship.properties).items()
            if key not in reserved
        },
    }


def _as_mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else dict(value)


def _entity_from_properties(properties: Any) -> Entity:
    value = dict(_as_mapping(properties))
    reserved = {"id", "name", "entity_type", "description"}
    return Entity(
        id=str(value.get("id") or ""),
        name=str(value.get("name") or ""),
        type=str(value.get("entity_type") or "概念"),
        description=str(value.get("description") or ""),
        properties={key: item for key, item in value.items() if key not in reserved},
    )


class Neo4jGraphStore:
    """Parameterized Cypher adapter with one transaction per graph fragment."""

    def __init__(self, driver: Any, database: str = "neo4j") -> None:
        if driver is None:
            raise ValueError("driver must not be None")
        if not database.strip():
            raise ValueError("database must not be empty")
        self.driver = driver
        self.database = database.strip()

    @classmethod
    def connect(
        cls,
        uri: str,
        username: str,
        password: str,
        database: str = "neo4j",
    ) -> Neo4jGraphStore:
        """Create a driver lazily so the core package does not require Neo4j."""

        try:
            from neo4j import GraphDatabase  # type: ignore[import-not-found]
        except ImportError as error:
            raise RuntimeError(
                "Neo4j storage requires installation with the 'neo4j' extra"
            ) from error
        driver = GraphDatabase.driver(uri, auth=(username, password))
        return cls(driver=driver, database=database)

    @staticmethod
    def _write_transaction(transaction: Any, result: ExtractionResult) -> None:
        transaction.run(
            _WRITE_ENTITIES,
            entities=[_entity_payload(entity) for entity in result.entities],
        )
        transaction.run(
            _WRITE_RELATIONSHIPS,
            relationships=[
                _relationship_payload(relationship) for relationship in result.relationships
            ],
        )

    def write(self, result: ExtractionResult) -> None:
        with self.driver.session(database=self.database) as session:
            session.execute_write(lambda transaction: self._write_transaction(transaction, result))

    def get_entity(self, entity_id: str) -> Entity | None:
        query = """
        MATCH (entity:Entity {id: $entity_id})
        RETURN properties(entity) AS entity
        LIMIT 1
        """
        with self.driver.session(database=self.database) as session:
            record = next(iter(session.run(query, entity_id=entity_id)), None)
        return _entity_from_properties(record["entity"]) if record is not None else None

    def find_entities(self, terms: Sequence[str], limit: int = 5) -> list[Entity]:
        if limit < 1:
            raise ValueError("entity search limit must be greater than zero")
        normalized = [term.strip().casefold() for term in terms if term.strip()]
        if not normalized:
            return []
        query = """
        MATCH (entity:Entity)
        WHERE any(term IN $terms WHERE
            toLower(entity.name) = term OR
            toLower(entity.name) CONTAINS term OR
            term CONTAINS toLower(entity.name))
        WITH entity,
             max(CASE
                 WHEN toLower(entity.name) IN $terms THEN 3
                 WHEN any(term IN $terms WHERE term CONTAINS toLower(entity.name)) THEN 2
                 ELSE 1
             END) AS score
        RETURN properties(entity) AS entity
        ORDER BY score DESC, entity.name
        LIMIT $limit
        """
        with self.driver.session(database=self.database) as session:
            records = session.run(query, terms=normalized, limit=limit)
            return [_entity_from_properties(record["entity"]) for record in records]

    def neighborhood(
        self, entity_ids: Sequence[str], depth: int = 1, limit: int = 50
    ) -> GraphContext:
        if depth < 0:
            raise ValueError("retrieval depth must not be negative")
        if limit < 1:
            raise ValueError("context limit must be greater than zero")
        if not entity_ids:
            return GraphContext()
        # Cypher cannot parameterize a relationship depth. The validated integer is
        # the only interpolated value; all user data remains query parameters.
        entity_query = f"""
        MATCH (seed:Entity)
        WHERE seed.id IN $seed_ids
        MATCH path = (seed)-[:RELATED*0..{depth}]-(connected:Entity)
        WITH DISTINCT connected
        RETURN properties(connected) AS entity
        ORDER BY connected.name
        LIMIT $limit
        """
        with self.driver.session(database=self.database) as session:
            records = list(
                session.run(
                    entity_query,
                    seed_ids=list(entity_ids),
                    limit=limit + 1,
                )
            )
            truncated = len(records) > limit
            entities = tuple(
                _entity_from_properties(record["entity"]) for record in records[:limit]
            )
            selected_ids = [entity.id for entity in entities]
            if not selected_ids:
                return GraphContext()
            relationship_query = """
            MATCH (source:Entity)-[edge:RELATED]->(target:Entity)
            WHERE source.id IN $entity_ids AND target.id IN $entity_ids
            RETURN source.name AS source,
                   target.name AS target,
                   edge.relationship_type AS type,
                   edge.description AS description,
                   properties(edge) AS properties
            ORDER BY source.name, type, target.name
            """
            relationship_records = session.run(relationship_query, entity_ids=selected_ids)
            relationships = tuple(
                Relationship(
                    source=str(record["source"]),
                    target=str(record["target"]),
                    type=str(record["type"]),
                    description=str(record["description"] or ""),
                    properties={
                        key: value
                        for key, value in dict(record["properties"]).items()
                        if key not in {"id", "relationship_type", "description"}
                    },
                )
                for record in relationship_records
            )
        return GraphContext(
            entities=entities,
            relationships=relationships,
            truncated=truncated,
        )

    def stats(self) -> GraphStats:
        query = """
        MATCH (entity:Entity)
        WITH count(entity) AS entity_count
        OPTIONAL MATCH (:Entity)-[edge:RELATED]->(:Entity)
        RETURN entity_count, count(edge) AS relationship_count
        """
        with self.driver.session(database=self.database) as session:
            record = next(iter(session.run(query)), None)
        if record is None:
            return GraphStats(0, 0)
        return GraphStats(int(record["entity_count"]), int(record["relationship_count"]))

    def clear(self) -> None:
        with self.driver.session(database=self.database) as session:
            session.run("MATCH (entity:Entity) DETACH DELETE entity")

    def close(self) -> None:
        self.driver.close()
