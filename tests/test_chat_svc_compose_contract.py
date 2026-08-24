"""Static contracts for the production and local Compose runtime environments."""

from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
RUNTIME_SERVICES = ("chat-api", "chat-worker", "chat-generation-worker")


def _compose(name: str) -> dict[str, object]:
    return yaml.safe_load((REPO / name).read_text(encoding="utf-8"))


def test_production_runtime_services_inherit_fail_safe_text_only_beta_default() -> None:
    compose = _compose("compose.yaml")

    for service_name in RUNTIME_SERVICES:
        environment = compose["services"][service_name]["environment"]
        assert environment.get("RQC_TEXT_ONLY_BETA") == "${RQC_TEXT_ONLY_BETA:-true}"


def test_local_runtime_services_keep_non_beta_text_only_default() -> None:
    local = _compose("compose.local.yaml")

    for service_name in RUNTIME_SERVICES:
        environment = local["services"][service_name]["environment"]
        assert environment.get("RQC_TEXT_ONLY_BETA") == "${RQC_TEXT_ONLY_BETA:-false}"


def test_generation_healthcheck_runs_the_non_mutating_worker_dependency_check() -> None:
    compose = _compose("compose.yaml")

    healthcheck = compose["services"]["chat-generation-worker"]["healthcheck"]

    assert healthcheck["test"] == [
        "CMD",
        "relationship-quest-generation-worker",
        "--check",
    ]
