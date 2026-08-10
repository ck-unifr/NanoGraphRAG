"""Opt-in smoke test for the configured GLM OpenAI-compatible endpoint."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from nanographrag.application import create_llm_client
from nanographrag.config import AppConfig, find_project_root

pytestmark = pytest.mark.integration


def test_glm_query_model_returns_text() -> None:
    if os.getenv("RUN_LLM_INTEGRATION") != "1":
        pytest.skip("set RUN_LLM_INTEGRATION=1 to call the configured GLM endpoint")
    root = find_project_root(Path(__file__).resolve())
    config = AppConfig.from_env(env_file=root / ".env", project_root=root)
    client = create_llm_client(config, purpose="query")

    response = client.complete("只返回两个汉字：测试", thinking="disabled")

    assert response.strip()
