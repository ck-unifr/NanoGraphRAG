from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from threading import Event, Timer
from time import monotonic, sleep
from uuid import UUID, uuid4

import pytest
from anyio import CapacityLimiter
from fastapi.testclient import TestClient

from nanographrag.config import AppConfig, ConfigurationError
from nanographrag.extraction.extractor import ExtractionValidationError
from nanographrag.llm import LLMError, LLMTimeoutError, TransientLLMError
from nanographrag.web.app import create_app
from nanographrag.web.dependencies import WebServices
from nanographrag.web.jobs import (
    BuildAlreadyActiveError,
    BuildFailure,
    BuildJobState,
    BuildNotFoundError,
    BuildQueueUnavailableError,
    BuildReportSummary,
    BuildSubmission,
)
from nanographrag.web.services import (
    ActiveBuild,
    GraphNotReadyError,
    GraphStatus,
    GraphUnavailableError,
    QuestionContext,
    QuestionResult,
    ReadinessChecks,
    ReadinessResult,
)


def _config(tmp_path: Path) -> AppConfig:
    return AppConfig.from_env(
        env={"GLM_API_KEY": "test-key"},
        env_file=None,
        project_root=tmp_path,
    )


class StubReadiness:
    def __init__(self, result: ReadinessResult) -> None:
        self.result = result
        self.calls = 0

    def check(self) -> ReadinessResult:
        self.calls += 1
        return self.result


class StubGraph:
    def __init__(self, result: GraphStatus | Exception) -> None:
        self.result = result

    def get(self) -> GraphStatus:
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class StubQuestion:
    def __init__(self, result: QuestionResult | Exception) -> None:
        self.result = result
        self.questions: list[str] = []

    def ask(self, question: str) -> QuestionResult:
        self.questions.append(question)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class StubBuilds:
    def __init__(
        self,
        *,
        submission: BuildSubmission | Exception | None = None,
        state: BuildJobState | Exception | None = None,
    ) -> None:
        self.submission = submission or BuildSubmission(job_id=str(uuid4()), status="queued")
        self.state = state

    def submit(self) -> BuildSubmission:
        if isinstance(self.submission, Exception):
            raise self.submission
        return self.submission

    def get(self, job_id: str) -> BuildJobState:
        del job_id
        if isinstance(self.state, Exception):
            raise self.state
        if self.state is None:
            raise BuildNotFoundError
        return self.state


def _services(
    *,
    readiness: ReadinessResult | None = None,
    graph: GraphStatus | Exception | None = None,
    question: QuestionResult | Exception | None = None,
    question_limit: int = 2,
    question_max_length: int = 2000,
    question_timeout_seconds: float = 420.0,
    builds: StubBuilds | None = None,
) -> tuple[WebServices, StubReadiness]:
    ready = readiness or ReadinessResult(
        status="ready",
        checks=ReadinessChecks(
            model_configured=True,
            queue_reachable=True,
            data_directory_readable=True,
            build_input_available=True,
            graph_backend_supported=True,
        ),
    )
    readiness_service = StubReadiness(ready)
    return (
        WebServices(
            readiness=readiness_service,
            graph=StubGraph(
                graph
                or GraphStatus(
                    availability="absent",
                    backend="json",
                    entity_count=0,
                    relationship_count=0,
                )
            ),
            questions=(StubQuestion(question) if question is not None else None),
            question_limiter=CapacityLimiter(question_limit),
            question_max_length=question_max_length,
            question_timeout_seconds=question_timeout_seconds,
            builds=builds,
        ),
        readiness_service,
    )


