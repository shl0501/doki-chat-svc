from __future__ import annotations

from dataclasses import replace

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.chapter.transcript import NO_CARRYOVER_EVALUATION_POLICY
from relationship_quest_chat.domain.chapter_output_contracts import (
    FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2,
    TURN_ASSESSMENT_JSON_SCHEMA,
    TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2,
)
from relationship_quest_chat.domain.content.resolvers import (
    resolve_persona_v5,
    resolve_relationship_profile,
)
from relationship_quest_chat.domain.prompting.frame import PromptFrame
from relationship_quest_chat.domain.prompting.models import ChatRole
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    _assessment_system_contract,
    r5_prompt_version_for,
    reason_axis_matrix,
)
from relationship_quest_chat.domain.prompting.split_assessment import assessment_response_schema
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from tests.support.content import (
    ARCHIVED_HAN_QUEST_REVISION,
    archived_chapter_content,
    archived_quest_spec,
    chapter_contract,
    split_compiler,
)
from tests.support.paths import REPO_ROOT

PROJECT_ROOT = REPO_ROOT

# v2 프롬프트가 렌더하는 매트릭스의 첫 줄(직접 스냅샷) — 파라미터화 후에도 v1 rule set
# 렌더 결과가 byte-불변임을 고정한다.
_V1_MATRIX_FIRST_LINE = (
    "- SHARED_INTEREST: UP, 축은 FAMILIARITY|COMFORT|ATTRACTION만 허용, 최대 MEDIUM. "
    "금지 축: TRUST."
)


_REASON_AXIS_MATRIX_INTRO = archived_chapter_content(
    ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE"
).prompt_frame.assessment.reason_axis_matrix_intro


def test_matrix_renders_v1_rule_set_byte_identically() -> None:
    matrix = reason_axis_matrix(RelationshipRuleSet.bootstrap(), intro=_REASON_AXIS_MATRIX_INTRO)
    assert matrix.splitlines()[2] == _V1_MATRIX_FIRST_LINE
    assert "FLIRTATIOUS_TENSION" not in matrix


def test_matrix_renders_v2_rule_set_with_new_codes() -> None:
    matrix = reason_axis_matrix(RelationshipRuleSet.v2(), intro=_REASON_AXIS_MATRIX_INTRO)
    assert "FLIRTATIOUS_TENSION" in matrix
    assert "DISENGAGED_RESPONSE" in matrix


def test_split_prompt_compiler_rejects_unknown_assessor_vocabulary() -> None:

    with pytest.raises(ValueError, match="unsupported assessor vocabulary"):
        split_compiler(assessor_vocabulary="bogus")


