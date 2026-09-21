from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Any
from uuid import UUID

from relationship_quest_chat.domain.chapter.contract import (
    ChapterContract,
    TerminalActionType,
)
from relationship_quest_chat.domain.content.aggregates import DEFAULT_CONTENT_LOCALE
from relationship_quest_chat.domain.content.resolvers import (
    ContentDefinitionSource,
    ContentSourceError,
    resolve_persona_v5,
    resolve_quest,
    resolve_quest_chapter,
    resolve_relationship_profile,
)
from relationship_quest_chat.domain.quest.models import (
    QUEST_SCHEMA_VERSION_V4,
    QuestSpec,
)
from relationship_quest_chat.domain.relationship.models import Stage

_FIXED_SLOTS = (
    (Stage.STRANGER, TerminalActionType.USER_PROPOSE_ACTIVITY),
    (Stage.ACQUAINTANCE, TerminalActionType.USER_CONFIRM_MUTUAL_INTEREST),
    (Stage.FLIRTING, TerminalActionType.USER_CONFESS),
)


@dataclass(frozen=True, slots=True, order=True)
class DefinitionPin:
    kind: str
    revision: str
    digest: str


@dataclass(frozen=True, slots=True)
class CharacterPackClosure:
    schema_version: str
    character_uid: UUID
    quest_revision: str
    persona_revision: str
    chapter_uids: tuple[UUID, ...]
    relationship_profile_revisions: tuple[str, ...]
    chapter_definition_revisions: tuple[str, ...]
    chapter_asset_revisions: tuple[str, ...]
    split_prompt_bundle_revisions: tuple[str, ...]
    prompt_frame_revision: str
    model_config_revisions: tuple[str, ...]
    activity_revisions: tuple[str, ...]
    definition_pins: tuple[DefinitionPin, ...]
    closure_digest: str

    def as_dict(self) -> dict[str, object]:
        values = asdict(self)
        values.update(
            {
                "schemaVersion": values.pop("schema_version"),
                "characterUid": str(values.pop("character_uid")),
                "questRevision": values.pop("quest_revision"),
                "personaRevision": values.pop("persona_revision"),
                "chapterUids": [str(value) for value in values.pop("chapter_uids")],
                "relationshipProfileRevisions": values.pop("relationship_profile_revisions"),
                "chapterDefinitionRevisions": values.pop("chapter_definition_revisions"),
                "chapterAssetRevisions": values.pop("chapter_asset_revisions"),
                "splitPromptBundleRevisions": values.pop("split_prompt_bundle_revisions"),
                "promptFrameRevision": values.pop("prompt_frame_revision"),
                "modelConfigRevisions": values.pop("model_config_revisions"),
                "activityRevisions": values.pop("activity_revisions"),
                "definitionDigests": [
                    {"kind": pin.kind, "revision": pin.revision, "digest": pin.digest}
                    for pin in self.definition_pins
                ],
                "closureDigest": values.pop("closure_digest"),
            }
        )
        values.pop("definition_pins", None)
        return values


class CharacterPackValidationError(ValueError):
    pass


