"""Executable Compose contract for the private Admin control plane."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from relationship_quest_chat.adapters.content import artifact_store

REPO = Path(__file__).resolve().parents[1]
COMPOSE = REPO / "compose.yaml"
README = REPO / "README.md"
ROLES = REPO / "deploy" / "roles.yaml"
COMPOSE_SCRIPTS = (
    REPO / "scripts/chat_compose_smoke.sh",
    REPO / "scripts/chat_restore_smoke.sh",
)


def _services() -> dict[str, dict[str, object]]:
    document = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    return document["services"]


def test_workers_are_profileless_drain_roles_while_api_keeps_its_profile() -> None:
    document = yaml.safe_load(ROLES.read_text(encoding="utf-8"))
    roles = {role["name"]: role for role in document["roles"]}

    assert roles["turn-result-delivery-worker"] == {
        "name": "turn-result-delivery-worker",
        "command": ["relationship-quest-turn-result-delivery-worker"],
        "check": ["relationship-quest-turn-result-delivery-worker", "--check"],
        "stop_timeout": 90,
        "replace": "drain",
        "required": True,
    }
    assert roles["assessment-worker"] == {
        "name": "assessment-worker",
        "command": ["relationship-quest-assessment-worker"],
        "check": ["relationship-quest-assessment-worker", "--check"],
        "stop_timeout": 90,
        "replace": "drain",
    }
    assert roles["api"]["env_profile"] == "chat-svc"
    assert roles["admin-api"]["env_profile"] == "chat-svc-admin"
    assert "generation-worker" not in roles
    assert roles["api"]["environment"] == {"GENERATION_EXECUTION_MODE": "inline"}


def test_admin_api_uses_the_hardened_image_and_private_port_only() -> None:
    services = _services()
    admin = services["chat-admin-api"]
    runtime = services["chat-api"]

    for key in (
        "image",
        "read_only",
        "init",
        "cap_drop",
        "security_opt",
        "logging",
        "pids_limit",
        "cpus",
    ):
        assert admin[key] == runtime[key]

    assert admin["tmpfs"] == ["/tmp:size=768m,mode=1777"]
    assert admin["mem_limit"] == "1g"
    assert admin["deploy"]["resources"]["limits"] == {
        "cpus": "1.0",
        "memory": "1G",
        "pids": 128,
    }
    assert (
        admin["deploy"]["resources"]["reservations"]
        == runtime["deploy"]["resources"]["reservations"]
    )

    assert admin["command"] == ["relationship-quest-admin-api"]
    assert admin["expose"] == ["8081"]
    assert admin["networks"] == ["platform-chat"]
    assert admin["restart"] == "unless-stopped"
    assert "ports" not in admin
    assert "healthcheck" not in admin
    assert "labels" not in admin


def test_chat_api_has_artifact_materialization_capacity() -> None:
    chat_api = _services()["chat-api"]

    assert chat_api["tmpfs"] == ["/tmp:size=768m,mode=1777"]
    assert chat_api["mem_limit"] == "1g"
    assert chat_api["deploy"]["resources"]["limits"] == {
        "cpus": "1.0",
        "memory": "1G",
        "pids": 128,
    }


@pytest.mark.parametrize("service_name", ["chat-admin-api", "chat-api"])
def test_content_api_tmpfs_covers_every_artifact_limit_plus_fixed_overhead(
    service_name: str,
) -> None:
    service = _services()[service_name]
    tmpfs_mebibytes = int(service["tmpfs"][0].split("size=", 1)[1].split("m", 1)[0])
    bounded_artifact_bytes = (
        artifact_store._MAX_RAW_ARCHIVE_SIZE
        + artifact_store._MAX_DECOMPRESSED_TAR_SIZE
        + artifact_store._MAX_TOTAL_EXTRACTED_SIZE
    )
    overhead_bytes = tmpfs_mebibytes * 1024 * 1024 - bounded_artifact_bytes

    assert bounded_artifact_bytes == 576 * 1024 * 1024
    assert overhead_bytes >= 192 * 1024 * 1024


def test_admin_api_receives_private_control_plane_configuration_without_provider_inputs() -> None:
    admin = _services()["chat-admin-api"]
    environment = admin["environment"]

    required = {
        "RQC_ENV": "${RQC_ENV:-production}",
        "RQC_ADMIN_DATABASE_URL": "${RQC_ADMIN_DATABASE_URL:-}",
        "RQC_CONTENT_DATABASE_URL": "${RQC_CONTENT_DATABASE_URL:-}",
        "RQC_ADMIN_AUTH_TOKEN": "${RQC_ADMIN_AUTH_TOKEN:-}",
        "RQC_INTERNAL_AUTH_TOKEN": (
            "${RQC_INTERNAL_AUTH_TOKEN:?RQC_INTERNAL_AUTH_TOKEN is required for chat-admin-api}"
        ),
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
            "source": (
                "${RQC_CONTENT_ARTIFACT_HOST_PATH:?RQC_CONTENT_ARTIFACT_HOST_PATH is required "
                "for chat-admin-api}"
            ),
            "target": "/srv/relationship-quest/artifacts",
            "read_only": True,
            "bind": {"create_host_path": False},
        }
    ]


def _docker_compose_config(
    *arguments: str,
    environment: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    if shutil.which("docker") is None:
        pytest.skip("Docker Compose CLI is unavailable")
    return subprocess.run(
        ["docker", "compose", "-f", str(COMPOSE), "config", *arguments],
        cwd=REPO,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )


def _compose_environment() -> dict[str, str]:
    environment = os.environ.copy()
    environment.update(
        {
            "RQC_INTERNAL_AUTH_TOKEN": "runtime-secret",
            "RQC_DATABASE_URL": "postgresql+psycopg://runtime:test-only@db:5432/chat",
            "RQC_MIGRATION_DATABASE_URL": ("postgresql+psycopg://migration:test-only@db:5432/chat"),
            "RQC_CONTENT_DATABASE_URL": ("postgresql+psycopg://content:test-only@db:5432/chat"),
            "RQC_ADMIN_DATABASE_URL": "postgresql+psycopg://admin:test-only@db:5432/chat",
        }
    )
    return environment


def test_compose_rejects_an_unset_artifact_host_path() -> None:
    environment = _compose_environment()
    environment.pop("RQC_CONTENT_ARTIFACT_HOST_PATH", None)

    rendered = _docker_compose_config("--quiet", environment=environment)

    assert rendered.returncode != 0
    assert "RQC_CONTENT_ARTIFACT_HOST_PATH" in rendered.stderr


def test_compose_renders_a_noncreating_read_only_artifact_bind(tmp_path: Path) -> None:
    missing_host_path = tmp_path / "does-not-exist"
    environment = _compose_environment()
    environment["RQC_CONTENT_ARTIFACT_HOST_PATH"] = str(missing_host_path)

    rendered = _docker_compose_config("--format", "json", environment=environment)

    assert rendered.returncode == 0, rendered.stderr
    document = json.loads(rendered.stdout)
    volume = document["services"]["chat-admin-api"]["volumes"][0]
    assert {key: volume[key] for key in ("type", "source", "target", "read_only")} == {
        "type": "bind",
        "source": str(missing_host_path),
        "target": "/srv/relationship-quest/artifacts",
        "read_only": True,
    }
    # Older Compose JSON serializers omit an explicit false as an empty bind object.
    # The source-YAML assertion above owns the create_host_path contract; this render
    # check owns interpolation, read-only mode, and the absence of render-time creation.
    assert volume.get("bind", {}) in ({}, {"create_host_path": False})
    assert not missing_host_path.exists()


def test_readme_local_postgres_command_renders_only_postgres_without_ambient_secrets() -> None:
    if shutil.which("docker") is None:
        pytest.skip("Docker Compose CLI is unavailable")
    section = README.read_text(encoding="utf-8").split(
        "### DB처럼 (로컬 Postgres)",
        1,
    )[1]
    shell_block = section.split("```bash", 1)[1].split("```", 1)[0].strip()
    compose_command = shell_block.split("\nexport RQC_DATABASE_URL", 1)[0]
    render_command = compose_command.replace(
        "up -d postgres",
        "config postgres --format json",
    )
    environment = {name: value for name, value in os.environ.items() if not name.startswith("RQC_")}

    rendered = subprocess.run(
        ["bash", "-Eeuo", "pipefail", "-c", render_command],
        cwd=REPO,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert rendered.returncode == 0, rendered.stderr
    assert set(json.loads(rendered.stdout)["services"]) == {"postgres"}


def test_admin_grant_is_a_hardened_one_shot_migration_successor() -> None:
    services = _services()
    grant = services["chat-admin-grant"]
    migration = services["chat-migrate"]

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
        assert grant[key] == migration[key]
    assert grant["command"] == ["relationship-quest-admin-grant"]
    assert grant["restart"] == "no"
    assert grant["networks"] == ["platform-chat"]
    assert grant["depends_on"] == {"chat-migrate": {"condition": "service_completed_successfully"}}
    assert grant["environment"] == {
        "RQC_DATABASE_URL": (
            "${RQC_DATABASE_URL:?RQC_DATABASE_URL is required for chat-admin-grant}"
        ),
        "RQC_MIGRATION_DATABASE_URL": (
            "${RQC_MIGRATION_DATABASE_URL:?RQC_MIGRATION_DATABASE_URL is required "
            "for chat-admin-grant}"
        ),
        "RQC_CONTENT_DATABASE_URL": (
            "${RQC_CONTENT_DATABASE_URL:?RQC_CONTENT_DATABASE_URL is required for chat-admin-grant}"
        ),
        "RQC_ADMIN_DATABASE_URL": (
            "${RQC_ADMIN_DATABASE_URL:?RQC_ADMIN_DATABASE_URL is required for chat-admin-grant}"
        ),
    }


@pytest.mark.parametrize(
    "variable",
    (
        "RQC_DATABASE_URL",
        "RQC_MIGRATION_DATABASE_URL",
        "RQC_CONTENT_DATABASE_URL",
        "RQC_ADMIN_DATABASE_URL",
    ),
)
def test_compose_rejects_an_unset_admin_grant_database_role(variable: str) -> None:
    environment = _compose_environment()
    environment["RQC_CONTENT_ARTIFACT_HOST_PATH"] = "/tmp"
    environment.pop(variable)

    rendered = _docker_compose_config("--quiet", environment=environment)

    assert rendered.returncode != 0
    assert variable in rendered.stderr


def test_rendered_admin_startup_is_gated_on_the_grant_service(tmp_path: Path) -> None:
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()
    environment = _compose_environment()
    environment["RQC_CONTENT_ARTIFACT_HOST_PATH"] = str(artifact_root)

    rendered = _docker_compose_config("--format", "json", environment=environment)

    assert rendered.returncode == 0, rendered.stderr
    services = json.loads(rendered.stdout)["services"]
    assert services["chat-admin-grant"]["command"] == ["relationship-quest-admin-grant"]
    assert services["chat-admin-api"]["depends_on"] == {
        "chat-admin-grant": {
            "condition": "service_completed_successfully",
            "required": True,
        }
    }


def test_full_compose_compatibility_topology_keeps_the_legacy_generation_service() -> None:
    """Compose retains generation-worker for rollback; deploy/roles does not deploy it."""
    services = _services()
    admin = services["chat-admin-api"]

    assert set(services) == {
        "chat-migrate",
        "chat-admin-grant",
        "chat-content-publish",
        "chat-api",
        "chat-admin-api",
        "chat-worker",
        "chat-generation-worker",
        "chat-turn-result-delivery-worker",
    }
    assert admin["depends_on"] == {
        "chat-admin-grant": {"condition": "service_completed_successfully"}
    }


def test_default_compose_smoke_runs_inline_without_generation_worker(tmp_path: Path) -> None:
    """Catch the current smoke bypassing the attached inline POST stream."""
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    docker_log = tmp_path / "docker.log"
    curl_log = tmp_path / "curl.log"
    fake_docker = fake_bin / "docker"
    fake_docker.write_text(
        "#!/usr/bin/env bash\n"
        "printf 'mode=%s docker %s\\n' \"${GENERATION_EXECUTION_MODE-}\" \"$*\" "
        '>> "$RQC_FAKE_DOCKER_LOG"\n'
        "case \" $* \" in\n"
        "  *' exec -T postgres psql '*) printf '%s\\n' "
        "'0003_ordered_terminal_delivery' ;;\n"
        "  *' run --rm '*' alembic heads '*) printf '%s\\n' "
        "'0003_ordered_terminal_delivery (head)' ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    fake_docker.chmod(0o755)

    fake_curl = fake_bin / "curl"
    fake_curl.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "args = sys.argv[1:]\n"
        "with open(os.environ['RQC_FAKE_CURL_LOG'], 'a', encoding='utf-8') as log:\n"
        "    log.write(json.dumps(args) + '\\n')\n"
        "url = next((arg for arg in reversed(args) if arg.startswith('http')), '')\n"
        "if url.endswith('/v1/characters'):\n"
        "    print('[{\"characterId\":\"character-1\",'\n"
        "          '\"chapters\":[{\"chapterId\":\"chapter-1\"}]}]')\n"
        "elif url.endswith('/v1/characters?limit=20'):\n"
        "    print('{\"items\":[{\"characterUid\":'\n"
        "          '\"11111111-1111-4111-8111-111111111111\"}],\"nextCursor\":null}')\n"
        "elif '/v1/characters/' in url:\n"
        "    print('{\"chapters\":[{\"chapterUid\":\"22222222-2222-4222-8222-222222222222\"}]}')\n"
        "elif url.endswith('/session'):\n"
        "    print('{\"runId\":\"run-1\"}')\n"
        "elif url.endswith('/messages:stream'):\n"
        "    if os.environ.get('RQC_FAKE_INVALID_TERMINAL') == '1':\n"
        "        print('event: output_ready\\ndata: {}\\n')\n"
        "    else:\n"
        "        print('id: 1\\nevent: accepted\\n'\n"
        "              'data: {\"generationJobId\":\"gen_1\",\"runId\":\"run-1\",'\n"
        "              '\"turnNo\":1,\"attempt\":1,\"executionMode\":\"inline\",'\n"
        "              '\"status\":\"GENERATING\"}\\n')\n"
        "        print('id: 2\\nevent: output_ready\\n'\n"
        "              'data: {\"generationJobId\":\"gen_1\",\"runId\":\"run-1\",'\n"
        "              '\"turnNo\":1,\"attempt\":1,\"segments\":'\n"
        "              '[{\"segmentId\":\"s1\",\"text\":\"hello\"}]}\\n')\n"
        "elif url.endswith('/messages'):\n"
        "    print('{\"status\":\"GENERATING\",\"generationJobId\":\"gen_1\"}')\n"
        "elif url.endswith('/events'):\n"
        "    print('id: 2\\nevent: output_ready\\n'\n"
        "          'data: {\"generationJobId\":\"gen_1\",\"runId\":\"run-1\",'\n"
        "          '\"turnNo\":1,\"attempt\":1,\"segments\":[]}\\n')\n"
        "elif url.endswith('/v1/runs/run-1'):\n"
        "    print('{\"runId\":\"run-1\",\"messages\":[]}')\n"
        "else:\n"
        "    print('{}')\n",
        encoding="utf-8",
    )
    fake_curl.chmod(0o755)

    environment = os.environ.copy()
    environment.update(
        {
            "PATH": f"{fake_bin}:{environment['PATH']}",
            "RQC_FAKE_DOCKER_LOG": str(docker_log),
            "RQC_FAKE_CURL_LOG": str(curl_log),
        }
    )
    result = subprocess.run(
        ["bash", str(REPO / "scripts/chat_compose_smoke.sh")],
        cwd=REPO,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    commands = docker_log.read_text(encoding="utf-8")
    launch = next(line for line in commands.splitlines() if " up -d " in line)
    assert launch.startswith("mode=inline ")
    assert "chat-api chat-worker chat-turn-result-delivery-worker" in launch
    assert "chat-generation-worker" not in launch
    assert "chat-terminal-delivery-worker" not in launch
    calls = [json.loads(line) for line in curl_log.read_text(encoding="utf-8").splitlines()]
    stream_calls = [call for call in calls if call[-1].endswith("/messages:stream")]
    assert len(stream_calls) == 1
    stream_call = stream_calls[0]
    assert stream_call[stream_call.index("--request") + 1] == "POST"
    assert "Accept: text/event-stream" in stream_call
    assert not any(call[-1].endswith("/messages") for call in calls)

    invalid_environment = environment | {"RQC_FAKE_INVALID_TERMINAL": "1"}
    invalid = subprocess.run(
        ["bash", str(REPO / "scripts/chat_compose_smoke.sh")],
        cwd=REPO,
        env=invalid_environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert invalid.returncode != 0


@pytest.mark.parametrize("script", COMPOSE_SCRIPTS)
def test_compose_smoke_scripts_supply_required_admin_render_inputs(script: Path) -> None:
    text = script.read_text(encoding="utf-8")

    for variable in (
        "RQC_INTERNAL_AUTH_TOKEN",
        "RQC_CONTENT_ARTIFACT_HOST_PATH",
        "RQC_DATABASE_URL",
        "RQC_MIGRATION_DATABASE_URL",
        "RQC_CONTENT_DATABASE_URL",
        "RQC_ADMIN_DATABASE_URL",
    ):
        assert f"export {variable}=" in text
