# Contributing

Use Python 3.10 or newer and install `.[dev]`. Changes should preserve the module
boundaries described in `docs/architecture.md` and follow the TDD loop in
`docs/testing.md`.

Before opening a pull request, run:

```bash
pytest
pytest --cov=nanographrag --cov-report=term-missing
ruff check src tests scripts
ruff format --check src tests scripts
mypy src/nanographrag
```

Keep commits focused. Do not commit `.env`, collected datasets, generated graphs,
notebook outputs containing private data, or service credentials.
