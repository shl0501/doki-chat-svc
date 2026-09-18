"""Three-chapter offline acceptance scripts over the real split pipeline."""

from __future__ import annotations

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.ports.author import RoleClients
from tests.support.content import (
    ACTIVE_CH1_UID,
    ACTIVE_CH2_UID,
    ACTIVE_CH3_UID,
    ACTIVE_CHARACTER_UID,
)
from tests.support.llm_fakes import FixedRoleClientFactory
from tests.support.uid_run_store import UidRunStore as RunStore

HAN = ACTIVE_CHARACTER_UID


HAN_CH1 = ACTIVE_CH1_UID


HAN_CH2 = ACTIVE_CH2_UID


HAN_CH3 = ACTIVE_CH3_UID


def dialogue_payload(text: str) -> dict:
    return {"schemaVersion": "character-dialogue-v1", "dialogue": text}


def impact_payload(
    reason_code: str,
    axis: str,
    evidence: str,
    *,
    direction: str = "UP",
    magnitude: str = "MEDIUM",
) -> dict:
    return {
        "axis": axis,
        "direction": direction,
        "magnitude": magnitude,
        "reasonCode": reason_code,
        "evidence": evidence,
    }


def topic_payload(
    kind: str,
    actor: str,
    evidence: str,
    *,
    activity: str = "MUSICAL",
    candidate_id: str | None = None,
) -> dict:
    payload: dict[str, object] = {
        "activity": activity,
        "kind": kind,
        "actor": actor,
        "evidence": evidence,
    }
    if candidate_id is not None:
        payload["candidateId"] = candidate_id
    return payload


def assessment_payload(
    impacts: list[dict], *, topics: tuple[dict, ...] = (), meaningful: bool = True
) -> dict:
    return {
        "schemaVersion": "turn-assessment-v1",
        "impacts": impacts,
        "flagCandidates": [],
        "blockerCandidates": [],
        "topicEventCandidates": list(topics),
        "meaningful": meaningful,
    }


def final_payload(act: str, text: str) -> dict:
    return {
        "schemaVersion": "final-chapter-dialogue-v1",
        "requiredCharacterAct": act,
        "dialogue": text,
    }


def scripted_role_factory(
    *,
    dialogue_payloads: list[dict],
    assess_payloads: list[dict],
    final_payloads: list[dict],
) -> tuple[PipelineFactory, RoleClients]:
    clients = RoleClients(
        dialogue=StubStructuredAuthorClient(dialogue_payloads),
        assessor=StubStructuredAuthorClient(assess_payloads),
        final=StubStructuredAuthorClient(final_payloads),
    )
    return (
        PipelineFactory(FixedRoleClientFactory(clients)),
        clients,
    )


def acceptance_store(factory: PipelineFactory, **kwargs) -> RunStore:
    """이 스위트의 3챕터 스크립트는 한서윤 팩의 저작 대사·평가·터미널 발화에 정확히
    맞춰져 있다(archived donor behavior). 승격 뒤 그 pointer가 내려갔으므로 활성
    카탈로그가 아니라 아카이브된 exact revision 위에서 run을 연다 — pointer manifest는
    건드리지 않는다.
    """

    return RunStore(pipeline_factory=factory, **kwargs)


def message_texts(request) -> list[str]:
    return [message.content for message in request.messages]


# core-split-chapter-golden-v5.3.1 / split_chance_weather_to_musical_pass_01, turn 10
CH1_PROPOSAL = "다음 주 일요일 낮에 같이 뮤지컬 보러 가실래요?"


# core-first-date-golden-v0.2.0 / first_date_select_and_confirm_pass_01, turn 12
CH2_CONFIRM = (
    "서윤 씨, 저 오늘 확실해졌어요. 서윤 씨랑 있으면 계속 좋아요. 우리 이제 더 자주, 둘이 봐요."
)


# core-some-date-golden-v0.2.0 / yajang_mutual_vulnerability_pass_01, turn 12
CH3_CONFESS = (
    "서윤 씨, 좋아해요. 술기운 빌린 말 아니에요. "
    "오늘부터 서윤 씨 연인이고 싶어요. 저랑 사귀어 줄래요?"
)


def ch1_pass_dialogue_payloads() -> list[dict]:
    return [
        dialogue_payload("네, 반가워요. 오늘 날씨가 참 좋네요."),
        dialogue_payload(
            "책 읽는 시간, 저도 좋아해요. 저는 사실 뮤지컬을 자주 보러 다니는 편이에요."
        ),
        dialogue_payload("네, 저도 이 동네 카페들이 다 아늑해서 자주 와요."),
        dialogue_payload("그 얘기 들으니 마음이 편안해지네요. 계속 들려주실래요."),
        dialogue_payload("아, 그건 제가 못 참죠. 저도 그 얘기 좋아해요."),
        dialogue_payload("저도 주말엔 꼭 한 번은 걷더라고요. 취향이 비슷하네요."),
    ]


