from pathlib import Path
from typing import Any

import pytest

from nanographrag.config import AppConfig, ConfigurationError
from nanographrag.graph.json_store import JsonGraphStore
from nanographrag.models import Entity, ExtractionResult
from nanographrag.web.services import GraphNotReadyError, QuestionService


def _config(tmp_path: Path, **overrides: str) -> AppConfig:
    return AppConfig.from_env(
        env={"GLM_API_KEY": "test-key", **overrides},
        env_file=None,
        project_root=tmp_path,
    )


class StubCompletionClient:
    def __init__(self, response: str) -> None:
        self.response = response
        self.calls: list[dict[str, Any]] = []

    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        json_mode: bool = False,
        thinking: str | None = None,
    ) -> str:
        self.calls.append(
            {
                "prompt": prompt,
                "system": system,
                "json_mode": json_mode,
                "thinking": thinking,
            }
        )
        return self.response


def test_question_service_uses_fresh_graph_and_both_model_roles(tmp_path: Path) -> None:
    config = _config(tmp_path)
    extraction = StubCompletionClient('{"entities":["版权"]}')
    query = StubCompletionClient("训练使用需要评估版权授权。")
    clients = {"extraction": extraction, "query": query}

    def client_factory(_: AppConfig, purpose: str) -> StubCompletionClient:
        return clients[purpose]

    service = QuestionService(config, client_factory=client_factory)
    store = JsonGraphStore(config.graph.file)
    store.write(
        ExtractionResult(
            entities=(
                Entity(
                    name="版权",
                    type="概念",
                    description="保护作品表达",
                    properties={"url": "https://example.test/copyright"},
                ),
            )
        )
    )

    result = service.ask("训练数据有什么版权风险？")

    assert result.answer == "训练使用需要评估版权授权。"
    assert result.sources == ("https://example.test/copyright",)
    assert result.context.entity_count == 1
    assert result.context.relationship_count == 0
    assert result.context.truncated is False
    assert extraction.calls[0]["json_mode"] is True
    assert extraction.calls[0]["thinking"] == "disabled"
    assert query.calls[0]["thinking"] == "enabled"


def test_question_service_rejects_missing_or_empty_graph(tmp_path: Path) -> None:
    service = QuestionService(
        _config(tmp_path),
        client_factory=lambda _config, _purpose: StubCompletionClient("unused"),
    )

    with pytest.raises(GraphNotReadyError, match="graph"):
        service.ask("问题")


def test_question_service_validates_model_before_opening_graph(tmp_path: Path) -> None:
    config = _config(tmp_path, GLM_API_KEY="")
    store_calls = 0

    def store_factory(_: AppConfig):
        nonlocal store_calls
        store_calls += 1
        raise AssertionError("store must not be opened")

    service = QuestionService(config, store_factory=store_factory)

    with pytest.raises(ConfigurationError, match="GLM_API_KEY"):
        service.ask("问题")

    assert store_calls == 0


def test_question_service_returns_no_context_answer_without_query_model_call(
    tmp_path: Path,
) -> None:
    config = _config(tmp_path)
    store = JsonGraphStore(config.graph.file)
    store.write(ExtractionResult(entities=(Entity(name="作者", type="人物"),)))
    extraction = StubCompletionClient('{"entities":["不存在的实体"]}')
    query = StubCompletionClient("must not be called")

    result = QuestionService(
        config,
        client_factory=lambda _config, purpose: {
            "extraction": extraction,
            "query": query,
        }[purpose],
    ).ask("完全无关的问题")

    assert "没有找到足够的信息" in result.answer
    assert result.sources == ()
    assert result.context.entity_count == 0
    assert query.calls == []
