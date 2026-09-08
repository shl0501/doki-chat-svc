"""Explicit operator recovery. No provider access and no edits to pinned inputs."""

from __future__ import annotations

from relationship_quest_chat.application.assessment_fingerprint import assessment_input_fingerprint
from relationship_quest_chat.application.assessment_input import (
    build_assessment_prompt_input,
    lineage_archives_for,
)
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.ports.chapter_run_repository import (
    AssessmentRecoveryOutcome,
    AssessmentRecoveryRejected,
    AssessmentRecoveryRequest,
    ChapterRunRepository,
    PersistedRun,
    validate_run_content_bundle,
)


def recovery_input_fingerprint(
    repository: ChapterRunRepository,
    persisted: PersistedRun,
    turn_no: int,
) -> str:
    validate_run_content_bundle(
        character_uid=persisted.character_uid,
        chapter_uid=persisted.chapter_uid,
        content=persisted.content,
    )
    if (
        persisted.assessor_version is None
        or persisted.content.chapter.prompt_bundle.assessment is None
    ):
        raise AssessmentRecoveryRejected("run has no assessment contract")
    if persisted.snapshot.contract.chapter_key != persisted.content.chapter.contract.chapter_key:
        raise AssessmentRecoveryRejected("pinned content differs from run contract")
    prompt = build_assessment_prompt_input(
        persisted.snapshot,
        turn_no=turn_no,
        meeting_context=MeetingContext(persisted.meeting_context)
        if persisted.meeting_context
        else None,
        prior_archives=lineage_archives_for(repository, persisted),
    )
    return assessment_input_fingerprint(persisted, turn_no, prompt)


def recover_assessment(
    repository: ChapterRunRepository,
    request: AssessmentRecoveryRequest,
) -> AssessmentRecoveryOutcome:
    # The adapter repeats ownership/state/attempt checks under its serialization lock.
    # Exact idempotent receipts remain readable even if the run has since completed.
    persisted = repository.load_run(request.run_id)
    if persisted.user_id != request.user_id:
        raise AssessmentRecoveryRejected("run owner does not match recovery request")
    fingerprint = recovery_input_fingerprint(repository, persisted, request.turn_no)
    return repository.recover_assessment(request, input_fingerprint=fingerprint)
