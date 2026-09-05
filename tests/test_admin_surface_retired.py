"""Proof that chat-svc ships no Admin control plane or publisher executable."""

from __future__ import annotations

import importlib.util
import tomllib
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]


def test_admin_modules_are_not_shipped() -> None:
    retired = (
        "relationship_quest_chat.adapters.http.admin_app",
        "relationship_quest_chat.adapters.http.admin_auth",
        "relationship_quest_chat.adapters.http.admin_main",
        "relationship_quest_chat.adapters.http.content_control_app",
        "relationship_quest_chat.application.admin",
        "relationship_quest_chat.application.content_control",
        "relationship_quest_chat.admin",
    )

    for module in retired:
        assert importlib.util.find_spec(module) is None, module


def test_pyproject_has_no_admin_or_publisher_entrypoint() -> None:
    project = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    scripts = project["project"]["scripts"]

    assert "relationship-quest-admin-api" not in scripts
    assert "relationship-quest-admin-grant" not in scripts
    assert "relationship-quest-content" not in scripts


def test_deployment_declares_only_runtime_and_migration_roles() -> None:
    contract = yaml.safe_load((REPO / "deploy" / "roles.yaml").read_text(encoding="utf-8"))

    assert {job["name"] for job in contract["jobs"]} == {"migrate"}
    assert {role["name"] for role in contract["roles"]} == {
        "api",
        "assessment-worker",
        "turn-result-delivery-worker",
    }


def test_repository_database_operations_are_not_copied_into_the_runtime_image() -> None:
    dockerfile = (REPO / "docker" / "chat-svc.Dockerfile").read_text(encoding="utf-8")

    assert (REPO / "scripts" / "db_ops" / "role_grants.py").is_file()
    assert (REPO / "scripts" / "db_ops" / "content_release.py").is_file()
    assert "COPY scripts" not in dockerfile


def test_disposable_compose_smoke_seeds_content_through_repository_operations() -> None:
    smoke = (REPO / "scripts" / "chat_compose_smoke.sh").read_text(encoding="utf-8")

    assert "python -m scripts.db_ops.content_release publish" in smoke
    assert "python -m scripts.db_ops.content_release verify" in smoke
    assert "chat-content-publish" not in smoke


def test_active_guidance_uses_the_repository_content_release_module() -> None:
    guidance = (REPO / "CLAUDE.md").read_text(encoding="utf-8")
    normalized = " ".join(guidance.split())
    assert "uv run python -m scripts.db_ops.content_release bump" in guidance
    assert "relationship-quest-content bump" not in guidance
    assert "운영 writer credential로 실행하지 않는다" in normalized


def test_local_role_sql_describes_public_alembic_visibility_for_both_readers() -> None:
    sql = (REPO / "scripts" / "local-admin-roles.sql").read_text(encoding="utf-8")
    assert "runtime and Admin roles" in sql
