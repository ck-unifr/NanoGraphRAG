"""Real RQ/Valkey contract tests; enabled explicitly for local or CI runs."""

from __future__ import annotations

import os
from pathlib import Path
from uuid import uuid4

import pytest
from redis import Redis
from rq import Queue, SimpleWorker
from rq.job import Job, JobStatus
from rq.serializers import JSONSerializer

from nanographrag.config import AppConfig
from nanographrag.web.jobs import (
    BuildAlreadyActiveError,
    BuildQueueService,
    RedisBuildLock,
    RQJobBackend,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def queue_client() -> Redis:
    if os.getenv("RUN_QUEUE_INTEGRATION") != "1":
        pytest.skip("set RUN_QUEUE_INTEGRATION=1 and QUEUE_URL to test RQ/Valkey")
    client = Redis.from_url(
        os.getenv("QUEUE_URL", "redis://127.0.0.1:6399/15"),
        decode_responses=False,
    )
    client.ping()
    client.flushdb()
    try:
        yield client
    finally:
        client.flushdb()
        client.close()


def _config(tmp_path: Path) -> AppConfig:
    return AppConfig.from_env(
        env={
            "GLM_API_KEY": "test-key",
            "QUEUE_URL": os.getenv("QUEUE_URL", "redis://127.0.0.1:6399/15"),
        },
        env_file=None,
        project_root=tmp_path,
    )


def test_valkey_lock_is_owner_safe(queue_client: Redis) -> None:
    lock = RedisBuildLock(queue_client, key=f"test-lock:{uuid4()}")

    assert lock.acquire("owner", 30) is True
    assert lock.acquire("other", 30) is False
    assert lock.owner() == "owner"
    assert lock.refresh("other", 60) is False
    assert lock.release("other") is False
    assert lock.refresh("owner", 60) is True
    assert lock.release("owner") is True
    assert lock.owner() is None


def test_rq_backend_and_build_lock_share_real_queue_state(
    queue_client: Redis, tmp_path: Path
) -> None:
    config = _config(tmp_path)
    backend = RQJobBackend(queue_client, config.jobs)
    lock = RedisBuildLock(queue_client, key=f"test-build-lock:{uuid4()}")
    service = BuildQueueService(config, backend, lock)

    submission = service.submit()

    assert service.get(submission.job_id).status == "queued"
    assert service.active_build() is not None
    with pytest.raises(BuildAlreadyActiveError):
        service.submit()


def test_rq_json_serializer_executes_and_persists_result(queue_client: Redis) -> None:
    queue = Queue("json-integration", connection=queue_client, serializer=JSONSerializer)
    job_id = str(uuid4())
    queue.enqueue_call(
        func="operator.add",
        args=(20, 22),
        job_id=job_id,
        result_ttl=60,
    )

    worker = SimpleWorker(
        [queue],
        connection=queue_client,
        serializer=JSONSerializer,
    )
    assert worker.work(burst=True, logging_level="WARNING") is True

    job = Job.fetch(job_id, connection=queue_client, serializer=JSONSerializer)
    assert job.get_status() == JobStatus.FINISHED
    assert job.return_value() == 42
