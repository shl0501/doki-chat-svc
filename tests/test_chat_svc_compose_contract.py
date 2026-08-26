"""Static contracts for the production and local Compose runtime environments."""

from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
RUNTIME_SERVICES = ("chat-api", "chat-worker", "chat-generation-worker")


def _compose(name: str) -> dict[str, object]:
    return yaml.safe_load((REPO / name).read_text(encoding="utf-8"))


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
