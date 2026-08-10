"""Knowledge-extraction contracts and the structured GLM implementation."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, Protocol

from nanographrag.extraction.prompts import (
    AI_COPYRIGHT_ONTOLOGY,
    EXTRACTION_SYSTEM_PROMPT,
    Ontology,
    build_extraction_prompt,
)
from nanographrag.llm import CompletionClient
from nanographrag.models import Entity, ExtractionResult, Relationship, TextChunk


class ExtractionError(RuntimeError):
    """A model request failed for one text chunk."""

    def __init__(self, chunk_id: str, message: str) -> None:
        super().__init__(f"knowledge extraction failed for chunk {chunk_id}: {message}")
        self.chunk_id = chunk_id


class ExtractionValidationError(ValueError):
    """The model returned JSON that violates the extraction contract."""


class KnowledgeExtractor(Protocol):
    def extract(self, chunk: TextChunk) -> ExtractionResult:
        """Extract a validated graph fragment from one chunk."""


def parse_json_object(text: str) -> dict[str, Any]:
    """Parse a JSON object, tolerating a single Markdown code fence."""

    cleaned = text.strip()
    if cleaned.startswith("```"):
        first_newline = cleaned.find("\n")
        if first_newline < 0 or not cleaned.endswith("```"):
            raise ExtractionValidationError("structured output has an invalid code fence")
        cleaned = cleaned[first_newline + 1 : -3].strip()
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError as error:
        raise ExtractionValidationError(
            f"structured output is not valid JSON: {error.msg}"
        ) from error
    if not isinstance(payload, dict):
        raise ExtractionValidationError("structured output must be a JSON object")
    return payload


def _object_list(payload: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    value = payload.get(key, [])
    if not isinstance(value, list):
        raise ExtractionValidationError(f"'{key}' must be a JSON array")
    if not all(isinstance(item, dict) for item in value):
        raise ExtractionValidationError(f"every '{key}' item must be a JSON object")
    return value


def _required_text(item: Mapping[str, Any], key: str, subject: str) -> str:
    value = item.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ExtractionValidationError(f"{subject}.{key} must be a non-empty string")
    return " ".join(value.split())


class LLMKnowledgeExtractor:
    """Convert a model's JSON response into validated, traceable graph values."""

    def __init__(
        self,
        client: CompletionClient,
        ontology: Ontology = AI_COPYRIGHT_ONTOLOGY,
        max_relationships: int = 20,
    ) -> None:
        if max_relationships < 1:
            raise ValueError("max_relationships must be greater than zero")
        self.client = client
        self.ontology = ontology
        self.max_relationships = max_relationships

    def extract(self, chunk: TextChunk) -> ExtractionResult:
        prompt = build_extraction_prompt(chunk, self.ontology, self.max_relationships)
        try:
            response = self.client.complete(
                prompt,
                system=EXTRACTION_SYSTEM_PROMPT,
                json_mode=True,
                thinking="disabled",
            )
        except Exception as error:
            raise ExtractionError(chunk.id, str(error)) from error
        payload = parse_json_object(response)
        entity_items = _object_list(payload, "entities")
        relationship_items = _object_list(payload, "relationships")
        provenance = {
            **dict(chunk.metadata),
            "document_id": chunk.document_id,
            "chunk_id": chunk.id,
            "chunk_index": chunk.index,
        }

        entities_by_id: dict[str, Entity] = {}
        names: dict[str, str] = {}
        for item in entity_items:
            name = _required_text(item, "name", "entity")
            entity_type = _required_text(item, "type", "entity")
            if entity_type not in self.ontology.entity_types:
                raise ExtractionValidationError(
                    f"unsupported entity type: {entity_type}; allowed: "
                    + ", ".join(self.ontology.entity_types)
                )
            description = str(item.get("description") or "").strip()
            entity = Entity(
                name=name,
                type=entity_type,
                description=description,
                properties=provenance,
            )
            if entity.id not in entities_by_id:
                entities_by_id[entity.id] = entity
                names[entity.name.casefold()] = entity.name

        relationships_by_id: dict[str, Relationship] = {}
        for item in relationship_items[: self.max_relationships]:
            source = _required_text(item, "source", "relationship")
            target = _required_text(item, "target", "relationship")
            relation_value = item.get("type", item.get("relation"))
            if not isinstance(relation_value, str) or not relation_value.strip():
                raise ExtractionValidationError("relationship.type must be a non-empty string")
            relation_type = " ".join(relation_value.split())
            if relation_type not in self.ontology.relationship_types:
                raise ExtractionValidationError(
                    f"unsupported relationship type: {relation_type}; allowed: "
                    + ", ".join(self.ontology.relationship_types)
                )
            source_name = names.get(source.casefold())
            target_name = names.get(target.casefold())
            if source_name is None or target_name is None:
                continue
            relationship = Relationship(
                source=source_name,
                target=target_name,
                type=relation_type,
                description=str(item.get("description") or "").strip(),
                properties=provenance,
            )
            relationships_by_id.setdefault(relationship.id, relationship)

        return ExtractionResult(
            entities=tuple(entities_by_id.values()),
            relationships=tuple(relationships_by_id.values()),
        )
