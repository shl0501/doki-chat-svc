"""배포 패키지와 모델 카탈로그가 서로 다른 디렉터리에 있어도 읽는다."""

from relationship_quest_chat.adapters.llm import role_clients
from relationship_quest_chat.adapters.llm.model_routes import DEFAULT_MODEL_ROUTES, MODEL_ROUTE_ENV
from tests.support.paths import DATA_DIR


def test_installed_factory_reads_explicit_model_catalog(monkeypatch, tmp_path):
    monkeypatch.setattr(role_clients, "_REPO_ROOT", tmp_path / "site-packages")
    monkeypatch.setenv("RQC_MODEL_CONFIG_DIR", str(DATA_DIR / "models"))
    for name in MODEL_ROUTE_ENV.values():
        monkeypatch.delenv(name, raising=False)

    routes = role_clients.EnvRoleClientFactory()._routes()

    assert {
        role: tuple(config.config_version for config in configs)
        for role, configs in routes.items()
    } == DEFAULT_MODEL_ROUTES
