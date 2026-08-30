from dataclasses import replace
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.llm import role_clients as role_clients_mod
from relationship_quest_chat.adapters.llm.role_clients import EnvRoleClientFactory
from relationship_quest_chat.domain.content.resolvers import (
    quest_for_character_uid,
    resolve_quest_chapter,
)
from relationship_quest_chat.domain.prompting.bundles import (
    AssessmentPromptDefinition,
    FinalPromptDefinition,
    PromptRoleDefinition,
    SplitPromptBundle,
)
from relationship_quest_chat.ports.author import RoleClientFactory, RoleClients
from tests.content_contracts import ACTIVE_CH1_UID, ACTIVE_CHARACTER_UID

REPO = Path(__file__).resolve().parents[1]


class _NeverCalledClient:
    def complete_structured(self, request):
        raise AssertionError("provider must not be called during client assembly")


class _StructuredOnly:
    def complete_structured(self, request):
        raise AssertionError("provider must not be called during client assembly")


class _TextOnly:
    def complete_text_stream(self, request, on_text_delta=None):
        raise AssertionError("provider must not be called during client assembly")


def _file_source() -> FileContentSource:
    return FileContentSource(REPO / "data")


def _bundle(*, dialogue_schema: str):
    source = _file_source()
    content = resolve_quest_chapter(
        source, quest_for_character_uid(source, ACTIVE_CHARACTER_UID), ACTIVE_CH1_UID
    )
    return replace(
        content.prompt_bundle,
        dialogue=replace(
            content.prompt_bundle.dialogue,
            response_schema_version=dialogue_schema,
        ),
    )


def test_env_factory_matches_role_client_factory_protocol() -> None:
    factory = EnvRoleClientFactory(FileContentSource(Path("data")))
    assert isinstance(factory, RoleClientFactory)


def test_clients_for_loads_dotenv_from_repo_root(monkeypatch) -> None:
    seen: list[Path] = []
    monkeypatch.setattr(
        role_clients_mod, "load_dotenv", lambda path, **kwargs: seen.append(Path(path))
    )
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(
        role_clients_mod, "build_author_client", lambda **kwargs: _NeverCalledClient()
    )

    EnvRoleClientFactory(_file_source()).clients_for(None)

    assert seen == [REPO / ".env"]