def resolve_character_pack(
    source: ContentDefinitionSource,
    quest_revision: str,
    approved_prompt_frame_revision: str,
) -> CharacterPackClosure:
    try:
        quest = resolve_quest(source, quest_revision)
        if quest.schema_version != QUEST_SCHEMA_VERSION_V4:
            _invalid(quest_revision, "schemaVersion")
        gated_count = sum(1 for binding in quest.chapters if _is_gated(source, quest, binding))
        if gated_count != 3 or any(
            _is_gated(source, quest, binding) for binding in quest.chapters[gated_count:]
        ):
            _invalid(quest_revision, "three gated chapters")
        _validate_active_uids(source, quest)

        try:
            persona = resolve_persona_v5(source, quest.persona_revision)
        except (ContentSourceError, ValueError) as exc:
            raise CharacterPackValidationError(f"{quest.persona_revision}: persona") from exc
        profiles: list[str] = []
        chapter_definitions: list[str] = []
        chapter_assets: list[str] = []
        bundles: list[str] = []
        activities: list[str] = []
        model_configs: list[str] = []
        for index, binding in enumerate(quest.chapters):
            if binding.chapter_revision is None:
                _invalid(quest_revision, f"chapters[{index}].chapterRevision")
            try:
                if binding.chapter_uid is None:
                    _invalid(quest_revision, f"chapters[{index}].chapterUid")
                content = resolve_quest_chapter(source, quest, binding.chapter_uid)
            except (ContentSourceError, ValueError) as exc:
                raise CharacterPackValidationError(
                    f"{binding.chapter_revision}: chapter definition"
                ) from exc
            try:
                profile = resolve_relationship_profile(source, binding.profile_revision)
            except (ContentSourceError, ValueError) as exc:
                raise CharacterPackValidationError(
                    f"{binding.profile_revision}: relationship profile"
                ) from exc
            _validate_profile(profile, persona, content.contract, binding.profile_revision)
            # 고정 슬롯은 gate를 가진 메인 챕터 3개에만 적용된다. 뒤따르는 FREE_CHAT
            # 챕터는 terminal action이 없어 슬롯 표에 자리가 없다(설계 §2.10-8).
            if index < len(_FIXED_SLOTS):
                expected_stage, expected_action = _FIXED_SLOTS[index]
                if (
                    content.contract.entry_stage,
                    content.contract.terminal_action,
                ) != (expected_stage, expected_action):
                    _invalid(
                        str(binding.chapter_uid),
                        f"fixed slot stage/terminal action "
                        f"{expected_stage.value}/{expected_action.value}",
                    )
            if content.prompt_frame.revision != approved_prompt_frame_revision:
                _invalid(str(binding.chapter_uid), "prompt frame")

            profiles.append(profile.revision)
            chapter_definitions.append(content.definition.chapter_revision)
            chapter_assets.append(content.definition.scene.chapter_asset_revision)
            bundles.append(content.prompt_bundle.revision)
            model_configs.extend(
                role.model_config_revision
                for role in (
                    content.prompt_bundle.dialogue,
                    content.prompt_bundle.assessment,
                    content.prompt_bundle.final_dialogue,
                )
                if role is not None
            )
            chapter_terminal = content.definition.terminal
            chapter_gate = content.definition.gate
            activities.extend(
                revision
                for revision in (
                    content.definition.scene.activity_revision,
                    chapter_terminal.activity_revision if chapter_terminal is not None else None,
                    chapter_gate.prerequisite_activity_revision
                    if chapter_gate is not None
                    else None,
                )
                if revision is not None
            )
            # 기본 배경은 `chapterAssetRevision`으로 이미 들어갔다 — closure는 참조 집합이라
            # 같은 revision을 두 번 싣지 않는다.
            chapter_assets.extend(
                revision
                for _key, revision in content.definition.scene.backgrounds
                if revision not in chapter_assets
            )
        revisions: list[tuple[str, str]] = [
            ("quest", quest.quest_revision),
            ("persona", persona.revision),
            *(("relationship_profile", revision) for revision in profiles),
            *(("chapter_definition", revision) for revision in chapter_definitions),
            *(("chapter_asset", revision) for revision in chapter_assets),
            *(("split_prompt_bundle", revision) for revision in bundles),
            *(("prompt_frame", approved_prompt_frame_revision),),
            *(("model_config", revision) for revision in model_configs),
            *(("activity", revision) for revision in activities),
        ]
        pins = _definition_pins(source, revisions)
        digest = _closure_digest(pins)
        return CharacterPackClosure(
            schema_version="character-pack-closure-v1",
            character_uid=_required_uid(quest.character_uid, quest.quest_revision),
            quest_revision=quest.quest_revision,
            persona_revision=persona.revision,
            chapter_uids=tuple(
                _required_uid(binding.chapter_uid, quest.quest_revision)
                for binding in quest.chapters
            ),
            relationship_profile_revisions=tuple(profiles),
            chapter_definition_revisions=tuple(chapter_definitions),
            chapter_asset_revisions=tuple(chapter_assets),
            split_prompt_bundle_revisions=tuple(bundles),
            prompt_frame_revision=approved_prompt_frame_revision,
            model_config_revisions=tuple(model_configs),
            activity_revisions=tuple(activities),
            definition_pins=pins,
            closure_digest=digest,
        )
    except CharacterPackValidationError:
        raise
    except (ContentSourceError, ValueError) as exc:
        raise CharacterPackValidationError(f"{quest_revision}: content definition") from exc