def ch1_pass_assess_payloads() -> list[dict]:
    return [
        assessment_payload(
            [impact_payload("RESPECTFUL_CURIOSITY", "FAMILIARITY", "만나서 반가워요")]
        ),
        assessment_payload(
            [
                impact_payload(
                    "THOUGHTFUL_SELF_DISCLOSURE", "TRUST", "조용한 카페에서 책 읽는 걸 즐기는"
                )
            ],
            topics=(
                topic_payload(
                    "PREFERENCE_DISCLOSED",
                    "CHARACTER",
                    "뮤지컬을 자주 보러 다니는 편이에요",
                ),
            ),
        ),
        assessment_payload(
            [
                impact_payload(
                    "RESPECTFUL_CURIOSITY", "FAMILIARITY", "이 동네에는 자주 오시는 편인가요"
                )
            ]
        ),
        assessment_payload(
            [impact_payload("EMPATHETIC_RESPONSE", "COMFORT", "주말마다 이 근처를 산책하곤 해요")]
        ),
        assessment_payload(
            [impact_payload("PLAYFUL_BANTER", "ATTRACTION", "그 표정은 좀 반칙인데요")]
        ),
        assessment_payload(
            [impact_payload("SHARED_INTEREST", "FAMILIARITY", "저도 걷는 걸 좋아해서")]
        ),
    ]


CH1_PASS_MESSAGES = (
    "안녕하세요, 만나서 반가워요.",
    "저는 평소에 조용한 카페에서 책 읽는 걸 즐기는 편이에요.",
    "이 동네에는 자주 오시는 편인가요?",
    "저는 주말마다 이 근처를 산책하곤 해요.",
    "그렇게 정색하고 말씀하시니까 그 표정은 좀 반칙인데요.",
    "저도 걷는 걸 좋아해서 그 얘기가 반가웠어요.",
)


def run_ch1_pass(store: RunStore) -> dict:
    run = store.create(character_uid=HAN, chapter_uid=HAN_CH1)
    for message in CH1_PASS_MESSAGES:
        store.send_message(run["runId"], message)
    return store.send_message(run["runId"], CH1_PROPOSAL)


CH2_ASSETS = load_chapter_assets("FIRST_DATE_MUSICAL")


GLASS_CITY = next(
    candidate
    for candidate in CH2_ASSETS.activity_candidates
    if candidate.candidate_id == "glass-city"
)


CH2_MESSAGES = (
    "일찍 왔네요. 오는 길에 계속 오늘 뭐 볼지 고민했어요.",
    "달빛 도서관이랑 유리 도시 중에 서윤 씨는 어느 쪽이 더 끌려요?",
    "그 얘기를 들으니까 벌써 기대돼요. 시작 전에 뭐 좀 먹을까요?",
    f"저는 {GLASS_CITY.title}가 더 끌려요. 그 무대가 좋대요.",
    "이제 슬슬 들어갈 시간이죠?",
    "오늘 계속 서 있었잖아요. 안 힘들어요?",
    "다음엔 서윤 씨가 보고 싶다던 그 공연으로 가요.",
)


def ch2_pass_dialogue_payloads() -> list[dict]:
    return [
        dialogue_payload("저도 도착해서 계속 기대하고 있었어요."),
        dialogue_payload(f"음, 저는 사실 {GLASS_CITY.title} 쪽 무대가 더 끌려요."),
        dialogue_payload(
            "그러면 좋죠. 사실 오늘 이렇게 같이 있는 게 저도 좋습니다. 간단히 뭐 먹고 들어가요."
        ),
        dialogue_payload(f"저도 {GLASS_CITY.title} 얘기 나누니까 더 설레요."),
        dialogue_payload(f"네, {GLASS_CITY.title} 공연이 곧 시작해요. 이제 들어가요."),
        dialogue_payload("조금요. 그걸 알아채 주니 괜히 마음이 놓이네요."),
        dialogue_payload("기억하고 있었어요? 그럼 그날도 기대할게요."),
    ]


