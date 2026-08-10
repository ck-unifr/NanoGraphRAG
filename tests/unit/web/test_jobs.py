from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest
from rq.serializers import JSONSerializer

from nanographrag.config import AppConfig
from nanographrag.web.jobs import (
    BuildAlreadyActiveError,
    BuildJobBackend,
    BuildNotFoundError,
    BuildQueueService,
    BuildQueueUnavailableError,
    BuildReportSummary,
    RawJob,
    RQJobBackend,
)


def _config(tmp_path: Path, **overrides: str) -> AppConfig:
    return AppConfig.from_env(
        env={"GLM_API_KEY": "test-key", **overrides},
        env_file=None,
        project_root=tmp_path,
    )


class FakeLock:
    def __init__(self, owner: str | None = None) -> None:
        self.owner_id = owner
        self.released: list[str] = []
        self.refreshed: list[tuple[str, int]] = []

    def acquire(self, job_id: str, ttl_seconds: int) -> bool:
        del ttl_seconds
        if self.owner_id is not None:
            return False
        self.owner_id = job_id
        return True

    def owner(self) -> str | None:
        return self.owner_id

    def refresh(self, job_id: str, ttl_seconds: int) -> bool:
        self.refreshed.append((job_id, ttl_seconds))
        return self.owner_id == job_id

    def release(self, job_id: str) -> bool:
        if self.owner_id != job_id:
            return False
        self.released.append(job_id)
        self.owner_id = None
        return True


class FakeBackend(BuildJobBackend):
    def __init__(self) -> None:
        self.jobs: dict[str, RawJob] = {}
        self.enqueued: list[str] = []
        self.enqueue_error: Exception | None = None
        self.reachable = True

    def ping(self) -> bool:
        return self.reachable

    def enqueue(self, job_id: str) -> None:
        if self.enqueue_error is not None:
            raise self.enqueue_error
        self.enqueued.append(job_id)
        self.jobs[job_id] = RawJob(job_id=job_id, status="queued")

    def fetch(self, job_id: str) -> RawJob | None:
        return self.jobs.get(job_id)


def test_build_submission_acquires_lock_before_enqueue(tmp_path: Path) -> None:
    backend = FakeBackend()
    lock = FakeLock()
    service = BuildQueueService(_config(tmp_path), backend, lock)

    submission = service.submit()

    UUID(submission.job_id)
    assert submission.status == "queued"
    assert backend.enqueued == [submission.job_id]
    assert lock.owner() == submission.job_id


def test_build_submission_rejects_an_active_job(tmp_path: Path) -> None:
    backend = FakeBackend()
    backend.jobs["active"] = RawJob(job_id="active", status="started")
    service = BuildQueueService(_config(tmp_path), backend, FakeLock("active"))

    with pytest.raises(BuildAlreadyActiveError) as captured:
        service.submit()

    assert captured.value.active_job_id == "active"


def test_build_submission_reconciles_terminal_lock(tmp_path: Path) -> None:
    backend = FakeBackend()
    backend.jobs["old"] = RawJob(
        job_id="old",
        status="finished",
        result={"outcome": "failed", "attempt": 1, "error": {"code": "BUILD_FAILED"}},
    )
    lock = FakeLock("old")
    service = BuildQueueService(_config(tmp_path), backend, lock)

    submission = service.submit()

    assert lock.released == ["old"]
    assert lock.owner() == submission.job_id


def test_build_submission_releases_its_lock_when_enqueue_fails(tmp_path: Path) -> None:
    backend = FakeBackend()
    backend.enqueue_error = ConnectionError("queue down")
    lock = FakeLock()
    service = BuildQueueService(_config(tmp_path), backend, lock)

    with pytest.raises(BuildQueueUnavailableError):
        service.submit()

    assert len(lock.released) == 1
    assert lock.owner() is None


