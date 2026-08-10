"""Composition helpers and injectable service container for the Web adapter."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import cast

from anyio import CapacityLimiter
from fastapi import Request
from redis import Redis

from nanographrag.config import AppConfig
from nanographrag.web.jobs import (
    BuildQueueService,
    RedisBuildLock,
    RQJobBackend,
)
from nanographrag.web.services import (
    GraphStatusProvider,
    GraphStatusService,
    QuestionProvider,
    QuestionResult,
    QuestionService,
    ReadinessProvider,
    ReadinessService,
)


@dataclass
class WebServices:
    readiness: ReadinessProvider
    graph: GraphStatusProvider
    questions: QuestionProvider | None = None
    question_limiter: CapacityLimiter | None = None
    question_max_length: int = 2000
    question_timeout_seconds: float = 420.0
    question_tasks: set[asyncio.Task[QuestionResult]] = field(default_factory=set)
    builds: BuildQueueService | None = None
    closers: tuple[Callable[[], None], ...] = field(default_factory=tuple)

    def close(self) -> None:
        first_error: Exception | None = None
        for close in reversed(self.closers):
            try:
                close()
            except Exception as error:
                if first_error is None:
                    first_error = error
        if first_error is not None:
            raise first_error


def create_default_services(config: AppConfig) -> WebServices:
    config.validate_web()
    # RQ stores compressed binary fields; response decoding must remain disabled.
    client = Redis.from_url(config.jobs.queue_url, decode_responses=False)
    backend = RQJobBackend(client, config.jobs)
    queue = BuildQueueService(config, backend, RedisBuildLock(client))
    return WebServices(
        readiness=ReadinessService(config, queue),
        graph=GraphStatusService(config, queue),
        questions=QuestionService(config),
        question_limiter=CapacityLimiter(config.web.question_concurrency),
        question_max_length=config.web.question_max_length,
        question_timeout_seconds=config.web.question_timeout_seconds,
        builds=queue,
        closers=(backend.close,),
    )


def get_services(request: Request) -> WebServices:
    return cast(WebServices, request.app.state.services)
