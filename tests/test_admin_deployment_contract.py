"""Executable Compose contract for the private Admin control plane."""

from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
COMPOSE = REPO / "compose.yaml"


def _services() -> dict[str, dict[str, object]]:
    document = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    return document["services"]


def test_admin_api_uses_the_hardened_image_and_private_port_only() -> None:
    services = _services()
    admin = services["chat-admin-api"]
    runtime = services["chat-api"]

    for key in (
        "image",
        "read_only",
        "tmpfs",
        "init",
        "cap_drop",
        "security_opt",
        "logging",
        "pids_limit",
        "mem_limit",
        "cpus",
        "deploy",
    ):
        assert admin[key] == runtime[key]

    assert admin["command"] == ["relationship-quest-admin-api"]
    assert admin["expose"] == ["8081"]
    assert admin["networks"] == ["platform-chat"]
    assert admin["restart"] == "unless-stopped"
    assert "ports" not in admin
    assert "healthcheck" not in admin
    assert "labels" not in admin


def test_admin_api_receives_private_control_plane_configuration_without_provider_inputs() -> None:
    admin = _services()["chat-admin-api"]
    environment = admin["environment"]

    required = {
        "RQC_ENV": "${RQC_ENV:-production}",
        "RQC_ADMIN_DATABASE_URL": "${RQC_ADMIN_DATABASE_URL:-}",
        "RQC_CONTENT_DATABASE_URL": "${RQC_CONTENT_DATABASE_URL:-}",
        "RQC_ADMIN_AUTH_TOKEN": "${RQC_ADMIN_AUTH_TOKEN:-}",
        "RQC_INTERNAL_AUTH_TOKEN": "${RQC_INTERNAL_AUTH_TOKEN:-}",
        "RQC_CONTENT_ARTIFACT_ROOT": "/srv/relationship-quest/artifacts",
        "RQC_DEPLOY_ENV": "${RQC_DEPLOY_ENV:-}",
        "RQC_ADMIN_BOOTSTRAP_OWNER_ID": "${RQC_ADMIN_BOOTSTRAP_OWNER_ID:-}",
        "RQC_ADMIN_API_HOST": "0.0.0.0",
        "RQC_ADMIN_API_PORT": 8081,
    }
    assert {name: environment[name] for name in required} == required
    assert {
        "RQC_DATABASE_URL",
        "RQC_AUTH_MODE",
        "RQC_ASSESSMENT_MODE",
        "GEMINI_API_KEY",
        "OPENAI_API_KEY",
        "LANGFUSE_PUBLIC_KEY",
        "LANGFUSE_SECRET_KEY",
        "RQC_TTS_BASE_URL",
        "RQC_TTS_INTERNAL_TOKEN",
        "RQC_VOD_BASE_URL",
        "RQC_VOD_INTERNAL_TOKEN",
    }.isdisjoint(environment)
    assert admin["volumes"] == [
        {
            "type": "bind",
            "source": "${RQC_CONTENT_ARTIFACT_HOST_PATH:-./artifacts}",
            "target": "/srv/relationship-quest/artifacts",
            "read_only": True,
        }
    ]


def test_admin_api_starts_after_migration_without_public_or_provider_dependencies() -> None:
    services = _services()
    admin = services["chat-admin-api"]

    assert set(services) == {
        "chat-migrate",
        "chat-content-publish",
        "chat-api",
        "chat-admin-api",
        "chat-worker",
        "chat-generation-worker",
    }
    assert admin["depends_on"] == {"chat-migrate": {"condition": "service_completed_successfully"}}
