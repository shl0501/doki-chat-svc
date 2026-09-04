"""Contracts for base and local Compose, including rollback compatibility."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]
COMPOSE_COMPATIBILITY_SERVICES = (
    "chat-api",
    "chat-worker",
    "chat-generation-worker",
    "chat-turn-result-delivery-worker",
)


def _compose(name: str) -> dict[str, object]:
    return yaml.safe_load((REPO / name).read_text(encoding="utf-8"))


def _render_local_compose(tmp_path: Path, **overrides: str) -> dict[str, object]:
    if shutil.which("docker") is None:
        pytest.skip("Docker Compose CLI is unavailable")

    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()
    environment = {
        name: value for name, value in os.environ.items() if not name.startswith("RQC_")
    }
    environment.update(
        {
            "RQC_INTERNAL_AUTH_TOKEN": "local-chat-token",
            "RQC_CONTENT_ARTIFACT_HOST_PATH": str(artifact_root),
            "RQC_DATABASE_URL": "postgresql+psycopg://rqc:test@postgres:5432/rqc",
            "RQC_MIGRATION_DATABASE_URL": "postgresql+psycopg://rqc:test@postgres:5432/rqc",
            "RQC_CONTENT_DATABASE_URL": "postgresql+psycopg://rqc:test@postgres:5432/rqc",
            "RQC_ADMIN_DATABASE_URL": "postgresql+psycopg://rqc:test@postgres:5432/rqc",
            **overrides,
        }
    )
    rendered = subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            "compose.yaml",
            "-f",
            "compose.local.yaml",
            "config",
            "--format",
            "json",
        ],
        cwd=REPO,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert rendered.returncode == 0, rendered.stderr
    return json.loads(rendered.stdout)


def _scalar_strings(value: object):
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _scalar_strings(key)
            yield from _scalar_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _scalar_strings(item)
    elif isinstance(value, str):
        yield value


def test_base_compose_compatibility_services_inherit_fail_safe_text_only_default() -> None:
    compose = _compose("compose.yaml")

    for service_name in COMPOSE_COMPATIBILITY_SERVICES:
        environment = compose["services"][service_name]["environment"]
        assert environment.get("RQC_TEXT_ONLY_BETA") == "${RQC_TEXT_ONLY_BETA:-true}"


def test_local_compose_compatibility_services_keep_non_beta_text_only_default() -> None:
    local = _compose("compose.local.yaml")

    for service_name in COMPOSE_COMPATIBILITY_SERVICES:
        environment = local["services"][service_name]["environment"]
        assert environment.get("RQC_TEXT_ONLY_BETA") == "${RQC_TEXT_ONLY_BETA:-false}"


def test_rollback_compatibility_generation_healthcheck_is_non_mutating() -> None:
    compose = _compose("compose.yaml")

    healthcheck = compose["services"]["chat-generation-worker"]["healthcheck"]

    assert healthcheck["test"] == [
        "CMD",
        "relationship-quest-generation-worker",
        "--check",
    ]


def test_assessment_worker_exposes_separate_batch_and_concurrency_controls() -> None:
    compose = _compose("compose.yaml")
    environment = compose["services"]["chat-worker"]["environment"]

    assert environment["RQC_ASSESSMENT_BATCH_SIZE"] == "${RQC_ASSESSMENT_BATCH_SIZE:-4}"
    assert environment["RQC_ASSESSMENT_MAX_IN_FLIGHT"] == (
        "${RQC_ASSESSMENT_MAX_IN_FLIGHT:-4}"
    )
    assert "RQC_WORKER_BATCH_SIZE" not in environment


def test_turn_result_delivery_worker_uses_dedicated_command_and_controls() -> None:
    compose = _compose("compose.yaml")
    worker = compose["services"]["chat-turn-result-delivery-worker"]

    assert worker["command"] == ["relationship-quest-turn-result-delivery-worker"]
    assert worker["healthcheck"]["test"] == [
        "CMD",
        "relationship-quest-turn-result-delivery-worker",
        "--check",
    ]
    assert worker["environment"]["RQC_TERMINAL_DELIVERY_MAX_IN_FLIGHT"] == (
        "${RQC_TERMINAL_DELIVERY_MAX_IN_FLIGHT:-4}"
    )
    assert worker["environment"]["RQC_TERMINAL_DELIVERY_MAX_BACKOFF_SECONDS"] == (
        "${RQC_TERMINAL_DELIVERY_MAX_BACKOFF_SECONDS:-60}"
    )
    assert "RQC_GENERATION_MAX_IN_FLIGHT" not in worker["environment"]


def test_generation_and_api_share_database_url_without_a_redis_topology() -> None:
    for name in ("compose.yaml", "compose.local.yaml"):
        compose = _compose(name)
        services = compose["services"]
        api_url = services["chat-api"]["environment"]["RQC_DATABASE_URL"]
        generation_url = services["chat-generation-worker"]["environment"]["RQC_DATABASE_URL"]

        assert api_url == generation_url
        for service_name, service in services.items():
            scalar_values = [service_name]
            for field in ("image", "build", "depends_on", "volumes", "networks", "environment"):
                scalar_values.extend(_scalar_strings(service.get(field)))
            assert all("redis" not in value.casefold() for value in scalar_values)


def test_local_inline_runtime_renders_as_restartable_compose_services(tmp_path: Path) -> None:
    compose = _render_local_compose(
        tmp_path,
        GENERATION_EXECUTION_MODE="inline",
        RQC_INLINE_GENERATION_MAX_IN_FLIGHT="7",
        RQC_INLINE_GENERATION_MAX_WAITERS="13",
        RQC_INLINE_GENERATION_WAIT_TIMEOUT_SECONDS="0.4",
        RQC_INLINE_DB_MAX_CONCURRENCY="6",
        RQC_VOICE_LIVE_CHANNEL_TTL_SECONDS="45",
    )
    services = compose["services"]
    expected_inline_environment = {
        "GENERATION_EXECUTION_MODE": "inline",
        "RQC_INLINE_GENERATION_MAX_IN_FLIGHT": "7",
        "RQC_INLINE_GENERATION_MAX_WAITERS": "13",
        "RQC_INLINE_GENERATION_WAIT_TIMEOUT_SECONDS": "0.4",
        "RQC_INLINE_DB_MAX_CONCURRENCY": "6",
        "RQC_VOICE_LIVE_CHANNEL_TTL_SECONDS": "45",
    }

    assert services["postgres"]["restart"] == "unless-stopped"
    for service_name in COMPOSE_COMPATIBILITY_SERVICES:
        service = services[service_name]
        assert service["restart"] == "unless-stopped"
        assert {
            name: service["environment"][name] for name in expected_inline_environment
        } == expected_inline_environment


def test_checked_in_inline_profile_renders_without_manual_runtime_exports(
    tmp_path: Path,
) -> None:
    if shutil.which("docker") is None:
        pytest.skip("Docker Compose CLI is unavailable")

    provider_env = tmp_path / "provider.env"
    provider_env.write_text("GEMINI_API_KEY=compose-provider-key\n", encoding="utf-8")
    environment = {
        name: value for name, value in os.environ.items() if not name.startswith("RQC_")
    }
    rendered = subprocess.run(
        [
            "docker",
            "compose",
            "--env-file",
            str(provider_env),
            "--env-file",
            "compose.inline.env",
            "-f",
            "compose.yaml",
            "-f",
            "compose.local.yaml",
            "config",
            "--format",
            "json",
        ],
        cwd=REPO,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert rendered.returncode == 0, rendered.stderr
    services = json.loads(rendered.stdout)["services"]
    assert services["chat-api"]["environment"]["GENERATION_EXECUTION_MODE"] == "inline"
    assert services["chat-api"]["environment"]["GEMINI_API_KEY"] == "compose-provider-key"
