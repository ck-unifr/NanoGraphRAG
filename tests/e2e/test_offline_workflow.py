"""Offline end-to-end proof of the persisted Graph RAG workflow."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from nanographrag.extraction.extractor import LLMKnowledgeExtractor
from nanographrag.graph.json_store import JsonGraphStore
from nanographrag.ingestion.loader import CsvDocumentLoader
from nanographrag.ingestion.splitter import SlidingWindowTextSplitter
from nanographrag.pipeline import GraphBuildPipeline, QuestionAnsweringPipeline
from nanographrag.rag.generator import GroundedAnswerGenerator
from nanographrag.rag.retriever import GraphRetriever

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class ExtractionClient:
    def complete(self, prompt: str, **kwargs: Any) -> str:
        del prompt, kwargs
        return json.dumps(
            {
                "entities": [
                    {"name": "OpenAI", "type": "组织", "description": "AI company"},
                    {
                        "name": "Copyright Act",
                        "type": "法律法规",
                        "description": "Copyright legislation",
                    },
                ],
                "relationships": [
                    {
                        "source": "OpenAI",
                        "target": "Copyright Act",
                        "type": "引用",
                        "description": "The article links training to copyright law",
                    }
                ],
            },
            ensure_ascii=False,
        )


class AnswerClient:
    def complete(self, prompt: str, **kwargs: Any) -> str:
        assert "OpenAI --[引用]--> Copyright Act" in prompt
        assert kwargs["thinking"] == "enabled"
        return "图谱显示 OpenAI 与版权法之间存在引用关系。"


def test_csv_to_persisted_graph_to_grounded_answer(tmp_path: Path) -> None:
    graph_file = tmp_path / "graph.json"
    store = JsonGraphStore(graph_file)
    build = GraphBuildPipeline(
        loader=CsvDocumentLoader(
            PROJECT_ROOT / "examples" / "ai_copyright_sample.csv",
            limit=2,
        ),
        splitter=SlidingWindowTextSplitter(chunk_size=500, chunk_overlap=50),
        extractor=LLMKnowledgeExtractor(ExtractionClient()),
        graph_store=store,
        max_workers=2,
    )

    report = build.run()
    restored = JsonGraphStore(graph_file)
    question_answering = QuestionAnsweringPipeline(
        GraphRetriever(restored, depth=1),
        GroundedAnswerGenerator(AnswerClient()),
    )
    answer = question_answering.ask("OpenAI 与版权法有什么关系？")

    assert report.document_count == 2
    assert report.entity_count == 2
    assert report.relationship_count == 1
    assert restored.stats() == store.stats()
    assert answer.text == "图谱显示 OpenAI 与版权法之间存在引用关系。"
    assert answer.sources == (
        "https://example.test/ai-case",
        "https://example.test/training-copyright",
    )
