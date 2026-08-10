"""Versioned HTTP routes with no Graph RAG implementation details."""

from __future__ import annotations

import asyncio
import logging
from typing import Annotated
from uuid import UUID

from anyio import CapacityLimiter, WouldBlock, to_thread
from fastapi import APIRouter, Body, Depends
from fastapi.responses import JSONResponse

from nanographrag.config import ConfigurationError
from nanographrag.extraction.extractor import ExtractionValidationError
from nanographrag.llm import LLMError, LLMTimeoutError, TransientLLMError
from nanographrag.web.dependencies import WebServices, get_services
from nanographrag.web.errors import WebError
from nanographrag.web.jobs import (
    BuildAlreadyActiveError,
    BuildNotFoundError,
    BuildQueueUnavailableError,
)
from nanographrag.web.schemas import (
    ActiveBuildResponse,
    BuildCreateResponse,
    BuildFailureResponse,
    BuildReportResponse,
    BuildStatusResponse,
    GraphStatusResponse,
    LiveResponse,
    QuestionContextResponse,
    QuestionRequest,
    QuestionResponse,
    ReadinessChecksResponse,
    ReadinessResponse,
)
from nanographrag.web.services import (
    GraphNotReadyError,
    GraphUnavailableError,
    QuestionProvider,
    QuestionResult,
)

router = APIRouter(prefix="/api/v1")
Services = Annotated[WebServices, Depends(get_services)]
logger = logging.getLogger(__name__)


async def _run_question(
    provider: QuestionProvider,
    limiter: CapacityLimiter,
    borrower: object,
    question: str,
) -> QuestionResult:
    """Keep the capacity token until the non-cancelable worker thread exits."""

    try:
        return await to_thread.run_sync(
            provider.ask,
            question,
            abandon_on_cancel=False,
        )
    finally:
        # CapacityLimiter uses explicit borrower identity so a child task may release it.
        limiter.release_on_behalf_of(borrower)


def _observe_late_question_result(task: asyncio.Task[QuestionResult]) -> None:
    """Retrieve a detached task exception so asyncio never emits an orphan warning."""

    try:
        error = task.exception()
    except asyncio.CancelledError:
        return
    if error is not None:
        logger.warning(
            "question task failed after the HTTP request stopped waiting",
            extra={"error_type": type(error).__name__},
        )


@router.get("/health/live", response_model=LiveResponse)
def live() -> LiveResponse:
    return LiveResponse()


@router.get("/health/ready", response_model=ReadinessResponse)
def ready(services: Services) -> ReadinessResponse | JSONResponse:
    result = services.readiness.check()
    response = ReadinessResponse(
        status=result.status,
        checks=ReadinessChecksResponse(
            model_configured=result.checks.model_configured,
            queue_reachable=result.checks.queue_reachable,
            data_directory_readable=result.checks.data_directory_readable,
            build_input_available=result.checks.build_input_available,
            graph_backend_supported=result.checks.graph_backend_supported,
        ),
    )
    if result.status == "degraded":
        return JSONResponse(status_code=503, content=response.model_dump(mode="json"))
    return response


@router.get("/graph", response_model=GraphStatusResponse)
def graph(services: Services) -> GraphStatusResponse:
    result = services.graph.get()
    active = (
        ActiveBuildResponse(job_id=result.active_build.job_id, status=result.active_build.status)
        if result.active_build is not None
        else None
    )
    return GraphStatusResponse(
        availability=result.availability,
        backend=result.backend,
        entity_count=result.entity_count,
        relationship_count=result.relationship_count,
        active_build=active,
        error_code=result.error_code,
    )


@router.post("/builds", response_model=BuildCreateResponse, status_code=202)
def create_build(
    services: Services,
    payload: Annotated[None, Body()] = None,
) -> BuildCreateResponse:
    del payload
    if services.builds is None:
        raise WebError(
            code="CONFIG_NOT_READY",
            message="构图服务尚未配置。",
            status_code=503,
        )
    try:
        result = services.builds.submit()
    except BuildAlreadyActiveError as error:
        raise WebError(
            code="BUILD_ALREADY_ACTIVE",
            message="已有构图任务正在执行。",
            status_code=409,
            details={"active_job_id": error.active_job_id},
        ) from error
    except BuildQueueUnavailableError as error:
        raise WebError(
            code="BUILD_QUEUE_UNAVAILABLE",
            message="构图队列当前不可用。",
            status_code=503,
            retryable=True,
        ) from error
    return BuildCreateResponse(
        job_id=result.job_id,
        status=result.status,
        status_url=f"/api/v1/builds/{result.job_id}",
    )


