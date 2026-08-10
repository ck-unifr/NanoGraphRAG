"""FastAPI application factory and process-level lifecycle."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, Request, Response

from nanographrag.config import AppConfig, find_project_root
from nanographrag.web.api import router
from nanographrag.web.dependencies import WebServices, create_default_services
from nanographrag.web.errors import install_exception_handlers

REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def _load_config() -> AppConfig:
    root = find_project_root()
    return AppConfig.from_env(env_file=Path(root) / ".env", project_root=root)


def create_app(
    config: AppConfig | None = None,
    *,
    services: WebServices | None = None,
) -> FastAPI:
    selected_config = config or _load_config()
    selected_services = services or create_default_services(selected_config)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            selected_services.close()

    app = FastAPI(
        title="NanoGraphRAG API",
        version="1.0.0",
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    app.state.config = selected_config
    app.state.services = selected_services

    @app.middleware("http")
    async def request_id_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        supplied = request.headers.get("X-Request-ID", "")
        request_id = supplied if REQUEST_ID_PATTERN.fullmatch(supplied) else str(uuid4())
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response

    install_exception_handlers(app)
    app.include_router(router)
    return app
