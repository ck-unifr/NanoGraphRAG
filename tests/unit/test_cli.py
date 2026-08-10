"""CLI parsers must stay usable without loading credentials or external services."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from nanographrag import cli
from nanographrag.cli import ask_main, build_main, collect_main
from nanographrag.collection import CollectedItem, SearchHit
from nanographrag.config import AppConfig
from nanographrag.graph.json_store import JsonGraphStore
from nanographrag.models import Entity, ExtractionResult, Relationship


@pytest.mark.parametrize("entrypoint", [collect_main, build_main, ask_main])
def test_command_help_exits_successfully(entrypoint) -> None:
    with pytest.raises(SystemExit) as error_info:
        entrypoint(["--help"])

    assert error_info.value.code == 0


def _config(tmp_path: Path, **values: str) -> AppConfig:
    return AppConfig.from_env(
        env={
            "GLM_API_KEY": "test-key",
            "SERPAPI_KEY": "search-key",
            **values,
        },
        env_file=None,
        project_root=tmp_path,
    )


class StubClient:
    def __init__(self, response: str) -> None:
        self.response = response

    def complete(self, prompt: str, **kwargs: Any) -> str:
        del prompt, kwargs
        return self.response


def test_collect_command_writes_dataset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    output = tmp_path / "collected.csv"

    class StubCollectionPipeline:
        def __init__(self, **kwargs: Any) -> None:
            assert kwargs["max_workers"] == 2

        def collect(self, queries, results_per_query):
            assert queries == ["AI law"]
            assert results_per_query == 3
            return [
                CollectedItem(
                    SearchHit("AI law", "Title", "https://a.test", "article"),
                    full_text="Article",
                    status="success",
                )
            ]

    monkeypatch.setattr(cli, "_config", lambda _: config)
    monkeypatch.setattr(cli, "CollectionPipeline", StubCollectionPipeline)

    exit_code = collect_main(
        [
            "--query",
            "AI law",
            "--output",
            str(output),
            "--limit",
            "3",
            "--workers",
            "2",
            "--delay",
            "0",
        ]
    )

    assert exit_code == 0
    assert output.is_file()
    assert "有效内容 1/1" in capsys.readouterr().out


def test_collect_command_reports_missing_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        cli,
        "_config",
        lambda _: AppConfig.from_env(env={}, env_file=None, project_root=tmp_path),
    )

    assert collect_main([]) == 2
    assert "SERPAPI_KEY" in capsys.readouterr().err


def test_build_command_runs_real_pipeline_with_injected_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "dataset.csv"
    source.write_text(
        "title,url,status,full_text\nA,https://a.test,success,OpenAI cites copyright law.\n",
        encoding="utf-8",
    )
    response = json.dumps(
        {
            "entities": [
                {"name": "OpenAI", "type": "组织", "description": "Company"},
                {"name": "Copyright Act", "type": "法律法规", "description": "Law"},
            ],
            "relationships": [
                {
                    "source": "OpenAI",
                    "target": "Copyright Act",
                    "type": "引用",
                    "description": "Citation",
                }
            ],
        },
        ensure_ascii=False,
    )
    config = _config(tmp_path)
    monkeypatch.setattr(cli, "_config", lambda _: config)
    monkeypatch.setattr(cli, "create_llm_client", lambda config, purpose: StubClient(response))

    exit_code = build_main(
        [
            "--input",
            str(source),
            "--backend",
            "memory",
            "--workers",
            "1",
            "--chunk-size",
            "100",
            "--chunk-overlap",
            "0",
        ]
    )

    assert exit_code == 0
    assert "实体 2，关系 1" in capsys.readouterr().out


def test_build_command_reports_missing_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "_config", lambda _: _config(tmp_path))

    assert build_main(["--input", str(tmp_path / "missing.csv")]) == 2
    assert "does not exist" in capsys.readouterr().err


def test_ask_command_reads_json_graph_and_prints_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    graph_file = tmp_path / "graph.json"
    store = JsonGraphStore(graph_file)
    store.write(
        ExtractionResult(
            entities=(
                Entity(
                    name="OpenAI",
                    type="组织",
                    properties={"url": "https://a.test"},
                ),
                Entity(name="Copyright Act", type="法律法规"),
            ),
            relationships=(Relationship(source="OpenAI", target="Copyright Act", type="引用"),),
        )
    )
    config = _config(tmp_path, GRAPH_FILE=str(graph_file))
    extraction_client = StubClient('{"entities": ["OpenAI"]}')
    query_client = StubClient("OpenAI 引用了版权法。")
    monkeypatch.setattr(cli, "_config", lambda _: config)
    monkeypatch.setattr(
        cli,
        "create_llm_client",
        lambda config, purpose: extraction_client if purpose == "extraction" else query_client,
    )

    exit_code = ask_main(["OpenAI 引用了什么？"])
    output = capsys.readouterr().out

    assert exit_code == 0
    assert "OpenAI 引用了版权法" in output
    assert "https://a.test" in output


def test_ask_command_reports_empty_graph(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    monkeypatch.setattr(cli, "_config", lambda _: config)

    assert ask_main(["question"]) == 2
    assert "图谱为空" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("entrypoint", "argument"),
    [(collect_main, "--limit"), (build_main, "--workers"), (ask_main, "--top-k")],
)
def test_positive_cli_options_reject_zero(entrypoint, argument: str) -> None:
    with pytest.raises(SystemExit) as error_info:
        entrypoint([argument, "0"])

    assert error_info.value.code == 2
