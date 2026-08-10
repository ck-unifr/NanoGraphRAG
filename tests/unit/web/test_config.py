from pathlib import Path

import pytest

from nanographrag.config import AppConfig, ConfigurationError


def _config(tmp_path: Path, **overrides: str) -> AppConfig:
    return AppConfig.from_env(env=overrides, env_file=None, project_root=tmp_path)


def test_web_configuration_has_safe_local_defaults(tmp_path: Path) -> None:
    config = _config(tmp_path)

    assert config.web.build_input == tmp_path / "data/output/ai_copyright_dataset.csv"
    assert config.web.question_max_length == 2000
    assert config.web.question_concurrency == 2
    assert config.web.question_timeout_seconds == 420.0
    assert config.web.log_level == "INFO"
    assert config.jobs.queue_url == "redis://queue:6379/0"
    assert config.jobs.timeout_seconds == 3600
    assert config.jobs.result_ttl_seconds == 86400
    assert config.jobs.lock_ttl_seconds == 3660
    assert config.jobs.max_retries == 0
    config.validate_web()


def test_web_configuration_supports_explicit_operator_overrides(tmp_path: Path) -> None:
    config = _config(
        tmp_path,
        WEB_BUILD_INPUT="fixtures/dataset.csv",
        WEB_QUESTION_MAX_LENGTH="512",
        WEB_QUESTION_CONCURRENCY="3",
        WEB_QUESTION_TIMEOUT_SECONDS="90.5",
        WEB_LOG_LEVEL="warning",
        QUEUE_URL="rediss://queue.example:6380/2",
        BUILD_JOB_TIMEOUT_SECONDS="120",
        BUILD_JOB_RESULT_TTL_SECONDS="600",
        BUILD_LOCK_TTL_SECONDS="150",
        BUILD_JOB_MAX_RETRIES="2",
    )

    assert config.web.build_input == tmp_path / "fixtures/dataset.csv"
    assert config.web.question_max_length == 512
    assert config.web.question_concurrency == 3
    assert config.web.question_timeout_seconds == 90.5
    assert config.web.log_level == "WARNING"
    assert config.jobs.queue_url == "rediss://queue.example:6380/2"
    assert config.jobs.timeout_seconds == 120
    assert config.jobs.result_ttl_seconds == 600
    assert config.jobs.lock_ttl_seconds == 150
    assert config.jobs.max_retries == 2
    config.validate_web()


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"GRAPH_BACKEND": "memory"}, "does not support the memory graph backend"),
        ({"WEB_LOG_LEVEL": "verbose"}, "WEB_LOG_LEVEL"),
        ({"WEB_QUESTION_TIMEOUT_SECONDS": "420.1"}, "WEB_QUESTION_TIMEOUT_SECONDS"),
        ({"QUEUE_URL": "http://queue:6379"}, "QUEUE_URL"),
        (
            {"BUILD_JOB_TIMEOUT_SECONDS": "60", "BUILD_LOCK_TTL_SECONDS": "60"},
            "BUILD_LOCK_TTL_SECONDS",
        ),
    ],
)
def test_validate_web_rejects_unsafe_or_inconsistent_settings(
    tmp_path: Path,
    overrides: dict[str, str],
    message: str,
) -> None:
    config = _config(tmp_path, **overrides)

    with pytest.raises(ConfigurationError, match=message):
        config.validate_web()


@pytest.mark.parametrize(
    "name",
    [
        "WEB_QUESTION_MAX_LENGTH",
        "WEB_QUESTION_CONCURRENCY",
        "BUILD_JOB_TIMEOUT_SECONDS",
        "BUILD_LOCK_TTL_SECONDS",
    ],
)
def test_positive_web_settings_reject_zero(tmp_path: Path, name: str) -> None:
    with pytest.raises(ConfigurationError, match=name):
        _config(tmp_path, **{name: "0"})
