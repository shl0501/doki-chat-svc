from dataclasses import replace
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.llm import role_clients as role_clients_mod
from relationship_quest_chat.adapters.llm.model_routes import MODEL_ROUTE_ENV, ModelRouteError
from relationship_quest_chat.adapters.llm.role_clients import EnvRoleClientFactory
from relationship_quest_chat.ports.author import RoleClientFactory, RoleClients
from tests.support.content import ACTIVE_CH1_UID, ACTIVE_CHARACTER_UID
from tests.support.paths import REPO_ROOT
from tests.support.role_clients import free_chat_content, matching_generation, run_content

REPO = REPO_ROOT


@pytest.fixture(autouse=True)
def _single_model_routes(monkeypatch) -> None:
    """역할마다 프로필이 pin한 설정 하나만 부르게 해, 조립 검사를 route 길이와 분리한다."""

    profile = matching_generation(_typed_content()).model_configs
    for role, name in MODEL_ROUTE_ENV.items():
        monkeypatch.setenv(name, profile[role].config_version)


class _NeverCalledClient:
    def complete_structured(self, request):
        raise AssertionError("provider must not be called during client assembly")


class _StructuredOnly:
    def complete_structured(self, request):
        raise AssertionError("provider must not be called during client assembly")


class _TextOnly:
    def complete_text_stream(self, request, on_text_delta=None):
        raise AssertionError("provider must not be called during client assembly")


class _AnyClient(_StructuredOnly, _TextOnly):
    pass


def _typed_content():
    return run_content(character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID)


def _typed_args(*, dialogue_schema: str | None = None):
    content = _typed_content()
    bundle = content.chapter.prompt_bundle
    if dialogue_schema is not None:
        bundle = replace(
            bundle,
            dialogue=replace(bundle.dialogue, response_schema_version=dialogue_schema),
        )
    return bundle, matching_generation(content)


def _capable_client(config_version: str):
    del config_version
    return _AnyClient()


def test_clients_for_rejects_prompt_role_provenance_mismatch_before_provider_call(
    monkeypatch,
) -> None:
    content = _typed_content()
    mismatched = replace(
        matching_generation(content),
        model_configs={
            **matching_generation(content).model_configs,
            "dialogue": replace(
                matching_generation(content).model_configs["dialogue"],
                config_version="wrong-dialogue-config",
            ),
        },
    )
    monkeypatch.setattr(
        role_clients_mod,
        "build_author_client",
        lambda **_: (_ for _ in ()).throw(AssertionError("provider assembly must not run")),
    )

    with pytest.raises(ValueError, match="dialogue.*model config"):
        EnvRoleClientFactory().clients_for(
            prompt_bundle=content.chapter.prompt_bundle,
            generation_profile=mismatched,
        )