def test_live_endpoint_has_no_dependency_side_effects(tmp_path: Path) -> None:
    services, readiness = _services()

    with TestClient(create_app(_config(tmp_path), services=services)) as client:
        response = client.get("/api/v1/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "alive"}
    assert readiness.calls == 0
    UUID(response.headers["X-Request-ID"])


def test_ready_endpoint_uses_503_for_degraded_capabilities(tmp_path: Path) -> None:
    services, _ = _services(
        readiness=ReadinessResult(
            status="degraded",
            checks=ReadinessChecks(
                model_configured=False,
                queue_reachable=False,
                data_directory_readable=True,
                build_input_available=False,
                graph_backend_supported=True,
            ),
        )
    )

    with TestClient(create_app(_config(tmp_path), services=services)) as client:
        response = client.get("/api/v1/health/ready", headers={"X-Request-ID": "trace_123"})

    assert response.status_code == 503
    assert response.headers["X-Request-ID"] == "trace_123"
    assert response.json() == {
        "status": "degraded",
        "checks": {
            "model_configured": False,
            "queue_reachable": False,
            "data_directory_readable": True,
            "build_input_available": False,
            "graph_backend_supported": True,
        },
    }


def test_graph_endpoint_preserves_graph_and_build_state(tmp_path: Path) -> None:
    services, _ = _services(
        graph=GraphStatus(
            availability="ready",
            backend="json",
            entity_count=12,
            relationship_count=17,
            active_build=ActiveBuild(job_id="job-1", status="running"),
        )
    )

    with TestClient(create_app(_config(tmp_path), services=services)) as client:
        response = client.get("/api/v1/graph")

    assert response.status_code == 200
    assert response.json() == {
        "availability": "ready",
        "backend": "json",
        "entity_count": 12,
        "relationship_count": 17,
        "active_build": {"job_id": "job-1", "status": "running"},
        "error_code": None,
    }


def test_invalid_request_id_is_replaced(tmp_path: Path) -> None:
    services, _ = _services()

    with TestClient(create_app(_config(tmp_path), services=services)) as client:
        response = client.get("/api/v1/health/live", headers={"X-Request-ID": "bad id!"})

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] != "bad id!"
    UUID(response.headers["X-Request-ID"])


def test_http_and_unexpected_errors_use_safe_envelope(tmp_path: Path) -> None:
    services, _ = _services(graph=RuntimeError("secret internal detail"))

    with TestClient(
        create_app(_config(tmp_path), services=services),
        raise_server_exceptions=False,
    ) as client:
        missing = client.get("/api/v1/missing")
        wrong_method = client.post("/api/v1/health/live")
        unexpected = client.get("/api/v1/graph")

    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "NOT_FOUND"
    assert wrong_method.status_code == 405
    assert wrong_method.json()["error"]["code"] == "METHOD_NOT_ALLOWED"
    assert unexpected.status_code == 500
    assert unexpected.json()["error"]["code"] == "INTERNAL_ERROR"
    assert "secret internal detail" not in unexpected.text
    assert unexpected.json()["error"]["request_id"] == unexpected.headers["X-Request-ID"]


def test_openapi_uses_stable_paths_and_excludes_cors_headers(tmp_path: Path) -> None:
    services, _ = _services()

    with TestClient(create_app(_config(tmp_path), services=services)) as client:
        schema = client.get("/api/openapi.json")
        preflight = client.options(
            "/api/v1/graph",
            headers={"Origin": "https://untrusted.example"},
        )

    assert schema.status_code == 200
    assert set(schema.json()["paths"]) == {
        "/api/v1/graph",
        "/api/v1/builds",
        "/api/v1/builds/{job_id}",
        "/api/v1/health/live",
        "/api/v1/health/ready",
        "/api/v1/questions",
    }
    assert "access-control-allow-origin" not in preflight.headers


def _question_result() -> QuestionResult:
    return QuestionResult(
        question="版权问题",
        answer="有依据的回答",
        sources=("https://example.test/source",),
        context=QuestionContext(entity_count=2, relationship_count=1, truncated=False),
    )


def test_question_endpoint_returns_grounded_result(tmp_path: Path) -> None:
    services, _ = _services(question=_question_result())

    with TestClient(create_app(_config(tmp_path), services=services)) as client:
        response = client.post("/api/v1/questions", json={"question": "  版权问题  "})

    assert response.status_code == 200
    assert response.json() == {
        "question": "版权问题",
        "answer": "有依据的回答",
        "sources": ["https://example.test/source"],
        "context": {"entity_count": 2, "relationship_count": 1, "truncated": False},
    }


