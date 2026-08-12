"""POC generation assembly — r5 persona/profile/contract/assets → SplitModelPipeline.

Mirrors the r5 chapter-arm context assembly in
`relationship_quest_chat.evaluation.cli._r5_chapter_arm_context` (constants
copied, not imported — runtime code under `poc_api` must not depend on
`relationship_quest_chat.evaluation.*`). `tests/test_poc_generation.py` pins
the profile-revision map against the CLI's copy.

`build_role_clients(source)` (§9.6, the current serving path) and the legacy
`default_role_clients()` both read `.env`/environment only when called, never at
import time, so importing this module never touches the environment.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from relationship_quest_chat.adapters.llm.factory import build_author_client
from relationship_quest_chat.application.split_generation import (
    R5SplitGenerationContext,
    SplitModelPipeline,
)
from relationship_quest_chat.domain.chapter.template_assets import (
    ChapterPromptAssets,
    load_chapter_assets,
)
from relationship_quest_chat.domain.chapter.transcript import (
    NO_CARRYOVER_EVALUATION_POLICY,
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
)
from relationship_quest_chat.domain.content.resolvers import resolve_model_config
from relationship_quest_chat.domain.model_config import LocalModelConfigRegistry
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.registry import LocalPersonaRegistry
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    ChapterRelationshipProfileSpec,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.domain.prompting.split import SplitPromptCompiler
from relationship_quest_chat.poc_api.chapters import chapter_spec
from relationship_quest_chat.ports.author import StructuredAuthorClient
from relationship_quest_chat.ports.content_registry import ContentDefinitionSource

_REPO_ROOT = Path(__file__).resolve().parents[3]

# Fixed r5 wire — same values as the r5 evaluation arm in evaluation/cli.py.
R5_PERSONA_REVISION = "han-seoyun-musical-r5"
R5_CHAPTER_PROFILE_REVISIONS: dict[str, str] = {
    "FIRST_MEETING_CAFE": "han-seoyun-first-meeting-r1",
    "FIRST_DATE_MUSICAL": "han-seoyun-first-date-r1",
    "SOME_DATE_YAJANG": "han-seoyun-some-date-r1",
}
WANG_DAGYEONG_R5_PERSONA_REVISION = "wang-dagyeong-r1"
WANG_DAGYEONG_R5_CHAPTER_PROFILE_REVISIONS: dict[str, str] = {
    "FIRST_MEETING_CAFE": "wang-dagyeong-first-meeting-cafe-r1",
    "FIRST_DATE_MUSICAL": "wang-dagyeong-first-date-musical-r1",
    "SOME_DATE_YAJANG": "wang-dagyeong-some-date-yajang-r1",
}
DIALOGUE_MODEL_CONFIG_VERSION = "dialogue-gemini-3-6-flash-minimal-v1"
ASSESSOR_MODEL_CONFIG_VERSION = "assessor-gemini-3-6-flash-low-v1"
FINAL_DIALOGUE_MODEL_CONFIG_VERSION = "final-dialogue-gemini-3-6-flash-minimal-v1"

# writer-spoken-register-username design spec (2026-08-11): POC always compiles the r5
# dialogue/final writer in its v2 register (spoken-register norm — see
# `domain.prompting.split.SplitPromptCompiler`'s `writer_register` knob) and threads a
# partner display name into every dialogue/final prompt input. POC has no real
# user-profile lookup yet, so this constant stands in for it. It is the single seam a
# later real-profile lookup replaces: `PocPipelineFactory.__init__`'s
# `user_profile_display_name` parameter below defaults to it, and every call site reads
# the factory's `user_display_name` property rather than the literal — nothing
# downstream changes shape when the source of the value changes.
DEFAULT_USER_PROFILE_DISPLAY_NAME = "차성우"


@dataclass(frozen=True, slots=True)
class PocRoleClients:
    """The three independent split-role provider clients for one POC run."""

    dialogue: StructuredAuthorClient
    assessor: StructuredAuthorClient
    final: StructuredAuthorClient


@dataclass(frozen=True, slots=True)
class PocCharacterPins:
    """Immutable runtime selection pins for one selectable POC character."""

    persona_revision: str
    chapter_profile_revisions: Mapping[str, str]


R5_CHARACTER_PINS: dict[str, PocCharacterPins] = {
    "han-seoyun": PocCharacterPins(
        persona_revision=R5_PERSONA_REVISION,
        chapter_profile_revisions=R5_CHAPTER_PROFILE_REVISIONS,
    ),
    "wang-dagyeong": PocCharacterPins(
        persona_revision=WANG_DAGYEONG_R5_PERSONA_REVISION,
        chapter_profile_revisions=WANG_DAGYEONG_R5_CHAPTER_PROFILE_REVISIONS,
    ),
}


def character_pins(character_id: str) -> PocCharacterPins:
    try:
        return R5_CHARACTER_PINS[character_id]
    except KeyError as exc:
        raise ValueError("unknown characterId") from exc


def build_role_clients(source: ContentDefinitionSource) -> PocRoleClients:
    """세 역할 클라이언트를 콘텐츠 registry의 모델 설정으로 만든다.

    §9.6: revision 문자열은 코드 상수로 남고(quest는 모델을 소유하지 않는다) 본문만
    콘텐츠에서 온다. 키도 더 이상 `GEMINI_API_KEY` 하나가 아니다 — 각 설정의
    `apiKeyEnv`가 지목하는 변수를 읽으므로, 콘텐츠만으로 vendor를 갈아끼워도
    잘못된 키로 호출되지 않는다.

    `.env` 적재는 여기서(호출 시점에) 한다. import는 환경을 건드리지 않는다.
    """

    load_dotenv(_REPO_ROOT / ".env")
    return PocRoleClients(
        dialogue=_role_client(source, DIALOGUE_MODEL_CONFIG_VERSION),
        assessor=_role_client(source, ASSESSOR_MODEL_CONFIG_VERSION),
        final=_role_client(source, FINAL_DIALOGUE_MODEL_CONFIG_VERSION),
    )


def _role_client(
    source: ContentDefinitionSource, config_version: str
) -> StructuredAuthorClient:
    config = resolve_model_config(source, config_version)
    api_key = os.environ.get(config.api_key_env)
    if not api_key:
        raise RuntimeError(
            f"model config {config.config_version} requires environment variable "
            f"{config.api_key_env}; copy .env.example to .env and set it"
        )
    return build_author_client(config=config, api_key=api_key, langfuse_tracing=False)


def _build_role_clients_from_api_key(api_key: str) -> PocRoleClients:
    """레거시 단일 `GEMINI_API_KEY` 경로 — `default_role_clients()`만 쓴다.

    `build_role_clients(source)`(위)가 §9.6의 현행 경로다. 이 헬퍼는 병행 세션이
    소유한 `tests/test_poc_generation.py`(및 `chat_worker/__main__.py`)의
    `default_role_clients()` 회귀를 건드리지 않기 위해 이름만 바꿔 남긴다.
    """

    registry = LocalModelConfigRegistry(_REPO_ROOT / "data" / "models")
    dialogue_config = registry.resolve(DIALOGUE_MODEL_CONFIG_VERSION)
    assessor_config = registry.resolve(ASSESSOR_MODEL_CONFIG_VERSION)
    final_config = registry.resolve(FINAL_DIALOGUE_MODEL_CONFIG_VERSION)
    return PocRoleClients(
        dialogue=build_author_client(
            config=dialogue_config, api_key=api_key, langfuse_tracing=False
        ),
        assessor=build_author_client(
            config=assessor_config, api_key=api_key, langfuse_tracing=False
        ),
        final=build_author_client(
            config=final_config, api_key=api_key, langfuse_tracing=False
        ),
    )


def default_role_clients() -> PocRoleClients:
    """Build role clients from `.env`/environment, read lazily at call time."""

    load_dotenv(_REPO_ROOT / ".env")
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError(
            "GEMINI_API_KEY is required; copy .env.example to .env and set the key"
        )
    return _build_role_clients_from_api_key(api_key)


class PocPipelineFactory:
    """Loads/caches the r5 persona, chapter profiles, contracts, and assets once,
    then assembles a per-run `SplitModelPipeline` for a chapter and its carried-over
    archives.
    """

    def __init__(
        self,
        clients: PocRoleClients,
        *,
        user_profile_display_name: str = DEFAULT_USER_PROFILE_DISPLAY_NAME,
    ) -> None:
        self._clients = clients
        self._user_display_name = user_profile_display_name
        persona_registry = LocalPersonaRegistry(_REPO_ROOT / "data" / "personas")
        profile_registry = LocalRelationshipProfileRegistry(
            _REPO_ROOT / "data" / "relationship_profiles"
        )
        self._personas: dict[str, PersonaSpecV5] = {}
        self._profiles: dict[str, dict[str, ChapterRelationshipProfileSpec]] = {}
        for character_id, pins in R5_CHARACTER_PINS.items():
            persona = persona_registry.resolve(pins.persona_revision)
            if not isinstance(persona, PersonaSpecV5):
                raise ValueError(f"POC character requires PersonaSpecV5: {character_id}")
            profiles = {
                chapter_id: profile_registry.resolve(revision)
                for chapter_id, revision in pins.chapter_profile_revisions.items()
            }
            for chapter_id, profile in profiles.items():
                profile.validate_for(
                    persona=persona,
                    contract=chapter_spec(chapter_id).contract_factory(),
                )
            self._personas[character_id] = persona
            self._profiles[character_id] = profiles
        chapter_ids = {
            chapter_id
            for pins in R5_CHARACTER_PINS.values()
            for chapter_id in pins.chapter_profile_revisions
        }
        self._assets: dict[str, ChapterPromptAssets] = {
            chapter_id: load_chapter_assets(chapter_id)
            for chapter_id in chapter_ids
        }
        # writer-spoken-register-username design spec: POC always compiles the r5
        # writer in its v2 register. One compiler instance is reused across every
        # chapter's `make()` call, exactly like `self._personas`/`self._profiles`/
        # `self._assets` above — `SplitPromptCompiler` dispatches per-chapter
        # internally from `contract.dialogue_policy_id`, so it needs no per-chapter
        # construction. Every other ctor kwarg (assessor prompt versions/vocabulary)
        # stays at its default — this task does not touch assessor wiring.
        self._compiler = SplitPromptCompiler(writer_register="v2")

    @property
    def persona(self) -> PersonaSpecV5:
        """Backward-compatible accessor for the original single-character wire."""

        return self.persona_for("han-seoyun")

    def persona_for(self, character_id: str) -> PersonaSpecV5:
        character_pins(character_id)
        return self._personas[character_id]

    @property
    def user_display_name(self) -> str:
        return self._user_display_name

    def make(
        self,
        character_id: str,
        chapter_id: str,
        prior_archives: tuple[ChapterDialogueArchive, ...],
    ) -> SplitModelPipeline:
        persona = self.persona_for(character_id)
        profiles = self._profiles[character_id]
        chapter_specification = chapter_spec(chapter_id)
        carryover_policy = (
            NO_CARRYOVER_EVALUATION_POLICY
            if not prior_archives
            else SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION
        )
        return SplitModelPipeline(
            dialogue_client=self._clients.dialogue,
            assessor_client=self._clients.assessor,
            final_dialogue_client=self._clients.final,
            contract=chapter_specification.contract_factory(),
            assets=self._assets[chapter_id],
            prompt_compiler=self._compiler,
            r5_context=R5SplitGenerationContext(
                persona=persona,
                relationship_profile=profiles[chapter_id],
                prior_chapter_transcripts=prior_archives,
                carryover_policy=carryover_policy,
            ),
        )