def test_clients_for_follows_environment_model_routes_not_the_profile(monkeypatch) -> None:
    content = _typed_content()
    generation = matching_generation(content)
    monkeypatch.setattr(role_clients_mod, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv(
        "RQC_DIALOGUE_MODEL_CONFIGS",
        "dialogue-gemini-3-8-flash-native-low-v1, dialogue-gemini-3-6-flash-native-minimal-v1",
    )
    monkeypatch.setenv("RQC_ASSESSOR_MODEL_CONFIGS", "assessor-gemini-3-8-flash-low-v1")
    seen: list[str] = []

    def _fake_build(*, config, **_kwargs):
        seen.append(config.config_version)
        return _capable_client(config.config_version)

    monkeypatch.setattr(role_clients_mod, "build_author_client", _fake_build)

    clients = EnvRoleClientFactory().clients_for(
        prompt_bundle=content.chapter.prompt_bundle,
        generation_profile=generation,
    )

    assert seen == [
        "dialogue-gemini-3-8-flash-native-low-v1",
        "dialogue-gemini-3-6-flash-native-minimal-v1",
        "assessor-gemini-3-8-flash-low-v1",
        generation.model_configs["final"].config_version,
        generation.model_configs["user_final"].config_version,
    ]
    assert clients.dialogue.model_config_versions == (
        "dialogue-gemini-3-8-flash-native-low-v1",
        "dialogue-gemini-3-6-flash-native-minimal-v1",
    )


def test_clients_for_rejects_an_unknown_model_route_before_provider_assembly(
    monkeypatch,
) -> None:
    monkeypatch.setattr(role_clients_mod, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("RQC_ASSESSOR_MODEL_CONFIGS", "assessor-does-not-exist-v1")
    monkeypatch.setattr(
        role_clients_mod,
        "build_author_client",
        lambda **_: (_ for _ in ()).throw(AssertionError("provider assembly must not run")),
    )

    bundle, generation = _typed_args()
    with pytest.raises(ModelRouteError, match="RQC_ASSESSOR_MODEL_CONFIGS"):
        EnvRoleClientFactory().clients_for(prompt_bundle=bundle, generation_profile=generation)


def test_env_factory_matches_role_client_factory_protocol() -> None:
    factory = EnvRoleClientFactory()
    assert isinstance(factory, RoleClientFactory)


def test_clients_for_loads_dotenv_from_repo_root(monkeypatch) -> None:
    seen: list[Path] = []
    monkeypatch.setattr(
        role_clients_mod, "load_dotenv", lambda path, **kwargs: seen.append(Path(path))
    )
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(
        role_clients_mod,
        "build_author_client",
        lambda **kwargs: _capable_client(kwargs["config"].config_version),
    )

    bundle, generation = _typed_args()
    EnvRoleClientFactory().clients_for(
        prompt_bundle=bundle, generation_profile=generation
    )

    assert seen == [REPO / ".env"]


def test_clients_for_reads_the_key_named_by_the_model_config(monkeypatch) -> None:
    monkeypatch.setattr(role_clients_mod, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    _forget_langfuse_env(monkeypatch)
    seen: list[tuple[str, str, bool]] = []

    def _fake_build(*, config, api_key, langfuse_tracing, langfuse_prompt=None):
        seen.append((config.config_version, api_key, langfuse_tracing))
        return _capable_client(config.config_version)

    monkeypatch.setattr(role_clients_mod, "build_author_client", _fake_build)

    bundle, generation = _typed_args()
    clients = EnvRoleClientFactory().clients_for(
        prompt_bundle=bundle, generation_profile=generation
    )

    assert isinstance(clients, RoleClients)
    assert seen == [
        (generation.model_configs[role].config_version, "test-key", False)
        for role in ("dialogue", "assessor", "final", "user_final")
    ]


def _forget_langfuse_env(monkeypatch) -> None:
    for name in (
        "LANGFUSE_PUBLIC_KEY",
        "LANGFUSE_SECRET_KEY",
        "LANGFUSE_TRACING_ENABLED",
    ):
        monkeypatch.delenv(name, raising=False)


def _record_tracing(monkeypatch) -> list[bool]:
    seen: list[bool] = []

    def _fake_build(*, config, api_key, langfuse_tracing, langfuse_prompt=None):
        del api_key, langfuse_prompt
        seen.append(langfuse_tracing)
        return _capable_client(config.config_version)

    monkeypatch.setattr(role_clients_mod, "build_author_client", _fake_build)
    return seen


def test_clients_for_traces_when_langfuse_credentials_are_configured(monkeypatch) -> None:
    monkeypatch.setattr(role_clients_mod, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    _forget_langfuse_env(monkeypatch)
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-unit-fixture")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-unit-fixture")
    seen = _record_tracing(monkeypatch)

    bundle, generation = _typed_args()
    EnvRoleClientFactory().clients_for(prompt_bundle=bundle, generation_profile=generation)

    assert seen == [True, True, True, True]


def test_clients_for_does_not_trace_without_langfuse_credentials(monkeypatch) -> None:
    monkeypatch.setattr(role_clients_mod, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    _forget_langfuse_env(monkeypatch)
    seen = _record_tracing(monkeypatch)

    bundle, generation = _typed_args()
    EnvRoleClientFactory().clients_for(prompt_bundle=bundle, generation_profile=generation)

    assert seen == [False, False, False, False]


def test_clients_for_honours_langfuse_tracing_enabled_false(monkeypatch) -> None:
    monkeypatch.setattr(role_clients_mod, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    _forget_langfuse_env(monkeypatch)
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-unit-fixture")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-unit-fixture")
    monkeypatch.setenv("LANGFUSE_TRACING_ENABLED", "false")
    seen = _record_tracing(monkeypatch)

    bundle, generation = _typed_args()
    EnvRoleClientFactory().clients_for(prompt_bundle=bundle, generation_profile=generation)

    assert seen == [False, False, False, False]


def test_clients_for_keeps_explicit_tracing_opt_out_over_environment(monkeypatch) -> None:
    monkeypatch.setattr(role_clients_mod, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    _forget_langfuse_env(monkeypatch)
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-unit-fixture")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-unit-fixture")
    seen = _record_tracing(monkeypatch)

    bundle, generation = _typed_args()
    EnvRoleClientFactory(langfuse_tracing=False).clients_for(
        prompt_bundle=bundle, generation_profile=generation
    )

    assert seen == [False, False, False, False]


def test_clients_for_can_enable_langfuse_tracing_explicitly(monkeypatch) -> None:
    monkeypatch.setattr(role_clients_mod, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    seen: list[bool] = []

    def _fake_build(*, config, api_key, langfuse_tracing, langfuse_prompt=None):
        del api_key, langfuse_prompt
        seen.append(langfuse_tracing)
        return _capable_client(config.config_version)

    monkeypatch.setattr(role_clients_mod, "build_author_client", _fake_build)

    bundle, generation = _typed_args()
    EnvRoleClientFactory(langfuse_tracing=True).clients_for(
        prompt_bundle=bundle, generation_profile=generation
    )

    assert seen == [True, True, True, True]


def test_clients_for_names_the_missing_variable(monkeypatch) -> None:
    monkeypatch.setattr(role_clients_mod, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        bundle, generation = _typed_args()
        EnvRoleClientFactory().clients_for(
            prompt_bundle=bundle, generation_profile=generation
        )


def test_clients_for_keeps_user_final_on_compatibility_model(monkeypatch) -> None:
    monkeypatch.setattr(role_clients_mod, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    bundle, generation = _typed_args(dialogue_schema="character-dialogue-text-v1")
    native_version = generation.model_configs["dialogue"].config_version
    seen: list[str] = []
    built: dict[str, object] = {}

    def _fake_build(*, config, api_key, langfuse_tracing=False, langfuse_prompt=None):
        assert api_key == "test-key"
        assert langfuse_tracing is False
        seen.append(config.config_version)
        client = _TextOnly() if config.config_version == native_version else _StructuredOnly()
        built[config.config_version] = client
        return client

    monkeypatch.setattr(role_clients_mod, "build_author_client", _fake_build)

    clients = EnvRoleClientFactory().clients_for(
        prompt_bundle=bundle,
        generation_profile=generation,
    )

    assert seen == [
        native_version,
        generation.model_configs["assessor"].config_version,
        generation.model_configs["final"].config_version,
        # 대필은 DIALOGUE 를 따라가지 않는다 — 그것이 이 테스트의 요점이다.
        generation.model_configs["user_final"].config_version,
    ]
    assert clients.user_final.model_config_versions == (
        generation.model_configs["user_final"].config_version,
    )
    assert set(built) == set(seen)
    assert clients.user_final_model_config_version == (
        generation.model_configs["user_final"].config_version
    )


def test_plain_text_bundle_rejects_dialogue_client_without_text_stream(monkeypatch) -> None:
    bundle, generation = _typed_args(dialogue_schema="character-dialogue-text-v1")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(role_clients_mod, "build_author_client", lambda **_: _StructuredOnly())

    with pytest.raises(ValueError, match="dialogue.*TextStreamingAuthorClient"):
        EnvRoleClientFactory().clients_for(
            prompt_bundle=bundle, generation_profile=generation
        )


def test_json_bundle_rejects_dialogue_client_without_structured_completion(monkeypatch) -> None:
    bundle, generation = _typed_args(dialogue_schema="character-dialogue-v1")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(role_clients_mod, "build_author_client", lambda **_: _TextOnly())

    with pytest.raises(ValueError, match="dialogue.*StructuredAuthorClient"):
        EnvRoleClientFactory().clients_for(
            prompt_bundle=bundle, generation_profile=generation
        )


def test_clients_for_builds_only_dialogue_when_the_bundle_has_no_assessor(monkeypatch) -> None:
    """자유 통화 번들은 assessment·final 계약이 없다 — 그 역할의 클라이언트를 요구하면
    통화 run은 파이프라인 조립 전에 죽는다."""

    content = free_chat_content()
    bundle = content.chapter.prompt_bundle
    assert bundle.assessment is None and bundle.final_dialogue is None
    generation = matching_generation(content)
    monkeypatch.setattr(role_clients_mod, "load_dotenv", lambda *args, **kwargs: None)
    for config in generation.model_configs.values():
        monkeypatch.setenv(config.api_key_env, f"key-for-{config.config_version}")
    seen: list[str] = []

    def _fake_build(*, config, **_kwargs):
        seen.append(config.config_version)
        return _capable_client(config.config_version)

    monkeypatch.setattr(role_clients_mod, "build_author_client", _fake_build)

    clients = EnvRoleClientFactory().clients_for(
        prompt_bundle=bundle,
        generation_profile=generation,
    )

    assert clients.assessor is None
    assert clients.final is None
    assert clients.dialogue is not None
    assert seen == [
        generation.model_configs["dialogue"].config_version,
        generation.model_configs["user_final"].config_version,
    ]
