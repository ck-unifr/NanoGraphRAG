"""Dependency-free domain models shared by every pipeline stage.

The core objects deliberately contain no framework-specific types. Loaders, LLM
clients, and graph databases can therefore be replaced without changing the data
contract between modules.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any


def normalize_name(value: str) -> str:
    """Collapse whitespace while preserving the human-readable spelling."""

    return " ".join(str(value).split())


def _stable_id(prefix: str, *parts: str) -> str:
    canonical = "\x1f".join(part.casefold() for part in parts)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]
    return f"{prefix}_{digest}"


def _copy_mapping(value: Mapping[str, Any]) -> dict[str, Any]:
    """Detach caller-owned dictionaries from frozen domain values."""

    return {str(key): item for key, item in value.items()}


def source_urls(properties: Mapping[str, Any]) -> tuple[str, ...]:
    """Return normalized, de-duplicated provenance URLs from graph properties."""

    urls: set[str] = set()
    primary = str(properties.get("url") or "").strip()
    if primary:
        urls.add(primary)
    accumulated = properties.get("source_urls", ())
    if isinstance(accumulated, (list, tuple, set)):
        urls.update(str(value).strip() for value in accumulated if str(value).strip())
    return tuple(sorted(urls))


@dataclass(frozen=True)
class Document:
    """A validated source document before chunking.

    The identifier is content-based. Re-loading the same source produces the same
    ID, which makes retries and graph updates idempotent.
    """

    text: str
    metadata: Mapping[str, Any] = field(default_factory=dict)
    id: str = ""

    def __post_init__(self) -> None:
        text = str(self.text).strip()
        if not text:
            raise ValueError("document text must not be empty")
        metadata = _copy_mapping(self.metadata)
        identifier = (
            self.id.strip()
            if self.id
            else _stable_id(
                "doc",
                text,
                json.dumps(metadata, sort_keys=True, ensure_ascii=False, default=str),
            )
        )
        object.__setattr__(self, "text", text)
        object.__setattr__(self, "metadata", metadata)
        object.__setattr__(self, "id", identifier)


@dataclass(frozen=True)
class TextChunk:
    """A numbered text window with source-document provenance."""

    text: str
    document_id: str
    index: int
    metadata: Mapping[str, Any] = field(default_factory=dict)
    id: str = ""

    def __post_init__(self) -> None:
        text = str(self.text).strip()
        document_id = str(self.document_id).strip()
        if not text:
            raise ValueError("chunk text must not be empty")
        if not document_id:
            raise ValueError("document_id must not be empty")
        if self.index < 0:
            raise ValueError("chunk index must be zero or greater")
        identifier = (
            self.id.strip() if self.id else _stable_id("chunk", document_id, str(self.index), text)
        )
        object.__setattr__(self, "text", text)
        object.__setattr__(self, "document_id", document_id)
        object.__setattr__(self, "metadata", _copy_mapping(self.metadata))
        object.__setattr__(self, "id", identifier)


@dataclass(frozen=True)
class Entity:
    """A named graph entity.

    Identity uses only the normalized name. This follows the notebook's graph
    behavior and lets relationships refer to names without framework-generated IDs.
    """

    name: str
    type: str
    description: str = ""
    properties: Mapping[str, Any] = field(default_factory=dict)
    id: str = ""

    def __post_init__(self) -> None:
        name = normalize_name(self.name)
        entity_type = normalize_name(self.type)
        if not name:
            raise ValueError("entity name must not be empty")
        if not entity_type:
            raise ValueError("entity type must not be empty")
        identifier = self.id.strip() if self.id else _stable_id("entity", name)
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "type", entity_type)
        object.__setattr__(self, "description", str(self.description).strip())
        object.__setattr__(self, "properties", _copy_mapping(self.properties))
        object.__setattr__(self, "id", identifier)


@dataclass(frozen=True)
class Relationship:
    """A directed, typed relationship between two entity names."""

    source: str
    target: str
    type: str
    description: str = ""
    properties: Mapping[str, Any] = field(default_factory=dict)
    id: str = ""

    def __post_init__(self) -> None:
        source = normalize_name(self.source)
        target = normalize_name(self.target)
        relation_type = normalize_name(self.type)
        if not source or not target:
            raise ValueError("relationship endpoints must not be empty")
        if not relation_type:
            raise ValueError("relationship type must not be empty")
        identifier = (
            self.id.strip() if self.id else _stable_id("relation", source, relation_type, target)
        )
        object.__setattr__(self, "source", source)
        object.__setattr__(self, "target", target)
        object.__setattr__(self, "type", relation_type)
        object.__setattr__(self, "description", str(self.description).strip())
        object.__setattr__(self, "properties", _copy_mapping(self.properties))
        object.__setattr__(self, "id", identifier)

    @property
    def source_id(self) -> str:
        return _stable_id("entity", self.source)

    @property
    def target_id(self) -> str:
        return _stable_id("entity", self.target)


@dataclass(frozen=True)
class ExtractionResult:
    """Validated entity and relationship output for one or more chunks."""

    entities: tuple[Entity, ...] = ()
    relationships: tuple[Relationship, ...] = ()

    def __post_init__(self) -> None:
        entities = tuple(self.entities)
        relationships = tuple(self.relationships)
        names = {entity.name.casefold() for entity in entities}
        for relationship in relationships:
            missing = [
                name
                for name in (relationship.source, relationship.target)
                if name.casefold() not in names
            ]
            if missing:
                raise ValueError("relationship references missing entities: " + ", ".join(missing))
        object.__setattr__(self, "entities", entities)
        object.__setattr__(self, "relationships", relationships)


@dataclass(frozen=True)
class GraphContext:
    """A bounded subgraph supplied to answer generation."""

    entities: tuple[Entity, ...] = ()
    relationships: tuple[Relationship, ...] = ()
    truncated: bool = False

    @property
    def is_empty(self) -> bool:
        return not self.entities

    def to_prompt_text(self) -> str:
        """Render deterministic evidence that is easy for an LLM to cite."""

        entity_lines = [
            f"- {entity.name}（{entity.type}）：{entity.description or '无说明'}"
            for entity in sorted(self.entities, key=lambda item: item.name.casefold())
        ]
        relationship_lines = [
            (
                f"- {relation.source} --[{relation.type}]--> {relation.target}"
                + (f"：{relation.description}" if relation.description else "")
            )
            for relation in sorted(
                self.relationships,
                key=lambda item: (
                    item.source.casefold(),
                    item.type.casefold(),
                    item.target.casefold(),
                ),
            )
        ]
        suffix = "\n注意：上下文已达到检索上限。" if self.truncated else ""
        return (
            "实体：\n"
            + ("\n".join(entity_lines) or "- 无")
            + "\n\n关系：\n"
            + ("\n".join(relationship_lines) or "- 无")
            + suffix
        )


@dataclass(frozen=True)
class Answer:
    """A generated answer together with the exact graph evidence used."""

    question: str
    text: str
    context: GraphContext = field(default_factory=GraphContext)

    def __post_init__(self) -> None:
        question = str(self.question).strip()
        text = str(self.text).strip()
        if not question:
            raise ValueError("question must not be empty")
        if not text:
            raise ValueError("answer text must not be empty")
        object.__setattr__(self, "question", question)
        object.__setattr__(self, "text", text)

    @property
    def sources(self) -> tuple[str, ...]:
        urls = {url for entity in self.context.entities for url in source_urls(entity.properties)}
        return tuple(sorted(urls))
