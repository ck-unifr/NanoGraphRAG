"""Question analysis and bounded graph-context retrieval."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from nanographrag.extraction.extractor import (
    ExtractionValidationError,
    parse_json_object,
)
from nanographrag.extraction.prompts import (
    QUERY_ENTITY_SYSTEM_PROMPT,
    build_query_entity_prompt,
)
from nanographrag.graph.store import GraphStore
from nanographrag.llm import CompletionClient
from nanographrag.models import GraphContext


class QueryAnalyzer(Protocol):
    def analyze(self, question: str) -> Sequence[str]:
        """Return likely graph entity names from a question."""


class Retriever(Protocol):
    def retrieve(self, question: str) -> GraphContext:
        """Return grounded graph evidence for one question."""


class LLMQueryAnalyzer:
    """Use the fast extraction model to identify explicit entity names."""

    def __init__(self, client: CompletionClient) -> None:
        self.client = client

    def analyze(self, question: str) -> tuple[str, ...]:
        response = self.client.complete(
            build_query_entity_prompt(question),
            system=QUERY_ENTITY_SYSTEM_PROMPT,
            json_mode=True,
            thinking="disabled",
        )
        payload = parse_json_object(response)
        raw_entities = payload.get("entities", [])
        if not isinstance(raw_entities, list):
            raise ExtractionValidationError("query entities must be a JSON array")
        entities: list[str] = []
        seen: set[str] = set()
        for raw_entity in raw_entities:
            if not isinstance(raw_entity, str):
                raise ExtractionValidationError("query entity names must be strings")
            entity = " ".join(raw_entity.split())
            key = entity.casefold()
            if entity and key not in seen:
                seen.add(key)
                entities.append(entity)
        return tuple(entities)


class GraphRetriever:
    """Resolve seed entities, then expand their bounded graph neighborhood."""

    def __init__(
        self,
        graph_store: GraphStore,
        analyzer: QueryAnalyzer | None = None,
        *,
        top_k_entities: int = 5,
        depth: int = 1,
        context_limit: int = 50,
    ) -> None:
        if top_k_entities < 1:
            raise ValueError("top_k_entities must be greater than zero")
        if depth < 0:
            raise ValueError("depth must not be negative")
        if context_limit < 1:
            raise ValueError("context_limit must be greater than zero")
        self.graph_store = graph_store
        self.analyzer = analyzer
        self.top_k_entities = top_k_entities
        self.depth = depth
        self.context_limit = context_limit

    def retrieve(self, question: str) -> GraphContext:
        question = question.strip()
        if not question:
            raise ValueError("question must not be empty")
        analyzed_terms = tuple(self.analyzer.analyze(question)) if self.analyzer else ()
        # Including the original question preserves lexical retrieval when an
        # analyzer returns only part of an entity name.
        terms = (*analyzed_terms, question)
        seeds = self.graph_store.find_entities(terms, limit=self.top_k_entities)
        if not seeds:
            return GraphContext()
        return self.graph_store.neighborhood(
            [entity.id for entity in seeds],
            depth=self.depth,
            limit=self.context_limit,
        )
