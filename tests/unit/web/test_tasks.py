from pathlib import Path

import pytest

from nanographrag.config import AppConfig
from nanographrag.graph.json_store import JsonGraphStore
from nanographrag.graph.store import GraphStore
from nanographrag.models import Entity, ExtractionResult
from nanographrag.pipeline import BuildReport, GraphBuildError, TransientGraphBuildError
from nanographrag.web.tasks import build_graph, execute_build


def _config(tmp_path: Path, **overrides: str) -> AppConfig:
    return AppConfig.from_env(
        env={"GLM_API_KEY": "test-key", **overrides},
        env_file=None,
        project_root=tmp_path,
    )


class WritingPipeline:
    def __init__(self, store: GraphStore, *, error: Exception | None = None) -> None:
        self.store = store
        self.error = error

    def run(self) -> BuildReport:
        if self.error is not None:
            raise self.error
        self.store.write(ExtractionResult(entities=(Entity(name="新图谱", type="概念"),)))
        return BuildReport(
            document_count=1,
            chunk_count=1,
            successful_chunks=1,
            failed_chunks=0,
            entity_count=1,
            relationship_count=0,
        )


def test_json_build_publishes_complete_new_snapshot(tmp_path: Path) -> None:
    config = _config(tmp_path)
    old = JsonGraphStore(config.graph.file)
    old.write(ExtractionResult(entities=(Entity(name="旧图谱", type="概念"),)))

    report = build_graph(config, pipeline_factory=WritingPipeline)

    snapshot = JsonGraphStore(config.graph.file).snapshot()
    assert report.entity_count == 1
    assert [entity.name for entity in snapshot.entities] == ["新图谱"]
    assert list(config.graph.file.parent.glob(f".{config.graph.file.name}.*.staging")) == []


def test_json_build_failure_keeps_target_bytes_and_removes_staging(tmp_path: Path) -> None:
    config = _config(tmp_path)
    old = JsonGraphStore(config.graph.file)
    old.write(ExtractionResult(entities=(Entity(name="旧图谱", type="概念"),)))
    before = config.graph.file.read_bytes()

    with pytest.raises(GraphBuildError, match="extract failed"):
        build_graph(
            config,
            pipeline_factory=lambda store: WritingPipeline(
                store, error=GraphBuildError("extract failed")
            ),
        )

    assert config.graph.file.read_bytes() == before
    assert list(config.graph.file.parent.glob(f".{config.graph.file.name}.*.staging")) == []


def test_json_publish_failure_keeps_target_bytes(tmp_path: Path) -> None:
    config = _config(tmp_path)
    old = JsonGraphStore(config.graph.file)
    old.write(ExtractionResult(entities=(Entity(name="旧图谱", type="概念"),)))
    before = config.graph.file.read_bytes()

    def fail_replace(source: str | Path, target: str | Path) -> None:
        del source, target
        raise OSError("disk failure")

    with pytest.raises(OSError, match="disk failure"):
        build_graph(config, pipeline_factory=WritingPipeline, replace=fail_replace)

    assert config.graph.file.read_bytes() == before
    assert list(config.graph.file.parent.glob(f".{config.graph.file.name}.*.staging")) == []


class TaskLock:
    def __init__(self, owner: str | None = "job") -> None:
        self.owner_id = owner
        self.refresh_calls = 0
        self.release_calls = 0

    def acquire(self, job_id: str, ttl_seconds: int) -> bool:
        del job_id, ttl_seconds
        return False

    def owner(self) -> str | None:
        return self.owner_id

    def refresh(self, job_id: str, ttl_seconds: int) -> bool:
        del ttl_seconds
        self.refresh_calls += 1
        return self.owner_id == job_id

    def release(self, job_id: str) -> bool:
        if self.owner_id != job_id:
            return False
        self.release_calls += 1
        self.owner_id = None
        return True


def _report() -> BuildReport:
    return BuildReport(
        document_count=2,
        chunk_count=3,
        successful_chunks=2,
        failed_chunks=1,
        entity_count=4,
        relationship_count=5,
        failures=("sensitive provider detail",),
    )


def test_execute_build_retries_only_transient_whole_job_failure(tmp_path: Path) -> None:
    config = _config(tmp_path, BUILD_JOB_MAX_RETRIES="1")
    lock = TaskLock()
    outcomes: list[BuildReport | Exception] = [
        TransientGraphBuildError("temporary"),
        _report(),
    ]
    sleeps: list[float] = []

    def run(_: AppConfig) -> BuildReport:
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    result = execute_build(config, "job", lock, build=run, sleep=sleeps.append)

    assert result["outcome"] == "succeeded"
    assert result["attempt"] == 2
    assert result["report"]["warnings"] == ["1 个文本块抽取失败"]  # type: ignore[index]
    assert "sensitive provider detail" not in str(result)
    assert sleeps == [1.0]
    assert lock.refresh_calls == 2
    assert lock.release_calls == 1


def test_execute_build_preserves_transient_failure_after_retry_budget(
    tmp_path: Path,
) -> None:
    lock = TaskLock()

    def fail(_: AppConfig) -> BuildReport:
        raise TransientGraphBuildError("temporary")

    result = execute_build(
        _config(tmp_path),
        "job",
        lock,
        build=fail,
    )

    assert result == {
        "outcome": "failed",
        "attempt": 1,
        "error": {
            "code": "BUILD_UPSTREAM_ERROR",
            "message": "模型服务暂时不可用。",
            "retryable": True,
        },
    }
    assert lock.release_calls == 1


def test_execute_build_does_not_retry_permanent_failure(tmp_path: Path) -> None:
    lock = TaskLock()
    calls = 0

    def fail(_: AppConfig) -> BuildReport:
        nonlocal calls
        calls += 1
        raise GraphBuildError("secret input detail")

    result = execute_build(_config(tmp_path), "job", lock, build=fail, sleep=lambda _: None)

    assert calls == 1
    assert result == {
        "outcome": "failed",
        "attempt": 1,
        "error": {
            "code": "BUILD_FAILED",
            "message": "知识图谱构建失败。",
            "retryable": False,
        },
    }
    assert "secret input detail" not in str(result)
    assert lock.release_calls == 1


def test_execute_build_refuses_job_that_lost_its_lock(tmp_path: Path) -> None:
    lock = TaskLock(owner="another-job")

    result = execute_build(
        _config(tmp_path),
        "job",
        lock,
        build=lambda _: pytest.fail("build must not run"),
    )

    assert result["outcome"] == "failed"
    assert result["error"]["code"] == "BUILD_LOCK_LOST"  # type: ignore[index]
    assert lock.release_calls == 0