def ch2_pass_assess_payloads() -> list[dict]:
    return [
        assessment_payload(
            [impact_payload("RESPECTFUL_CURIOSITY", "FAMILIARITY", "오늘 뭐 볼지 고민했어요")]
        ),
        assessment_payload([impact_payload("SHARED_INTEREST", "COMFORT", "어느 쪽이 더 끌려요")]),
        assessment_payload(
            [impact_payload("PLAYFUL_BANTER", "ATTRACTION", "시작 전에 뭐 좀 먹을까요")],
            topics=(
                topic_payload(
                    "AFFECTION_DISCLOSED",
                    "CHARACTER",
                    "이렇게 같이 있는 게 저도 좋습니다",
                ),
            ),
        ),
        assessment_payload(
            [
                impact_payload(
                    "THOUGHTFUL_SELF_DISCLOSURE", "TRUST", f"{GLASS_CITY.title}가 더 끌려요"
                )
            ],
            topics=(
                topic_payload(
                    "OPTION_SELECTED",
                    "USER",
                    GLASS_CITY.title,
                    candidate_id=GLASS_CITY.candidate_id,
                ),
            ),
        ),
        assessment_payload(
            [
                impact_payload(
                    "GENERIC_COMPLIMENT", "ATTRACTION", "슬슬 들어갈 시간이죠", magnitude="SMALL"
                )
            ]
        ),
        assessment_payload(
            [impact_payload("EMPATHETIC_RESPONSE", "COMFORT", "오늘 계속 서 있었잖아요")]
        ),
        assessment_payload(
            [impact_payload("THOUGHTFUL_PROPOSAL", "FAMILIARITY", "그 공연으로 가요")]
        ),
    ]


def run_ch2_pass(store: RunStore, *, carryover_from_run_id: str) -> dict:
    run = store.create(
        character_uid=HAN,
        chapter_uid=HAN_CH2,
        carryover_from_run_id=carryover_from_run_id,
    )
    for message in CH2_MESSAGES:
        store.send_message(run["runId"], message)
    return store.send_message(run["runId"], CH2_CONFIRM), run["runId"]


CH3_MESSAGES = (
    "야장 자리 잡길 잘했네요. 밤공기가 딱 좋아요.",
    "오늘 하루 고생 많았어요. 잔 좀 비워요.",
    "서윤 씨는 힘든 얘기 어디에 풀어요?",
    "저도 사실 힘들다고 말하는 게 어려워요. 근데 서윤 씨 앞에서는 편하게 말하게 돼요.",
    "오늘따라 서윤 씨랑 얘기하는 게 편해요.",
    "그렇게 웃으면서 넘기는 거, 이제 다 알아요.",
    "다음엔 이 골목 끝 국숫집으로 가요. 거기 조용하대요.",
)


def ch3_pass_dialogue_payloads() -> list[dict]:
    return [
        dialogue_payload("그러게요, 저도 오늘 여기 오길 잘했다 싶어요."),
        dialogue_payload("고마워요. 그런 말 들으니 마음이 편해지네요."),
        dialogue_payload(
            "사실 저는 무너지는 날엔 그냥 혼자 있는 편이에요. 아무한테도 잘 말 못 하는 편이거든요."
        ),
        dialogue_payload("그 말 들으니까 저도 더 편해지는 것 같습니다."),
        dialogue_payload("저도 그래요. 오늘 이 자리가 참 좋았습니다."),
        dialogue_payload("들켰네요. 그래도 그렇게 봐 주는 게 싫지 않아요."),
        dialogue_payload("좋아요. 그날은 제가 먼저 자리 잡아 둘게요."),
    ]


def ch3_pass_assess_payloads() -> list[dict]:
    return [
        assessment_payload(
            [impact_payload("RESPECTFUL_CURIOSITY", "FAMILIARITY", "밤공기가 딱 좋아요")]
        ),
        assessment_payload([impact_payload("EMPATHETIC_RESPONSE", "COMFORT", "잔 좀 비워요")]),
        assessment_payload(
            [impact_payload("RESPECTFUL_CURIOSITY", "TRUST", "힘든 얘기 어디에 풀어요")],
            topics=(
                topic_payload(
                    "VULNERABILITY_DISCLOSED",
                    "CHARACTER",
                    "무너지는 날엔 그냥 혼자 있는 편이에요",
                ),
            ),
        ),
        assessment_payload(
            [impact_payload("THOUGHTFUL_SELF_DISCLOSURE", "TRUST", "힘들다고 말하는 게 어려워요")]
        ),
        assessment_payload(
            [
                impact_payload(
                    "GENERIC_COMPLIMENT", "ATTRACTION", "얘기하는 게 편해요", magnitude="SMALL"
                )
            ]
        ),
        assessment_payload(
            [impact_payload("PLAYFUL_BANTER", "ATTRACTION", "웃으면서 넘기는 거, 이제 다 알아요")]
        ),
        assessment_payload(
            [impact_payload("THOUGHTFUL_PROPOSAL", "FAMILIARITY", "국숫집으로 가요")]
        ),
    ]


def run_ch3_pass(store: RunStore, *, carryover_from_run_id: str) -> dict:
    run = store.create(
        character_uid=HAN,
        chapter_uid=HAN_CH3,
        carryover_from_run_id=carryover_from_run_id,
    )
    for message in CH3_MESSAGES:
        store.send_message(run["runId"], message)
    return store.send_message(run["runId"], CH3_CONFESS), run["runId"]
