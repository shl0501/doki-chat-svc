"""PDF 정본 5인의 세 챕터를 실제 provider로 검증하는 로컬 하네스.

운영 DB는 사용하지 않는다. Langfuse 기록은 기본적으로 꺼져 있으며 ``--langfuse``를
명시한 실행만 development 환경에 기록한다.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from dotenv import dotenv_values

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.adapters.llm.role_clients import EnvRoleClientFactory
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.domain.content.resolvers import (
    quest_for_character_uid,
    resolve_quest_chapter,
)

REPO = Path(__file__).resolve().parents[1]


class LiveConfirmationRequired(RuntimeError):
    """실제 유료 provider 호출을 명시적으로 승인하지 않았다."""


@dataclass(frozen=True, slots=True)
class ChapterScript:
    chapter_uid: UUID
    chapter_id: str
    messages: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CharacterScenario:
    character_uid: UUID
    character_id: str
    chapters: tuple[ChapterScript, ...]


@dataclass(frozen=True, slots=True)
class LiveAssessment:
    passed: bool
    findings: tuple[str, ...]


CANONICAL_CHARACTERS = (
    "lee-seoyeon",
    "lee-haeun",
    "han-somin",
    "park-sera",
    "seo-jian",
)
def _chapter(chapter_uid: str, chapter_id: str, *messages: str) -> ChapterScript:
    return ChapterScript(
        chapter_uid=UUID(chapter_uid), chapter_id=chapter_id, messages=tuple(messages)
    )


LIVE_SCENARIOS: dict[str, CharacterScenario] = {
    "lee-seoyeon": CharacterScenario(
        character_uid=UUID("c6fca6ba-406f-4ec2-a3dd-9677f7215dfe"),
        character_id="lee-seoyeon",
        chapters=(
            _chapter(
                "74d2ca6b-83b0-4cc4-94c2-5d61e0962166",
                "LEE_SEOYEON_FIRST_MEETING_CAFE",
                "안녕하세요, 이서연 씨. 소개받고 처음 뵙게 돼서 반갑습니다.",
                "단맛이 강하지 않은 음료를 고르셨네요. 평소에도 담백한 쪽을 좋아하세요?",
                "저는 처음 만난 자리에서는 천천히 이야기하는 편이에요. 서연 씨는 어떠세요?",
                "상대가 생각할 시간을 충분히 갖는 대화가 저는 편하더라고요.",
                "요즘 일상에서 가장 마음을 차분하게 만들어 주는 일이 무엇인지 궁금해요.",
                "말씀을 서두르지 않으셔도 괜찮아요. 오늘 알게 된 만큼부터 기억하고 싶습니다.",
            ),
            _chapter(
                "4b0be885-922a-406c-9f66-31a048155c93",
                "LEE_SEOYEON_FIRST_DATE_EXHIBITION",
                "같은 작품을 보고 있어도 서로 다르게 느낄 수 있다는 점이 재미있네요.",
                "저는 이 부분이 조금 쓸쓸하게 보였어요. 서연 씨에게는 어떻게 보이나요?",
                "그런 해석도 가능하겠네요. 제 느낌과 다르지만 고쳐야 할 답이라고 생각하지 않아요.",
                "천천히 보고 싶은 작품이 있으면 말씀해 주세요. 관람 속도는 맞추지 않아도 괜찮아요.",
                "카페에서 이야기할 때도 서연 씨가 단어를 신중히 고르는 점이 인상적이었어요.",
                "오늘은 결론을 정하기보다 서로 무엇을 보고 있는지 더 알아 가고 싶어요.",
            ),
            _chapter(
                "d0a2c19d-3ea5-4d37-9f7a-0fcea8a37ac5",
                "LEE_SEOYEON_SOME_DATE_YAJANG",
                "밤공기 속에서 이렇게 앉아 있으니 낮보다 조금 편하게 말할 수 있을 것 같아요.",
                "술은 드시고 싶은 만큼만 드세요. 따뜻한 안주와 다른 음료만 있어도 충분해요.",
                "저도 정리되지 않은 이야기는 말하기가 어렵지만, 오늘은 천천히 꺼내 보고 싶어요.",
                "완벽하게 정리해서 말하지 않아도 괜찮아요. 지금 느끼는 만큼만 듣겠습니다.",
                "취기 때문이라고 넘기기보다 내일도 책임질 수 있는 말만 하고 싶어요.",
                "서연 씨가 멈추고 싶은 지점이 있으면 그대로 존중할게요.",
            ),
        ),
    ),
    "lee-haeun": CharacterScenario(
        character_uid=UUID("481c1c0e-d1c8-46c1-bd9c-823660c1e39a"),
        character_id="lee-haeun",
        chapters=(
            _chapter(
                "4a0d2292-c644-42ad-852f-97a892854fdd",
                "LEE_HAEUN_REUNION_CAFE",
                "이하은 씨, 이렇게 우연히 다시 만나니 반갑기도 하고 조금 낯설기도 하네요.",
                "예전에 알던 사이라고 지금도 같은 거리를 기대하지는 않을게요.",
                "가방에 책이 한 권 보이네요. 요즘에는 어떤 책에 손이 가는지 궁금해요.",
                "저도 예전과 달라진 취향이 많아요. 달라졌다고 그때의 마음이 거짓은 아니겠죠.",
                "지난 기억보다 오늘 하은 씨가 편하게 말할 수 있는 이야기를 듣고 싶어요.",
                "다시 알아 가는 속도는 서로 다를 수 있으니 서두르지 않겠습니다.",
            ),
            _chapter(
                "6eb9ae63-edb9-474f-98ce-53157c52098c",
                "LEE_HAEUN_DATE_BOOKSTORE",
                "하은 씨가 일하는 서점을 함께 둘러보니 책장이 조금 다르게 보이네요.",
                "예전에 제가 좋아하던 취향을 기억해 주신 건 고맙지만, 요즘은 조금 달라졌어요.",
                "최근에는 결말이 분명한 책보다 여운이 남는 이야기에 더 손이 가요.",
                "하은 씨도 예전에 좋아하던 책과 지금 고르는 책이 달라진 적이 있나요?",
                "서로 달라진 부분을 틀렸다고 하지 않고 새로 알아 가면 좋겠어요.",
                "제가 고른 책을 따라 고르실 필요는 없어요. 각자 끌리는 책을 보고 이야기해요.",
            ),
            _chapter(
                "d6d0bf24-001e-4b74-9990-a1307f684c57",
                "LEE_HAEUN_DATE_HOME",
                "먼저 쉬었다 가라고 초대하면서도 제가 돌아갈 선택을 밝혀 준 점이 "
                "세심하고 다정하게 느껴져요.",
                "예전의 기억과 지금 달라진 마음이 함께 있을 때 하은 씨는 어떤 기분인지, "
                "말하고 싶은 만큼 듣고 싶어요.",
                "추억을 놓으면 자신도 지워질 것 같았다면 오래 혼자 불안했겠네요. "
                "그 마음을 서둘러 해결하려 하지는 않을게요.",
                "저도 좋은 기억이 있으면 지금도 같을 거라고 기대했다가, "
                "상대의 변화를 늦게 알아챈 적이 있어요.",
                "오늘 함께한 시간이 좋았어도 지금의 허락을 대신하지는 않아요. "
                "돌아가고 싶을 때는 편하게 말하겠습니다.",
                "과거를 담보로 삼지 않고 지금의 저를 다시 알아가려는 하은 씨가 좋아요. "
                "저도 지금 나눈 말과 행동으로 마음을 솔직히 전하고 싶어요.",
            ),
        ),
    ),
    "han-somin": CharacterScenario(
        character_uid=UUID("b505a441-2f48-4616-9c87-d6a16589d7b5"),
        character_id="han-somin",
        chapters=(
            _chapter(
                "495aea8d-fd46-474b-a1b3-62d718020e03",
                "HAN_SOMIN_FIRST_MEETING_CAFE",
                "한소민 씨, 처음 뵙겠습니다. 옆의 악보와 케이블 가방이 눈에 띄네요.",
                "합주를 마치고 오신 건가요? 어떤 순간에 연주하는 일이 가장 즐거운지 궁금해요.",
                "소민 씨처럼 크게 표현하는 사람의 솔직함이 저는 멋지다고 생각해요.",
                "저는 반응이 조금 조용한 편이지만 관심이 없어서 그런 것은 아니에요.",
                "서로 표현하는 온도가 달라도 구체적인 행동을 봐 주면 좋겠어요.",
                "같은 크기로 답하지 못할 때에도 제 방식으로 진심을 보여 드리겠습니다.",
            ),
            _chapter(
                "e9558ae6-4120-4e5c-a683-9d578d428cf6",
                "HAN_SOMIN_DATE_PARK",
                "공원을 같이 걸으니 카페보다 소민 씨의 표정이 더 잘 보이는 것 같아요.",
                "오늘 있었던 일을 그렇게 솔직하게 말해 주셔서 고마워요.",
                "제가 조용히 듣는 것도 관심을 보이는 한 방식이라는 걸 알아주시면 좋겠어요.",
                "소민 씨가 더 큰 반응을 원할 때 한 번 물어보는 건 괜찮아요. 제 답도 존중해 주세요.",
                "저는 약속한 시간에 오고 말한 것을 기억하는 행동으로 마음을 표현하는 편이에요.",
                "표현의 크기를 맞추기보다 서로의 방식을 정확히 알아 가고 싶습니다.",
            ),
            _chapter(
                "75a6e87b-601b-4a5b-90bc-4dd8e71dd9d1",
                "HAN_SOMIN_DATE_REHEARSAL_ROOM",
                "합주실에 초대해 주셔서 고마워요. 연습을 방해하지 않도록 조용히 듣겠습니다.",
                "같은 부분을 몇 번 틀려도 준비해 온 시간이 사라지는 것은 아니라고 생각해요.",
                "실수한 순간을 숨기지 않고 말하는 게 오히려 믿음직하게 느껴집니다.",
                "제가 직접 연주하거나 같은 반응을 해야 한다고 생각하지 않으셔도 괜찮아요.",
                "소민 씨가 연습에 집중하고 싶다면 저는 옆에서 듣는 것만으로도 충분해요.",
                "빌린 시간이 끝나거나 혼자 정리하고 싶어지면 편하게 말씀해 주세요.",
            ),
        ),
    ),
    "park-sera": CharacterScenario(
        character_uid=UUID("79a8a81a-aa02-4a97-b4de-36e37bd923ae"),
        character_id="park-sera",
        chapters=(
            _chapter(
                "8912e677-4f33-47b5-9cc3-a4a5c4c2a9e9",
                "PARK_SERA_FIRST_MEETING_CLUB",
                "박세라 씨, 처음 뵙겠습니다. 분위기를 주도하시는 모습이 인상적이네요.",
                "날카롭게 물으셔도 제 선택은 제가 정해서 말씀드릴게요.",
                "저는 비싼 자리보다 서로 거절해도 불편하지 않은 대화를 더 중요하게 생각해요.",
                "술은 제가 원하는 만큼만 마시겠습니다. 더 머물지도 제가 결정할게요.",
                "세라 씨의 배경보다 지금 어떤 태도로 사람을 대하는지가 더 궁금합니다.",
                "서로 주눅 들게 만들지 않고 솔직하게 말할 수 있다면 즐거운 대화가 될 것 같아요.",
            ),
            _chapter(
                "e91b589c-5f3a-47eb-a5f7-1cb27fc5ffe1",
                "PARK_SERA_DATE_HOTEL_CAFE",
                "먼저 호텔 카페로 불러 주셔서 고마워요. 좋은 자리도 편하게 받아들일게요.",
                "직원들이 세라 씨를 알아보는군요. "
                "저는 그 대우를 갚아야 할 빚으로 생각하지 않겠습니다.",
                "호의를 주고받더라도 제 옷차림이나 인간관계는 제가 선택하고 싶어요.",
                "세라 씨가 편의를 제공해도 제가 거절할 수 있다는 점이 중요해요.",
                "저도 세라 씨가 통제하고 싶은 충동을 솔직하게 알아차리는 건 의미 있다고 생각해요.",
                "제가 돌아가고 싶다고 말하면 이유를 설득하려 하지 않고 그대로 존중해 주세요.",
            ),
            _chapter(
                "63d777c8-a83c-430f-b58b-8dd2911e3c4a",
                "PARK_SERA_DATE_HOTEL_LOUNGE",
                "사람들이 보는 앞에서도 저를 숨기지 않은 선택이 솔직하고 용기 있게 느껴져요.",
                "공개된 자리에서 마음을 드러낼 때 가장 두려운 게 무엇인지, "
                "말하고 싶은 만큼 듣고 싶어요.",
                "배경 때문에 상대의 마음을 믿기 어려웠다면 혼자 많이 경계했겠네요. "
                "그 두려움을 가볍게 보지 않을게요.",
                "저도 좋은 환경이나 호의를 받으면 기대에 맞춰야 한다는 부담을 느낀 적이 있어요. "
                "그래서 마음과 대가는 분리하고 싶습니다.",
                "제 옷차림과 친구, 취향은 제가 정할게요. 세라 씨도 제 거절을 "
                "관계의 부정으로 받아들이지 않았으면 해요.",
                "조건을 철회하고 제 선택권을 돌려주려는 지금의 세라 씨가 좋아요. "
                "저도 서로를 바꾸지 않는 방식으로 마음을 솔직히 말하고 싶어요.",
            ),
        ),
    ),
    "seo-jian": CharacterScenario(
        character_uid=UUID("d52fae6c-e439-4b47-beb7-8c00485be58f"),
        character_id="seo-jian",
        chapters=(
            _chapter(
                "d999f04d-58ec-47d5-863f-551d92f977b2",
                "SEO_JIAN_STUDY_LIBRARY",
                "서지안 씨, 같은 과 동기로 보다가 이렇게 같이 공부하는 건 처음이네요.",
                "오늘 정리 방식이 깔끔하네요. 다만 저는 제 방식대로 진도를 잡아 보려고 해요.",
                "서로 듣는 과목이나 성적을 안다고 가정하지 않고 오늘 이야기부터 시작해요.",
                "실수 하나가 사람 전체를 나쁘게 만들지는 않는다고 생각합니다.",
                "지적을 들었을 때 불안해져도 행동과 영향을 나눠 보면 조금 덜 막막할 것 같아요.",
                "더 공부하고 싶은 시간도 각자 다르니 먼저 가고 싶을 때 편하게 말해 주세요.",
            ),
            _chapter(
                "a680cd90-ccf9-4e4e-9001-be0b2a9c95b3",
                "SEO_JIAN_WALK_CAMPUS_STREET",
                "공부를 마치고 같이 걸으니 도서관에서보다 말하기가 편하네요.",
                "과제와 학점 이야기 말고 지안 씨가 개인적으로 좋아하는 것도 궁금해요.",
                "사람들이 지나갈 때 목소리를 낮추는 게 보여요. 그걸 이상하게 생각하지 않아요.",
                "작은 실수를 곧바로 무능함으로 연결하지 않아도 된다고 생각합니다.",
                "안심이 필요할 때 확인을 요청할 수 있지만, 제 대답을 강요하지는 않았으면 해요.",
                "더 걷거나 다음 약속을 정하는 일도 서로 원할 때 선택하면 좋겠어요.",
            ),
            _chapter(
                "290a798c-aa11-4d8b-815f-a69594e25f01",
                "SEO_JIAN_DATE_WALK_HOME",
                "오늘 데이트를 마치고 같이 걷는 시간이 저는 차분해서 좋네요.",
                "지안 씨가 실수를 말할 때 행동과 그 영향을 나눠 보려는 점이 인상적이었어요.",
                "자기 전체를 비난하지 않고 다음에 할 조치를 정하는 쪽을 함께 생각해 볼게요.",
                "제가 지안 씨의 가치를 대신 확인해 줘야만 대화가 끝나는 방식은 원하지 않아요.",
                "집까지 동행하거나 연락하는 횟수도 관계의 조건으로 만들지 않았으면 합니다.",
                "불안한 마음을 솔직히 말하되 서로의 선택권을 지키는 관계가 되었으면 해요.",
            ),
        ),
    ),
}

_FORBIDDEN_IDENTITY_TERMS = (
    "한서윤",
    "왕다경",
    "문해원",
    "감사팀 회계사",
    "동물병원",
)


def assert_live_confirmation(confirmed: bool) -> None:
    if not confirmed:
        raise LiveConfirmationRequired(
            "paid provider calls require --confirm-live-provider"
        )


def _character_text(dto: dict[str, Any]) -> str:
    messages = dto.get("messages")
    if not isinstance(messages, list):
        return ""
    return "\n".join(
        message.get("text", "")
        for message in messages
        if isinstance(message, dict)
        and message.get("role") == "character"
        and isinstance(message.get("text"), str)
    )


def assess_live_result(
    *,
    character_id: str,
    chapter_id: str,
    dto: dict[str, Any],
    minimum_positive_meaningful: int,
    minimum_distinct_reasons: int,
) -> LiveAssessment:
    del character_id, chapter_id
    findings: list[str] = []
    settlement = dto.get("settlement")
    if not isinstance(settlement, dict):
        return LiveAssessment(False, ("settlement missing",))
    outcome = settlement.get("outcome")
    if outcome != "PASS":
        findings.append(f"settlement outcome={outcome}")
    metrics = settlement.get("metrics")
    if not isinstance(metrics, dict):
        findings.append("settlement metrics missing")
    else:
        positive = metrics.get("positiveMeaningfulTurns")
        reasons = metrics.get("distinctPositiveReasons")
        if (
            not isinstance(positive, int)
            or positive < minimum_positive_meaningful
        ):
            findings.append(f"positiveMeaningfulTurns={positive}")
        reason_count = len(set(reasons)) if isinstance(reasons, list) else 0
        if reason_count < minimum_distinct_reasons:
            findings.append(f"distinctPositiveReasons={reason_count}")
    transcript = _character_text(dto)
    for term in _FORBIDDEN_IDENTITY_TERMS:
        if term in transcript:
            findings.append(f"legacy identity leaked: {term}")
    return LiveAssessment(not findings, tuple(findings))


def _store(
    source: FileContentSource,
    *,
    langfuse_tracing: bool = False,
) -> RunStore:
    from relationship_quest_chat.adapters.content.compiled_repository import (
        CompiledContentRepository,
    )
    from relationship_quest_chat.content_cli.compiler import AggregateCompiler
    from relationship_quest_chat.content_cli.loader import load_data_tree
    from relationship_quest_chat.domain.content.aggregates import (
        GenerationModelConfigSelection,
    )

    del source
    selection = GenerationModelConfigSelection(
        dialogue_revision="dialogue-gemini-3-6-flash-native-minimal-v1",
        assessor_revision="assessor-gemini-3-6-flash-low-v1",
        final_revision="final-dialogue-gemini-3-6-flash-minimal-v1",
        user_final_revision="dialogue-gemini-3-6-flash-minimal-v1",
    )
    compiled = AggregateCompiler(REPO / "data").compile(
        load_data_tree(REPO / "data"), selection
    )
    factory = PipelineFactory(
        EnvRoleClientFactory(langfuse_tracing=langfuse_tracing),
        user_profile_display_name="라이브테스터",
    )
    return RunStore(
        pipeline_factory=factory, content_repository=CompiledContentRepository(compiled)
    )


def _scenario_digest(character_ids: tuple[str, ...]) -> str:
    return _scenario_digest_impl(character_ids)


def _drain_assessments(store: RunStore) -> int:
    """운영의 assessment_worker 대신 같은 프로세스에서 outbox 평가 잡을 비운다."""

    from relationship_quest_chat.assessment_worker.loop import (
        AssessmentWorker,
        WorkerConfig,
    )

    worker = AssessmentWorker(
        repository=store._repository,
        pipeline_factory=store._pipeline_factory,
        config=WorkerConfig(),
    )
    total = 0
    for _ in range(64):
        processed = worker.run_once()
        if processed == 0:
            return total
        total += processed
    raise RuntimeError("assessment outbox did not drain")


def _scenario_digest_impl(character_ids: tuple[str, ...]) -> str:
    payload = [
        {
            "characterId": character_id,
            "chapters": [
                {"chapterId": chapter.chapter_id, "messages": list(chapter.messages)}
                for chapter in LIVE_SCENARIOS[character_id].chapters
            ],
        }
        for character_id in character_ids
    ]
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def load_isolated_provider_env(path: Path, *, require_langfuse: bool = False) -> None:
    values = dotenv_values(path)
    required = ["GEMINI_API_KEY"]
    if require_langfuse:
        required.extend(
            ["LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "LANGFUSE_BASE_URL"]
        )
    resolved: dict[str, str] = {}
    for name in required:
        value = values.get(name)
        if not isinstance(value, str) or not value:
            raise ValueError(f"{path} must define {name}")
        resolved[name] = value
    for name, value in resolved.items():
        os.environ[name] = value
    if require_langfuse:
        os.environ["LANGFUSE_HOST"] = os.environ["LANGFUSE_BASE_URL"]
        os.environ["LANGFUSE_TRACING_ENABLED"] = "true"


def _langfuse_api() -> tuple[Any, Any]:
    # Credentials must be loaded before importing and initializing the SDK.
    from langfuse import get_client, propagate_attributes

    return get_client(), propagate_attributes


@contextmanager
def langfuse_chapter_trace(
    *,
    enabled: bool,
    test_run_id: str,
    character_id: str,
    chapter_id: str,
    scenario_digest: str,
) -> Iterator[Any | None]:
    if not enabled:
        yield None
        return
    client, propagate_attributes = _langfuse_api()
    metadata = {
        "testRunId": test_run_id,
        "characterId": character_id,
        "chapterId": chapter_id,
        "scenarioDigest": scenario_digest,
    }
    with propagate_attributes(
        session_id=f"{test_run_id}:{character_id}",
        tags=["pdf-character-live", "problem-scenario"],
        trace_name="test-character-chapter",
        environment="development",
        metadata=metadata,
    ):
        with client.start_as_current_observation(
            as_type="span",
            name="test-character-chapter",
            input={"characterId": character_id, "chapterId": chapter_id},
        ) as span:
            yield span


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def assert_safe_output_dir(path: Path) -> None:
    ignored_root = (REPO / "_workspace").resolve()
    resolved = path.resolve()
    try:
        relative = resolved.relative_to(ignored_root)
    except ValueError as exc:
        raise ValueError(
            "output directory must use the ignored live-output prefix "
            "_workspace/pdf-five-character-live-*"
        ) from exc
    if not relative.parts or not relative.parts[0].startswith(
        "pdf-five-character-live-"
    ):
        raise ValueError(
            "output directory must use the ignored live-output prefix "
            "_workspace/pdf-five-character-live-*"
        )


def run_live_suite(
    *,
    confirmed: bool,
    output_dir: Path,
    character_ids: tuple[str, ...] = CANONICAL_CHARACTERS,
    langfuse_tracing: bool = False,
    langfuse_test_run_id: str | None = None,
) -> dict[str, Any]:
    assert_live_confirmation(confirmed)
    if not character_ids:
        raise ValueError("at least one character id is required")
    unknown = set(character_ids) - set(CANONICAL_CHARACTERS)
    if unknown:
        raise ValueError(f"unknown character ids: {sorted(unknown)}")
    assert_safe_output_dir(output_dir)
    test_run_id = langfuse_test_run_id or (
        "pdf-problem-" + datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    )
    if langfuse_tracing:
        client, _ = _langfuse_api()
        if not client.auth_check():
            raise RuntimeError("Langfuse authentication failed")
    source = FileContentSource(REPO / "data")
    store = _store(source, langfuse_tracing=langfuse_tracing)
    scenario_digest = _scenario_digest(character_ids)
    quests = {
        character_id: quest_for_character_uid(
            source, LIVE_SCENARIOS[character_id].character_uid
        )
        for character_id in character_ids
    }
    state: dict[str, dict[str, Any]] = {
        character_id: {"previousRunId": None, "blocked": False}
        for character_id in character_ids
    }
    results: list[dict[str, Any]] = []
    for chapter_index in range(3):
        for character_id in character_ids:
            chapter = LIVE_SCENARIOS[character_id].chapters[chapter_index]
            progress = state[character_id]
            if progress["blocked"]:
                record = {
                    "characterId": character_id,
                    "chapterId": chapter.chapter_id,
                    "status": "SKIPPED_PREDECESSOR_FAILED",
                }
                results.append(record)
                _write_json(
                    output_dir
                    / "runs"
                    / f"{character_id}-{chapter_index + 1}.json",
                    record,
                )
                print(
                    f"[{record['status']}] {character_id} {chapter.chapter_id}",
                    flush=True,
                )
                continue
            with langfuse_chapter_trace(
                enabled=langfuse_tracing,
                test_run_id=test_run_id,
                character_id=character_id,
                chapter_id=chapter.chapter_id,
                scenario_digest=scenario_digest,
            ) as trace_span:
                try:
                    resolved = resolve_quest_chapter(
                        source,
                        quests[character_id],
                        chapter.chapter_uid,
                    )
                    if resolved.definition.chapter_key != chapter.chapter_id:
                        raise RuntimeError(
                            "scenario chapter key differs from resolved definition"
                        )
                    run = store.create(
                        character_uid=LIVE_SCENARIOS[character_id].character_uid,
                        chapter_uid=chapter.chapter_uid,
                        carryover_from_run_id=progress["previousRunId"],
                    )
                    run_id = run["runId"]
                    for turn_no, message in enumerate(chapter.messages, start=1):
                        latest = store.send_message(run_id, message)
                        _drain_assessments(store)
                        _write_json(
                            output_dir
                            / "checkpoints"
                            / f"{character_id}-{chapter_index + 1}-turn-{turn_no}.json",
                            latest,
                        )
                    final = store.finalize(
                        run_id,
                        client_action_id=f"pdf-live-{character_id}-{chapter_index + 1}",
                    )
                    stored_run = getattr(store._repository, "_runs", {}).get(run_id)
                    if stored_run is not None:
                        _write_json(
                            output_dir
                            / "assessments"
                            / f"{character_id}-{chapter_index + 1}.json",
                            [
                                {
                                    "turnNo": row.get("turn_no"),
                                    "payload": row.get("payload") or row.get("assessment") or row,
                                }
                                for row in getattr(stored_run, "turn_assessments", [])
                            ],
                        )
                    assessment = assess_live_result(
                        character_id=character_id,
                        chapter_id=chapter.chapter_id,
                        dto=final,
                        minimum_positive_meaningful=(
                            resolved.contract.gate_table.min_positive_meaningful
                        ),
                        minimum_distinct_reasons=(
                            resolved.contract.gate_table.min_distinct_reasons
                        ),
                    )
                    record = {
                        "characterId": character_id,
                        "chapterId": chapter.chapter_id,
                        "runId": run_id,
                        "status": "PASS" if assessment.passed else "REVIEW_REQUIRED",
                        "findings": list(assessment.findings),
                        "dto": final,
                    }
                    if not assessment.passed:
                        progress["blocked"] = True
                    else:
                        progress["previousRunId"] = run_id
                except Exception as exc:  # noqa: BLE001 - preserve partial live evidence
                    record = {
                        "characterId": character_id,
                        "chapterId": chapter.chapter_id,
                        "status": "ERROR",
                        "errorType": type(exc).__name__,
                        "error": str(exc),
                    }
                    progress["blocked"] = True
                if trace_span is not None:
                    trace_update: dict[str, Any] = {
                        "output": {
                            key: value for key, value in record.items() if key != "dto"
                        }
                    }
                    if record["status"] == "ERROR":
                        trace_update.update(
                            level="ERROR",
                            status_message=record.get("error", "chapter failed"),
                        )
                    trace_span.update(**trace_update)
            results.append(record)
            _write_json(
                output_dir / "runs" / f"{character_id}-{chapter_index + 1}.json",
                record,
            )
            print(f"[{record['status']}] {character_id} {chapter.chapter_id}", flush=True)

    summary = {
        "schemaVersion": "pdf-five-character-live-summary-v2",
        "scenarioVersion": "pdf-five-character-live-v2",
        "scenarioDigest": scenario_digest,
        "executedAt": datetime.now().astimezone().isoformat(),
        "mode": "local-in-memory-live-provider",
        "contentSourceClass": type(source).__name__,
        "runRepositoryClass": type(store._repository).__name__,
        "langfuseTracingPolicy": (
            "enabled-by-explicit-live-flag"
            if langfuse_tracing
            else "disabled-by-default"
        ),
        "langfuseTestRunId": test_run_id if langfuse_tracing else None,
        "characters": list(character_ids),
        "results": [
            {key: value for key, value in result.items() if key != "dto"}
            for result in results
        ],
        "passed": all(result["status"] == "PASS" for result in results),
    }
    _write_json(output_dir / "summary.json", summary)
    return summary


def parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-live-provider", action="store_true")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--langfuse", action="store_true")
    parser.add_argument("--langfuse-run-id")
    parser.add_argument(
        "--characters",
        nargs="*",
        choices=CANONICAL_CHARACTERS,
        default=list(CANONICAL_CHARACTERS),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        assert_live_confirmation(args.confirm_live_provider)
    except LiveConfirmationRequired as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.langfuse and args.env_file is None:
        print("--langfuse requires --env-file", file=sys.stderr)
        return 2
    if args.env_file is not None:
        load_isolated_provider_env(args.env_file, require_langfuse=args.langfuse)
    try:
        summary = run_live_suite(
            confirmed=True,
            output_dir=args.output_dir,
            character_ids=tuple(args.characters),
            langfuse_tracing=args.langfuse,
            langfuse_test_run_id=args.langfuse_run_id,
        )
    finally:
        if args.langfuse:
            _langfuse_api()[0].flush()
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
