"""PDF 정본 5인 캐릭터 팩의 계약 정본 (설계 §4·§5·§7·§8).

이 파일은 콘텐츠보다 **먼저** 존재한다. 다섯 팩을 저작하는 태스크와 pointer를 승격하는
태스크가 모두 이 매트릭스 하나를 향해 수렴해야, characterId·persona revision·chapterId·
스테이지 체인이 파일마다 조금씩 어긋나는 사고를 막을 수 있다.

핵심 불변식은 §7의 "증거 전용 게이트"다 — topic-ledger 선행조건, 특정 활동, required
reason code 없이 긍정 meaningful 4건과 reason code 2종류만으로 통과한다. donor 원형에서
복제하는 방식이므로, donor 고유 이름·직업 문자열이 새 팩 텍스트에 남지 않는지도 함께
못 박는다(§8-6).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from uuid import UUID

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.content_cli.loader import load_data_tree, validate_tree
from relationship_quest_chat.domain.chapter.definitions import ChapterMode
from relationship_quest_chat.domain.chapter.models import (
    ChapterCompletionAction,
    ChapterOutcome,
)
from relationship_quest_chat.domain.chapter.settlement import ChapterSettlementJudge
from relationship_quest_chat.domain.chapter.transcript import (
    NO_CARRYOVER_EVALUATION_POLICY,
)
from relationship_quest_chat.domain.content.resolvers import (
    quest_for_character_uid,
    resolve_persona_v5,
    resolve_quest_chapter,
    resolve_relationship_profile,
)
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.split import (
    DialoguePromptInput,
    SplitPromptCompiler,
)
from relationship_quest_chat.domain.relationship.evidence import EvidenceLedger
from relationship_quest_chat.domain.relationship.models import (
    RelationshipState,
    Stage,
    TurnEvidenceRecord,
)
from relationship_quest_chat.domain.topic.models import (
    TopicActivity,
    TopicActor,
    TopicEventKind,
    TopicEventLedger,
    TopicEventRecord,
)
from tests.support.active_content import active_quest_revision, active_quest_revision_by_slug
from tests.support.content import (
    ACTIVE_CH1_UID,
    ACTIVE_CH2_UID,
    ACTIVE_CH3_UID,
    ACTIVE_CHARACTER_UID,
    HAN_SOMIN_CH1_UID,
    HAN_SOMIN_CH2_UID,
    HAN_SOMIN_CH3_UID,
    HAN_SOMIN_CHARACTER_UID,
    OTHER_ACTIVE_CH1_UID,
    OTHER_ACTIVE_CH2_UID,
    OTHER_ACTIVE_CH3_UID,
    OTHER_ACTIVE_CHARACTER_UID,
    SEO_JIAN_CH1_UID,
    SEO_JIAN_CH2_UID,
    SEO_JIAN_CH3_UID,
    SEO_JIAN_CHARACTER_UID,
)
from tests.support.free_chat_ids import (
    PARK_SERA_CH1_UID,
    PARK_SERA_CH2_UID,
    PARK_SERA_CH3_UID,
    PARK_SERA_CHARACTER_UID,
    PARK_SERA_VIDEO_CALL_UID,
)
from tests.support.paths import REPO_ROOT

REPO = REPO_ROOT
DATA = REPO / "data"
SOURCE = FileContentSource(DATA)

# 세 슬롯(친해지기 → 썸타기 → 고백하기)의 스테이지 체인은 다섯 캐릭터가 공유한다(§5).
# 서지안이 같은 과 동기로 시작해도 로맨스 stage 계약은 STRANGER를 유지한다(§8-7).
ENTRY_STAGES = (Stage.STRANGER, Stage.ACQUAINTANCE, Stage.FLIRTING)
TARGET_STAGES = (Stage.ACQUAINTANCE, Stage.FLIRTING, Stage.DATING)


@dataclass(frozen=True, slots=True)
class PdfCharacter:
    character_uid: UUID
    character_id: str
    display_name: str
    persona_revision: str
    age: int
    occupation: str
    chapter_ids: tuple[str, str, str]
    chapter_uids: tuple[UUID, UUID, UUID]
    quest_revision: str
    free_chat_uid: UUID | None = None
    entry_stages: tuple[Stage, Stage, Stage] = ENTRY_STAGES
    target_stages: tuple[Stage, Stage, Stage] = TARGET_STAGES


PDF_CHARACTERS: tuple[PdfCharacter, ...] = (
    PdfCharacter(
        character_uid=ACTIVE_CHARACTER_UID,
        character_id="lee-seoyeon",
        display_name="이서연",
        persona_revision="lee-seoyeon-r10",
        age=21,
        occupation="사진학과 대학생",
        chapter_ids=(
            "LEE_SEOYEON_FIRST_MEETING_CAFE",
            "LEE_SEOYEON_FIRST_DATE_EXHIBITION",
            "LEE_SEOYEON_SOME_DATE_YAJANG",
        ),
        chapter_uids=(
            ACTIVE_CH1_UID,
            ACTIVE_CH2_UID,
            ACTIVE_CH3_UID,
        ),
        quest_revision=active_quest_revision(str(ACTIVE_CHARACTER_UID)),
        free_chat_uid=UUID("0a7c5ad6-a7a4-42aa-b1a7-f582ee0d6afa"),
    ),
    PdfCharacter(
        character_uid=OTHER_ACTIVE_CHARACTER_UID,
        character_id="lee-haeun",
        display_name="이하은",
        persona_revision="lee-haeun-r6",
        age=21,
        occupation="문헌정보학과 대학생",
        chapter_ids=(
            "LEE_HAEUN_REUNION_CAFE",
            "LEE_HAEUN_DATE_BOOKSTORE",
            "LEE_HAEUN_DATE_HOME",
        ),
        chapter_uids=(
            OTHER_ACTIVE_CH1_UID,
            OTHER_ACTIVE_CH2_UID,
            OTHER_ACTIVE_CH3_UID,
        ),
        quest_revision=active_quest_revision(str(OTHER_ACTIVE_CHARACTER_UID)),
        free_chat_uid=UUID("ca9ccf9d-bdf1-428c-b010-9bf2728c06ba"),
    ),
    PdfCharacter(
        character_uid=HAN_SOMIN_CHARACTER_UID,
        character_id="han-somin",
        display_name="한소민",
        persona_revision="han-somin-r6",
        age=22,
        occupation="실용음악과 3학년, 밴드 보컬",
        chapter_ids=(
            "HAN_SOMIN_FIRST_MEETING_CAFE",
            "HAN_SOMIN_DATE_PARK",
            "HAN_SOMIN_DATE_REHEARSAL_ROOM",
        ),
        chapter_uids=(
            HAN_SOMIN_CH1_UID,
            HAN_SOMIN_CH2_UID,
            HAN_SOMIN_CH3_UID,
        ),
        quest_revision=active_quest_revision(str(HAN_SOMIN_CHARACTER_UID)),
        free_chat_uid=UUID("754c4f04-d557-4b10-a025-9550766b57e7"),
    ),
    PdfCharacter(
        character_uid=PARK_SERA_CHARACTER_UID,
        character_id="park-sera",
        display_name="박세라",
        persona_revision="park-sera-r8",
        age=22,
        occupation="법학과 3학년 대학생",
        chapter_ids=(
            "PARK_SERA_FIRST_MEETING_CLUB",
            "PARK_SERA_DATE_HOTEL_CAFE",
            "PARK_SERA_DATE_HOTEL_LOUNGE",
        ),
        chapter_uids=(
            PARK_SERA_CH1_UID,
            PARK_SERA_CH2_UID,
            PARK_SERA_CH3_UID,
        ),
        quest_revision=active_quest_revision(str(PARK_SERA_CHARACTER_UID)),
        free_chat_uid=PARK_SERA_VIDEO_CALL_UID,
    ),
    PdfCharacter(
        character_uid=SEO_JIAN_CHARACTER_UID,
        character_id="seo-jian",
        display_name="서지안",
        persona_revision="seo-jian-r7",
        age=24,
        occupation="대학생이자 프리랜서 패션 스타일리스트",
        chapter_ids=(
            "SEO_JIAN_STUDY_LIBRARY",
            "SEO_JIAN_WALK_CAMPUS_STREET",
            "SEO_JIAN_DATE_WALK_HOME",
        ),
        chapter_uids=(
            SEO_JIAN_CH1_UID,
            SEO_JIAN_CH2_UID,
            SEO_JIAN_CH3_UID,
        ),
        quest_revision=active_quest_revision(str(SEO_JIAN_CHARACTER_UID)),
        free_chat_uid=UUID("9780c8c6-9beb-4ed8-af13-1bc067105012"),
    ),
)

# donor 원형에서만 나오는 이름과 직업/생활 소재. 복제 저작이므로 치환을 빠뜨리면
# 새 캐릭터 텍스트에 그대로 남는다 — 그 사고를 문자열 수준에서 잡는다(§2·§8-6).
FORBIDDEN_DONOR_COPY = {
    # 웹 정본(2026-09-24) 프로필이 서연의 취미로 뮤지컬을 명시하므로 이름만 막는다.
    "lee-seoyeon": ("한서윤",),
    "lee-haeun": ("홍세아", "철도 유실물센터"),
    "han-somin": ("신라희", "조명 프로그래머"),
    "park-sera": ("왕다경", "감사팀 회계사"),
    "seo-jian": ("문해원", "동물병원 야간 접수보조"),
}

CHARACTER_IDS = tuple(character.character_id for character in PDF_CHARACTERS)
# 15개 챕터를 (캐릭터, 챕터) 쌍으로 펼친다. 정산 회귀는 다섯 팩 중 하나만 통과해도
# 의미가 없다 — "증거 전용"은 활성 챕터 전부에서 성립해야 하는 불변식이다(§7).
ALL_CHAPTERS: tuple[tuple[PdfCharacter, str, UUID], ...] = tuple(
    (character, chapter_id, chapter_uid)
    for character in PDF_CHARACTERS
    for chapter_id, chapter_uid in zip(character.chapter_ids, character.chapter_uids, strict=True)
)


def _ids(character: PdfCharacter) -> str:
    return character.character_id


def _chapter_ids(case: tuple[PdfCharacter, str, UUID]) -> str:
    return case[1]


def _raw_text(kind: str, revision: str) -> str:
    payload, _ = SOURCE.raw(kind, revision)
    return json.dumps(payload, ensure_ascii=False)


def _quest(character: PdfCharacter):
    return quest_for_character_uid(SOURCE, character.character_uid)


@pytest.mark.parametrize("character", PDF_CHARACTERS, ids=_ids)
def test_pdf_character_pack_has_three_evidence_only_chapters(character: PdfCharacter) -> None:
    """§7: 통과 조건은 terminal blocker 없음 + 긍정 meaningful 4건 + reason code 2종류뿐.

    prerequisite와 objective activity가 None이어야 한다는 것이 이 팩의 정의적 차이다 —
    legacy 챕터는 뮤지컬 선호 공개 같은 topic-ledger 선행조건을 게이트에 걸었다.
    """

    quest = _quest(character)
    assert quest.quest_revision == character.quest_revision
    assert quest.persona_revision == character.persona_revision
    # 증거 기반 메인 챕터는 언제나 앞의 3개다. 그 뒤에 붙을 수 있는 FREE_CHAT 통화
    # 챕터는 게이트가 없어 이 팩의 정산 규칙 대상이 아니다.
    assert tuple(binding.chapter_uid for binding in quest.chapters[:3]) == character.chapter_uids

    for index, (chapter_id, chapter_uid) in enumerate(
        zip(character.chapter_ids, character.chapter_uids, strict=True)
    ):
        content = resolve_quest_chapter(SOURCE, quest, chapter_uid)
        assert content.definition.chapter_key == chapter_id
        gate = content.contract.gate_table
        assert content.contract.entry_stage is character.entry_stages[index]
        assert content.contract.target_stage is character.target_stages[index]
        assert gate.prerequisite_kind is None
        assert gate.prerequisite_activity is None
        assert gate.min_positive_meaningful == 4
        assert gate.min_distinct_reasons == 2
        assert gate.required_reason_code is None
        assert content.contract.objective_activity is None
        # `objective_activity`는 terminal activity만 반영한다. scene 쪽 활동은 계약
        # 표면에 나타나지 않으므로 저작 원문에서 직접 확인해야 장소·활동이 정산
        # 조건으로 새어 들어오지 않는다(§6·§7).
        assert content.definition.scene.activity_revision is None
        payload, _ = SOURCE.raw("chapter_definition", content.definition.chapter_revision)
        assert payload["scene"]["activityRevision"] is None


@pytest.mark.parametrize("character", PDF_CHARACTERS, ids=_ids)
def test_pdf_persona_identity_matches_the_pdf_canon(character: PdfCharacter) -> None:
    """§4: 이름·나이·직업은 PDF 정본이며 donor 원형보다 우선한다."""

    persona = resolve_persona_v5(SOURCE, character.persona_revision)

    assert persona.persona_id == character.character_id
    assert persona.revision == character.persona_revision
    assert persona.display_name == character.display_name
    assert persona.identity.age == character.age
    assert persona.identity.occupation == character.occupation


@pytest.mark.parametrize("character", PDF_CHARACTERS, ids=_ids)
def test_pdf_pack_text_carries_no_donor_only_copy(character: PdfCharacter) -> None:
    """persona와 챕터 3장의 직렬화 원문 어디에도 donor 고유 문자열이 남지 않는다."""

    quest = _quest(character)
    documents: list[tuple[str, str]] = [
        (character.persona_revision, _raw_text("persona", character.persona_revision))
    ]
    # quest 자체도 검사 대상이다 — `display.tagline`이 donor 소재를 그대로 물려받기
    # 가장 쉬운 자리이고(예: "뮤지컬을 좋아하는 북 디자이너"), 카탈로그에 그대로 노출된다.
    documents.append((quest.quest_revision, _raw_text("quest", quest.quest_revision)))
    for binding in quest.chapters[:3]:
        assert binding.chapter_revision is not None, binding.chapter_uid
        documents.append(
            (binding.chapter_revision, _raw_text("chapter_definition", binding.chapter_revision))
        )
        documents.append(
            (binding.profile_revision, _raw_text("relationship_profile", binding.profile_revision))
        )
        content = resolve_quest_chapter(SOURCE, quest, binding.chapter_uid)
        asset_revision = content.definition.scene.chapter_asset_revision
        documents.append((asset_revision, _raw_text("chapter_asset", asset_revision)))
        bundle_revision = content.definition.split_prompt_bundle_revision
        documents.append((bundle_revision, _raw_text("split_prompt_bundle", bundle_revision)))

    forbidden = FORBIDDEN_DONOR_COPY[character.character_id]
    for revision, text in documents:
        for needle in forbidden:
            assert needle not in text, (character.character_id, revision, needle)


def test_pdf_five_character_tree_passes_every_cross_reference_rule() -> None:
    """§8-1·§8-2: 다섯 quest가 persona 1개와 고유 chapterId 3개를 pin하고,
    profile의 persona revision·chapterId·appliesToStage가 definition과 일치한다."""

    validate_tree(load_data_tree(DATA))

    seen_chapter_uids: set[UUID] = set()
    for character in PDF_CHARACTERS:
        quest = _quest(character)
        assert quest.character_uid == character.character_uid
        assert quest.display_name == character.display_name
        assert tuple(b.chapter_uid for b in quest.chapters[:3]) == character.chapter_uids
        for binding in quest.chapters[3:]:
            assert binding.chapter_uid is not None
            trailing = resolve_quest_chapter(SOURCE, quest, binding.chapter_uid)
            assert trailing.definition.mode is ChapterMode.FREE_CHAT
        for binding in quest.chapters:
            assert binding.chapter_uid not in seen_chapter_uids, binding.chapter_uid
            assert binding.chapter_uid is not None
            seen_chapter_uids.add(binding.chapter_uid)


@pytest.mark.parametrize("character", PDF_CHARACTERS, ids=_ids)
def test_every_active_character_has_one_dating_free_chat(character: PdfCharacter) -> None:
    quest = _quest(character)
    assert len(quest.chapters) == 4
    assert quest.chapters[-1].chapter_uid == character.free_chat_uid

    content = resolve_quest_chapter(SOURCE, quest, character.free_chat_uid)
    assert content.definition.mode is ChapterMode.FREE_CHAT
    assert content.contract.entry_stage is Stage.DATING
    assert content.contract.turn_limit is None
    assert len(content.background_assets) == 3
    assert content.prompt_bundle.assessment is None
    assert content.prompt_bundle.final_dialogue is None
    for assets in content.background_assets.values():
        assert assets.relationship_canon == ()
        assert "통화" in assets.scene_facts[0]


@pytest.mark.parametrize(
    "character",
    tuple(character for character in PDF_CHARACTERS if character.character_id != "park-sera"),
    ids=_ids,
)
def test_active_main_chapters_follow_the_r5_authoring_contract(character: PdfCharacter) -> None:
    quest = _quest(character)
    persona = resolve_persona_v5(SOURCE, quest.persona_revision)
    assert "핵심 긴장" in persona.core_psyche.self_stories[0]
    assert "관계 단계와 무관하게 유지" in persona.expression.voice[0]

    for loop in persona.relationship_behavior.loops:
        assert "감정" in loop.appraisal
        assert loop.trigger.strip()
        assert loop.flip_conditions.strip()
        assert "상대의 현재 선택을 다시 들을 수 있는 감정으로 바뀐다" not in loop.flip_conditions

    for binding in quest.chapters[:3]:
        content = resolve_quest_chapter(SOURCE, quest, binding.chapter_uid)
        profile = resolve_relationship_profile(SOURCE, binding.profile_revision)
        assert "현재" in profile.entry_posture[0]
        # 고정 공개 한도 대신 지금 마음(관계 설정 v3)을 저작한다. 네 단계가 모두 있고,
        # 1챕터는 믿게 되면 꺼낼 이야기를 두지 않는다.
        assert profile.disclosure_ceiling is None
        assert profile.mood_range is not None and profile.mood_range.complete
        assert profile.scene_want and profile.presence_reason and profile.speaking_way
        assert (profile.trusted_story is None) is (binding is quest.chapters[0])
        assert "상한" not in content.prompt_bundle.dialogue.contract
        assert "400자" in content.prompt_bundle.dialogue.contract
        assert "주된 반응 하나" in content.prompt_bundle.dialogue.contract
        assert content.prompt_bundle.assessment is not None
        assessor = content.prompt_bundle.assessment.contract
        assert "[REASON_CODE_SPLIT]" in assessor
        assert "공통 정의보다 우선" in assessor
        assert "긍정" in assessor and "부정" in assessor


def test_active_seo_jian_dialogue_prompt_has_a_bounded_single_beat_turn() -> None:
    """서지안의 결함 표현이 한 턴의 장문 독백으로 번지지 않아야 한다.

    이 테스트는 원본 JSON 문구가 아니라 런타임이 모델에 실제로 전달하는 컴파일
    프롬프트를 검사한다. 활성 pointer나 quest/bundle pin이 옛 revision으로 돌아가도
    실패하므로, 새 규칙이 저작 파일에만 남고 운영 경로에서 빠지는 사고를 잡는다.
    """

    quest = _quest(PDF_CHARACTERS[4])
    assert quest.quest_revision == active_quest_revision_by_slug("seo-jian")
    assert quest.persona_revision == "seo-jian-r7"

    persona = resolve_persona_v5(SOURCE, quest.persona_revision)
    for binding in quest.chapters[:3]:
        content = resolve_quest_chapter(SOURCE, quest, binding.chapter_uid)
        compiler = SplitPromptCompiler(
            writer_register=content.prompt_bundle.writer_register,
            assessor_vocabulary=content.prompt_bundle.assessor_vocabulary,
            bundle=content.prompt_bundle,
            frame=content.prompt_frame,
            chapter_definition=content.definition,
        )
        compiled = compiler.compile_dialogue(
            persona=persona,
            relationship_profile=resolve_relationship_profile(SOURCE, binding.profile_revision),
            contract=content.contract,
            assets=content.assets,
            prompt_input=DialoguePromptInput(
                chapter_key=content.contract.chapter_key,
                scene_key=content.contract.scene_key,
                meeting_context=None,
                history=(),
                current_user_message="그때 네가 실수했던 일은 어떻게 생각해?",
                prior_chapter_transcripts=(),
                user_display_name="차성우",
            ),
            carryover_policy=NO_CARRYOVER_EVALUATION_POLICY,
        )
        wire = "\n".join(message.content for message in compiled.messages)

        assert "대개 짧은 1~2문장" in wire
        assert "3문장을 넘기지 않는다" in wire
        assert "4문장" not in wire
        assert "400자" in wire
        assert "주된 반응 하나를 먼저 담고" in wire
        assert "구체적인 사실·경험·선택 하나" not in wire
        assert "직전 턴에서 이미 말한 실수·불안·수습 설명을 다시 요약하지 않는다" in wire
        assert "여러 문장으로 번지는 변화를 보인다" not in wire


def test_active_park_sera_keeps_casual_korean_through_all_relationship_stages() -> None:
    """박세라는 관계가 깊어져도 왕다경 원형의 반말을 존댓말로 바꾸지 않는다.

    활성 pointer부터 실제 writer 입력까지 확인해, 새 프로필만 작성하고 운영 quest가
    예전 존댓말 프로필이나 bundle을 계속 참조하는 배포 누락도 함께 잡는다.
    """

    quest = _quest(PDF_CHARACTERS[3])
    assert quest.quest_revision == active_quest_revision_by_slug("park-sera")
    assert quest.persona_revision == "park-sera-r8"

    persona = resolve_persona_v5(SOURCE, quest.persona_revision)
    # 메인 세 챕터의 wire만 본다 — 통화 챕터의 대우법은 아래 speech level 테스트가 본다.
    for binding in quest.chapters[:3]:
        profile = resolve_relationship_profile(SOURCE, binding.profile_revision)
        content = resolve_quest_chapter(SOURCE, quest, binding.chapter_uid)
        compiler = SplitPromptCompiler(
            writer_register=content.prompt_bundle.writer_register,
            assessor_vocabulary=content.prompt_bundle.assessor_vocabulary,
            bundle=content.prompt_bundle,
            frame=content.prompt_frame,
            chapter_definition=content.definition,
        )
        compiled = compiler.compile_dialogue(
            persona=persona,
            relationship_profile=profile,
            contract=content.contract,
            assets=content.assets,
            prompt_input=DialoguePromptInput(
                chapter_key=content.contract.chapter_key,
                scene_key=content.contract.scene_key,
                meeting_context=None,
                history=(),
                current_user_message="말투는 편하게 해도 돼요.",
                prior_chapter_transcripts=(),
                user_display_name="차성우",
            ),
            carryover_policy=NO_CARRYOVER_EVALUATION_POLICY,
        )
        wire = "\n".join(message.content for message in compiled.messages)

        assert profile.speech_level.canonical.value == "CASUAL"
        # v13 프레임: speechLevel 값 이름 대신 현재 프로필의 청자 대우법 블록이 렌더된다.
        assert "프로파일이 이 장면에 지정한 반말을 쓴다" in wire
        assert "씨·님을 붙이지 않는다" in wire
        assert "이 자리를 주도한다는 표시" in wire
        assert "끝까지 존댓말을 유지한다" not in wire
        # r5 구조: 개인어(페르소나)와 청자 대우법(챕터 프로필)이 분리되어 모두 wire에 실린다.
        assert "관계 단계와 무관하게 유지되는 세라의 개인어다" in wire
        assert "청자 대우법:" not in wire


def test_active_speech_levels_follow_chapter_defaults() -> None:
    expected = ("POLITE", "FLEXIBLE", "CASUAL")
    # 네 번째는 연인 단계 통화 프로파일이다 — 반말은 여기서도 유지된다.
    sera = ("CASUAL", "CASUAL", "CASUAL", "CASUAL")
    for character in PDF_CHARACTERS:
        quest = _quest(character)
        levels = tuple(
            resolve_relationship_profile(
                SOURCE, binding.profile_revision
            ).speech_level.canonical.value
            for binding in quest.chapters
        )
        if character.character_id == "park-sera":
            assert levels == sera
        else:
            assert levels == (*expected, "CASUAL")


# ---------------------------------------------------------------------------
# §7 증거 전용 정산: 실제 ChapterSettlementJudge로 15개 챕터를 모두 판정한다.
# ---------------------------------------------------------------------------


def _evidence_ledger(
    run_id: str, positives: tuple[bool, ...], reasons: tuple[str, ...]
) -> EvidenceLedger:
    """턴별 긍정 여부와 reason code를 손으로 지정해 증거 원장을 만든다.

    긍정이 아닌 턴을 섞어 두는 이유는, 정산이 원장 길이가 아니라 긍정 레코드 수를
    세는지 구분하기 위해서다. 두 값이 같으면 그 둘을 바꿔치기해도 테스트가 통과한다.
    """

    ledger = EvidenceLedger(run_id=run_id)
    for index, (positive, reason) in enumerate(zip(positives, reasons, strict=True), start=1):
        ledger = ledger.append(
            TurnEvidenceRecord(
                run_id=run_id,
                turn_no=index,
                rule_set_version="synthetic-relationship-rules-v1",
                proposal_digest=f"digest-{index}",
                applied_impacts=(),
                reason_codes=frozenset({reason}),
                flags_added=frozenset(),
                blockers_added=frozenset(),
                meaningful=True,
                positive=positive,
                state_version_before=index - 1,
                state_version_after=index,
            )
        )
    return ledger


def _empty_topic_ledger(run_id: str, processed_turns: int) -> TopicEventLedger:
    return TopicEventLedger(run_id=run_id, processed_turns=processed_turns, records=())


def _activity_topic_ledger(run_id: str, processed_turns: int) -> TopicEventLedger:
    """활동 선호 공개와 활동 옵션 선택이 모두 기록된 topic 원장.

    legacy 챕터라면 이 레코드들이 선행조건 게이트를 열어 주는 열쇠였다. 새 팩에서는
    정산 입력으로 들어오되 결과를 바꾸지 못해야 한다.
    """

    def record(
        turn_no: int, kind: TopicEventKind, actor: TopicActor, evidence: str
    ) -> TopicEventRecord:
        return TopicEventRecord(
            run_id=run_id,
            turn_no=turn_no,
            rule_set_version=TopicEventLedger(run_id=run_id).rule_set_version,
            activity=TopicActivity.MUSICAL,
            kind=kind,
            actor=actor,
            evidence=evidence,
            source_message_digest=f"source-digest-{turn_no}-{kind.value}",
        )

    return TopicEventLedger(
        run_id=run_id,
        processed_turns=processed_turns,
        records=(
            record(
                1,
                TopicEventKind.PREFERENCE_DISCLOSED,
                TopicActor.CHARACTER,
                "그 공연을 좋아해요",
            ),
            record(
                1,
                TopicEventKind.OPTION_SELECTED,
                TopicActor.USER,
                "그럼 그걸로 해요",
            ),
        ),
    )


def _decide(
    character: PdfCharacter,
    chapter_id: str,
    chapter_uid: UUID,
    *,
    run_id: str,
    evidence_ledger: EvidenceLedger,
    topic_ledger: TopicEventLedger,
    cutoff: int,
):
    content = resolve_quest_chapter(SOURCE, _quest(character), chapter_uid)
    assert content.definition.chapter_key == chapter_id
    contract = content.contract
    return ChapterSettlementJudge().decide(
        contract=contract,
        state_before_proposal=RelationshipState(stage=contract.entry_stage, version=cutoff),
        evidence_ledger=evidence_ledger,
        topic_ledger=topic_ledger,
        assessed_through_turn=cutoff,
        settlement_cutoff_turn=cutoff,
        proposal_present=True,
    )


@pytest.mark.parametrize("case", ALL_CHAPTERS, ids=_chapter_ids)
def test_every_chapter_passes_on_evidence_alone(
    case: tuple[PdfCharacter, str, UUID],
) -> None:
    """공략도가 챕터 목표를 넘으면, topic 원장이 비어 있어도 PASS한다(SDD 09 §5).

    이 팩의 열다섯 챕터는 모두 `runtime.gate.affinity`를 들고 있으므로 readiness를
    긍정 턴 수가 아니라 점수로 판정한다. 카테고리마다 다른 코드를 한 번씩 쌓아
    1·2장 목표 50과 3장 목표 55를 원장 하나로 함께 넘긴다.

    topic 원장이 비었는데도 prerequisite_disclosed가 True인 것은 선행조건이 None이라
    공허하게 충족되기 때문이다. 이 팩에는 충족시킬 topic event 자체가 없다.
    """

    character, chapter_id, chapter_uid = case
    run_id = f"evidence-only-pass-{chapter_id}"
    # 8턴 중 1턴은 긍정이 아니다. 긍정으로 세어지는 것은 정확히 7건이어야 한다.
    # 같은 코드를 반복하면 novelty 감쇠가 붙으므로 카테고리마다 다른 코드를 쓴다.
    evidence_ledger = _evidence_ledger(
        run_id,
        positives=(True, True, False, True, True, True, True, True),
        reasons=(
            "RESPECTFUL_CURIOSITY",
            "EMPATHETIC_RESPONSE",
            "DISENGAGED_RESPONSE",
            "PLAYFUL_BANTER",
            "THOUGHTFUL_SELF_DISCLOSURE",
            "THOUGHTFUL_PROPOSAL",
            "SHARED_INTEREST",
            "CONSIDERATE_GESTURE",
        ),
    )

    decision = _decide(
        character,
        chapter_id,
        chapter_uid,
        run_id=run_id,
        evidence_ledger=evidence_ledger,
        topic_ledger=_empty_topic_ledger(run_id, 8),
        cutoff=8,
    )

    assert decision.outcome is ChapterOutcome.PASS
    assert decision.metrics.prerequisite_disclosed is True
    assert decision.metrics.positive_meaningful_turns == 7
    assert decision.metrics.affinity_rules_version == "affinity-rules-v1"
    assert decision.metrics.affinity_score >= decision.metrics.affinity_target
    assert decision.reason_codes == (
        "PASS_RELATIONSHIP_READINESS_MET",
        "PASS_EVIDENCE_DIVERSITY_MET",
    )
    # 긍정이 아닌 턴의 reason code는 다양성 계산에 들어오면 안 된다. DISENGAGED_RESPONSE가
    # 빠진 일곱 종이 정확히 남는 것이 그 경계다 — 포함 여부만 보면 다른 코드가 새어 들어와도
    # 통과한다.
    assert decision.metrics.distinct_positive_reasons == (
        "CONSIDERATE_GESTURE",
        "EMPATHETIC_RESPONSE",
        "PLAYFUL_BANTER",
        "RESPECTFUL_CURIOSITY",
        "SHARED_INTEREST",
        "THOUGHTFUL_PROPOSAL",
        "THOUGHTFUL_SELF_DISCLOSURE",
    )
    assert decision.completion_action is ChapterCompletionAction.ADVANCE_TO_NEXT_CHAPTER
    assert decision.target_stage is TARGET_STAGES[character.chapter_ids.index(chapter_id)]


@pytest.mark.parametrize("case", ALL_CHAPTERS, ids=_chapter_ids)
def test_every_chapter_fails_readiness_with_three_positive_turns(
    case: tuple[PdfCharacter, str, UUID],
) -> None:
    """긍정 3건이면 reason이 2종이어도 공략도가 목표에 못 미쳐 readiness FAIL이다."""

    character, chapter_id, chapter_uid = case
    run_id = f"evidence-only-short-{chapter_id}"
    evidence_ledger = _evidence_ledger(
        run_id,
        positives=(True, True, False, True),
        reasons=(
            "RESPECTFUL_CURIOSITY",
            "THOUGHTFUL_SELF_DISCLOSURE",
            "DISENGAGED_RESPONSE",
            "RESPECTFUL_CURIOSITY",
        ),
    )

    decision = _decide(
        character,
        chapter_id,
        chapter_uid,
        run_id=run_id,
        evidence_ledger=evidence_ledger,
        topic_ledger=_empty_topic_ledger(run_id, 4),
        cutoff=4,
    )

    assert decision.outcome is ChapterOutcome.FAIL
    assert decision.reason_codes == ("FAIL_RELATIONSHIP_READINESS_UNMET",)
    assert decision.required_character_act is ObjectiveAct.DEFER
    assert decision.metrics.positive_meaningful_turns == 3
    assert decision.metrics.affinity_score < decision.metrics.affinity_target
    # 선행조건이 없어 공허하게 충족되므로, 실패 원인은 오직 증거 임계치다.
    assert decision.metrics.prerequisite_disclosed is True
    assert decision.completion_action is ChapterCompletionAction.RETRY_CHAPTER
    assert decision.target_stage is None


@pytest.mark.parametrize("case", ALL_CHAPTERS, ids=_chapter_ids)
def test_every_chapter_fails_readiness_with_a_single_reason_code(
    case: tuple[PdfCharacter, str, UUID],
) -> None:
    """긍정 4건이어도 reason이 1종뿐이면 다양성 임계치에서 막힌다."""

    character, chapter_id, chapter_uid = case
    run_id = f"evidence-only-monotone-{chapter_id}"
    evidence_ledger = _evidence_ledger(
        run_id,
        positives=(True, True, True, True),
        reasons=("RESPECTFUL_CURIOSITY",) * 4,
    )

    decision = _decide(
        character,
        chapter_id,
        chapter_uid,
        run_id=run_id,
        evidence_ledger=evidence_ledger,
        topic_ledger=_empty_topic_ledger(run_id, 4),
        cutoff=4,
    )

    assert decision.outcome is ChapterOutcome.FAIL
    assert decision.reason_codes == ("FAIL_RELATIONSHIP_READINESS_UNMET",)
    assert decision.metrics.positive_meaningful_turns == 4
    assert decision.metrics.distinct_positive_reasons == ("RESPECTFUL_CURIOSITY",)
    assert decision.metrics.prerequisite_disclosed is True


@pytest.mark.parametrize("case", ALL_CHAPTERS, ids=_chapter_ids)
def test_activity_topic_events_cannot_rescue_a_below_threshold_ledger(
    case: tuple[PdfCharacter, str, UUID],
) -> None:
    """활동 선호 공개와 옵션 선택을 모두 넣어도 미달 판정은 그대로 FAIL이다."""

    character, chapter_id, chapter_uid = case
    run_id = f"activity-noise-{chapter_id}"
    evidence_ledger = _evidence_ledger(
        run_id,
        positives=(True, True, False, True),
        reasons=(
            "RESPECTFUL_CURIOSITY",
            "THOUGHTFUL_SELF_DISCLOSURE",
            "DISENGAGED_RESPONSE",
            "RESPECTFUL_CURIOSITY",
        ),
    )

    baseline = _decide(
        character,
        chapter_id,
        chapter_uid,
        run_id=run_id,
        evidence_ledger=evidence_ledger,
        topic_ledger=_empty_topic_ledger(run_id, 4),
        cutoff=4,
    )
    with_activity = _decide(
        character,
        chapter_id,
        chapter_uid,
        run_id=run_id,
        evidence_ledger=evidence_ledger,
        topic_ledger=_activity_topic_ledger(run_id, 4),
        cutoff=4,
    )

    assert with_activity.outcome is ChapterOutcome.FAIL
    assert with_activity.outcome is baseline.outcome
    assert with_activity.reason_codes == ("FAIL_RELATIONSHIP_READINESS_UNMET",)
    assert with_activity.reason_codes == baseline.reason_codes
    assert with_activity.required_character_act is baseline.required_character_act
    assert with_activity.metrics.positive_meaningful_turns == 3
    assert with_activity.target_stage is None