@pytest.mark.parametrize(
    ("raw_status", "expected"),
    [
        ("created", "queued"),
        ("queued", "queued"),
        ("deferred", "queued"),
        ("scheduled", "queued"),
        ("started", "running"),
        ("failed", "failed"),
        ("stopped", "canceled"),
        ("canceled", "canceled"),
        ("future-status", "unknown"),
    ],
)
def test_build_status_normalizes_rq_states(tmp_path: Path, raw_status: str, expected: str) -> None:
    backend = FakeBackend()
    backend.jobs["job"] = RawJob(job_id="job", status=raw_status)
    service = BuildQueueService(_config(tmp_path), backend, FakeLock("job"))

    assert service.get("job").status == expected


def test_finished_build_maps_sanitized_report_and_releases_lock(tmp_path: Path) -> None:
    backend = FakeBackend()
    backend.jobs["job"] = RawJob(
        job_id="job",
        status="finished",
        created_at=datetime(2026, 8, 10, tzinfo=UTC),
        result={
            "outcome": "succeeded",
            "attempt": 2,
            "report": {
                "document_count": 3,
                "chunk_count": 4,
                "successful_chunks": 3,
                "failed_chunks": 1,
                "entity_count": 5,
                "relationship_count": 6,
                "warnings": ["1 个文本块抽取失败"],
            },
        },
    )
    lock = FakeLock("job")

    result = BuildQueueService(_config(tmp_path), backend, lock).get("job")

    assert result.status == "succeeded"
    assert result.attempt == 2
    assert result.report == BuildReportSummary(
        document_count=3,
        chunk_count=4,
        successful_chunks=3,
        failed_chunks=1,
        entity_count=5,
        relationship_count=6,
        warnings=("1 个文本块抽取失败",),
    )
    assert result.error is None
    assert lock.released == ["job"]


def test_finished_failure_never_exposes_backend_exception(tmp_path: Path) -> None:
    backend = FakeBackend()
    backend.jobs["job"] = RawJob(
        job_id="job",
        status="finished",
        result={
            "outcome": "failed",
            "attempt": 1,
            "error": {
                "code": "BUILD_FAILED",
                "message": "构图失败。",
                "retryable": False,
            },
        },
        exc_info="Traceback with secret-key",
    )

    result = BuildQueueService(_config(tmp_path), backend, FakeLock("job")).get("job")

    assert result.status == "failed"
    assert result.error is not None
    assert result.error.code == "BUILD_FAILED"
    assert "secret-key" not in result.error.message


def test_finished_transient_failure_remains_retryable(tmp_path: Path) -> None:
    backend = FakeBackend()
    backend.jobs["job"] = RawJob(
        job_id="job",
        status="finished",
        result={
            "outcome": "failed",
            "attempt": 1,
            "error": {"code": "BUILD_UPSTREAM_ERROR"},
        },
    )

    result = BuildQueueService(_config(tmp_path), backend, FakeLock("job")).get("job")

    assert result.error is not None
    assert result.error.code == "BUILD_UPSTREAM_ERROR"
    assert result.error.retryable is True


def test_missing_job_has_explicit_error(tmp_path: Path) -> None:
    with pytest.raises(BuildNotFoundError):
        BuildQueueService(_config(tmp_path), FakeBackend(), FakeLock()).get("missing")


def test_active_build_keeps_unknown_lock_owner_conservative(tmp_path: Path) -> None:
    service = BuildQueueService(_config(tmp_path), FakeBackend(), FakeLock("not-enqueued-yet"))

    assert service.active_build() is not None
    assert service.active_build().status == "unknown"  # type: ignore[union-attr]


class FakeRQQueue:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def enqueue_call(self, **kwargs):
        self.calls.append(kwargs)


def test_rq_backend_only_enqueues_fixed_json_safe_task(tmp_path: Path) -> None:
    queue = FakeRQQueue()
    backend = RQJobBackend(object(), _config(tmp_path).jobs, queue=queue)

    backend.enqueue("job-1")

    assert backend.serializer is JSONSerializer
    assert queue.calls == [
        {
            "func": "nanographrag.web.tasks.run_graph_build",
            "args": ("job-1",),
            "job_id": "job-1",
            "timeout": 3600,
            "result_ttl": 86400,
            "failure_ttl": 86400,
            "meta": {"kind": "graph-build", "attempt": 1},
        }
    ]
