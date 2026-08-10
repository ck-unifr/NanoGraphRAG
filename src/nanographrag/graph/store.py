"""Backend-independent graph contract and in-memory reference implementation."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from threading import RLock
from typing import Protocol

from nanographrag.models import (
    Entity,
    ExtractionResult,
    GraphContext,
    Relationship,
    source_urls,
)


class GraphIntegrityError(ValueError):
    """A write would create a relationship with a missing endpoint."""


@dataclass(frozen=True)
class GraphStats:
    entity_count: int
    relationship_count: int


class GraphStore(Protocol):
    """Storage port consumed by graph construction and retrieval."""

    def write(self, result: ExtractionResult) -> None:
        """Atomically upsert one validated graph fragment."""

    def get_entity(self, entity_id: str) -> Entity | None:
        """Return one entity by stable ID."""

    def find_entities(self, terms: Sequence[str], limit: int = 5) -> list[Entity]:
        """Find likely seed entities for a natural-language query."""

    def neighborhood(
        self, entity_ids: Sequence[str], depth: int = 1, limit: int = 50
    ) -> GraphContext:
        """Return a bounded neighborhood around seed entity IDs."""

    def stats(self) -> GraphStats:
        """Return current graph size."""

    def clear(self) -> None:
        """Remove graph data owned by this store."""

    def close(self) -> None:
        """Release storage resources."""


def _richer_text(first: str, second: str) -> str:
    """Keep the more informative description during idempotent upserts."""

    return second if len(second) > len(first) else first


def _merge_properties(
    current: Mapping[str, object], incoming: Mapping[str, object]
) -> dict[str, object]:
    merged = {**dict(current), **dict(incoming)}
    urls = sorted({*source_urls(current), *source_urls(incoming)})
    if urls:
        merged["source_urls"] = urls
    return merged


def _merge_entity(current: Entity, incoming: Entity) -> Entity:
    return Entity(
        id=current.id,
        name=current.name,
        type=current.type,
        description=_richer_text(current.description, incoming.description),
        properties=_merge_properties(current.properties, incoming.properties),
    )


def _merge_relationship(current: Relationship, incoming: Relationship) -> Relationship:
    return Relationship(
        id=current.id,
        source=current.source,
        target=current.target,
        type=current.type,
        description=_richer_text(current.description, incoming.description),
        properties=_merge_properties(current.properties, incoming.properties),
    )


class InMemoryGraphStore:
    """Thread-safe reference store used by tests and small experiments."""

    def __init__(self) -> None:
        self._entities: dict[str, Entity] = {}
        self._relationships: dict[str, Relationship] = {}
        self._lock = RLock()

    def write(self, result: ExtractionResult) -> None:
        with self._lock:
            available_ids = set(self._entities)
            available_ids.update(entity.id for entity in result.entities)
            for relationship in result.relationships:
                if relationship.source_id not in available_ids:
                    raise GraphIntegrityError(
                        f"relationship source entity is missing: {relationship.source}"
                    )
                if relationship.target_id not in available_ids:
                    raise GraphIntegrityError(
                        f"relationship target entity is missing: {relationship.target}"
                    )

            # Work on copies so validation or merging cannot expose a partial write.
            entities = dict(self._entities)
            relationships = dict(self._relationships)
            for entity in result.entities:
                current_entity = entities.get(entity.id)
                entities[entity.id] = (
                    _merge_entity(current_entity, entity) if current_entity is not None else entity
                )
            for relationship in result.relationships:
                current_relationship = relationships.get(relationship.id)
                relationships[relationship.id] = (
                    _merge_relationship(current_relationship, relationship)
                    if current_relationship is not None
                    else relationship
                )
            self._entities = entities
            self._relationships = relationships

    def get_entity(self, entity_id: str) -> Entity | None:
        with self._lock:
            return self._entities.get(entity_id)

    @staticmethod
    def _match_score(entity: Entity, terms: Sequence[str]) -> int:
        name = entity.name.casefold()
        score = 0
        for raw_term in terms:
            term = raw_term.strip().casefold()
            if not term:
                continue
            if term == name:
                score = max(score, 1000)
            elif name in term:
                score = max(score, 800 + min(len(name), 100))
            elif term in name:
                score = max(score, 600 + min(len(term), 100))
            tokens = re.findall(r"[\w-]+", term, flags=re.UNICODE)
            token_matches = sum(len(token) for token in tokens if len(token) > 1 and token in name)
            if token_matches:
                score = max(score, 400 + token_matches)
        return score

    def find_entities(self, terms: Sequence[str], limit: int = 5) -> list[Entity]:
        if limit < 1:
            raise ValueError("entity search limit must be greater than zero")
        with self._lock:
            ranked = [
                (self._match_score(entity, terms), entity) for entity in self._entities.values()
            ]
        matches = [(score, entity) for score, entity in ranked if score > 0]
        matches.sort(key=lambda item: (-item[0], item[1].name.casefold()))
        return [entity for _, entity in matches[:limit]]

    def neighborhood(
        self, entity_ids: Sequence[str], depth: int = 1, limit: int = 50
    ) -> GraphContext:
        if depth < 0:
            raise ValueError("retrieval depth must not be negative")
        if limit < 1:
            raise ValueError("context limit must be greater than zero")
        with self._lock:
            entities = dict(self._entities)
            relationships = dict(self._relationships)

        selected = {entity_id for entity_id in entity_ids if entity_id in entities}
        selected = set(sorted(selected)[:limit])
        frontier = set(selected)
        truncated = len(selected) < len(
            {entity_id for entity_id in entity_ids if entity_id in entities}
        )
        ordered_relationships = sorted(relationships.values(), key=lambda item: item.id)

        for _ in range(depth):
            if not frontier:
                break
            next_frontier: set[str] = set()
            for relationship in ordered_relationships:
                candidate: str | None = None
                if relationship.source_id in frontier:
                    candidate = relationship.target_id
                elif relationship.target_id in frontier:
                    candidate = relationship.source_id
                if candidate is None or candidate in selected:
                    continue
                if len(selected) >= limit:
                    truncated = True
                    continue
                selected.add(candidate)
                next_frontier.add(candidate)
            frontier = next_frontier

        context_entities = tuple(
            sorted(
                (entities[entity_id] for entity_id in selected),
                key=lambda item: item.name.casefold(),
            )
        )
        context_relationships = tuple(
            relationship
            for relationship in ordered_relationships
            if relationship.source_id in selected and relationship.target_id in selected
        )
        return GraphContext(
            entities=context_entities,
            relationships=context_relationships,
            truncated=truncated,
        )

    def stats(self) -> GraphStats:
        with self._lock:
            return GraphStats(len(self._entities), len(self._relationships))

    def snapshot(self) -> ExtractionResult:
        with self._lock:
            return ExtractionResult(
                entities=tuple(sorted(self._entities.values(), key=lambda item: item.id)),
                relationships=tuple(sorted(self._relationships.values(), key=lambda item: item.id)),
            )

    def clear(self) -> None:
        with self._lock:
            self._entities = {}
            self._relationships = {}

    def close(self) -> None:
        """The in-memory implementation owns no external resources."""
