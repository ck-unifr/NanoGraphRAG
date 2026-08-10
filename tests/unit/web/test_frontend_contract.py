import json
from pathlib import Path

from nanographrag.config import AppConfig
from nanographrag.web.app import create_app

PROJECT_ROOT = Path(__file__).parents[3]


def test_committed_openapi_contract_matches_backend_schema() -> None:
    contract_path = PROJECT_ROOT / "frontend" / "openapi.json"
    committed = json.loads(contract_path.read_text(encoding="utf-8"))
    config = AppConfig.from_env(env={}, env_file=None, project_root=PROJECT_ROOT)
    app = create_app(config)
    try:
        assert committed == app.openapi()
    finally:
        app.state.services.close()


def test_frontend_types_are_derived_from_generated_schema() -> None:
    types = (PROJECT_ROOT / "frontend" / "src" / "api" / "types.ts").read_text(encoding="utf-8")
    generated = (PROJECT_ROOT / "frontend" / "src" / "api" / "schema.d.ts").read_text(
        encoding="utf-8"
    )

    assert 'from "./schema"' in types
    assert "ReadinessResponse" in generated
    assert "BuildStatusResponse" in generated
