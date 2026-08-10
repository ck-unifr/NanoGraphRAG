from pathlib import Path

from nanographrag.config import AppConfig
from nanographrag.graph.json_store import JsonGraphStore
from nanographrag.models import Entity, ExtractionResult
from nanographrag.web.services import (
    ActiveBuild,
    GraphStatusService,
    ReadinessService,
)


def _config(tmp_path: Path, **overrides: str) -> AppConfig:
    defaults = {"GLM_API_KEY": "test-key"}
    return AppConfig.from_env(
        env={**defaults, **overrides},
        env_file=None,
        project_root=tmp_path,
    )


class StubQueueState:
    def __init__(
        self,
        *,
        reachable: bool = True,
        active: ActiveBuild | None = None,
        error: Exception | None = None,
    ) -> None:
        self.reachable = reachable
        self.active = active
        self.error = error

    def ping(self) -> bool:
        if self.error is not None:
            raise self.error
        return self.reachable

    def active_build(self) -> ActiveBuild | None:
        if self.error is not None:
            raise self.error
        return self.active


def test_readiness_reports_each_required_capability(tmp_path: Path) -> None:
    dataset = tmp_path / "data/output/ai_copyright_dataset.csv"
    dataset.parent.mkdir(parents=True)
    dataset.write_text("url,content\nhttps://example.test,text\n", encoding="utf-8")

    result = ReadinessService(_config(tmp_path), StubQueueState()).check()

    assert result.status == "ready"
    assert result.checks.model_configured is True
    assert result.checks.queue_reachable is True
    assert result.checks.data_directory_readable is True
    assert result.checks.build_input_available is True
    assert result.checks.graph_backend_supported is True


def test_readiness_degrades_without_calling_an_external_model(tmp_path: Path) -> None:
    dataset_dir = tmp_path / "data/output"
    dataset_dir.mkdir(parents=True)
    config = _config(tmp_path, GLM_API_KEY="")

    result = ReadinessService(
        config,
        StubQueueState(error=ConnectionError("queue unavailable")),
    ).check()

    assert result.status == "degraded"
    assert result.checks.model_configured is False
    assert result.checks.queue_reachable is False
    assert result.checks.data_directory_readable is True
    assert result.checks.build_input_available is False
    assert result.checks.graph_backend_supported is True


def test_readiness_degrades_when_selected_graph_backend_is_not_configured(
    tmp_path: Path,
) -> None:
    dataset = tmp_path / "data/output/ai_copyright_dataset.csv"
    dataset.parent.mkdir(parents=True)
    dataset.write_text("url,content\nhttps://example.test,text\n", encoding="utf-8")
    config = _config(tmp_path, GRAPH_BACKEND="neo4j", NEO4J_PASSWORD="")

    result = ReadinessService(config, StubQueueState()).check()

    assert result.status == "degraded"
    assert result.checks.graph_backend_supported is False


def test_graph_status_distinguishes_absent_empty_ready_and_invalid_files(tmp_path: Path) -> None:
    config = _config(tmp_path)
    service = GraphStatusService(config, StubQueueState())

    assert service.get().availability == "absent"

    store = JsonGraphStore(config.graph.file)
    store.clear()
    assert service.get().availability == "empty"

    store.write(ExtractionResult(entities=(Entity(name="版权", type="概念"),)))
    ready = service.get()
    assert ready.availability == "ready"
    assert ready.entity_count == 1
    assert ready.relationship_count == 0
    assert ready.error_code is None

    config.graph.file.write_text('{"version": 999}', encoding="utf-8")
    invalid = service.get()
    assert invalid.availability == "error"
    assert invalid.entity_count == 0
    assert invalid.relationship_count == 0
    assert invalid.error_code == "GRAPH_FILE_INVALID"


def test_graph_status_keeps_ready_graph_while_build_is_active(tmp_path: Path) -> None:
    config = _config(tmp_path)
    store = JsonGraphStore(config.graph.file)
    store.write(ExtractionResult(entities=(Entity(name="模型", type="人工智能系统"),)))
    queue = StubQueueState(active=ActiveBuild(job_id="job-1", status="running"))

    result = GraphStatusService(config, queue).get()

    assert result.availability == "ready"
    assert result.active_build == ActiveBuild(job_id="job-1", status="running")


def test_graph_status_remains_available_when_queue_probe_fails(tmp_path: Path) -> None:
    config = _config(tmp_path)
    store = JsonGraphStore(config.graph.file)
    store.write(ExtractionResult(entities=(Entity(name="作者", type="人物"),)))

    result = GraphStatusService(
        config,
        StubQueueState(error=ConnectionError("queue unavailable")),
    ).get()

    assert result.availability == "ready"
    assert result.active_build is None
