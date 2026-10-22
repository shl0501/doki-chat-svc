from __future__ import annotations

from dataclasses import replace
from typing import cast

import pytest

from relationship_quest_chat.adapters.http.service import default_content_repository
from relationship_quest_chat.application.assessment_fingerprint import (
    assessment_input_fingerprint,
)
from relationship_quest_chat.application.assessment_input import (
    build_assessment_prompt_input,
)
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.assessment_worker.projector import project_assessment_results
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.chapter.transcript import (
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
)
from relationship_quest_chat.domain.content.aggregates import AggregateVersionRef
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.relationship.models import (
    Direction,
    ImpactProposal,
    Magnitude,
    RelationshipAxis,
    Stage,
)
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.ports.chapter_run_repository import (
    ChapterRepositoryError,
    ConflictingAssessment,
    PersistedRun,
    StoredAssessmentResult,
    validate_stored_assessment_result,
)
from tests.support.content import ACTIVE_CH1_UID, ACTIVE_CHARACTER_UID

_DIALOGUE = (
    ("저도 공연을 좋아해요.", "같은 취향이라니 반갑네요."),
    ("천천히 더 알아가고 싶어요.", "저도 편하게 이야기하고 싶어요."),
    ("오늘 대화가 즐거웠어요.", "저도 즐거웠어요."),
)


def _persisted(*, turns: int = 3) -> PersistedRun:
    content = default_content_repository().run_content(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        locale="ko",
    )
    snapshot = ChapterRuntime().start(
        "projection-pure-run",
        contract=content.chapter.contract,
        initial_state=content.chapter.definition.initial_state,
        assets=content.chapter.assets,
    )
    runtime = ChapterRuntime()
    for user_message, character_dialogue in _DIALOGUE[:turns]:
        snapshot = runtime.commit_dialogue(
            snapshot,
            user_message=user_message,
            character_dialogue=character_dialogue,
        )
    assessment_pin = content.chapter.prompt_bundle.assessment
    assert assessment_pin is not None
    return PersistedRun(
        run_id=snapshot.run_id,
        user_id="projection-pure-user",
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        meeting_context=None,
        carryover_from_run_id=None,
        state_version=turns,
        assessor_version=assessment_pin.prompt_version,
        snapshot=snapshot,
        content=content,
    )


def _assessment(turn_no: int) -> TurnAssessment:
    axes = (
        RelationshipAxis.FAMILIARITY,
        RelationshipAxis.TRUST,
        RelationshipAxis.COMFORT,
    )
    reasons = (
        "SHARED_INTEREST",
        "RESPECTFUL_CURIOSITY",
        "EMPATHETIC_RESPONSE",
    )
    return TurnAssessment(
        impacts=(
            ImpactProposal(
                axis=axes[turn_no - 1],
                direction=Direction.UP,
                magnitude=Magnitude.SMALL,
                reason_code=reasons[turn_no - 1],
                evidence=_DIALOGUE[turn_no - 1][0],
            ),
        ),
        meaningful=True,
    )


def _result(
    persisted: PersistedRun,
    turn_no: int,
    *,
    assessment: TurnAssessment | None = None,
) -> StoredAssessmentResult:
    assessment_pin = persisted.content.chapter.prompt_bundle.assessment
    assert assessment_pin is not None
    return StoredAssessmentResult(
        turn_no=turn_no,
        assessment=assessment or _assessment(turn_no),
        assessor_version=assessment_pin.prompt_version,
        relationship_rule_set_version=assessment_pin.relationship_rule_set_version,
        input_fingerprint=(f"{turn_no:x}" * 64)[:64],
        content_ref=persisted.content.ref,
    )


def test_reverse_arrival_projects_the_same_complete_snapshot_and_ledgers_as_sequential() -> None:
    persisted = _persisted()
    results = tuple(_result(persisted, turn_no) for turn_no in (1, 2, 3))
    projected = project_assessment_results(persisted, tuple(reversed(results)))

    rules_pin = persisted.content.chapter.prompt_bundle.assessment
    assert rules_pin is not None
    rules = RelationshipRuleSet.for_version(rules_pin.relationship_rule_set_version)
    expected = persisted.snapshot
    runtime = ChapterRuntime()
    for result in results:
        expected = runtime.submit_assessment(
            expected,
            turn_no=result.turn_no,
            assessment=result.assessment,
            relationship_rules=rules,
        )

    assert projected == expected
    assert projected.assessed_through_turn == 3
    assert tuple(record.turn_no for record in projected.evidence_ledger.records) == (1, 2, 3)


def test_projection_stops_at_first_missing_raw_result() -> None:
    persisted = _persisted()

    projected = project_assessment_results(
        persisted,
        (_result(persisted, 3), _result(persisted, 1)),
    )

    assert projected.assessed_through_turn == 1
    assert tuple(item.turn_no for item in projected.assessment_submissions) == (1,)


