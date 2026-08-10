# Contributing

Use Python 3.10 or newer and install `.[dev,web]`; install frontend dependencies with
`npm ci --prefix frontend`. Changes should preserve the module
boundaries described in `docs/architecture.md` and follow the TDD loop in
`docs/testing.md`.

Before opening a pull request, run:

```bash
pytest
pytest --cov=nanographrag --cov-report=term-missing
ruff check src tests scripts
ruff format --check src tests scripts
mypy src/nanographrag
npm run contract:check --prefix frontend
npm run lint --prefix frontend
npm run typecheck --prefix frontend
npm run test:coverage --prefix frontend
npm run build --prefix frontend
docker compose config --quiet
```

Keep commits focused. Do not commit `.env`, collected datasets, generated graphs,
notebook outputs containing private data, or service credentials.

Dependency changes must update `frontend/package-lock.json` or the hashed files under
`docker/` and pass `npm audit`. Regenerate OpenAPI declarations after any HTTP schema change.
Run the opt-in Docker E2E test for Compose, image, Nginx, queue, worker, or process-entry changes.
