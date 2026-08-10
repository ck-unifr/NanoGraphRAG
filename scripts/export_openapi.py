"""Export the deterministic Web API contract for frontend type generation."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from nanographrag.config import AppConfig
from nanographrag.web.app import create_app

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = PROJECT_ROOT / "frontend" / "openapi.json"
DEFAULT_TYPES_OUTPUT = PROJECT_ROOT / "frontend" / "src" / "api" / "schema.d.ts"


def render_contract() -> str:
    """Build OpenAPI without reading credentials or contacting external services."""

    config = AppConfig.from_env(env={}, env_file=None, project_root=PROJECT_ROOT)
    app = create_app(config)
    try:
        return json.dumps(app.openapi(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    finally:
        app.state.services.close()


def _typescript_generator() -> Path:
    suffix = ".cmd" if sys.platform == "win32" else ""
    return PROJECT_ROOT / "frontend" / "node_modules" / ".bin" / f"openapi-typescript{suffix}"


def generate_types(contract: Path, output: Path) -> None:
    """Generate TypeScript declarations with the lockfile-pinned CLI."""

    generator = _typescript_generator()
    if not generator.is_file():
        raise FileNotFoundError("run npm ci --prefix frontend before generating frontend types")
    output.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [str(generator), str(contract), "--output", str(output)],
        cwd=PROJECT_ROOT,
        check=True,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument(
        "--check",
        action="store_true",
        help="fail instead of writing when the committed contract is stale",
    )
    parser.add_argument(
        "--with-types",
        action="store_true",
        help="also generate or check frontend/src/api/schema.d.ts",
    )
    args = parser.parse_args()
    expected = render_contract()

    if args.check:
        actual = args.output.read_text(encoding="utf-8") if args.output.is_file() else ""
        if actual != expected:
            parser.error(f"OpenAPI contract is stale: {args.output}")
        if args.with_types:
            with tempfile.TemporaryDirectory() as directory:
                temporary_contract = Path(directory) / "openapi.json"
                temporary_types = Path(directory) / "schema.d.ts"
                temporary_contract.write_text(expected, encoding="utf-8")
                generate_types(temporary_contract, temporary_types)
                actual_types = (
                    DEFAULT_TYPES_OUTPUT.read_text(encoding="utf-8")
                    if DEFAULT_TYPES_OUTPUT.is_file()
                    else ""
                )
                if actual_types != temporary_types.read_text(encoding="utf-8"):
                    parser.error(f"TypeScript contract is stale: {DEFAULT_TYPES_OUTPUT}")
        return 0

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(expected, encoding="utf-8")
    if args.with_types:
        generate_types(args.output, DEFAULT_TYPES_OUTPUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