def active_shared_prompt_frame_revision(source: ContentDefinitionSource) -> str:
    revisions: set[str] = set()
    try:
        for _, quest_revision in source.list_pointers("quest", locale=DEFAULT_CONTENT_LOCALE):
            quest = resolve_quest(source, quest_revision)
            for binding in quest.chapters:
                if binding.chapter_uid is None:
                    _invalid(quest.quest_revision, "chapterUid")
                content = resolve_quest_chapter(source, quest, binding.chapter_uid)
                revisions.add(content.prompt_frame.revision)
    except (ContentSourceError, ValueError) as exc:
        raise CharacterPackValidationError("active quest: content definition") from exc
    if len(revisions) != 1:
        raise CharacterPackValidationError("active quests: prompt frame revisions")
    return next(iter(revisions))


def _is_gated(source: ContentDefinitionSource, quest: QuestSpec, binding: Any) -> bool:
    """gate를 가진 메인 챕터인가 — FREE_CHAT 통화 챕터는 gate가 없다."""

    if binding.chapter_uid is None or binding.chapter_revision is None:
        return False
    return resolve_quest_chapter(source, quest, binding.chapter_uid).definition.gate is not None


def _validate_profile(profile: Any, persona: Any, contract: ChapterContract, revision: str) -> None:
    try:
        profile.validate_for(persona=persona, contract=contract)
    except ValueError as exc:
        raise CharacterPackValidationError(f"{revision}: profile validation") from exc


def _validate_active_uids(source: ContentDefinitionSource, candidate: QuestSpec) -> None:
    candidate_character_uid = _required_uid(candidate.character_uid, candidate.quest_revision)
    candidate_uids = {
        _required_uid(binding.chapter_uid, candidate.quest_revision)
        for binding in candidate.chapters
    }
    for active_character_uid, active_revision in source.list_pointers(
        "quest", locale=DEFAULT_CONTENT_LOCALE
    ):
        if active_revision == candidate.quest_revision or active_character_uid == str(
            candidate_character_uid
        ):
            continue
        try:
            active = resolve_quest(source, active_revision)
        except (ContentSourceError, ValueError) as exc:
            raise CharacterPackValidationError(f"{active_revision}: active quest") from exc
        if active.schema_version != QUEST_SCHEMA_VERSION_V4:
            _invalid(active_revision, "active quest schemaVersion")
        if active.character_uid == candidate_character_uid:
            _invalid(
                str(candidate_character_uid), f"active quest characterUid in {active_revision}"
            )
        duplicates = sorted(
            candidate_uids.intersection(
                binding.chapter_uid
                for binding in active.chapters
                if binding.chapter_uid is not None
            ),
            key=str,
        )
        if duplicates:
            _invalid(
                str(duplicates[0]),
                f"active quest chapterUid in {active.quest_revision}",
            )


def _required_uid(value: UUID | None, revision: str) -> UUID:
    if value is None:
        _invalid(revision, "UID")
    return value


def _definition_pins(
    source: ContentDefinitionSource, revisions: list[tuple[str, str]]
) -> tuple[DefinitionPin, ...]:
    pins: set[DefinitionPin] = set()
    for kind, revision in revisions:
        try:
            payload, digest = source.raw(kind, revision)
        except (ContentSourceError, ValueError) as exc:
            raise CharacterPackValidationError(f"{revision}: {kind}") from exc
        _reject_placeholders(payload, revision, kind)
        pins.add(DefinitionPin(kind, revision, digest))
    return tuple(sorted(pins))


def _reject_placeholders(value: object, revision: str, kind: str) -> None:
    if isinstance(value, str):
        if any(marker in value for marker in ("[교체 필수]", "replace_", "authoring-template")):
            raise CharacterPackValidationError(f"{revision}: {kind} placeholder")
    elif isinstance(value, dict):
        for key, child in value.items():
            if isinstance(key, str):
                _reject_placeholders(key, revision, kind)
            _reject_placeholders(child, revision, kind)
    elif isinstance(value, list):
        for child in value:
            _reject_placeholders(child, revision, kind)


def _closure_digest(pins: tuple[DefinitionPin, ...]) -> str:
    encoded = json.dumps(
        [(pin.kind, pin.revision, pin.digest) for pin in sorted(pins)],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _invalid(revision: str, field: str) -> None:
    raise CharacterPackValidationError(f"{revision}: {field}")


__all__ = [
    "CharacterPackClosure",
    "CharacterPackValidationError",
    "DefinitionPin",
    "active_shared_prompt_frame_revision",
    "resolve_character_pack",
]
