"""RQ/Valkey adapter with deterministic status and lock semantics."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal, Protocol, cast
from uuid import uuid4

from redis import Redis
from rq import Queue
from rq.exceptions import NoSuchJobError
from rq.job import Job, JobStatus
from rq.serializers import JSONSerializer

from nanographrag.config import AppConfig, JobConfig
from nanographrag.web.services import ActiveBuild, BuildStatus

BUILD_QUEUE_NAME = "graph-build"
BUILD_LOCK_KEY = "nanographrag:web:graph-build-lock"
TASK_REFERENCE = "nanographrag.web.tasks.run_graph_build"

_RELEASE_SCRIPT = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""

_REFRESH_SCRIPT = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('expire', KEYS[1], ARGV[2])
end
return 0
"""


@dataclass(frozen=True)
class BuildSubmission:
    job_id: str
    status: Literal["queued"] = "queued"


@dataclass(frozen=True)
class BuildReportSummary:
    document_count: int
    chunk_count: int
    successful_chunks: int
    failed_chunks: int
    entity_count: int
    relationship_count: int
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class BuildFailure:
    code: str
    message: str
    retryable: bool


@dataclass(frozen=True)
class BuildJobState:
    job_id: str
    status: BuildStatus
    created_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    attempt: int = 1
    report: BuildReportSummary | None = None
    error: BuildFailure | None = None


@dataclass(frozen=True)
class RawJob:
    job_id: str
    status: str
    created_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    attempt: int = 1
    result: object = None
    exc_info: str | None = None


class BuildAlreadyActiveError(RuntimeError):
    def __init__(self, active_job_id: str) -> None:
        super().__init__("a graph build is already active")
        self.active_job_id = active_job_id


class BuildQueueUnavailableError(RuntimeError):
    """The queue could not accept or inspect a build job."""


class BuildNotFoundError(LookupError):
    """The requested job does not exist or its result has expired."""


class BuildLock(Protocol):
    def acquire(self, job_id: str, ttl_seconds: int) -> bool: ...

    def owner(self) -> str | None: ...

    def refresh(self, job_id: str, ttl_seconds: int) -> bool: ...

    def release(self, job_id: str) -> bool: ...


class BuildJobBackend(Protocol):
    def ping(self) -> bool: ...

    def enqueue(self, job_id: str) -> None: ...

    def fetch(self, job_id: str) -> RawJob | None: ...


class RQQueuePort(Protocol):
    def enqueue_call(self, **kwargs: Any) -> object: ...


class RedisBuildLock:
    def __init__(self, client: Redis, key: str = BUILD_LOCK_KEY) -> None:
        self.client = client
        self.key = key

    def acquire(self, job_id: str, ttl_seconds: int) -> bool:
        return bool(self.client.set(self.key, job_id, nx=True, ex=ttl_seconds))

    def owner(self) -> str | None:
        value = self.client.get(self.key)
        if value is None:
            return None
        return value.decode() if isinstance(value, bytes) else str(value)

    def refresh(self, job_id: str, ttl_seconds: int) -> bool:
        return bool(self.client.eval(_REFRESH_SCRIPT, 1, self.key, job_id, ttl_seconds))

    def release(self, job_id: str) -> bool:
        return bool(self.client.eval(_RELEASE_SCRIPT, 1, self.key, job_id))