def test_projection_advances_through_a_legacy_canonical_out_of_order_submission() -> None:
    persisted = _persisted()
    assessment_pin = persisted.content.chapter.prompt_bundle.assessment
    assert assessment_pin is not None
    rules = RelationshipRuleSet.for_version(assessment_pin.relationship_rule_set_version)
    legacy_snapshot = ChapterRuntime().submit_assessment(
        persisted.snapshot,
        turn_no=3,
        assessment=_assessment(3),
        relationship_rules=rules,
    )
    assert legacy_snapshot.assessed_through_turn == 0
    legacy = replace(persisted, snapshot=legacy_snapshot)

    projected = project_assessment_results(
        legacy,
        (_result(legacy, 2), _result(legacy, 1)),
    )

    assert projected.assessed_through_turn == 3
    assert tuple(item.turn_no for item in projected.assessment_submissions) == (1, 2, 3)
    assert tuple(record.turn_no for record in projected.evidence_ledger.records) == (1, 2, 3)


def test_projection_rejects_raw_payload_conflicting_with_an_already_projected_turn() -> None:
    persisted = _persisted(turns=1)
    assessment_pin = persisted.content.chapter.prompt_bundle.assessment
    assert assessment_pin is not None
    projected = ChapterRuntime().submit_assessment(
        persisted.snapshot,
        turn_no=1,
        assessment=_assessment(1),
        relationship_rules=RelationshipRuleSet.for_version(
            assessment_pin.relationship_rule_set_version
        ),
    )
    raw_conflict = _result(
        replace(persisted, snapshot=projected),
        1,
        assessment=TurnAssessment(),
    )

    with pytest.raises(ConflictingAssessment, match="canonical turn 1"):
        project_assessment_results(
            replace(persisted, snapshot=projected),
            (raw_conflict,),
        )


@pytest.mark.parametrize(
    "change",
    (
        {"assessor_version": "other-assessor"},
        {"relationship_rule_set_version": "relationship-rules-v1"},
        {
            "content_ref": AggregateVersionRef(
                release_id="other-release",
                character_version_id=1,
                chapter_version_id=2,
                generation_profile_version_id=3,
            )
        },
    ),
)
def test_stored_result_rejects_provenance_that_conflicts_with_run_pins(
    change: dict[str, object],
) -> None:
    persisted = _persisted()

    with pytest.raises(ConflictingAssessment):
        validate_stored_assessment_result(persisted, replace(_result(persisted, 1), **change))


@pytest.mark.parametrize("fingerprint", ("A" * 64, "a" * 63, "g" * 64))
def test_stored_result_rejects_a_noncanonical_fingerprint(fingerprint: str) -> None:
    persisted = _persisted()

    with pytest.raises(ChapterRepositoryError, match="fingerprint"):
        validate_stored_assessment_result(
            persisted,
            replace(_result(persisted, 1), input_fingerprint=fingerprint),
        )


def test_stored_result_rejects_a_non_string_fingerprint_as_repository_error() -> None:
    persisted = _persisted()

    with pytest.raises(ChapterRepositoryError, match="fingerprint"):
        validate_stored_assessment_result(
            persisted,
            replace(
                _result(persisted, 1),
                input_fingerprint=cast(str, None),
            ),
        )


def test_stored_result_requires_a_committed_turn_and_supported_assessment() -> None:
    persisted = _persisted(turns=1)
    with pytest.raises(ChapterRepositoryError, match="committed"):
        validate_stored_assessment_result(persisted, _result(persisted, 2))

    malformed = replace(
        _result(persisted, 1),
        assessment=cast(TurnAssessment, object()),
    )
    with pytest.raises(ChapterRepositoryError, match="assessment"):
        validate_stored_assessment_result(persisted, malformed)


def _with_assessment_schema_pin(persisted: PersistedRun, schema_version: str) -> PersistedRun:
    """같은 run을 assessment 응답 스키마 핀만 바꿔 복제한다(번들 저작 없이 저장 게이트를 본다)."""
    chapter = persisted.content.chapter
    bundle = chapter.prompt_bundle
    assert bundle.assessment is not None
    pinned = replace(
        bundle,
        assessment=replace(bundle.assessment, response_schema_version=schema_version),
    )
    return replace(
        persisted,
        content=replace(persisted.content, chapter=replace(chapter, prompt_bundle=pinned)),
    )


def test_stored_result_accepts_a_turn_assessment_v2_pin() -> None:
    """turn-assessment-v2를 핀한 run의 v2 결과는 저장 게이트를 통과한다(SDD 09 §4)."""
    persisted = _with_assessment_schema_pin(_persisted(turns=1), "turn-assessment-v2")
    result = _result(
        persisted,
        1,
        assessment=replace(_assessment(1), schema_version="turn-assessment-v2"),
    )

    validate_stored_assessment_result(persisted, result)


def test_stored_result_still_rejects_an_unknown_assessment_schema_pin() -> None:
    persisted = _with_assessment_schema_pin(_persisted(turns=1), "turn-assessment-v4")

    with pytest.raises(ChapterRepositoryError, match="unsupported assessment schema"):
        validate_stored_assessment_result(persisted, _result(persisted, 1))