@pytest.mark.parametrize(
    "payload",
    [
        {"question": "   "},
        {"question": "too long"},
        {"question": "valid", "backend": "memory"},
    ],
)
def test_question_endpoint_rejects_invalid_or_extra_input(
    tmp_path: Path, payload: dict[str, str]
) -> None:
    services, _ = _services(
        question=_question_result(),
        question_max_length=5,
    )

    with TestClient(create_app(_config(tmp_path), services=services)) as client:
        response = client.post("/api/v1/questions", json=payload)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


@pytest.mark.parametrize(
    ("error", "status", "code", "retryable"),
    [
        (ConfigurationError("missing key"), 503, "CONFIG_NOT_READY", False),
        (GraphNotReadyError("no graph"), 409, "GRAPH_NOT_READY", False),
        (GraphUnavailableError("offline"), 503, "GRAPH_UNAVAILABLE", True),
        (LLMTimeoutError("timeout"), 504, "MODEL_TIMEOUT", True),
        (TransientLLMError("limited"), 502, "MODEL_UPSTREAM_ERROR", True),
        (ExtractionValidationError("bad JSON"), 502, "MODEL_INVALID_RESPONSE", False),
        (LLMError("bad response"), 502, "MODEL_INVALID_RESPONSE", False),
    ],
)
def test_question_endpoint_maps_known_failures(
    tmp_path: Path,
    error: Exception,
    status: int,
    code: str,
    retryable: bool,
) -> None:
    services, _ = _services(question=error)

    with TestClient(create_app(_config(tmp_path), services=services)) as client:
        response = client.post("/api/v1/questions", json={"question": "版权问题"})

    assert response.status_code == status
    assert response.json()["error"]["code"] == code
    assert response.json()["error"]["retryable"] is retryable
    assert str(error) not in response.text


class BlockingQuestion:
    def __init__(self) -> None:
        self.entered = Event()
        self.release = Event()

    def ask(self, question: str) -> QuestionResult:
        del question
        self.entered.set()
        assert self.release.wait(timeout=5)
        return _question_result()


def test_question_capacity_fails_fast_without_queueing(tmp_path: Path) -> None:
    blocking = BlockingQuestion()
    services, _ = _services(question=_question_result(), question_limit=1)
    services.questions = blocking

    with TestClient(create_app(_config(tmp_path), services=services)) as client:
        with ThreadPoolExecutor(max_workers=1) as executor:
            first = executor.submit(
                client.post,
                "/api/v1/questions",
                json={"question": "first"},
            )
            assert blocking.entered.wait(timeout=5)
            second = client.post("/api/v1/questions", json={"question": "second"})
            blocking.release.set()
            first_response = first.result(timeout=5)

    assert second.status_code == 429
    assert second.json()["error"] == {
        "code": "QUESTION_CAPACITY_EXCEEDED",
        "message": "问答服务当前繁忙，请稍后重试。",
        "request_id": second.headers["X-Request-ID"],
        "retryable": True,
        "details": None,
    }
    assert first_response.status_code == 200


def test_question_timeout_keeps_capacity_until_worker_thread_finishes(tmp_path: Path) -> None:
    blocking = BlockingQuestion()
    services, _ = _services(
        question=_question_result(),
        question_limit=1,
        question_timeout_seconds=0.02,
    )
    services.questions = blocking
    release = Timer(0.2, blocking.release.set)
    release.start()

    try:
        with TestClient(create_app(_config(tmp_path), services=services)) as client:
            started = monotonic()
            timed_out = client.post(
                "/api/v1/questions",
                json={"question": "first"},
            )
            elapsed = monotonic() - started
            busy = client.post(
                "/api/v1/questions",
                json={"question": "second"},
            )

            deadline = monotonic() + 2
            while services.question_limiter.available_tokens == 0 and monotonic() < deadline:
                sleep(0.01)
            recovered = client.post(
                "/api/v1/questions",
                json={"question": "third"},
            )
    finally:
        blocking.release.set()
        release.join(timeout=1)

    assert elapsed < 0.15
    assert timed_out.status_code == 504
    assert timed_out.json()["error"]["code"] == "MODEL_TIMEOUT"
    assert timed_out.json()["error"]["retryable"] is True
    assert busy.status_code == 429
    assert recovered.status_code == 200


