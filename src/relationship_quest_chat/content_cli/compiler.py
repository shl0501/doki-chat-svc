from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any
from uuid import UUID

from relationship_quest_chat.content_cli.loader import (
    LoadedTree,
    LoadedTreeContentSource,
    validate_tree,
)
from relationship_quest_chat.domain.content.aggregates import (
    DEFAULT_CONTENT_LOCALE,
    SUPPORTED_CONTENT_LOCALES,
    CompiledChapterVersion,
    CompiledCharacterVersion,
    CompiledGenerationProfileVersion,
    CompiledRelease,
    CompiledReleaseChapter,
    CompiledReleaseCharacter,
    GenerationModelConfigSelection,
    aggregate_revision,
    canonical_hash,
)
from relationship_quest_chat.domain.content.character_pack import resolve_character_pack
from relationship_quest_chat.domain.content.resolvers import (
    list_quests,
    resolve_model_config,
    resolve_persona_v5,
    resolve_quest_chapter,
)
from relationship_quest_chat.domain.quest.models import QuestSpec, parse_quest


class AggregateCompileError(ValueError):
    """An authored tree cannot be materialized into runtime aggregates."""


@dataclass(slots=True)
class _ReleaseAccumulator:
    """locale 루프가 함께 채우는 릴리스 적재함.

    버전은 (uid, revision)마다 하나, generation profile은 revision마다 하나다 —
    두 언어가 같은 revision을 가리키면 버전 행은 하나다. membership은 언어 축을
    가진다: 캐릭터는 (characterUid, locale), 챕터는 (chapterUid, locale)마다 하나다
    (migration 0026). persona가 캐릭터 버전 payload에 실리므로 캐릭터 membership에도
    언어가 있어야 en run이 en persona를 pin한다.
    """

    characters: dict[tuple[UUID, str], CompiledCharacterVersion] = field(default_factory=dict)
    character_memberships: dict[tuple[UUID, str], CompiledReleaseCharacter] = field(
        default_factory=dict
    )
    chapters: dict[tuple[UUID, str], CompiledChapterVersion] = field(default_factory=dict)
    chapter_memberships: list[CompiledReleaseChapter] = field(default_factory=list)
    generation_profiles: dict[str, CompiledGenerationProfileVersion] = field(default_factory=dict)
    #: chapterUid → 소유 캐릭터. locale 루프 바깥의 한 맵이라 앞선 언어가 적은 주인과
    #: 다르면 거절한다(설계 §4.2-2). 파일 트리에서는 _validate_all_chapter_owners가
    #: 트리의 모든 quest 정의를 먼저 훑어 같은 충돌을 잡으므로, 이 맵은 pointer만 보는
    #: 소스(장래의 DB 소스)와 컴파일러 자체 불변식을 지키는 자리다.
    chapter_owners: dict[UUID, UUID] = field(default_factory=dict)