def test_fingerprint_depends_on_exact_prompt_input_and_immutable_assessment_pins_only() -> None:
    persisted = _persisted(turns=1)
    prompt_input = build_assessment_prompt_input(
        persisted.snapshot,
        turn_no=1,
        meeting_context=None,
    )
    baseline = assessment_input_fingerprint(persisted, 1, prompt_input)

    assessment_pin = persisted.content.chapter.prompt_bundle.assessment
    assert assessment_pin is not None
    rules = RelationshipRuleSet.for_version(assessment_pin.relationship_rule_set_version)
    changed_snapshot = ChapterRuntime().submit_assessment(
        persisted.snapshot,
        turn_no=1,
        assessment=_assessment(1),
        relationship_rules=rules,
    )
    changed_snapshot = ChapterRuntime().commit_dialogue(
        changed_snapshot,
        user_message=_DIALOGUE[1][0],
        character_dialogue=_DIALOGUE[1][1],
    )
    mutable_state_changed = replace(
        persisted,
        state_version=999,
        snapshot=replace(changed_snapshot, status=ChapterStatus.RESOLVING),
    )

    assert assessment_input_fingerprint(mutable_state_changed, 1, prompt_input) == baseline
    assert baseline == baseline.lower()
    assert len(baseline) == 64
    assert (
        assessment_input_fingerprint(
            persisted,
            1,
            replace(prompt_input, character_dialogue="다른 확정 대사"),
        )
        != baseline
    )
    assert assessment_input_fingerprint(persisted, 2, prompt_input) != baseline


def test_fingerprint_includes_immutable_run_identity_and_context() -> None:
    persisted = _persisted(turns=1)
    prompt_input = build_assessment_prompt_input(
        persisted.snapshot,
        turn_no=1,
        meeting_context=None,
    )
    baseline = assessment_input_fingerprint(persisted, 1, prompt_input)

    assert (
        assessment_input_fingerprint(replace(persisted, run_id="other-run"), 1, prompt_input)
        != baseline
    )
    assert (
        assessment_input_fingerprint(replace(persisted, background="CAFE_WINDOW"), 1, prompt_input)
        != baseline
    )
    assert (
        assessment_input_fingerprint(
            replace(persisted, carryover_from_run_id="prior-run"), 1, prompt_input
        )
        != baseline
    )


def test_fingerprint_includes_archive_digests_and_each_assessment_pin() -> None:
    persisted = _persisted(turns=1)
    prompt_input = build_assessment_prompt_input(
        persisted.snapshot,
        turn_no=1,
        meeting_context=None,
    )
    baseline = assessment_input_fingerprint(persisted, 1, prompt_input)
    assessment_pin = persisted.content.chapter.prompt_bundle.assessment
    assert assessment_pin is not None
    archive = ChapterDialogueArchive(
        schema_version=SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        run_id="prior-run",
        chapter_uid=ACTIVE_CH1_UID,
        resulting_stage=Stage.ACQUAINTANCE,
        messages=(
            ChatMessage(ChatRole.USER, "예전 사용자 발화"),
            ChatMessage(ChatRole.ASSISTANT, "예전 캐릭터 발화"),
        ),
    )
    with_archive = replace(prompt_input, prior_chapter_transcripts=(archive,))

    changed_assessor = replace(persisted, assessor_version="assessor-other")
    changed_schema = replace(
        persisted,
        content=replace(
            persisted.content,
            chapter=replace(
                persisted.content.chapter,
                prompt_bundle=replace(
                    persisted.content.chapter.prompt_bundle,
                    assessment=replace(assessment_pin, response_schema_version="schema-other"),
                ),
            ),
        ),
    )
    changed_model = replace(
        persisted,
        content=replace(
            persisted.content,
            chapter=replace(
                persisted.content.chapter,
                prompt_bundle=replace(
                    persisted.content.chapter.prompt_bundle,
                    assessment=replace(assessment_pin, model_config_revision="model-other"),
                ),
            ),
        ),
    )
    changed_rules = replace(
        persisted,
        content=replace(
            persisted.content,
            chapter=replace(
                persisted.content.chapter,
                prompt_bundle=replace(
                    persisted.content.chapter.prompt_bundle,
                    assessment=replace(
                        assessment_pin,
                        relationship_rule_set_version="relationship-rules-v1",
                    ),
                ),
            ),
        ),
    )

    assert assessment_input_fingerprint(changed_assessor, 1, prompt_input) != baseline
    assert assessment_input_fingerprint(changed_schema, 1, prompt_input) != baseline
    assert assessment_input_fingerprint(changed_model, 1, prompt_input) != baseline
    assert assessment_input_fingerprint(changed_rules, 1, prompt_input) != baseline
    assert assessment_input_fingerprint(persisted, 1, with_archive) != baseline
    assert assessment_input_fingerprint(
        persisted,
        1,
        replace(
            with_archive,
            prior_chapter_transcripts=(
                replace(
                    archive,
                    messages=(
                        ChatMessage(ChatRole.USER, "수정된 사용자 발화"),
                        archive.messages[1],
                    ),
                ),
            ),
        ),
    ) != assessment_input_fingerprint(persisted, 1, with_archive)
