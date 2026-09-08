from __future__ import annotations

from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.ports.chapter_run_repository import (
    AssessmentJob,
    StoredAssessmentResult,
)


def stored_assessment_result(
    repository,
    job: AssessmentJob,
    assessment: TurnAssessment,
    *,
    input_fingerprint: str = "a" * 64,
) -> StoredAssessmentResult:
    """Build a raw result with the immutable pins of the claimed run."""

    persisted = repository.load_run(job.run_id)
    contract = persisted.content.chapter.prompt_bundle.assessment
    assert contract is not None
    assert persisted.assessor_version is not None
    return StoredAssessmentResult(
        turn_no=job.turn_no,
        assessment=assessment,
        assessor_version=persisted.assessor_version,
        relationship_rule_set_version=contract.relationship_rule_set_version,
        input_fingerprint=input_fingerprint,
        content_ref=persisted.content.ref,
    )
