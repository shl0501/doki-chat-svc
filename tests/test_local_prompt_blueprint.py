from __future__ import annotations

import json
from pathlib import Path

from relationship_quest_chat.adapters.observability.langfuse_split_prompt import (
    SplitPromptKind,
)
from relationship_quest_chat.evaluation.local_prompt_blueprint import (
    ArmPromptKey,
    MessageListPlaceholder,
    build_missing_local_prompt_blueprints,
)

PROJECT_ROOT = Path(__file__).parents[1]
ARM_MANIFEST = (
    PROJECT_ROOT
    / "data"
    / "evaluation"
    / "persona-r5-cross-chapter-candidate-v1"
    / "manifest.json"
)


def test_missing_local_prompt_blueprints_pin_exact_manifest_preimages() -> None:
    blueprints = build_missing_local_prompt_blueprints(PROJECT_ROOT)
    payload = json.loads(ARM_MANIFEST.read_text(encoding="utf-8"))
    pinned = {
        ArmPromptKey(arm["arm"], prompt["chapterId"], SplitPromptKind(prompt["promptKind"])): (
            prompt["name"],
            prompt["promptVersion"],
            prompt["modelConfigVersion"],
            prompt["templateDigest"],
        )
        for arm in (payload["baseline"], payload["candidate"])
        for prompt in arm["promptDefinitions"]
        if arm["arm"] == "candidate" or prompt["chapterId"] == "SOME_DATE_YAJANG"
    }

    assert len(blueprints) == len(pinned) == 12
    assert {
        blueprint.key: (
            blueprint.name,
            blueprint.prompt_version,
            blueprint.model_config_version,
            blueprint.template_digest,
        )
        for blueprint in blueprints
    } == pinned


def test_candidate_blueprints_separate_prior_and_current_history_placeholders() -> None:
    blueprints = build_missing_local_prompt_blueprints(PROJECT_ROOT)
    candidate = tuple(blueprint for blueprint in blueprints if blueprint.key.arm == "candidate")

    assert len(candidate) == 9
    for blueprint in candidate:
        placeholders = tuple(
            part.name for part in blueprint.parts if isinstance(part, MessageListPlaceholder)
        )
        assert placeholders.count("prior_chapter_transcripts") == 1
        assert placeholders.count("current_history") == 1


def test_blueprint_keys_cover_r4_ch3_and_all_r5_roles_exactly() -> None:
    blueprints = build_missing_local_prompt_blueprints(PROJECT_ROOT)

    assert tuple(blueprint.key for blueprint in blueprints) == tuple(
        ArmPromptKey(arm, chapter_id, kind)
        for arm, chapter_ids in (
            ("baseline", ("SOME_DATE_YAJANG",)),
            (
                "candidate",
                ("FIRST_MEETING_CAFE", "FIRST_DATE_MUSICAL", "SOME_DATE_YAJANG"),
            ),
        )
        for chapter_id in chapter_ids
        for kind in (
            SplitPromptKind.DIALOGUE,
            SplitPromptKind.ASSESSOR,
            SplitPromptKind.FINAL_DIALOGUE,
        )
    )
