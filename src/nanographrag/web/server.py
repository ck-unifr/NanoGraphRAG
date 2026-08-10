"""Production HTTP process entry point.

The module owns process settings only. HTTP routes and application lifecycle stay in
``app.py``, which keeps this entry point easy to replace in another deployment system.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import uvicorn

from nanographrag.config import AppConfig, find_project_root
from nanographrag.web.app import create_app

ServerRunner = Callable[..., None]


def _load_config() -> AppConfig:
    root = find_project_root()
    return AppConfig.from_env(env_file=Path(root) / ".env", project_root=root)


def run_server(config: AppConfig, *, runner: ServerRunner = uvicorn.run) -> None:
    """Run the internal API server with one process and trusted proxy headers."""

    config.validate_web()
    runner(
        create_app(config),
        host="0.0.0.0",
        port=8000,
        workers=1,
        log_level=config.web.log_level.lower(),
        proxy_headers=True,
        forwarded_allow_ips="*",
        server_header=False,
    )


def main() -> None:
    run_server(_load_config())


if __name__ == "__main__":  # pragma: no cover - exercised through the console script
    main()