def test_build_endpoint_creates_job_without_client_parameters(tmp_path: Path) -> None:
    job_id = str(uuid4())
    builds = StubBuilds(submission=BuildSubmission(job_id=job_id, status="queued"))
    services, _ = _services(builds=builds)

    with TestClient(create_app(_config(tmp_path), services=services)) as client:
        response = client.post("/api/v1/builds")
        injected = client.post(
            "/api/v1/builds",
            json={"path": "/etc/passwd", "function": "unsafe"},
        )

    assert response.status_code == 202
    assert response.json() == {
        "job_id": job_id,
        "status": "queued",
        "status_url": f"/api/v1/builds/{job_id}",
    }
    assert injected.status_code == 422
    assert injected.json()["error"]["code"] == "VALIDATION_ERROR"


def test_build_status_returns_sanitized_report(tmp_path: Path) -> None:
    job_id = str(uuid4())
    state = BuildJobState(
        job_id=job_id,
        status="succeeded",
        created_at=datetime(2026, 8, 10, 8, 0, tzinfo=UTC),
        started_at=datetime(2026, 8, 10, 8, 1, tzinfo=UTC),
        finished_at=datetime(2026, 8, 10, 8, 2, tzinfo=UTC),
        attempt=1,
        report=BuildReportSummary(
            document_count=1,
            chunk_count=2,
            successful_chunks=2,
            failed_chunks=0,
            entity_count=3,
            relationship_count=4,
            warnings=(),
        ),
    )
    services, _ = _services(builds=StubBuilds(state=state))

    with TestClient(create_app(_config(tmp_path), services=services)) as client:
        response = client.get(f"/api/v1/builds/{job_id}")

    assert response.status_code == 200
    assert response.json() == {
        "job_id": job_id,
        "status": "succeeded",
        "created_at": "2026-08-10T08:00:00Z",
        "started_at": "2026-08-10T08:01:00Z",
        "finished_at": "2026-08-10T08:02:00Z",
        "attempt": 1,
        "report": {
            "document_count": 1,
            "chunk_count": 2,
            "successful_chunks": 2,
            "failed_chunks": 0,
            "entity_count": 3,
            "relationship_count": 4,
            "warnings": [],
        },
        "error": None,
    }


@pytest.mark.parametrize(
    ("builds", "method", "status", "code", "retryable"),
    [
        (
            StubBuilds(submission=BuildAlreadyActiveError("active-job")),
            "post",
            409,
            "BUILD_ALREADY_ACTIVE",
            False,
        ),
        (
            StubBuilds(submission=BuildQueueUnavailableError()),
            "post",
            503,
            "BUILD_QUEUE_UNAVAILABLE",
            True,
        ),
        (
            StubBuilds(state=BuildNotFoundError()),
            "get",
            404,
            "BUILD_NOT_FOUND",
            False,
        ),
    ],
)
def test_build_endpoints_map_known_failures(
    tmp_path: Path,
    builds: StubBuilds,
    method: str,
    status: int,
    code: str,
    retryable: bool,
) -> None:
    services, _ = _services(builds=builds)
    job_id = str(uuid4())

    with TestClient(create_app(_config(tmp_path), services=services)) as client:
        response = (
            client.post("/api/v1/builds")
            if method == "post"
            else client.get(f"/api/v1/builds/{job_id}")
        )

    assert response.status_code == status
    assert response.json()["error"]["code"] == code
    assert response.json()["error"]["retryable"] is retryable
    if code == "BUILD_ALREADY_ACTIVE":
        assert response.json()["error"]["details"] == {"active_job_id": "active-job"}


def test_build_status_rejects_non_uuid_identifier_without_queue_lookup(tmp_path: Path) -> None:
    services, _ = _services(
        builds=StubBuilds(
            state=BuildJobState(
                job_id="unused",
                status="failed",
                error=BuildFailure(code="BUILD_FAILED", message="failed", retryable=False),
            )
        )
    )

    with TestClient(create_app(_config(tmp_path), services=services)) as client:
        response = client.get("/api/v1/builds/not-a-uuid")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
