from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from rq.serializers import JSONSerializer

from nanographrag.config import AppConfig
from nanographrag.web.server import run_server
from nanographrag.web.worker import run_worker


def _config(tmp_path: Path, **overrides: str) -> AppConfig:
    return AppConfig.from_env(
        env={"GLM_API_KEY": "test-key", **overrides},
        env_file=None,
        project_root=tmp_path,
    )


def test_server_runs_one_internal_uvicorn_process_with_configured_log_level(
    tmp_path: Path,
) -> None:
    calls: list[tuple[object, dict[str, object]]] = []

    def runner(app: object, **kwargs: object) -> None:
        calls.append((app, kwargs))

    run_server(_config(tmp_path, WEB_LOG_LEVEL="WARNING"), runner=runner)

    assert len(calls) == 1
    app, options = calls[0]
    assert isinstance(app, FastAPI)
    assert options == {
        "host": "0.0.0.0",
        "port": 8000,
        "workers": 1,
        "log_level": "warning",
        "proxy_headers": True,
        "forwarded_allow_ips": "*",
        "server_header": False,
    }


class FakeRedis:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


class FakeWorker:
    def __init__(self, *, result: bool = True, error: Exception | None = None) -> None:
        self.result = result
        self.error = error
        self.work_options: dict[str, object] | None = None

    def work(self, **kwargs: object) -> bool:
        self.work_options = kwargs
        if self.error is not None:
            raise self.error
        return self.result


def test_worker_uses_binary_redis_json_jobs_and_one_fixed_queue(tmp_path: Path) -> None:
    redis = FakeRedis()
    redis_calls: list[tuple[str, dict[str, object]]] = []
    worker_calls: list[tuple[object, dict[str, object]]] = []
    worker = FakeWorker()

    def redis_factory(url: str, **kwargs: object) -> FakeRedis:
        redis_calls.append((url, kwargs))
        return redis

    def worker_factory(queues: object, **kwargs: Any) -> FakeWorker:
        worker_calls.append((queues, kwargs))
        return worker

    result = run_worker(
        _config(tmp_path, QUEUE_URL="redis://queue.test:6379/2", WEB_LOG_LEVEL="DEBUG"),
        redis_factory=redis_factory,
        worker_factory=worker_factory,
    )

    assert result is True
    assert redis_calls == [("redis://queue.test:6379/2", {"decode_responses": False})]
    assert worker_calls == [
        (
            ["graph-build"],
            {
                "connection": redis,
                "serializer": JSONSerializer,
                "name": "nanographrag-build-worker",
            },
        )
    ]
    assert worker.work_options == {
        "logging_level": "DEBUG",
        "with_scheduler": False,
    }
    assert redis.closed is True


def test_worker_closes_redis_when_rq_exits_with_an_error(tmp_path: Path) -> None:
    redis = FakeRedis()

    with pytest.raises(RuntimeError, match="worker stopped"):
        run_worker(
            _config(tmp_path),
            redis_factory=lambda url, **kwargs: redis,
            worker_factory=lambda queues, **kwargs: FakeWorker(
                error=RuntimeError("worker stopped")
            ),
        )

    assert redis.closed is True
