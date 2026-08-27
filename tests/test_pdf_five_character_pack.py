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
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.content_cli.loader import load_data_tree, validate_tree
from relationship_quest_chat.domain.content.resolvers import (
    quest_for_character,
    resolve_persona_v5,
    resolve_quest_chapter,
)
from relationship_quest_chat.domain.relationship.models import Stage

REPO = Path(__file__).resolve().parents[1]
DATA = REPO / "data"
SOURCE = FileContentSource(DATA)

# 세 슬롯(친해지기 → 썸타기 → 고백하기)의 스테이지 체인은 다섯 캐릭터가 공유한다(§5).
# 서지안이 같은 과 동기로 시작해도 로맨스 stage 계약은 STRANGER를 유지한다(§8-7).
ENTRY_STAGES = (Stage.STRANGER, Stage.ACQUAINTANCE, Stage.FLIRTING)
TARGET_STAGES = (Stage.ACQUAINTANCE, Stage.FLIRTING, Stage.DATING)


@dataclass(frozen=True, slots=True)
class PdfCharacter:
    character_id: str
    display_name: str
    persona_revision: str
    age: int
    occupation: str
    chapter_ids: tuple[str, str, str]
    entry_stages: tuple[Stage, Stage, Stage] = ENTRY_STAGES
    target_stages: tuple[Stage, Stage, Stage] = TARGET_STAGES


PDF_CHARACTERS: tuple[PdfCharacter, ...] = (
    PdfCharacter(
        character_id="lee-seoyeon",
        display_name="이서연",
        persona_revision="lee-seoyeon-r6",
        age=27,
        occupation="서울의 작은 출판 브랜드에서 일하는 편집 디자이너",
        chapter_ids=(
            "LEE_SEOYEON_FIRST_MEETING_CAFE",
            "LEE_SEOYEON_FIRST_DATE_EXHIBITION",
            "LEE_SEOYEON_SOME_DATE_YAJANG",
        ),
    ),
    PdfCharacter(
        character_id="lee-haeun",
        display_name="이하은",
        persona_revision="lee-haeun-r2",
        age=26,
        occupation="독립서점 매입·진열 담당자",
        chapter_ids=(
            "LEE_HAEUN_REUNION_CAFE",
            "LEE_HAEUN_DATE_BOOKSTORE",
            "LEE_HAEUN_DATE_HOME",
        ),
    ),
    PdfCharacter(
        character_id="han-somin",
        display_name="한소민",
        persona_revision="han-somin-r2",
        age=27,
        occupation="인디 밴드 키보디스트 겸 프리랜서 세션 연주자",
        chapter_ids=(
            "HAN_SOMIN_FIRST_MEETING_CAFE",
            "HAN_SOMIN_DATE_PARK",
            "HAN_SOMIN_DATE_REHEARSAL_ROOM",
        ),
    ),
    PdfCharacter(
        character_id="park-sera",
        display_name="박세라",
        persona_revision="park-sera-r2",
        age=26,
        occupation="호텔 계열사를 보유한 재벌가의 후계 교육을 받는 구성원",
        chapter_ids=(
            "PARK_SERA_FIRST_MEETING_CLUB",
            "PARK_SERA_DATE_HOTEL_CAFE",
            "PARK_SERA_DATE_HOTEL_LOUNGE",
        ),
    ),
    PdfCharacter(
        character_id="seo-jian",
        display_name="서지안",
        persona_revision="seo-jian-r2",
        age=23,
        occupation="문헌정보학과 4학년",
        chapter_ids=(
            "SEO_JIAN_STUDY_LIBRARY",
            "SEO_JIAN_WALK_CAMPUS_STREET",
            "SEO_JIAN_DATE_WALK_HOME",
        ),
    ),
)

# donor 원형에서만 나오는 이름과 직업/생활 소재. 복제 저작이므로 치환을 빠뜨리면
# 새 캐릭터 텍스트에 그대로 남는다 — 그 사고를 문자열 수준에서 잡는다(§2·§8-6).
FORBIDDEN_DONOR_COPY = {
    "lee-seoyeon": ("한서윤", "뮤지컬"),
    "lee-haeun": ("홍세아", "철도 유실물센터"),
    "han-somin": ("신라희", "조명 프로그래머"),
    "park-sera": ("왕다경", "감사팀 회계사"),
    "seo-jian": ("문해원", "동물병원 야간 접수보조"),
}

CHARACTER_IDS = tuple(character.character_id for character in PDF_CHARACTERS)


def _ids(character: PdfCharacter) -> str:
    return character.character_id


def _raw_text(kind: str, revision: str) -> str:
    payload, _ = SOURCE.raw(kind, revision)
    return json.dumps(payload, ensure_ascii=False)


@pytest.mark.parametrize("character", PDF_CHARACTERS, ids=_ids)
def test_pdf_character_pack_has_three_evidence_only_chapters(character: PdfCharacter) -> None:
    """§7: 통과 조건은 terminal blocker 없음 + 긍정 meaningful 4건 + reason code 2종류뿐.

    prerequisite와 objective activity가 None이어야 한다는 것이 이 팩의 정의적 차이다 —
    legacy 챕터는 뮤지컬 선호 공개 같은 topic-ledger 선행조건을 게이트에 걸었다.
    """

    quest = quest_for_character(SOURCE, character.character_id)
    assert quest.persona_revision == character.persona_revision
    assert tuple(binding.chapter_id for binding in quest.chapters) == character.chapter_ids

    for index, chapter_id in enumerate(character.chapter_ids):
        content = resolve_quest_chapter(SOURCE, quest, chapter_id)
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

    quest = quest_for_character(SOURCE, character.character_id)
    documents: list[tuple[str, str]] = [
        (character.persona_revision, _raw_text("persona", character.persona_revision))
    ]
    # quest 자체도 검사 대상이다 — `display.tagline`이 donor 소재를 그대로 물려받기
    # 가장 쉬운 자리이고(예: "뮤지컬을 좋아하는 북 디자이너"), 카탈로그에 그대로 노출된다.
    documents.append((quest.quest_revision, _raw_text("quest", quest.quest_revision)))
    for binding in quest.chapters:
        assert binding.chapter_revision is not None, binding.chapter_id
        documents.append(
            (binding.chapter_revision, _raw_text("chapter_definition", binding.chapter_revision))
        )
        documents.append(
            (binding.profile_revision, _raw_text("relationship_profile", binding.profile_revision))
        )
        content = resolve_quest_chapter(SOURCE, quest, binding.chapter_id)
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

    seen_chapter_ids: set[str] = set()
    for character in PDF_CHARACTERS:
        quest = quest_for_character(SOURCE, character.character_id)
        assert quest.character_id == character.character_id
        assert quest.display_name == character.display_name
        assert len(quest.chapters) == 3
        for binding in quest.chapters:
            assert binding.chapter_id not in seen_chapter_ids, binding.chapter_id
            seen_chapter_ids.add(binding.chapter_id)