class AggregateCompiler:
    def __init__(self, data_dir: Path) -> None:
        self._data_dir = data_dir

    def compile(
        self,
        tree: LoadedTree,
        model_configs: GenerationModelConfigSelection,
    ) -> CompiledRelease:
        # 무엇을 컴파일할지는 인자가 아니라 manifest가 정한다 — ACTIVE pointer의 locale
        # 집합이 곧 이 릴리스가 나르는 언어다(설계 §4.2-5, §5).
        locales = tree.locales
        if not locales:
            raise AggregateCompileError("no active quest pointers")
        for locale in locales:
            if locale not in SUPPORTED_CONTENT_LOCALES:
                raise AggregateCompileError(f"unsupported content locale: {locale}")
        try:
            validate_tree(tree)
            return self._compile_validated(tree, model_configs, locales=locales)
        except AggregateCompileError:
            raise
        except (KeyError, ValueError) as exc:
            raise AggregateCompileError(
                f"aggregate compile failed for {self._data_dir}: {exc}"
            ) from exc

    def _compile_validated(
        self,
        tree: LoadedTree,
        model_configs: GenerationModelConfigSelection,
        *,
        locales: tuple[str, ...],
    ) -> CompiledRelease:
        definitions = {(item.kind, item.revision): item.payload for item in tree.definitions}
        _validate_all_chapter_owners(tree)
        source = LoadedTreeContentSource(tree)

        # 언어 중립 자산(model config)은 locale 루프 밖에서 한 번 해석한다.
        selected_payloads: dict[str, dict[str, Any]] = {}
        for role, revision in model_configs.by_role():
            if role == "reply_suggester":
                continue
            resolve_model_config(source, revision)
            selected_payloads[role] = definitions["model_config", revision]

        release = _ReleaseAccumulator()

        # 기본 언어를 먼저 돈다 — 캐릭터 버전·membership은 언어마다 하나가 아니라
        # 캐릭터마다 하나고, 그 자리는 ko가 있으면 ko가 차지한다.
        for locale in sorted(locales, key=lambda item: (item != DEFAULT_CONTENT_LOCALE, item)):
            quests = list_quests(source, locale=locale)
            if any(quest.display_order is None for quest in quests):
                missing = next(quest for quest in quests if quest.display_order is None)
                raise AggregateCompileError(
                    f"active quest owner={missing.character_uid} "
                    f"revision={missing.quest_revision} is missing display.order"
                )
            for quest in quests:
                self._compile_quest(
                    quest,
                    locale=locale,
                    source=source,
                    definitions=definitions,
                    selected_payloads=selected_payloads,
                    model_configs=model_configs,
                    release=release,
                )

        characters = sorted(
            release.characters.values(),
            key=lambda item: (item.display_order, str(item.character_uid), item.revision),
        )
        chapters = sorted(
            release.chapters.values(),
            key=lambda item: (
                next(
                    character.display_order
                    for character in characters
                    if character.character_uid == item.character_uid
                ),
                str(item.character_uid),
                item.number,
                str(item.chapter_uid),
            ),
        )
        memberships = tuple(
            sorted(
                release.character_memberships.values(),
                key=lambda item: (item.display_order, str(item.character_uid), item.locale),
            )
        ) + tuple(release.chapter_memberships)
        compiled = CompiledRelease(
            characters=tuple(characters),
            chapters=tuple(chapters),
            generation_profiles=tuple(
                sorted(release.generation_profiles.values(), key=lambda item: item.revision)
            ),
            memberships=memberships,
            manifest_hash="",
        )
        return replace(compiled, manifest_hash=canonical_hash(compiled.manifest_material()))

    def _compile_quest(
        self,
        quest: QuestSpec,
        *,
        locale: str,
        source: LoadedTreeContentSource,
        definitions: dict[tuple[str, str], dict[str, Any]],
        selected_payloads: dict[str, dict[str, Any]],
        model_configs: GenerationModelConfigSelection,
        release: _ReleaseAccumulator,
    ) -> None:
        """한 locale의 quest 하나를 캐릭터·챕터 버전과 membership으로 푼다."""

        if quest.character_uid is None or quest.display_order is None:
            raise AggregateCompileError(
                f"active quest revision={quest.quest_revision} lacks canonical identity"
            )
        first_binding = quest.chapters[0]
        if first_binding.chapter_uid is None:
            raise AggregateCompileError(
                f"active quest owner={quest.character_uid} revision={quest.quest_revision} "
                "has a chapter without chapterUid"
            )
        first_content = resolve_quest_chapter(source, quest, first_binding.chapter_uid)
        resolve_character_pack(
            source,
            quest.quest_revision,
            first_content.prompt_frame.revision,
        )
        resolve_persona_v5(source, quest.persona_revision)
        for identity in (("quest", quest.quest_revision), ("persona", quest.persona_revision)):
            _validate_declared_locale(definitions[identity], locale, identity)
        persona_payload = definitions["persona", quest.persona_revision]
        character_sources = _sources(
            ("quest", quest.quest_revision),
            ("persona", quest.persona_revision),
        )
        character_revision = aggregate_revision(character_sources)
        character_projection = {
            "characterUid": str(quest.character_uid),
            "characterSlug": quest.character_slug,
            "name": quest.display_name,
            "tagline": quest.tagline,
            "displayOrder": quest.display_order,
            "persona": persona_payload,
        }
        character = CompiledCharacterVersion(
            character_uid=quest.character_uid,
            revision=character_revision,
            character_slug=quest.character_slug,
            name=quest.display_name,
            tagline=quest.tagline,
            display_order=quest.display_order,
            persona=persona_payload,
            sources=character_sources,
            payload_hash=canonical_hash(character_projection),
        )
        # 버전은 (uid, revision)마다 하나고, membership은 언어마다 하나다 — 두 언어가
        # 같은 revision을 가리키면 버전 행 하나를 두 membership이 공유한다.
        release.characters.setdefault((quest.character_uid, character_revision), character)
        release.character_memberships.setdefault(
            (quest.character_uid, locale),
            CompiledReleaseCharacter(
                character_uid=quest.character_uid,
                character_revision=character_revision,
                display_order=quest.display_order,
                locale=locale,
            ),
        )

        for number, binding in enumerate(quest.chapters, start=1):
            if binding.chapter_uid is None or binding.chapter_revision is None:
                raise AggregateCompileError(
                    f"active quest owner={quest.character_uid} revision={quest.quest_revision} "
                    f"has an incomplete chapter at number={number}"
                )
            previous_owner = release.chapter_owners.get(binding.chapter_uid)
            if previous_owner is not None and previous_owner != quest.character_uid:
                raise AggregateCompileError(
                    f"chapter owner changed: chapter={binding.chapter_uid} "
                    f"owner={quest.character_uid} previous_owner={previous_owner}"
                )
            release.chapter_owners[binding.chapter_uid] = quest.character_uid
            content = resolve_quest_chapter(source, quest, binding.chapter_uid)
            if content.prompt_frame.revision != first_content.prompt_frame.revision:
                raise AggregateCompileError(
                    f"active quest owner={quest.character_uid} revision={quest.quest_revision} "
                    f"uses multiple prompt frames at chapter={binding.chapter_uid}"
                )
            generation = _generation_profile(
                definitions=definitions,
                frame_revision=content.prompt_frame.revision,
                bundle_revision=content.prompt_bundle.revision,
                selected_payloads=selected_payloads,
                model_configs=model_configs,
            )
            release.generation_profiles.setdefault(generation.revision, generation)
            chapter = _chapter_candidate(
                definitions=definitions,
                quest_revision=quest.quest_revision,
                character_uid=quest.character_uid,
                chapter_uid=binding.chapter_uid,
                chapter_slug=binding.chapter_slug,
                number=number,
                required_predecessors=quest.predecessors(binding.chapter_uid),
                content=content,
            )
            for identity in (*chapter.sources, *generation.sources):
                _validate_declared_locale(definitions[identity], locale, identity)
            # 두 locale이 같은 revision을 가리키면 버전은 하나다 — 버전 행은
            # (chapterUid, revision)이 정체성이고 locale은 membership 축이다.
            release.chapters.setdefault((chapter.chapter_uid, chapter.revision), chapter)
            release.chapter_memberships.append(
                CompiledReleaseChapter(
                    character_uid=quest.character_uid,
                    chapter_uid=binding.chapter_uid,
                    chapter_revision=chapter.revision,
                    generation_profile_revision=generation.revision,
                    number=number,
                    locale=locale,
                )
            )


