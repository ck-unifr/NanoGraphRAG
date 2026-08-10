"""Strict JSON schemas owned by the HTTP boundary."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints

from nanographrag.web.services import BuildStatus, GraphAvailability, ReadinessStatus


class StrictSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LiveResponse(StrictSchema):
    status: Literal["alive"] = "alive"


class ReadinessChecksResponse(StrictSchema):
    model_configured: bool
    queue_reachable: bool
    data_directory_readable: bool
    build_input_available: bool
    graph_backend_supported: bool


class ReadinessResponse(StrictSchema):
    status: ReadinessStatus
    checks: ReadinessChecksResponse


class ActiveBuildResponse(StrictSchema):
    job_id: str
    status: BuildStatus


class GraphStatusResponse(StrictSchema):
    availability: GraphAvailability
    backend: str
    entity_count: int
    relationship_count: int
    active_build: ActiveBuildResponse | None = None
    error_code: str | None = None


QuestionText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class QuestionRequest(StrictSchema):
    question: QuestionText


class QuestionContextResponse(StrictSchema):
    entity_count: int
    relationship_count: int
    truncated: bool


class QuestionResponse(StrictSchema):
    question: str
    answer: str
    sources: list[str]
    context: QuestionContextResponse


class BuildCreateResponse(StrictSchema):
    job_id: str
    status: Literal["queued"]
    status_url: str


class BuildReportResponse(StrictSchema):
    document_count: int
    chunk_count: int
    successful_chunks: int
    failed_chunks: int
    entity_count: int
    relationship_count: int
    warnings: list[str]


class BuildFailureResponse(StrictSchema):
    code: str
    message: str
    retryable: bool


class BuildStatusResponse(StrictSchema):
    job_id: str
    status: BuildStatus
    created_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    attempt: int
    report: BuildReportResponse | None = None
    error: BuildFailureResponse | None = None


class ErrorBody(StrictSchema):
    code: str
    message: str
    request_id: str
    retryable: bool
    details: dict[str, Any] | None = None


class ErrorResponse(StrictSchema):
    error: ErrorBody
