from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Iterator
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

PROJECT_ROOT = Path(__file__).parents[2]
RUN_DOCKER_E2E = os.getenv("RUN_DOCKER_E2E") == "1"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not RUN_DOCKER_E2E, reason="set RUN_DOCKER_E2E=1 to run Docker tests"),
]


def _run(command: list[str], *, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        cwd=PROJECT_ROOT,
        env=env,
        check=False,
        capture_output=True,
        text=True,
        timeout=600,
    )
    if result.returncode != 0:
        output = "\n".join(part.strip() for part in (result.stdout, result.stderr) if part.strip())
        raise RuntimeError(f"command failed ({result.returncode}): {' '.join(command)}\n{output}")
    return result


def _docker_environment() -> dict[str, str]:
    allowed = ("PATH", "HOME", "TMPDIR", "DOCKER_HOST", "DOCKER_CONTEXT", "XDG_CONFIG_HOME")
    environment = {name: os.environ[name] for name in allowed if name in os.environ}
    environment["COMPOSE_DISABLE_ENV_FILE"] = "true"
    return environment


@pytest.fixture(scope="module")
def docker_stack() -> Iterator[tuple[str, list[str], dict[str, str]]]:
    project_name = f"nanographrag-e2e-{os.getpid()}"
    compose = ["docker", "compose", "--project-name", project_name]
    env = {**_docker_environment(), "WEB_BIND_ADDRESS": "127.0.0.1", "WEB_PORT": "0"}
    try:
        _run([*compose, "up", "--build", "--detach", "--wait"], env=env)
        published = _run([*compose, "port", "web", "8080"], env=env).stdout.strip()
        yield f"http://{published}", compose, env
    finally:
        subprocess.run(
            [*compose, "down", "--volumes", "--remove-orphans"],
            cwd=PROJECT_ROOT,
            env=env,
            check=False,
            capture_output=True,
            text=True,
            timeout=120,
        )


def _get(url: str) -> tuple[int, dict[str, str], bytes]:
    request = Request(url, headers={"Accept": "application/json"})
    try:
        response = urlopen(request, timeout=10)
    except HTTPError as error:
        headers = {key.lower(): value for key, value in error.headers.items()}
        return error.code, headers, error.read()
    with response:
        headers = {key.lower(): value for key, value in response.headers.items()}
        return response.status, headers, response.read()


def test_static_ui_and_same_origin_api_proxy(
    docker_stack: tuple[str, list[str], dict[str, str]],
) -> None:
    base_url, _, _ = docker_stack

    page_status, page_headers, page = _get(f"{base_url}/")
    live_status, live_headers, live = _get(f"{base_url}/api/v1/health/live")
    graph_status, _, graph = _get(f"{base_url}/api/v1/graph")
    readiness_status, _, readiness = _get(f"{base_url}/api/v1/health/ready")

    assert page_status == 200
    assert b"NanoGraphRAG" in page
    assert "default-src 'self'" in page_headers["content-security-policy"]
    assert page_headers["x-content-type-options"] == "nosniff"
    assert live_status == 200
    assert json.loads(live) == {"status": "alive"}
    assert live_headers["x-request-id"]
    assert graph_status == 200
    assert json.loads(graph)["availability"] in {"absent", "empty", "ready", "error"}
    assert readiness_status in {200, 503}
    assert json.loads(readiness)["status"] in {"ready", "degraded"}


def test_containers_are_hardened_and_only_web_is_published(
    docker_stack: tuple[str, list[str], dict[str, str]],
) -> None:
    _, compose, env = docker_stack

    for service in ("web", "api", "worker", "queue"):
        container_id = _run([*compose, "ps", "--quiet", service], env=env).stdout.strip()
        inspected = json.loads(_run(["docker", "inspect", container_id], env=env).stdout)[0]
        assert inspected["Config"]["User"] not in {"", "0", "0:0", "root"}
        assert inspected["HostConfig"]["ReadonlyRootfs"] is True
        assert "ALL" in inspected["HostConfig"]["CapDrop"]
        assert "no-new-privileges:true" in inspected["HostConfig"]["SecurityOpt"]

        ports = inspected["NetworkSettings"]["Ports"]
        if service == "web":
            assert ports["8080/tcp"][0]["HostIp"] == "127.0.0.1"
        else:
            assert all(bindings is None for bindings in ports.values())


def test_queue_data_survives_a_service_restart(
    docker_stack: tuple[str, list[str], dict[str, str]],
) -> None:
    _, compose, env = docker_stack
    key = "nanographrag:e2e:persistence"

    _run([*compose, "exec", "--no-TTY", "queue", "valkey-cli", "SET", key, "ok"], env=env)
    _run([*compose, "restart", "queue"], env=env)
    _run([*compose, "up", "--detach", "--wait"], env=env)
    value = _run([*compose, "exec", "--no-TTY", "queue", "valkey-cli", "GET", key], env=env)

    assert value.stdout.strip() == "ok"
