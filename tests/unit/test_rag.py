"""Retrieval and generation remain independently replaceable and testable."""

from __future__ import annotations

from typing import Any

import pytest

from nanographrag.graph.store import InMemoryGraphStore
from nanographrag.models import Entity, ExtractionResult, GraphContext, Relationship
from nanographrag.rag.generator import GroundedAnswerGenerator
from nanographrag.rag.retriever import GraphRetriever, LLMQueryAnalyzer


class StubClient:
    def __init__(self, responses: list[str]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def complete(self, prompt: str, **kwargs: Any) -> str:
        self.calls.append({"prompt": prompt, **kwargs})
        return self.responses.pop(0)


def _store() -> InMemoryGraphStore:
    store = InMemoryGraphStore()
    store.write(
        ExtractionResult(
            entities=(
                Entity(name="OpenAI", type="组织", properties={"url": "https://a.test"}),
                Entity(name="Copyright Act", type="法律法规"),
            ),
            relationships=(Relationship(source="OpenAI", target="Copyright Act", type="引用"),),
        )
    )
    return store


def test_retriever_uses_question_directly_without_analyzer() -> None:
    context = GraphRetriever(_store()).retrieve("OpenAI 是否引用法律？")

    assert {entity.name for entity in context.entities} == {"OpenAI", "Copyright Act"}


def test_llm_query_analyzer_returns_unique_clean_terms() -> None:
    analyzer = LLMQueryAnalyzer(StubClient(['{"entities":[" OpenAI ","OpenAI",""]}']))

    assert analyzer.analyze("question") == ("OpenAI",)


def test_retriever_rejects_blank_question() -> None:
    with pytest.raises(ValueError, match="question"):
        GraphRetriever(_store()).retrieve("  ")


def test_generator_does_not_call_model_for_empty_context() -> None:
    client = StubClient(["must not be used"])
    generator = GroundedAnswerGenerator(client)

    answer = generator.generate("Question", GraphContext())

    assert answer.text == "知识图谱中没有找到足够的信息来回答该问题。"
    assert client.calls == []


def test_generator_builds_grounded_prompt_and_returns_sources() -> None:
    client = StubClient(["Grounded answer"])
    generator = GroundedAnswerGenerator(client)
    context = GraphRetriever(_store()).retrieve("OpenAI")

    answer = generator.generate("What did OpenAI cite?", context)

    assert answer.text == "Grounded answer"
    assert answer.sources == ("https://a.test",)
    assert "OpenAI --[引用]--> Copyright Act" in client.calls[0]["prompt"]
    assert client.calls[0]["thinking"] == "enabled"