def test_compile_assessment_r5_vocabulary_v3_wires_matrix_schema_and_version_together() -> None:
    """Compiler-level wiring, not just the leaf `_r5_assessor_contract` helper.

    This closes a coupling gap this task's own change could silently reintroduce: the
    r5 compile path derives `prompt_version` for the compiled-prompt metadata via a
    *separate* call to `r5_prompt_version_for`, not from `_r5_assessor_contract`'s
    return value. If that second call site didn't also receive `vocabulary`,
    `compiled.prompt_version` would keep reporting r5-v1 while the actual body/schema
    were already the v3-vocabulary ones — exactly the "one version string must name
    exactly one wire" break the design explicitly warns against.

    The discriminating arm is the never-repointed `first-date-musical-r5-v2` bundle
    revision (assessorVocabulary "v2", 8-code, `first-date-turn-assessor-r5-v1`),
    loaded explicitly rather than through the pointer. Comparing against a second
    compile of the *pointer-current* bundle with an explicit `assessor_vocabulary="v3"`
    override would be a tautology after the 2026-08-16 promotion moved the pointer to
    the v3 bundle: the no-override default already resolves to v3, so the override
    would name the same wire the default already compiles (byte-identical prompt hash,
    proving nothing). Loading the old revision by name keeps this test able to catch a
    real regression in `r5_prompt_version_for` / `_assessment_response_schema` wiring.
    """
    from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
    from relationship_quest_chat.adapters.content.file_source import FileContentSource
    from relationship_quest_chat.adapters.content.local_registries import (
        LocalPersonaRegistry,
        LocalRelationshipProfileRegistry,
    )
    from relationship_quest_chat.domain.chapter.transcript import (
        NO_CARRYOVER_EVALUATION_POLICY,
    )
    from relationship_quest_chat.domain.content.resolvers import (
        resolve_prompt_frame,
        resolve_split_prompt_bundle,
    )
    from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
    from relationship_quest_chat.domain.prompting.split import (
        FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA,
        FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2,
        R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION,
        AssessmentPromptInput,
    )

    persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        "han-seoyun-musical-r5"
    )
    assert isinstance(persona, PersonaSpecV5)
    profile = LocalRelationshipProfileRegistry(
        PROJECT_ROOT / "data" / "relationship_profiles"
    ).resolve("han-seoyun-first-date-r1")
    assets = load_chapter_assets("FIRST_DATE_MUSICAL")
    contract = chapter_contract(ARCHIVED_HAN_QUEST_REVISION, "FIRST_DATE_MUSICAL")
    prompt_input = AssessmentPromptInput(
        chapter_key=contract.chapter_key,
        scene_key=contract.scene_key,
        meeting_context=None,
        history=(),
        current_user_message="그렇게 눈이 마주치니까 갑자기 심장이 두근거려요.",
        character_dialogue="그런 말을 들으니 저도 괜히 두근거리네요.",
    )
    common = {
        "persona": persona,
        "relationship_profile": profile,
        "contract": contract,
        "assets": assets,
        "prompt_input": prompt_input,
        # No prior chapter transcript needed for this compile-path wiring check.
        "carryover_policy": NO_CARRYOVER_EVALUATION_POLICY,
    }

    default_compiled = split_compiler(
        ARCHIVED_HAN_QUEST_REVISION, "FIRST_DATE_MUSICAL"
    ).compile_assessment(**common)
    source = FileContentSource(PROJECT_ROOT / "data")
    old_bundle = resolve_split_prompt_bundle(source, "first-date-musical-r5-v2")
    # A bundle compiles only under the frame it pins. This historical revision pins the
    # frame that was current when it was published, so it must be compiled with that
    # frame rather than whichever frame the pointer has since moved to.
    old_frame = resolve_prompt_frame(source, old_bundle.effective_frame_revision)
    old_compiled = split_compiler(
        ARCHIVED_HAN_QUEST_REVISION,
        "FIRST_DATE_MUSICAL",
        bundle=old_bundle,
        frame=old_frame,
        chapter_definition=None,
    ).compile_assessment(**common)

    default_wire = "\n".join(message.content for message in default_compiled.messages)
    old_wire = "\n".join(message.content for message in old_compiled.messages)

    # Content promotion (13-code vocabulary): the pointer-current bundle's own
    # `assessorVocabulary` is "v3", so the no-override default compiles the
    # v3-vocabulary body/schema/matrix. The compiled name comes from the bundle
    # (한 이름 = 한 wire), so derive it from the pointer instead of pinning a code
    # constant that content reissues move past.
    served_assessor_version = archived_chapter_content(
        ARCHIVED_HAN_QUEST_REVISION, "FIRST_DATE_MUSICAL"
    ).prompt_bundle.assessment.prompt_version
    assert default_compiled.prompt_version == served_assessor_version
    assert served_assessor_version != R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION
    assert "FLIRTATIOUS_TENSION" in default_wire
    assert default_compiled.response_schema is FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2
    # The near-output matrix (not just the static contract prose) must also carry the
    # rebalanced rule set: `assessment_current_turn_text` must receive
    # `RelationshipRuleSet.v2()` for the pointer-current (v3-vocabulary) bundle.
    assert "[REASON_AXIS_MATRIX]" in default_compiled.messages[-1].content
    assert "FLIRTATIOUS_TENSION" in default_compiled.messages[-1].content

    # Old revision (8-code vocabulary, r5-v1): the never-repointed
    # `first-date-musical-r5-v2` bundle still compiles its own coherent wire — body,
    # promptVersion, schema and matrix all agree with the bundle's authored
    # `assessorVocabulary: "v2"`, unaffected by where the pointer now sits.
    assert old_compiled.prompt_version == R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION
    assert "FLIRTATIOUS_TENSION" not in old_wire
    assert old_compiled.response_schema is FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA

    # One version string must always name exactly one wire, so the pointer-current
    # (v3) and old (v2) revisions must compile to different prompts.
    assert default_compiled.prompt_hash != old_compiled.prompt_hash