def _generation_profile(
    *,
    definitions: dict[tuple[str, str], dict[str, Any]],
    frame_revision: str,
    bundle_revision: str,
    selected_payloads: dict[str, dict[str, Any]],
    model_configs: GenerationModelConfigSelection,
) -> CompiledGenerationProfileVersion:
    bundle = definitions["split_prompt_bundle", bundle_revision]
    frame = definitions["prompt_frame", frame_revision]
    selected_payloads = {
        role: payload for role, payload in selected_payloads.items() if role != "reply_suggester"
    }
    recommendation = bundle.get("replySuggestions")
    if recommendation is not None:
        if not frame.get("replySuggestions"):
            raise AggregateCompileError("replySuggestions role requires a frame block")
        revision = recommendation["modelConfigRevision"]
        if model_configs.reply_suggester_revision not in (None, revision):
            raise AggregateCompileError("replySuggestions selection differs from bundle pin")
        selected_payloads["reply_suggester"] = definitions["model_config", revision]
    sources = _sources(
        ("prompt_frame", frame_revision),
        ("split_prompt_bundle", bundle_revision),
        *(("model_config", config["configVersion"]) for config in selected_payloads.values()),
    )
    payload = {
        "promptFrame": definitions["prompt_frame", frame_revision],
        "promptRoles": {
            "dialogue": bundle["dialogue"],
            "assessment": bundle["assessment"],
            "finalDialogue": bundle["finalDialogue"],
            "compilerOptions": bundle["compilerOptions"],
        },
        "modelConfigs": selected_payloads,
    }
    if recommendation is not None:
        payload["promptRoles"]["replySuggestions"] = recommendation
    return CompiledGenerationProfileVersion(
        revision=aggregate_revision(sources),
        payload=payload,
        sources=sources,
        payload_hash=canonical_hash(payload),
    )


