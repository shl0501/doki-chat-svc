from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Any

from relationship_quest_chat.domain.chapter.contract import (
    ChapterContract,
    TerminalActionType,
)
from relationship_quest_chat.domain.content.resolvers import (
    ContentDefinitionSource,
    ContentSourceError,
    resolve_persona_v5,
    resolve_quest,
    resolve_quest_chapter,
    resolve_relationship_profile,
)
from relationship_quest_chat.domain.quest.models import (
    QUEST_SCHEMA_VERSION_V2,
    QUEST_SCHEMA_VERSION_V3,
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
    character_id: str
    quest_revision: str
    persona_revision: str
    chapter_ids: tuple[str, ...]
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
                "characterId": values.pop("character_id"),
                "questRevision": values.pop("quest_revision"),
                "personaRevision": values.pop("persona_revision"),
                "chapterIds": values.pop("chapter_ids"),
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
        if quest.schema_version not in {QUEST_SCHEMA_VERSION_V2, QUEST_SCHEMA_VERSION_V3}:
            _invalid(quest_revision, "schemaVersion")
        if len(quest.chapters) != 3:
            _invalid(quest_revision, "three chapters")
        _validate_active_chapter_ids(source, quest)

        try:
            persona = resolve_persona_v5(source, quest.persona_revision)
        except (ContentSourceError, ValueError) as exc:
            raise CharacterPackValidationError(
                f"{quest.persona_revision}: persona"
            ) from exc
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
                content = resolve_quest_chapter(source, quest, binding.chapter_id)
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
            expected_stage, expected_action = _FIXED_SLOTS[index]
            if (
                content.contract.entry_stage,
                content.contract.terminal_action,
            ) != (expected_stage, expected_action):
                _invalid(
                    binding.chapter_id,
                    f"fixed slot stage/terminal action "
                    f"{expected_stage.value}/{expected_action.value}",
                )
            if content.prompt_frame.revision != approved_prompt_frame_revision:
                _invalid(binding.chapter_id, "prompt frame")

            profiles.append(profile.revision)
            chapter_definitions.append(content.definition.chapter_revision)
            chapter_assets.append(content.definition.scene.chapter_asset_revision)
            bundles.append(content.prompt_bundle.revision)
            model_configs.extend(
                (
                    content.prompt_bundle.dialogue.model_config_revision,
                    content.prompt_bundle.assessment.model_config_revision,
                    content.prompt_bundle.final_dialogue.model_config_revision,
                )
            )
            activities.extend(
                revision
                for revision in (
                    content.definition.scene.activity_revision,
                    content.definition.terminal.activity_revision,
                    content.definition.gate.prerequisite_activity_revision,
                )
                if revision is not None
            )
        revisions: list[tuple[str, str]] = [
            ("quest", quest.quest_revision),
            ("persona", persona.revision),
            *(('relationship_profile', revision) for revision in profiles),
            *(('chapter_definition', revision) for revision in chapter_definitions),
            *(('chapter_asset', revision) for revision in chapter_assets),
            *(('split_prompt_bundle', revision) for revision in bundles),
            *(('prompt_frame', approved_prompt_frame_revision),),
            *(('model_config', revision) for revision in model_configs),
            *(('activity', revision) for revision in activities),
        ]
        pins = _definition_pins(source, revisions)
        digest = _closure_digest(pins)
        return CharacterPackClosure(
            schema_version="character-pack-closure-v1",
            character_id=quest.character_id,
            quest_revision=quest.quest_revision,
            persona_revision=persona.revision,
            chapter_ids=tuple(binding.chapter_id for binding in quest.chapters),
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
        for _, quest_revision in source.list_pointers("quest"):
            quest = resolve_quest(source, quest_revision)
            for binding in quest.chapters:
                content = resolve_quest_chapter(source, quest, binding.chapter_id)
                revisions.add(content.prompt_frame.revision)
    except (ContentSourceError, ValueError) as exc:
        raise CharacterPackValidationError("active quest: content definition") from exc
    if len(revisions) != 1:
        raise CharacterPackValidationError("active quests: prompt frame revisions")
    return next(iter(revisions))


def _validate_profile(profile: Any, persona: Any, contract: ChapterContract, revision: str) -> None:
    try:
        profile.validate_for(persona=persona, contract=contract)
    except ValueError as exc:
        raise CharacterPackValidationError(f"{revision}: profile validation") from exc


def _validate_active_chapter_ids(
    source: ContentDefinitionSource, candidate: QuestSpec
) -> None:
    candidate_ids = {binding.chapter_id for binding in candidate.chapters}
    for active_character_id, active_revision in source.list_pointers("quest"):
        if (
            active_revision == candidate.quest_revision
            or active_character_id == candidate.character_id
        ):
            continue
        try:
            active = resolve_quest(source, active_revision)
        except (ContentSourceError, ValueError) as exc:
            raise CharacterPackValidationError(f"{active_revision}: active quest") from exc
        duplicates = sorted(
            candidate_ids.intersection(binding.chapter_id for binding in active.chapters)
        )
        if duplicates:
            _invalid(
                duplicates[0],
                f"active quest chapterId in {active.quest_revision}",
            )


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
