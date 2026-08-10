"""The extractor is tested against deterministic LLM responses."""

from __future__ import annotations

import json
from typing import Any

import pytest

from nanographrag.extraction.extractor import (
    ExtractionError,
    ExtractionValidationError,
    LLMKnowledgeExtractor,
)
from nanographrag.extraction.prompts import AI_COPYRIGHT_ONTOLOGY
from nanographrag.models import TextChunk


class StubClient:
    def __init__(self, response: str = "", error: Exception | None = None) -> None:
        self.response = response
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def complete(self, prompt: str, **kwargs: Any) -> str:
        self.calls.append({"prompt": prompt, **kwargs})
        if self.error:
            raise self.error
        return self.response


def _response() -> str:
    return json.dumps(
        {
            "entities": [
                {"name": " OpenAI ", "type": "组织", "description": "Company"},
                {"name": "OpenAI", "type": "组织", "description": "Duplicate"},
                {"name": "Copyright Act", "type": "法律法规", "description": "Law"},
            ],
            "relationships": [
                {
                    "source": "OpenAI",
                    "target": "Copyright Act",
                    "type": "引用",
                    "description": "Grounded",
                },
                {
                    "source": "OpenAI",
                    "target": "Missing",
                    "type": "引用",
                    "description": "Dangling",
                },
            ],
        },
        ensure_ascii=False,
    )


def test_extractor_builds_valid_deduplicated_graph() -> None:
    client = StubClient(_response())
    extractor = LLMKnowledgeExtractor(client, ontology=AI_COPYRIGHT_ONTOLOGY)
    chunk = TextChunk(
        text="OpenAI cites the Copyright Act.",
        document_id="doc",
        index=0,
        metadata={"url": "https://source.test"},
    )

    result = extractor.extract(chunk)

    assert [entity.name for entity in result.entities] == ["OpenAI", "Copyright Act"]
    assert len(result.relationships) == 1
    assert result.entities[0].properties["chunk_id"] == chunk.id
    assert result.entities[0].properties["url"] == "https://source.test"
    assert client.calls[0]["json_mode"] is True
    assert client.calls[0]["thinking"] == "disabled"


def test_extractor_accepts_json_in_markdown_fence() -> None:
    client = StubClient(f"```json\n{_response()}\n```")

    result = LLMKnowledgeExtractor(client).extract(
        TextChunk(text="content", document_id="doc", index=0)
    )

    assert len(result.entities) == 2


def test_extractor_rejects_unknown_ontology_type() -> None:
    response = json.dumps(
        {
            "entities": [{"name": "X", "type": "未知类型", "description": ""}],
            "relationships": [],
        },
        ensure_ascii=False,
    )

    with pytest.raises(ExtractionValidationError, match="未知类型"):
        LLMKnowledgeExtractor(StubClient(response)).extract(
            TextChunk(text="content", document_id="doc", index=0)
        )


@pytest.mark.parametrize("response", ["not json", "[]", '{"entities": "bad"}'])
def test_extractor_reports_malformed_structured_output(response: str) -> None:
    with pytest.raises(ExtractionValidationError):
        LLMKnowledgeExtractor(StubClient(response)).extract(
            TextChunk(text="content", document_id="doc", index=0)
        )


def test_extractor_wraps_client_error_with_chunk_context() -> None:
    client = StubClient(error=RuntimeError("Insufficient Balance"))
    chunk = TextChunk(text="content", document_id="doc", index=3)

    with pytest.raises(ExtractionError, match="Insufficient Balance") as error_info:
        LLMKnowledgeExtractor(client).extract(chunk)

    assert error_info.value.chunk_id == chunk.id