class RQJobBackend:
    serializer = JSONSerializer

    def __init__(
        self,
        client: Redis,
        config: JobConfig,
        *,
        queue: RQQueuePort | None = None,
    ) -> None:
        self.client = client
        self.config = config
        self.queue = queue or cast(
            RQQueuePort,
            Queue(BUILD_QUEUE_NAME, connection=client, serializer=self.serializer),
        )

    def ping(self) -> bool:
        return bool(self.client.ping())

    def enqueue(self, job_id: str) -> None:
        self.queue.enqueue_call(
            func=TASK_REFERENCE,
            args=(job_id,),
            job_id=job_id,
            timeout=self.config.timeout_seconds,
            result_ttl=self.config.result_ttl_seconds,
            failure_ttl=self.config.result_ttl_seconds,
            meta={"kind": "graph-build", "attempt": 1},
        )

    @staticmethod
    def _utc(value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def fetch(self, job_id: str) -> RawJob | None:
        try:
            job = Job.fetch(job_id, connection=self.client, serializer=self.serializer)
        except NoSuchJobError:
            return None
        status = job.get_status(refresh=True)
        raw_status = status.value if isinstance(status, JobStatus) else str(status)
        raw_attempt = job.meta.get("attempt", 1)
        attempt = raw_attempt if isinstance(raw_attempt, int) and raw_attempt > 0 else 1
        return RawJob(
            job_id=job.id,
            status=raw_status,
            created_at=self._utc(getattr(job, "created_at", None)),
            started_at=self._utc(getattr(job, "started_at", None)),
            finished_at=self._utc(getattr(job, "ended_at", None)),
            attempt=attempt,
            result=job.return_value(refresh=False),
        )

    def close(self) -> None:
        self.client.close()


_FAILURE_MESSAGES: dict[str, tuple[str, bool]] = {
    "BUILD_LOCK_LOST": ("构图任务已失去执行锁。", True),
    "CONFIG_NOT_READY": ("构图配置尚未就绪。", False),
    "BUILD_INPUT_NOT_FOUND": ("构图数据集不存在。", False),
    "EMPTY_GRAPH": ("构图完成但没有生成实体。", False),
    "BUILD_FAILED": ("知识图谱构建失败。", False),
    "BUILD_UPSTREAM_ERROR": ("模型服务暂时不可用。", True),
    "BUILD_STORAGE_ERROR": ("知识图谱无法写入。", True),
    "BUILD_INTERNAL_ERROR": ("构图任务发生内部错误。", False),
    "BUILD_WORKER_FAILED": ("构图 worker 异常终止。", True),
    "BUILD_RESULT_INVALID": ("构图任务返回了无效结果。", False),
}


def _failure(code: str) -> BuildFailure:
    safe_code = code if code in _FAILURE_MESSAGES else "BUILD_FAILED"
    message, retryable = _FAILURE_MESSAGES[safe_code]
    return BuildFailure(code=safe_code, message=message, retryable=retryable)


def _positive_int(mapping: dict[str, object], name: str) -> int | None:
    value = mapping.get(name)
    return value if isinstance(value, int) and value >= 0 else None


def _report(value: object) -> BuildReportSummary | None:
    if not isinstance(value, dict):
        return None
    fields = {
        name: _positive_int(value, name)
        for name in (
            "document_count",
            "chunk_count",
            "successful_chunks",
            "failed_chunks",
            "entity_count",
            "relationship_count",
        )
    }
    if any(item is None for item in fields.values()):
        return None
    raw_warnings = value.get("warnings", [])
    if not isinstance(raw_warnings, list) or not all(
        isinstance(item, str) for item in raw_warnings
    ):
        return None
    return BuildReportSummary(
        document_count=cast(int, fields["document_count"]),
        chunk_count=cast(int, fields["chunk_count"]),
        successful_chunks=cast(int, fields["successful_chunks"]),
        failed_chunks=cast(int, fields["failed_chunks"]),
        entity_count=cast(int, fields["entity_count"]),
        relationship_count=cast(int, fields["relationship_count"]),
        warnings=tuple(raw_warnings),
    )


class BuildQueueService:
    """Use case for build submission, status normalization, and stale-lock cleanup."""

    _QUEUED = {"created", "queued", "deferred", "scheduled"}
    _TERMINAL = {"succeeded", "failed", "canceled"}

    def __init__(
        self,
        config: AppConfig,
        backend: BuildJobBackend,
        lock: BuildLock,
    ) -> None:
        self.config = config
        self.backend = backend
        self.lock = lock

    def ping(self) -> bool:
        return self.backend.ping()

    def _state(self, raw: RawJob) -> BuildJobState:
        if raw.status in self._QUEUED:
            status: BuildStatus = "queued"
        elif raw.status == "started":
            status = "running"
        elif raw.status == "finished":
            status = "unknown"
        elif raw.status == "failed":
            status = "failed"
        elif raw.status in {"stopped", "canceled"}:
            status = "canceled"
        else:
            status = "unknown"

        attempt = raw.attempt
        report: BuildReportSummary | None = None
        error: BuildFailure | None = None
        if raw.status == "finished":
            result = raw.result
            if isinstance(result, dict):
                raw_attempt = result.get("attempt")
                if isinstance(raw_attempt, int) and raw_attempt > 0:
                    attempt = raw_attempt
                outcome = result.get("outcome")
                if outcome == "succeeded":
                    report = _report(result.get("report"))
                    if report is not None:
                        status = "succeeded"
                    else:
                        status = "failed"
                        error = _failure("BUILD_RESULT_INVALID")
                elif outcome == "failed":
                    raw_error = result.get("error")
                    code = raw_error.get("code") if isinstance(raw_error, dict) else None
                    status = "failed"
                    error = _failure(str(code or "BUILD_FAILED"))
                else:
                    status = "failed"
                    error = _failure("BUILD_RESULT_INVALID")
            else:
                status = "failed"
                error = _failure("BUILD_RESULT_INVALID")
        elif status == "failed":
            error = _failure("BUILD_WORKER_FAILED")

        return BuildJobState(
            job_id=raw.job_id,
            status=status,
            created_at=raw.created_at,
            started_at=raw.started_at,
            finished_at=raw.finished_at,
            attempt=attempt,
            report=report,
            error=error,
        )

    def _release_terminal_owner(self, job_id: str, state: BuildJobState) -> None:
        if state.status in self._TERMINAL:
            self.lock.release(job_id)

    def submit(self) -> BuildSubmission:
        job_id = str(uuid4())
        if not self.lock.acquire(job_id, self.config.jobs.lock_ttl_seconds):
            owner = self.lock.owner()
            if owner is None:
                if not self.lock.acquire(job_id, self.config.jobs.lock_ttl_seconds):
                    owner = self.lock.owner()
            elif owner:
                try:
                    raw = self.backend.fetch(owner)
                except Exception as error:
                    raise BuildQueueUnavailableError from error
                if raw is not None:
                    state = self._state(raw)
                    self._release_terminal_owner(owner, state)
                    if state.status in self._TERMINAL:
                        if not self.lock.acquire(job_id, self.config.jobs.lock_ttl_seconds):
                            owner = self.lock.owner()
                    else:
                        raise BuildAlreadyActiveError(owner)
                else:
                    raise BuildAlreadyActiveError(owner)
            if self.lock.owner() != job_id:
                raise BuildAlreadyActiveError(owner or "unknown")

        try:
            self.backend.enqueue(job_id)
        except Exception as error:
            self.lock.release(job_id)
            raise BuildQueueUnavailableError from error
        return BuildSubmission(job_id=job_id)

    def get(self, job_id: str) -> BuildJobState:
        try:
            raw = self.backend.fetch(job_id)
        except Exception as error:
            raise BuildQueueUnavailableError from error
        if raw is None:
            raise BuildNotFoundError(job_id)
        state = self._state(raw)
        self._release_terminal_owner(job_id, state)
        return state

    def active_build(self) -> ActiveBuild | None:
        owner = self.lock.owner()
        if owner is None:
            return None
        raw = self.backend.fetch(owner)
        if raw is None:
            return ActiveBuild(job_id=owner, status="unknown")
        state = self._state(raw)
        if state.status in self._TERMINAL:
            self.lock.release(owner)
            return None
        return ActiveBuild(job_id=owner, status=state.status)