def _chapter_candidate(
    *,
    definitions: dict[tuple[str, str], dict[str, Any]],
    quest_revision: str,
    character_uid: UUID,
    chapter_uid: UUID,
    chapter_slug: str | None,
    number: int,
    required_predecessors: tuple[UUID, ...],
    content,
) -> CompiledChapterVersion:
    definition = content.definition
    profile_revision = content.binding.profile_revision
    terminal = definition.terminal
    gate = definition.gate
    activity_revisions = tuple(
        sorted(
            {
                revision
                for revision in (
                    definition.scene.activity_revision,
                    terminal.activity_revision if terminal is not None else None,
                    gate.prerequisite_activity_revision if gate is not None else None,
                )
                if revision is not None
            }
        )
    )
    for revision in activity_revisions:
        # Resolve through the parser even when the primary chapter resolver materialized
        # another activity slot.
        resolve_activity_from = definitions["activity", revision]
        if resolve_activity_from.get("activityRevision") != revision:
            raise AggregateCompileError(
                f"activity revision differs: chapter={chapter_uid} revision={revision}"
            )
    sources = _sources(
        ("quest", quest_revision),
        ("relationship_profile", profile_revision),
        ("chapter_definition", definition.chapter_revision),
        ("chapter_asset", definition.scene.chapter_asset_revision),
        ("split_prompt_bundle", content.prompt_bundle.revision),
        *(("activity", revision) for revision in activity_revisions),
        *(("chapter_asset", revision) for _key, revision in definition.scene.backgrounds),
    )
    payload = {
        "relationshipProfile": definitions["relationship_profile", profile_revision],
        "chapterDefinition": definitions["chapter_definition", definition.chapter_revision],
        "chapterAsset": definitions["chapter_asset", definition.scene.chapter_asset_revision],
        "activities": {
            revision: definitions["activity", revision] for revision in activity_revisions
        },
        "splitPromptBundle": definitions["split_prompt_bundle", content.prompt_bundle.revision],
        "requiredPredecessorUids": [str(value) for value in required_predecessors],
        # run은 release 뒤 파일을 읽지 않으므로 배경 자산 본문도 챕터 payload가 나른다.
        "backgroundAssets": {
            key: definitions["chapter_asset", revision]
            for key, revision in definition.scene.backgrounds
        },
    }
    projection = {
        "chapterUid": str(chapter_uid),
        "characterUid": str(character_uid),
        "sourceChapterRevision": definition.chapter_revision,
        "chapterSlug": chapter_slug,
        "number": number,
        "title": definition.display.title,
        "goal": definition.display.goal_summary,
        "turnLimit": definition.turn_limit,
        "entryStage": definition.entry_stage.value,
        "kernelReady": definition.display.kernel_ready,
        "payload": payload,
    }
    return CompiledChapterVersion(
        chapter_uid=chapter_uid,
        character_uid=character_uid,
        revision=aggregate_revision(sources),
        source_chapter_revision=definition.chapter_revision,
        chapter_slug=chapter_slug,
        number=number,
        title=definition.display.title,
        goal=definition.display.goal_summary,
        turn_limit=definition.turn_limit,
        entry_stage=definition.entry_stage.value,
        kernel_ready=definition.display.kernel_ready,
        required_predecessors=required_predecessors,
        payload=payload,
        sources=sources,
        payload_hash=canonical_hash(projection),
    )


def _validate_declared_locale(
    payload: dict[str, Any], locale: str, identity: tuple[str, str]
) -> None:
    # 과거 자산에는 메타데이터가 없다. 명시된 저작 언어는 membership과 반드시 일치한다.
    if "locale" in payload and payload["locale"] != locale:
        raise AggregateCompileError(f"asset locale mismatch: {identity} expected {locale}")


def _sources(*items: tuple[str, str]) -> tuple[tuple[str, str], ...]:
    # 같은 (kind, revision)을 두 자리가 가리킬 수 있다 — FREE_CHAT 챕터의 기본 배경은
    # `scene.chapterAssetRevision`이자 `scene.backgrounds`의 값이다. aggregate revision은
    # 참조 집합이지 목록이 아니므로 중복을 제거한다.
    return tuple(sorted(set(items)))


def _validate_all_chapter_owners(tree: LoadedTree) -> None:
    owners: dict[UUID, tuple[UUID, str, Path]] = {}
    for definition in tree.definitions:
        if definition.kind != "quest":
            continue
        quest = parse_quest(
            definition.revision,
            definition.payload,
            definition.content_hash,
        )
        if quest.character_uid is None:
            continue
        for binding in quest.chapters:
            if binding.chapter_uid is None:
                continue
            previous = owners.get(binding.chapter_uid)
            if previous is not None and previous[0] != quest.character_uid:
                previous_owner, previous_revision, previous_path = previous
                raise AggregateCompileError(
                    f"chapter owner changed: chapter={binding.chapter_uid} "
                    f"owner={quest.character_uid} revision={quest.quest_revision} "
                    f"source={definition.path}; previous_owner={previous_owner} "
                    f"previous_revision={previous_revision} source={previous_path}"
                )
            owners[binding.chapter_uid] = (
                quest.character_uid,
                quest.quest_revision,
                definition.path,
            )


__all__ = ["AggregateCompileError", "AggregateCompiler"]