def _assessment_system_blobs(
    quest_revision: str,
    chapter_key: str,
    frame: PromptFrame | None = None,
) -> list[str]:
    """Compile one pointer-current assessor prompt, optionally overriding the frame.

    Only the frame varies between callers; persona/profile/contract/assets/input stay
    fixed for a given chapter, so any difference in the system blobs is attributable to
    `frame.assessment` alone.
    """
    source = FileContentSource(PROJECT_ROOT / "data")
    quest = archived_quest_spec(quest_revision)
    content = archived_chapter_content(quest_revision, chapter_key)
    # Only first-meeting scenes declare meeting contexts; later chapters reject one.
    meeting_context = (
        MeetingContext.ARRANGED_INTRODUCTION if content.definition.scene.meeting_contexts else None
    )
    compiled = split_compiler(
        quest_revision, chapter_key, frame=content.prompt_frame if frame is None else frame
    ).compile_assessment(
        persona=resolve_persona_v5(source, quest.persona_revision),
        relationship_profile=resolve_relationship_profile(source, content.binding.profile_revision),
        prompt_input=AssessmentPromptInput(
            chapter_key=chapter_key,
            scene_key=content.contract.scene_key,
            meeting_context=meeting_context,
            history=(),
            current_user_message="테스트 발화입니다.",
            character_dialogue="테스트 대사입니다.",
        ),
        contract=content.contract,
        assets=content.assets,
        carryover_policy=NO_CARRYOVER_EVALUATION_POLICY,
    )
    return [message.content for message in compiled.messages if message.role is ChatRole.SYSTEM]


