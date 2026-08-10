"""Single-queue RQ worker entry point for graph builds."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from redis import Redis
from rq import Worker
from rq.serializers import JSONSerializer

from nanographrag.config import AppConfig, find_project_root
from nanographrag.web.jobs import BUILD_QUEUE_NAME

RedisFactory = Callable[..., Redis]
WorkerFactory = Callable[..., Worker]


def _load_config() -> AppConfig:
    root = find_project_root()
    return AppConfig.from_env(env_file=Path(root) / ".env", project_root=root)


def run_worker(
    config: AppConfig,
    *,
    redis_factory: RedisFactory = Redis.from_url,
    worker_factory: WorkerFactory = Worker,
) -> bool:
    """Run one worker and close its queue connection on every exit path."""

    config.validate_web()
    connection = redis_factory(config.jobs.queue_url, decode_responses=False)
    try:
        worker = worker_factory(
            [BUILD_QUEUE_NAME],
            connection=connection,
            serializer=JSONSerializer,
            name="nanographrag-build-worker",
        )
        return worker.work(
            logging_level=config.web.log_level,
            with_scheduler=False,
        )
    finally:
        connection.close()


def main() -> None:
    run_worker(_load_config())


if __name__ == "__main__":  # pragma: no cover - exercised through the console script
    main()
