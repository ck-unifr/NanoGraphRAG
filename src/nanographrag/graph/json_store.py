"""Atomic local JSON persistence for a zero-infrastructure quick start."""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from nanographrag.graph.store import InMemoryGraphStore
from nanographrag.models import Entity, ExtractionResult, Relationship


class JsonGraphStore(InMemoryGraphStore):
    """Persist the in-memory graph after every successful mutation.

    The format is deliberately simple and versioned. It is intended for learning,
    local demos, and tests; Neo4j remains the adapter for concurrent deployments.
    """

    FORMAT_VERSION = 1

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        super().__init__()
        if self.path.exists():
            self._load()

    @staticmethod
    def _entity_from_dict(value: Mapping[str, Any]) -> Entity:
        return Entity(
            id=str(value.get("id") or ""),
            name=str(value["name"]),
            type=str(value["type"]),
            description=str(value.get("description") or ""),
            properties=dict(value.get("properties") or {}),
        )

    @staticmethod
    def _relationship_from_dict(value: Mapping[str, Any]) -> Relationship:
        return Relationship(
            id=str(value.get("id") or ""),
            source=str(value["source"]),
            target=str(value["target"]),
            type=str(value["type"]),
            description=str(value.get("description") or ""),
            properties=dict(value.get("properties") or {}),
        )

    def _load(self) -> None:
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict) or payload.get("version") != self.FORMAT_VERSION:
                raise ValueError("unsupported format version")
            raw_entities = payload.get("entities", [])
            raw_relationships = payload.get("relationships", [])
            if not isinstance(raw_entities, list) or not isinstance(raw_relationships, list):
                raise ValueError("entities and relationships must be arrays")
            result = ExtractionResult(
                entities=tuple(self._entity_from_dict(item) for item in raw_entities),
                relationships=tuple(
                    self._relationship_from_dict(item) for item in raw_relationships
                ),
            )
        except (KeyError, TypeError, json.JSONDecodeError, ValueError) as error:
            raise ValueError(f"invalid graph file {self.path}: {error}") from error
        super().write(result)

    @staticmethod
    def _entity_dict(entity: Entity) -> dict[str, Any]:
        return {
            "id": entity.id,
            "name": entity.name,
            "type": entity.type,
            "description": entity.description,
            "properties": dict(entity.properties),
        }

    @staticmethod
    def _relationship_dict(relationship: Relationship) -> dict[str, Any]:
        return {
            "id": relationship.id,
            "source": relationship.source,
            "target": relationship.target,
            "type": relationship.type,
            "description": relationship.description,
            "properties": dict(relationship.properties),
        }

    def _persist(self) -> None:
        snapshot = self.snapshot()
        payload = {
            "version": self.FORMAT_VERSION,
            "entities": [self._entity_dict(entity) for entity in snapshot.entities],
            "relationships": [
                self._relationship_dict(relationship) for relationship in snapshot.relationships
            ],
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary_name = ""
        try:
            with tempfile.NamedTemporaryFile(
                "w",
                encoding="utf-8",
                dir=self.path.parent,
                prefix=f".{self.path.name}.",
                suffix=".tmp",
                delete=False,
            ) as handle:
                temporary_name = handle.name
                json.dump(payload, handle, ensure_ascii=False, indent=2, default=str)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary_name, self.path)
        finally:
            if temporary_name and os.path.exists(temporary_name):
                os.unlink(temporary_name)

    def write(self, result: ExtractionResult) -> None:
        with self._lock:
            old_entities = dict(self._entities)
            old_relationships = dict(self._relationships)
            super().write(result)
            try:
                self._persist()
            except Exception:
                self._entities = old_entities
                self._relationships = old_relationships
                raise

    def clear(self) -> None:
        with self._lock:
            super().clear()
            self._persist()

    def close(self) -> None:
        """Writes are already durable; kept for the common store contract."""