def _first_meeting_assessment_system_blobs(frame: PromptFrame) -> list[str]:
    return _assessment_system_blobs(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE", frame)


def _assessor_contract_blob(quest_revision: str, chapter_key: str) -> str:
    blobs = [
        blob
        for blob in _assessment_system_blobs(quest_revision, chapter_key)
        if "[RELATIONSHIP_EVIDENCE]" in blob
    ]
    assert len(blobs) == 1
    return blobs[0]


def test_assessment_system_message_inserts_frame_reason_semantics() -> None:
    """The reason-code semantics live on the frame, so the compiler must wire them.

    Today that text only reaches the model because it is baked into the bundle's
    authored assessor contract. This pins the frame slot as the seam a later content
    task can author into without editing `split.py` again.
    """
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    marker = "- UNITTEST_REASON_SEMANTICS_ONLY"
    frame = replace(
        content.prompt_frame,
        assessment=replace(content.prompt_frame.assessment, reason_semantics=marker),
    )

    joined = "\n".join(_first_meeting_assessment_system_blobs(frame))

    assert marker in joined
    assert content.prompt_frame.assessment.archive_boundary in joined


def test_empty_reason_semantics_keeps_the_current_assessor_system_blob() -> None:
    """Empty semantics must stay byte-identical to the pre-change wire.

    A frame that authors no `reasonSemantics` must not add a stray blank-line join —
    otherwise every served assessor prompt hash moves without any content revision
    naming the change. The empty frame is synthesized here rather than read off the
    pointer, so this pins the compiler's empty branch instead of today's content state
    (a later content task authors semantics onto the served frame).
    """
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    frame = replace(
        content.prompt_frame,
        assessment=replace(content.prompt_frame.assessment, reason_semantics=""),
    )
    expected = (
        content.prompt_bundle.assessment.contract
        + "\n\n"
        + content.prompt_frame.assessment.archive_boundary
    )

    assert expected in _first_meeting_assessment_system_blobs(frame)


def test_served_assessor_contract_does_not_repeat_the_reason_table() -> None:
    """Pointer-current split: shared reason prose belongs to the frame, not the bundle.

    The compact "이유와 최대 크기" one-liner is retired outright (the near-output
    `[REASON_AXIS_MATRIX]` is now the only axis/magnitude listing) and the shared
    per-code semantics moved onto `prompt_frame.assessment.reasonSemantics`. A bundle
    that re-authored either would duplicate the frame's bullets in the served wire, so
    this asserts on pointer-current content rather than a synthesized frame.
    """
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    contract = content.prompt_bundle.assessment.contract
    semantics = content.prompt_frame.assessment.reason_semantics

    assert "이유와 최대 크기" not in contract
    assert "FLIRTATIOUS_TENSION은" not in contract
    assert semantics is not None
    assert "FLIRTATIOUS_TENSION은" in semantics


def test_served_assessor_wire_carries_each_shared_reason_bullet_exactly_once() -> None:
    """The frame move must not double-print shared prose into the compiled wire.

    The test above pins the authored bundle text; this pins the compiled result the
    model actually receives, which is where a chapter-local re-author or a second frame
    insertion would surface. The matrix keeps all 13 rules-v2 codes.
    """
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    joined = "\n".join(_first_meeting_assessment_system_blobs(content.prompt_frame))
    bullets = [
        line
        for line in (content.prompt_frame.assessment.reason_semantics or "").splitlines()
        if line.strip()
    ]

    assert len(bullets) == 10
    for bullet in bullets:
        assert joined.count(bullet) == 1, bullet
    assert "이유와 최대 크기" not in joined

    # The matrix rides the USER turn (asserted above in the compiler-wiring test), so
    # its 13 rows are counted on the rendered table itself.
    matrix = reason_axis_matrix(
        RelationshipRuleSet.v2(),
        intro=content.prompt_frame.assessment.reason_axis_matrix_intro,
    )
    assert len([line for line in matrix.splitlines() if line.startswith("- ")]) == 13


@pytest.mark.parametrize(
    ("quest_revision", "chapter_key"),
    [
        (ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE"),
        (ARCHIVED_HAN_QUEST_REVISION, "FIRST_DATE_MUSICAL"),
        (ARCHIVED_HAN_QUEST_REVISION, "SOME_DATE_YAJANG"),
        ("wang-dagyeong-quest-v11", "WANG_FIRST_MEETING_NIGHT_STORE"),
        ("wang-dagyeong-quest-v11", "WANG_FIRST_DATE_PHOTO_BOOTH"),
        ("wang-dagyeong-quest-v11", "WANG_SOME_DATE_POJANG"),
    ],
)
def test_served_assessor_wire_places_shared_reason_prose_under_its_own_header(
    quest_revision: str, chapter_key: str
) -> None:
    """Membership is not enough: the shared bullets must land in the right section.

    The bundle owns the section headers and the frame owns the shared prose, so a
    compiler that appends semantics after the contract files relationship-evidence
    rules under `[TOPIC_EVIDENCE]` and — for the two bundles whose local bullets all
    moved to the frame — serves an empty `[RELATIONSHIP_EVIDENCE]` header. The move is
    supposed to leave product behaviour unchanged, so pin the position, not membership.
    """
    blob = _assessor_contract_blob(quest_revision, chapter_key)
    relationship_at = blob.index("[RELATIONSHIP_EVIDENCE]\n")
    topic_at = blob.index("[TOPIC_EVIDENCE]\n")

    assert "[RELATIONSHIP_EVIDENCE]\n\n" not in blob
    assert relationship_at < blob.index("FLIRTATIOUS_TENSION은") < topic_at
    assert relationship_at < blob.index("- impact는 현재 사용자 발화가") < topic_at


def test_assessor_contract_without_the_relationship_header_fails_loudly() -> None:
    """A contract with no anchor must raise, never silently append the shared prose.

    Appending would file relationship-evidence rules under whichever section happens to
    come last, which is exactly the placement bug this seam exists to prevent.
    """
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")

    with pytest.raises(ValueError, match="RELATIONSHIP_EVIDENCE"):
        _assessment_system_contract(content.prompt_frame, "[TURN_ASSESSOR: x]\nno sections")


# --- assessment.contextMode (2026-09-14 affinity-score design §10) -----------------


def _scene_mode_frame(frame: PromptFrame) -> PromptFrame:
    return replace(frame, assessment=replace(frame.assessment, context_mode="scene"))


def test_scene_context_mode_drops_persona_loops_and_prior_references() -> None:
    """`scene` keeps only what a behavior classifier needs.

    The persona canon, behavior loops, and relationship-profile prose are writer
    material; the assessor classifies what the user did, and how much this character
    cares belongs to the weight table. Everything the classifier still needs — actor,
    scene, stage, scene facts, boundaries — must survive.
    """
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    blobs = _first_meeting_assessment_system_blobs(_scene_mode_frame(content.prompt_frame))
    joined = "\n".join(blobs)

    assert "[CANON / FACTS]" not in joined
    assert "[LOOP:" not in joined
    assert "[ENABLED_REACTION_LOOPS]" not in joined
    assert "[CURRENT_RELATIONSHIP:" not in joined
    assert "[ASSESSMENT_CONTEXT]" in blobs[0]
    assert "actor=한서윤" in blobs[0]
    assert "FIRST_MEETING_CAFE" in blobs[0]
    assert "CAFE_FIRST_MEETING" in blobs[0]
    assert "stage=STRANGER" in blobs[0]
    assert "meeting_context=ARRANGED_INTRODUCTION" in blobs[0]
    # The contract and boundary still follow the context block unchanged.
    assert content.prompt_bundle.assessment.contract.splitlines()[0] in joined
    assert content.prompt_frame.assessment.archive_boundary in joined


def test_scene_context_mode_is_much_smaller_than_character_mode() -> None:
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    character = sum(len(b) for b in _first_meeting_assessment_system_blobs(content.prompt_frame))
    scene = sum(
        len(b)
        for b in _first_meeting_assessment_system_blobs(_scene_mode_frame(content.prompt_frame))
    )
    assert scene < character / 2


def test_character_context_mode_is_the_default_and_keeps_the_served_wire() -> None:
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    assert content.prompt_frame.assessment.context_mode == "character"
    explicit = replace(
        content.prompt_frame,
        assessment=replace(content.prompt_frame.assessment, context_mode="character"),
    )
    assert _first_meeting_assessment_system_blobs(
        explicit
    ) == _first_meeting_assessment_system_blobs(content.prompt_frame)


def test_scene_context_mode_states_the_chapter_prerequisite_when_the_gate_has_one() -> None:
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    gate = content.contract.gate_table
    assert gate.prerequisite_kind is not None and gate.prerequisite_activity is not None
    blobs = _first_meeting_assessment_system_blobs(_scene_mode_frame(content.prompt_frame))
    assert "[CHAPTER_PREREQUISITE]" in blobs[0]
    assert f"{gate.prerequisite_kind.value}:{gate.prerequisite_activity.value}" in blobs[0]


# --- 어휘 v4 라벨(= 규칙표 v3) 배선, SDD 09 §4 ---------------------------------


@pytest.mark.parametrize("policy_id", ["first-meeting-v1", "first-date-v1", "some-date-v1"])
def test_assessment_response_schema_v4_serves_the_22_code_enum(policy_id: str) -> None:
    schema = assessment_response_schema(policy_id, vocabulary="v4")
    codes = [rule.code for rule in RelationshipRuleSet.v3().reason_rules]

    assert schema["properties"]["impacts"]["items"]["properties"]["reasonCode"]["enum"] == codes
    assert schema["properties"]["schemaVersion"]["const"] == "turn-assessment-v2"


def test_assessment_response_schema_v3_and_v2_are_unchanged() -> None:
    """v4를 더해도 이미 발행된 두 라벨의 스키마 객체는 같은 객체를 그대로 준다."""
    assert (
        assessment_response_schema("first-meeting-v1", vocabulary="v3")
        is TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2
    )
    assert (
        assessment_response_schema("first-date-v1", vocabulary="v3")
        is FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2
    )
    assert (
        assessment_response_schema("first-meeting-v1", vocabulary="v2")
        is TURN_ASSESSMENT_JSON_SCHEMA
    )


def test_matrix_renders_v3_rule_set_with_the_nine_new_codes() -> None:
    matrix = reason_axis_matrix(RelationshipRuleSet.v3(), intro=_REASON_AXIS_MATRIX_INTRO)

    for code in (
        "REMEMBERED_DETAIL",
        "CONSIDERATE_GESTURE",
        "OWN_WORLD",
        "CONFIDENT_STANCE",
        "CLEAR_INTEREST",
        "SELF_ABSORBED",
        "RUSHED_INTIMACY",
        "DISMISSIVE",
        "INCONSISTENT",
    ):
        assert code in matrix
    # v2 매트릭스의 첫 줄은 그대로 앞자리에 남는다.
    assert matrix.splitlines()[2] == _V1_MATRIX_FIRST_LINE


def test_r5_assessor_prompt_version_v4_names_its_own_wire() -> None:
    versions = {
        policy_id: r5_prompt_version_for(policy_id, kind="assessment", vocabulary="v4")
        for policy_id in ("first-meeting-v1", "first-date-v1", "some-date-v1")
    }

    assert versions == {
        "first-meeting-v1": "first-meeting-turn-assessor-r5-v3",
        "first-date-v1": "first-date-turn-assessor-r5-v3",
        "some-date-v1": "some-date-turn-assessor-r5-v3",
    }
    # 어휘 손잡이는 assessment 역할에만 있다 — writer 쪽으로 새면 거절한다.
    with pytest.raises(ValueError, match="unsupported r5 prompt binding"):
        r5_prompt_version_for("first-meeting-v1", kind="dialogue", vocabulary="v4")
