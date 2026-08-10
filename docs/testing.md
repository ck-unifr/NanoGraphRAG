# Testing

Install the editable package and development tools:

```bash
python -m pip install -e ".[dev]"
```

## Local checks

```bash
pytest
pytest --cov=nanographrag --cov-report=term-missing
ruff check src tests scripts
ruff format --check src tests scripts
mypy src/nanographrag
```

Unit tests do not use the network, credentials, Neo4j, or paid model calls. HTTP,
search, LLM, and database boundaries use injected fakes. The notebook regression
tests are skipped automatically when notebook-only dependencies are not installed.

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
