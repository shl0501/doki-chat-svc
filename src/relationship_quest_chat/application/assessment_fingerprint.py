"""Immutable fingerprint for one assessment provider input."""

from __future__ import annotations

from relationship_quest_chat.domain.content.aggregates import canonical_hash
from relationship_quest_chat.domain.prompting.split import AssessmentPromptInput
from relationship_quest_chat.ports.chapter_run_repository import (
    ChapterRepositoryError,
    PersistedRun,
)


def assessment_input_fingerprint(
    persisted: PersistedRun,
    turn_no: int,
    prompt_input: AssessmentPromptInput,
) -> str:
    """Hash the exact prompt input and every immutable assessment execution pin."""

    assessment_pin = persisted.content.chapter.prompt_bundle.assessment
    if assessment_pin is None or persisted.assessor_version is None:
        raise ChapterRepositoryError("run has no assessment contract")
    ref = persisted.content.ref
    return canonical_hash(
        {
            "fingerprintVersion": "assessment-input-v1",
            "run": {
                "runId": persisted.run_id,
                "background": persisted.background,
                "carryoverFromRunId": persisted.carryover_from_run_id,
            },
            "turnNo": turn_no,
            "promptInput": {
                "chapterKey": prompt_input.chapter_key,
                "sceneKey": prompt_input.scene_key,
                "meetingContext": (
                    None
                    if prompt_input.meeting_context is None
                    else prompt_input.meeting_context.value
                ),
                "history": [message.as_dict() for message in prompt_input.history],
                "currentUserMessage": prompt_input.current_user_message,
                # 커밋 전 입력(SDD 09 §8.2)에서는 None이다. 해시 재료의 자리는 그대로
                # 두므로 대사가 있는 커밋 입력의 fingerprint는 바이트 불변이다.
                "characterDialogue": prompt_input.character_dialogue,
                "priorChapterTranscripts": [
                    {
                        "digest": archive.digest,
                        "transcript": archive.as_dict(),
                    }
                    for archive in prompt_input.prior_chapter_transcripts
                ],
            },
            "pins": {
                "contentRef": {
                    "releaseId": ref.release_id,
                    "characterVersionId": ref.character_version_id,
                    "chapterVersionId": ref.chapter_version_id,
                    "generationProfileVersionId": ref.generation_profile_version_id,
                },
                "assessorVersion": persisted.assessor_version,
                "responseSchemaVersion": assessment_pin.response_schema_version,
                "modelConfigRevision": assessment_pin.model_config_revision,
                "relationshipRuleSetVersion": (
                    assessment_pin.relationship_rule_set_version
                ),
            },
        }
    )


__all__ = ["assessment_input_fingerprint"]