@router.get("/builds/{job_id}", response_model=BuildStatusResponse)
def build_status(job_id: UUID, services: Services) -> BuildStatusResponse:
    if services.builds is None:
        raise WebError(
            code="CONFIG_NOT_READY",
            message="构图服务尚未配置。",
            status_code=503,
        )
    try:
        result = services.builds.get(str(job_id))
    except BuildNotFoundError as error:
        raise WebError(
            code="BUILD_NOT_FOUND",
            message="构图任务不存在或结果已过期。",
            status_code=404,
        ) from error
    except BuildQueueUnavailableError as error:
        raise WebError(
            code="BUILD_QUEUE_UNAVAILABLE",
            message="构图队列当前不可用。",
            status_code=503,
            retryable=True,
        ) from error

    report = (
        BuildReportResponse(
            document_count=result.report.document_count,
            chunk_count=result.report.chunk_count,
            successful_chunks=result.report.successful_chunks,
            failed_chunks=result.report.failed_chunks,
            entity_count=result.report.entity_count,
            relationship_count=result.report.relationship_count,
            warnings=list(result.report.warnings),
        )
        if result.report is not None
        else None
    )
    failure = (
        BuildFailureResponse(
            code=result.error.code,
            message=result.error.message,
            retryable=result.error.retryable,
        )
        if result.error is not None
        else None
    )
    return BuildStatusResponse(
        job_id=result.job_id,
        status=result.status,
        created_at=result.created_at,
        started_at=result.started_at,
        finished_at=result.finished_at,
        attempt=result.attempt,
        report=report,
        error=failure,
    )


@router.post("/questions", response_model=QuestionResponse)
async def question(payload: QuestionRequest, services: Services) -> QuestionResponse:
    if len(payload.question) > services.question_max_length:
        raise WebError(
            code="VALIDATION_ERROR",
            message="请求内容不符合接口约束。",
            status_code=422,
            details={"fields": [{"location": "body.question", "type": "string_too_long"}]},
        )
    if services.questions is None or services.question_limiter is None:
        raise WebError(
            code="CONFIG_NOT_READY",
            message="问答服务尚未配置。",
            status_code=503,
        )

    provider = services.questions
    limiter = services.question_limiter
    borrower = object()
    try:
        limiter.acquire_on_behalf_of_nowait(borrower)
    except WouldBlock as error:
        raise WebError(
            code="QUESTION_CAPACITY_EXCEEDED",
            message="问答服务当前繁忙，请稍后重试。",
            status_code=429,
            retryable=True,
        ) from error

    try:
        task = asyncio.create_task(
            _run_question(
                provider,
                limiter,
                borrower,
                payload.question,
            )
        )
    except BaseException:
        limiter.release_on_behalf_of(borrower)
        raise

    services.question_tasks.add(task)
    task.add_done_callback(services.question_tasks.discard)
    try:
        result = await asyncio.wait_for(
            asyncio.shield(task),
            timeout=services.question_timeout_seconds,
        )
    except TimeoutError as error:
        task.add_done_callback(_observe_late_question_result)
        raise WebError(
            code="MODEL_TIMEOUT",
            message="模型服务响应超时。",
            status_code=504,
            retryable=True,
        ) from error
    except asyncio.CancelledError:
        task.add_done_callback(_observe_late_question_result)
        raise
    except ConfigurationError as error:
        raise WebError(
            code="CONFIG_NOT_READY",
            message="模型配置尚未就绪。",
            status_code=503,
        ) from error
    except GraphNotReadyError as error:
        raise WebError(
            code="GRAPH_NOT_READY",
            message="知识图谱尚不可用，请先完成构建。",
            status_code=409,
        ) from error
    except GraphUnavailableError as error:
        raise WebError(
            code="GRAPH_UNAVAILABLE",
            message="知识图谱当前无法读取。",
            status_code=503,
            retryable=True,
        ) from error
    except LLMTimeoutError as error:
        raise WebError(
            code="MODEL_TIMEOUT",
            message="模型服务响应超时。",
            status_code=504,
            retryable=True,
        ) from error
    except TransientLLMError as error:
        raise WebError(
            code="MODEL_UPSTREAM_ERROR",
            message="模型服务暂时不可用。",
            status_code=502,
            retryable=True,
        ) from error
    except (ExtractionValidationError, LLMError) as error:
        raise WebError(
            code="MODEL_INVALID_RESPONSE",
            message="模型返回了无法处理的结果。",
            status_code=502,
        ) from error
    return QuestionResponse(
        question=result.question,
        answer=result.answer,
        sources=list(result.sources),
        context=QuestionContextResponse(
            entity_count=result.context.entity_count,
            relationship_count=result.context.relationship_count,
            truncated=result.context.truncated,
        ),
    )