def test_clients_for_reads_the_key_named_by_the_model_config(monkeypatch) -> None:
    monkeypatch.setattr(role_clients_mod, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    seen: list[tuple[str, str, bool]] = []

    def _fake_build(*, config, api_key, langfuse_tracing, langfuse_prompt=None):
        seen.append((config.config_version, api_key, langfuse_tracing))
        return _NeverCalledClient()

    monkeypatch.setattr(role_clients_mod, "build_author_client", _fake_build)

    clients = EnvRoleClientFactory(_file_source()).clients_for(None)

    assert isinstance(clients, RoleClients)
    assert seen == [
        (role_clients_mod.DIALOGUE_MODEL_CONFIG_VERSION, "test-key", False),
        (role_clients_mod.ASSESSOR_MODEL_CONFIG_VERSION, "test-key", False),
        (role_clients_mod.FINAL_DIALOGUE_MODEL_CONFIG_VERSION, "test-key", False),
        (role_clients_mod.USER_FINAL_MODEL_CONFIG_VERSION, "test-key", False),
    ]


def test_clients_for_can_enable_langfuse_tracing_explicitly(monkeypatch) -> None:
    monkeypatch.setattr(role_clients_mod, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    seen: list[bool] = []

    def _fake_build(*, config, api_key, langfuse_tracing, langfuse_prompt=None):
        del config, api_key, langfuse_prompt
        seen.append(langfuse_tracing)
        return _NeverCalledClient()

    monkeypatch.setattr(role_clients_mod, "build_author_client", _fake_build)

    EnvRoleClientFactory(_file_source(), langfuse_tracing=True).clients_for(None)

    assert seen == [True, True, True, True]


def test_clients_for_names_the_missing_variable(monkeypatch) -> None:
    monkeypatch.setattr(role_clients_mod, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        EnvRoleClientFactory(_file_source()).clients_for(None)


def test_clients_for_ignores_bundle_model_revisions(monkeypatch) -> None:
    """모델 선택은 코드가 소유한다(§9.6).

    번들에 남아 있는 `modelConfigRevision` 은 2026-08-12 assessor vendor A/B 의 잔재다.
    그 값을 읽으면 모델 하나를 바꾸는 데 캐릭터 번들 전부를 재발급해야 하므로, 번들이
    무엇을 들고 있든 코드 상수로 client 를 만든다.
    """

    monkeypatch.setattr(role_clients_mod, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    seen: list[str] = []

    def _fake_build(*, config, api_key, langfuse_tracing=False, langfuse_prompt=None):
        seen.append(config.config_version)
        return _NeverCalledClient()

    monkeypatch.setattr(role_clients_mod, "build_author_client", _fake_build)

    bundle = SplitPromptBundle(
        schema_version="split-prompt-bundle-v1",
        revision="test-bundle",
        dialogue=PromptRoleDefinition(
            prompt_version="p",
            response_schema_version="s",
            model_config_revision="dialogue-gemini-3-6-flash-low-v1",
            contract="",
        ),
        assessment=AssessmentPromptDefinition(
            prompt_version="p",
            response_schema_version="s",
            model_config_revision="assessor-gemini-3-6-flash-medium-v1",
            contract="",
            relationship_rule_set_version="r",
        ),
        final_dialogue=FinalPromptDefinition(
            prompt_version="p",
            response_schema_version="s",
            model_config_revision="final-dialogue-gemini-3-6-flash-low-v1",
            contract="",
            response_focus=None,
            response_contexts=(),
        ),
        writer_register="v2",
        assessor_vocabulary="v2",
        source_digest="d",
        frame_revision=None,
    )

    clients = EnvRoleClientFactory(_file_source()).clients_for(bundle)

    assert isinstance(clients, RoleClients)
    assert seen == [
        role_clients_mod.DIALOGUE_MODEL_CONFIG_VERSION,
        role_clients_mod.ASSESSOR_MODEL_CONFIG_VERSION,
        role_clients_mod.FINAL_DIALOGUE_MODEL_CONFIG_VERSION,
        role_clients_mod.USER_FINAL_MODEL_CONFIG_VERSION,
    ]
    # 번들은 일부러 다른 값을 들고 있다 — 무시된다는 사실 자체가 이 테스트의 요점이다.
    assert bundle.assessment.model_config_revision == "assessor-gemini-3-6-flash-medium-v1"


def test_clients_for_keeps_user_final_on_compatibility_model(monkeypatch) -> None:
    monkeypatch.setattr(role_clients_mod, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    native_version = "dialogue-gemini-3-6-flash-native-minimal-v1"
    # DIALOGUE 역할이 native streaming 모델에 고정된 상황을 만든다. 모델 선택은 코드가
    # 소유하므로 pin 자체를 바꿔야 한다 — 번들에 값을 넣어도 더 이상 읽지 않는다.
    monkeypatch.setattr(role_clients_mod, "DIALOGUE_MODEL_CONFIG_VERSION", native_version)
    bundle = _bundle(dialogue_schema="character-dialogue-text-v1")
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

    clients = EnvRoleClientFactory(_file_source()).clients_for(bundle)

    assert seen == [
        native_version,
        role_clients_mod.ASSESSOR_MODEL_CONFIG_VERSION,
        role_clients_mod.FINAL_DIALOGUE_MODEL_CONFIG_VERSION,
        # 대필은 DIALOGUE 를 따라가지 않는다 — 그것이 이 테스트의 요점이다.
        role_clients_mod.USER_FINAL_MODEL_CONFIG_VERSION,
    ]
    assert clients.user_final is built[role_clients_mod.USER_FINAL_MODEL_CONFIG_VERSION]
    assert clients.user_final_model_config_version == (
        role_clients_mod.USER_FINAL_MODEL_CONFIG_VERSION
    )


def test_plain_text_bundle_rejects_dialogue_client_without_text_stream(monkeypatch) -> None:
    bundle = _bundle(dialogue_schema="character-dialogue-text-v1")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(role_clients_mod, "build_author_client", lambda **_: _StructuredOnly())

    with pytest.raises(ValueError, match="dialogue.*TextStreamingAuthorClient"):
        EnvRoleClientFactory(_file_source()).clients_for(bundle)


def test_json_bundle_rejects_dialogue_client_without_structured_completion(monkeypatch) -> None:
    bundle = _bundle(dialogue_schema="character-dialogue-v1")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(role_clients_mod, "build_author_client", lambda **_: _TextOnly())

    with pytest.raises(ValueError, match="dialogue.*StructuredAuthorClient"):
        EnvRoleClientFactory(_file_source()).clients_for(bundle)
