ARG PYTHON_IMAGE=python:3.12.13-slim-bookworm@sha256:4766d8b510c428e595d74b9cc5bbb2fae8e26316fffb4adc89908d79aacd58a2

FROM ${PYTHON_IMAGE} AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_ROOT_USER_ACTION=ignore
WORKDIR /build

COPY docker/requirements-build.lock docker/requirements-web.lock /tmp/
RUN python -m pip install \
    --require-hashes \
    --requirement=/tmp/requirements-build.lock
RUN python -m pip install \
    --prefix=/install \
    --require-hashes \
    --requirement=/tmp/requirements-web.lock

COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN python -m pip wheel \
    --no-build-isolation \
    --no-deps \
    --wheel-dir=/wheels \
    .
RUN python -m pip install \
    --prefix=/install \
    --no-deps \
    /wheels/nanographrag-*.whl

FROM ${PYTHON_IMAGE} AS runtime

LABEL org.opencontainers.image.title="NanoGraphRAG backend" \
      org.opencontainers.image.description="FastAPI and RQ runtime for NanoGraphRAG"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN groupadd --gid 10001 nanographrag \
    && useradd --uid 10001 --gid 10001 --no-log-init --create-home nanographrag \
    && install --directory --owner=10001 --group=10001 /app /app/data

COPY --from=builder /install /usr/local
COPY --chown=10001:10001 pyproject.toml /app/pyproject.toml

WORKDIR /app
USER 10001:10001
EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=6 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health/live', timeout=2).read()"]

CMD ["nanographrag-api"]
