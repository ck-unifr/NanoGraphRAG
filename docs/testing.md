# 🧪 Testing

Install the editable package and development tools:

```bash
python -m pip install -e ".[dev,web]"
npm ci --prefix frontend
```

## Local checks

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

Unit tests do not use the network, credentials, Neo4j, or paid model calls. HTTP,
search, LLM, queue, clock, and database boundaries use injected fakes. The notebook regression
tests are skipped automatically when notebook-only dependencies are not installed.

Python and frontend coverage each enforce at least 85% statements, branches, functions,
and lines where supported. `contract:check` regenerates OpenAPI and TypeScript declarations
in temporary files and fails on either backend or frontend drift.

## TDD workflow

1. Add a focused test that describes one externally visible behavior.
2. Run the focused test and confirm it fails for the expected reason.
3. Implement the smallest coherent change that satisfies the contract.
4. Run the focused tests, then the full unit suite.
5. Run coverage, Ruff, and mypy before submitting a change.

Prefer outcome assertions over private implementation details. Tests for adapters
should verify request shape, parameterization, response mapping, retries, and error
classification without contacting the external service.

## Optional integration tests

Integration tests are opt-in and marked `integration`:

```bash
RUN_LLM_INTEGRATION=1 pytest -m integration tests/integration/test_glm.py
RUN_NEO4J_INTEGRATION=1 pytest -m integration tests/integration/test_neo4j.py
```

They read the same `.env` variables as the CLI. Never place real credentials in
tests, notebooks, committed output, or command-line arguments.

RQ/Valkey and the complete Docker stack have separate opt-in tests:

```bash
RUN_QUEUE_INTEGRATION=1 QUEUE_URL=redis://127.0.0.1:6399/15 \
  pytest -m integration tests/integration/test_web_queue.py
RUN_DOCKER_E2E=1 pytest tests/e2e/test_docker_stack.py
```

The Docker test uses an isolated Compose project, lets Docker allocate a random loopback
port, and removes only its own containers, network, and volume. It does not submit a real
model build. It verifies image build, health, proxy headers, non-root/read-only settings,
unpublished internal ports, and Valkey persistence across restart.
