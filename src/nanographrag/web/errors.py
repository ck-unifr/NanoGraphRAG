"""Stable, non-sensitive HTTP error mapping."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from nanographrag.web.schemas import ErrorBody, ErrorResponse

LOGGER = logging.getLogger("nanographrag.web")


@dataclass
class WebError(Exception):
    code: str
    message: str
    status_code: int
    retryable: bool = False
    details: dict[str, Any] | None = None


def _request_id(request: Request) -> str:
    return str(getattr(request.state, "request_id", "unknown"))


def _response(
    request: Request,
    *,
    status_code: int,
    code: str,
    message: str,
    retryable: bool = False,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
    request_id = _request_id(request)
    payload = ErrorResponse(
        error=ErrorBody(
            code=code,
            message=message,
            request_id=request_id,
            retryable=retryable,
            details=details,
        )
    )
    return JSONResponse(
        status_code=status_code,
        content=payload.model_dump(mode="json"),
        headers={"X-Request-ID": request_id},
    )


def install_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(WebError)
    async def handle_web_error(request: Request, error: WebError) -> JSONResponse:
        return _response(
            request,
            status_code=error.status_code,
            code=error.code,
            message=error.message,
            retryable=error.retryable,
            details=error.details,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, error: RequestValidationError
    ) -> JSONResponse:
        fields = [
            {
                "location": ".".join(str(part) for part in item.get("loc", ())),
                "type": str(item.get("type", "validation_error")),
            }
            for item in error.errors()
        ]
        return _response(
            request,
            status_code=422,
            code="VALIDATION_ERROR",
            message="请求内容不符合接口约束。",
            details={"fields": fields},
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(request: Request, error: StarletteHTTPException) -> JSONResponse:
        if error.status_code == 404:
            code, message = "NOT_FOUND", "请求的资源不存在。"
        elif error.status_code == 405:
            code, message = "METHOD_NOT_ALLOWED", "该资源不支持此请求方法。"
        else:
            code, message = "HTTP_ERROR", "请求无法处理。"
        return _response(request, status_code=error.status_code, code=code, message=message)

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, error: Exception) -> JSONResponse:
        LOGGER.error(
            "unhandled web error request_id=%s type=%s",
            _request_id(request),
            type(error).__name__,
        )
        return _response(
            request,
            status_code=500,
            code="INTERNAL_ERROR",
            message="服务发生内部错误。",
        )
