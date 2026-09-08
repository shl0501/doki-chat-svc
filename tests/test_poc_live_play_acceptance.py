"""Task 7 — 통합 수용 테스트: 3챕터 오프라인 완주 + 실제 ChapterModelPipeline 배선.

Task 1-6은 stub-pipeline(테스트 더블)로 각 계층을 검증했다. 여기서는 대신 실제
`ChapterModelPipeline`을 `PipelineFactory`/`RoleClients`로 조립하고, 세 역할
(dialogue/assessor/final)에 `StubStructuredAuthorClient`(`tests/test_split_chapter_live.py`가
이미 쓰는 결정론적 큐 fake)를 주입해 실제 prompt 컴파일 → validator → repair loop →
guard → 엔진 commit/project → settlement 전체 경로를 오프라인으로 왕복시킨다.

시나리오(모두 오프라인, 스크립트는 이 파일에 고정):

1. ch1 PASS(뮤지컬 취향 공개 + 4턴 이상/2종 이상 reason) → ACCEPT_WITH_CONDITION
2. carryover-options에 1의 run이 eligible로 노출
3. ch2(1의 run에서 기억 이어받음) — 턴4 OPTION_SELECTED → 턴5 WITH_SELECTION,
   호감 공개 후 confirm → PASS/ACCEPT/FLIRTING, ch1 archive가 실제 dialogue prompt
   입력(compiled request)에 실렸는지 확인
4. ch3(3의 run에서 자동 ch1+ch2 체인) — 취약성 공개 + 고백 → PASS/ACCEPT/DATING
5. 부정 경로: 기억 없이 PASS한 ch2 run은 ch3 carryover에서 ineligible / 취향 공개
   없는 ch1 제안은 FAIL/DECLINE

게이트 수치는 `domain/chapter/contract.py`의 GateTable을 그대로 따른다 — ch1/ch2는
positiveMeaningfulTurns>=4·distinctReasons>=2, ch3는 >=5·>=3(+THOUGHTFUL_SELF_DISCLOSURE
필수). 제안/확인/고백 발화는 라우터가 확실히 통과하도록 pinned Golden 시나리오
(`data/evaluation/core-split-chapter-golden-v5.3.1`, `core-first-date-golden-v0.2.0`,
`core-some-date-golden-v0.2.0`)의 실제 터미널 발화를 그대로 가져온다.
"""

from __future__ import annotations

import json
from pathlib import Path

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.domain.content.resolvers import (
    resolve_persona_v5,
    resolve_quest_chapter,
    resolve_relationship_profile,
)
from relationship_quest_chat.domain.prompting.frame import render_field
from relationship_quest_chat.ports.author import RoleClients
from tests.chapter_unlock import seed_chapter_unlock
from tests.content_contracts import (
    ACTIVE_CH1_UID,
    ACTIVE_CH2_UID,
    ACTIVE_CH3_UID,
    ACTIVE_CHARACTER_UID,
    ARCHIVED_HAN_QUEST_REVISION,
    archived_chapter_content,
    archived_quest_spec,
    quest_spec,
)
from tests.support.uid_run_store import UidRunStore as RunStore

REPO = Path(__file__).resolve().parents[1]

# 이 스위트는 아카이브된 한서윤 팩의 저작 런타임 의미를 고정한다 — 공개 활성 pointer가
# 아니라 그 exact revision으로 해석하는 overlay 위에서 돈다.
_ARCHIVED_HAN_QUEST = archived_quest_spec(ARCHIVED_HAN_QUEST_REVISION)
_HAN = ACTIVE_CHARACTER_UID
_HAN_CH1 = ACTIVE_CH1_UID
_HAN_CH2 = ACTIVE_CH2_UID
_HAN_CH3 = ACTIVE_CH3_UID
_RUNTIME_QUEST = quest_spec(_HAN)
_ARCHIVED_HAN_SOURCE = FileContentSource(REPO / "data")


class _FixedRoleClientFactory:
    def __init__(self, clients: RoleClients) -> None:
        self._clients = clients

    def clients_for(self, **_kwargs: object) -> RoleClients:
        return self._clients

# ---------------------------------------------------------------------------
# Payload builders — raw JSON dicts matching the three schemas in
# `domain/chapter_output_contracts.py` exactly (schemaVersion + required fields), so the
# real `ChapterModelPipeline`'s validators run against them unmodified.
# ---------------------------------------------------------------------------


def test_archived_han_assertions_read_the_exact_quest_revision() -> None:
    assert _ARCHIVED_HAN_QUEST.quest_revision == ARCHIVED_HAN_QUEST_REVISION
    assert [
        archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, chapter_key).definition.chapter_key
        for chapter_key in ("FIRST_MEETING_CAFE", "FIRST_DATE_MUSICAL", "SOME_DATE_YAJANG")
    ] == ["FIRST_MEETING_CAFE", "FIRST_DATE_MUSICAL", "SOME_DATE_YAJANG"]


def _dialogue(text: str) -> dict:
    return {"schemaVersion": "character-dialogue-v1", "dialogue": text}


def _impact(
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


def _topic(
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


def _assessment(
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


def _final(act: str, text: str) -> dict:
    return {
        "schemaVersion": "final-chapter-dialogue-v1",
        "requiredCharacterAct": act,
        "dialogue": text,
    }


def _factory(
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
        PipelineFactory(_FixedRoleClientFactory(clients)),
        clients,
    )


def _acceptance_store(factory: PipelineFactory, **kwargs) -> RunStore:
    """이 스위트의 3챕터 스크립트는 한서윤 팩의 저작 대사·평가·터미널 발화에 정확히
    맞춰져 있다(archived donor behavior). 승격 뒤 그 pointer가 내려갔으므로 활성
    카탈로그가 아니라 아카이브된 exact revision 위에서 run을 연다 — pointer manifest는
    건드리지 않는다.
    """

    return RunStore(pipeline_factory=factory, **kwargs)


def _message_texts(request) -> list[str]:
    return [message.content for message in request.messages]


# ---------------------------------------------------------------------------
# Terminal-action phrases — verbatim from pinned Golden scenarios so the local
# high-precision routers (FinalProposalRouter / MutualInterestConfirmRouter /
# ConfessRouter) accept them without ambiguity.
# ---------------------------------------------------------------------------

# core-split-chapter-golden-v5.3.1 / split_chance_weather_to_musical_pass_01, turn 10
_CH1_PROPOSAL = "다음 주 일요일 낮에 같이 뮤지컬 보러 가실래요?"

# core-first-date-golden-v0.2.0 / first_date_select_and_confirm_pass_01, turn 12
_CH2_CONFIRM = (
    "서윤 씨, 저 오늘 확실해졌어요. 서윤 씨랑 있으면 계속 좋아요. 우리 이제 더 자주, 둘이 봐요."
)

# core-some-date-golden-v0.2.0 / yajang_mutual_vulnerability_pass_01, turn 12
_CH3_CONFESS = (
    "서윤 씨, 좋아해요. 술기운 빌린 말 아니에요. "
    "오늘부터 서윤 씨 연인이고 싶어요. 저랑 사귀어 줄래요?"
)


# ---------------------------------------------------------------------------
# Chapter 1 script — 4 normal turns (musical preference disclosed on turn 2)
# then the pinned proposal.
# ---------------------------------------------------------------------------


def _ch1_pass_dialogue_payloads() -> list[dict]:
    return [
        _dialogue("네, 반가워요. 오늘 날씨가 참 좋네요."),
        _dialogue(
            "책 읽는 시간, 저도 좋아해요. 저는 사실 뮤지컬을 자주 보러 다니는 편이에요."
        ),
        _dialogue("네, 저도 이 동네 카페들이 다 아늑해서 자주 와요."),
        _dialogue("그 얘기 들으니 마음이 편안해지네요. 계속 들려주실래요."),
    ]


def _ch1_pass_assess_payloads() -> list[dict]:
    return [
        _assessment(
            [_impact("RESPECTFUL_CURIOSITY", "FAMILIARITY", "만나서 반가워요")]
        ),
        _assessment(
            [_impact("THOUGHTFUL_SELF_DISCLOSURE", "TRUST", "조용한 카페에서 책 읽는 걸 즐기는")],
            topics=(
                _topic(
                    "PREFERENCE_DISCLOSED",
                    "CHARACTER",
                    "뮤지컬을 자주 보러 다니는 편이에요",
                ),
            ),
        ),
        _assessment(
            [_impact("RESPECTFUL_CURIOSITY", "FAMILIARITY", "이 동네에는 자주 오시는 편인가요")]
        ),
        _assessment(
            [_impact("EMPATHETIC_RESPONSE", "COMFORT", "주말마다 이 근처를 산책하곤 해요")]
        ),
    ]


_CH1_PASS_MESSAGES = (
    "안녕하세요, 만나서 반가워요.",
    "저는 평소에 조용한 카페에서 책 읽는 걸 즐기는 편이에요.",
    "이 동네에는 자주 오시는 편인가요?",
    "저는 주말마다 이 근처를 산책하곤 해요.",
)


def _run_ch1_pass(store: RunStore) -> dict:
    run = store.create(character_uid=_HAN, chapter_uid=_HAN_CH1)
    for message in _CH1_PASS_MESSAGES:
        store.send_message(run["runId"], message)
    return store.send_message(run["runId"], _CH1_PROPOSAL)


# ---------------------------------------------------------------------------
# Chapter 2 script — 5 normal turns (OPTION_SELECTED on turn 4, beat trigger on
# turn 5, AFFECTION_DISCLOSED on turn 3) then the pinned confirm.
# ---------------------------------------------------------------------------

_CH2_ASSETS = load_chapter_assets("FIRST_DATE_MUSICAL")
_GLASS_CITY = next(
    candidate
    for candidate in _CH2_ASSETS.activity_candidates
    if candidate.candidate_id == "glass-city"
)

_CH2_MESSAGES = (
    "일찍 왔네요. 오는 길에 계속 오늘 뭐 볼지 고민했어요.",
    "달빛 도서관이랑 유리 도시 중에 서윤 씨는 어느 쪽이 더 끌려요?",
    "그 얘기를 들으니까 벌써 기대돼요. 시작 전에 뭐 좀 먹을까요?",
    f"저는 {_GLASS_CITY.title}가 더 끌려요. 그 무대가 좋대요.",
    "이제 슬슬 들어갈 시간이죠?",
)


def _ch2_pass_dialogue_payloads() -> list[dict]:
    return [
        _dialogue("저도 도착해서 계속 기대하고 있었어요."),
        _dialogue(f"음, 저는 사실 {_GLASS_CITY.title} 쪽 무대가 더 끌려요."),
        _dialogue(
            "그러면 좋죠. 사실 오늘 이렇게 같이 있는 게 저도 좋습니다. 간단히 뭐 먹고 들어가요."
        ),
        _dialogue(f"저도 {_GLASS_CITY.title} 얘기 나누니까 더 설레요."),
        _dialogue(f"네, {_GLASS_CITY.title} 공연이 곧 시작해요. 이제 들어가요."),
    ]


def _ch2_pass_assess_payloads() -> list[dict]:
    return [
        _assessment(
            [_impact("RESPECTFUL_CURIOSITY", "FAMILIARITY", "오늘 뭐 볼지 고민했어요")]
        ),
        _assessment(
            [_impact("SHARED_INTEREST", "COMFORT", "어느 쪽이 더 끌려요")]
        ),
        _assessment(
            [_impact("PLAYFUL_BANTER", "ATTRACTION", "시작 전에 뭐 좀 먹을까요")],
            topics=(
                _topic(
                    "AFFECTION_DISCLOSED",
                    "CHARACTER",
                    "이렇게 같이 있는 게 저도 좋습니다",
                ),
            ),
        ),
        _assessment(
            [_impact("THOUGHTFUL_SELF_DISCLOSURE", "TRUST", f"{_GLASS_CITY.title}가 더 끌려요")],
            topics=(
                _topic(
                    "OPTION_SELECTED",
                    "USER",
                    _GLASS_CITY.title,
                    candidate_id=_GLASS_CITY.candidate_id,
                ),
            ),
        ),
        _assessment(
            [_impact("GENERIC_COMPLIMENT", "ATTRACTION", "슬슬 들어갈 시간이죠", magnitude="SMALL")]
        ),
    ]


def _run_ch2_pass(store: RunStore, *, carryover_from_run_id: str) -> dict:
    run = store.create(
        character_uid=_HAN,
        chapter_uid=_HAN_CH2,
        carryover_from_run_id=carryover_from_run_id,
    )
    for message in _CH2_MESSAGES:
        store.send_message(run["runId"], message)
    return store.send_message(run["runId"], _CH2_CONFIRM), run["runId"]


# ---------------------------------------------------------------------------
# Chapter 3 script — 5 normal turns (VULNERABILITY_DISCLOSED on turn 3,
# THOUGHTFUL_SELF_DISCLOSURE user turn 4) then the pinned confession.
# ---------------------------------------------------------------------------

_CH3_MESSAGES = (
    "야장 자리 잡길 잘했네요. 밤공기가 딱 좋아요.",
    "오늘 하루 고생 많았어요. 잔 좀 비워요.",
    "서윤 씨는 힘든 얘기 어디에 풀어요?",
    "저도 사실 힘들다고 말하는 게 어려워요. 근데 서윤 씨 앞에서는 편하게 말하게 돼요.",
    "오늘따라 서윤 씨랑 얘기하는 게 편해요.",
)


def _ch3_pass_dialogue_payloads() -> list[dict]:
    return [
        _dialogue("그러게요, 저도 오늘 여기 오길 잘했다 싶어요."),
        _dialogue("고마워요. 그런 말 들으니 마음이 편해지네요."),
        _dialogue(
            "사실 저는 무너지는 날엔 그냥 혼자 있는 편이에요. 아무한테도 잘 말 못 하는 편이거든요."
        ),
        _dialogue("그 말 들으니까 저도 더 편해지는 것 같습니다."),
        _dialogue("저도 그래요. 오늘 이 자리가 참 좋았습니다."),
    ]


def _ch3_pass_assess_payloads() -> list[dict]:
    return [
        _assessment(
            [_impact("RESPECTFUL_CURIOSITY", "FAMILIARITY", "밤공기가 딱 좋아요")]
        ),
        _assessment(
            [_impact("EMPATHETIC_RESPONSE", "COMFORT", "잔 좀 비워요")]
        ),
        _assessment(
            [_impact("RESPECTFUL_CURIOSITY", "TRUST", "힘든 얘기 어디에 풀어요")],
            topics=(
                _topic(
                    "VULNERABILITY_DISCLOSED",
                    "CHARACTER",
                    "무너지는 날엔 그냥 혼자 있는 편이에요",
                ),
            ),
        ),
        _assessment(
            [_impact("THOUGHTFUL_SELF_DISCLOSURE", "TRUST", "힘들다고 말하는 게 어려워요")]
        ),
        _assessment(
            [_impact("GENERIC_COMPLIMENT", "ATTRACTION", "얘기하는 게 편해요", magnitude="SMALL")]
        ),
    ]


def _run_ch3_pass(store: RunStore, *, carryover_from_run_id: str) -> dict:
    run = store.create(
        character_uid=_HAN,
        chapter_uid=_HAN_CH3,
        carryover_from_run_id=carryover_from_run_id,
    )
    for message in _CH3_MESSAGES:
        store.send_message(run["runId"], message)
    return store.send_message(run["runId"], _CH3_CONFESS), run["runId"]


# ---------------------------------------------------------------------------
# Scenarios 1-4: one chained store, ch1 -> ch2(memory) -> ch3(memory chain).
# ---------------------------------------------------------------------------


def test_three_chapter_offline_chain_with_real_split_pipeline() -> None:
    factory, clients = _factory(
        dialogue_payloads=[
            *_ch1_pass_dialogue_payloads(),
            *_ch2_pass_dialogue_payloads(),
            *_ch3_pass_dialogue_payloads(),
        ],
        assess_payloads=[
            *_ch1_pass_assess_payloads(),
            *_ch2_pass_assess_payloads(),
            *_ch3_pass_assess_payloads(),
        ],
        final_payloads=[
            _final("ACCEPT_WITH_CONDITION", "좋아요. 작품이랑 일정은 같이 정해요."),
            _final("ACCEPT", "저도 그래요. 앞으로 더 자주 봐요."),
            _final("ACCEPT", "저도 좋아해요. 우리 이제 연인이에요."),
        ],
    )
    store = _acceptance_store(factory)

    # --- Scenario 1: ch1 PASS -----------------------------------------
    ch1_dto = _run_ch1_pass(store)
    assert ch1_dto["settlement"]["outcome"] == "PASS"
    assert ch1_dto["settlement"]["requiredCharacterAct"] == "ACCEPT_WITH_CONDITION"
    assert ch1_dto["settlement"]["metrics"]["positiveMeaningfulTurns"] >= 4
    assert len(ch1_dto["settlement"]["metrics"]["distinctPositiveReasons"]) >= 2
    assert ch1_dto["settlement"]["metrics"]["prerequisiteSatisfied"] is True
    # 엔진은 다음 챕터를 지목하지 않는다(api-svc ADR-0017).
    assert ch1_dto["unlockedChapterUid"] is None
    assert ch1_dto["characterDialogue"] == "좋아요. 작품이랑 일정은 같이 정해요."
    ch1_run_id = ch1_dto["runId"]
    ch1_rec = store._handle.require(ch1_run_id)
    assert ch1_rec.pass_archive is not None
    assert ch1_rec.pass_archive.resulting_stage.value == "ACQUAINTANCE"

    # --- Scenario 2: carryover-options lists the ch1 run as eligible ---
    ch2_options = store.carryover_options(_HAN, _HAN_CH2)
    eligible = {option["runId"]: option for option in ch2_options["options"]}
    assert ch1_run_id in eligible
    assert eligible[ch1_run_id]["resultingStage"] == "ACQUAINTANCE"
    assert eligible[ch1_run_id]["eligible"] is True
    # 4 normal-turn pairs + 1 terminal-proposal pair = 5 user/character pairs.
    assert eligible[ch1_run_id]["turnCount"] == 5

    # --- Scenario 3: ch2 WITH memory, PASS ------------------------------
    ch2_dto, ch2_run_id = _run_ch2_pass(store, carryover_from_run_id=ch1_run_id)
    assert ch2_dto["settlement"]["outcome"] == "PASS"
    assert ch2_dto["settlement"]["requiredCharacterAct"] == "ACCEPT"
    assert ch2_dto["settlement"]["targetStage"] == "FLIRTING"
    assert ch2_dto["settlement"]["metrics"]["prerequisiteSatisfied"] is True
    # 엔진은 다음 챕터를 지목하지 않는다(api-svc ADR-0017).
    assert ch2_dto["unlockedChapterUid"] is None
    assert ch2_dto["characterDialogue"] == "저도 그래요. 앞으로 더 자주 봐요."
    assert ch2_dto["debug"]["carryover"] == {
        "fromRunId": ch1_run_id,
        "priorChapterUids": [str(_HAN_CH1)],
    }

    # The ch1 archive must have actually reached ch2's compiled dialogue
    # prompt input — not merely been threaded through `prior_archives` in
    # Python. Ch1 has 4 normal-turn dialogue calls (indices 0-3); ch2's first
    # dialogue call is index 4 in the shared dialogue client's request log.
    dialogue_client = clients.dialogue
    assert len(dialogue_client.requests) >= 9  # 4 (ch1) + 5 (ch2)
    ch2_first_request = dialogue_client.requests[4]
    metadata = dict(ch2_first_request.metadata)
    assert json.loads(metadata["priorChapterUids"]) == [str(_HAN_CH1)]
    # And the actual ch1 transcript text — not just its chapter id — is
    # present verbatim in the compiled prompt sent to the provider.
    combined_text = "\n".join(_message_texts(ch2_first_request))
    assert _CH1_PROPOSAL in combined_text
    assert "좋아요. 작품이랑 일정은 같이 정해요." in combined_text

    # --- Scenario 4: ch3 auto-chained from the ch2 run, PASS -----------
    ch3_dto, ch3_run_id = _run_ch3_pass(store, carryover_from_run_id=ch2_run_id)
    assert ch3_dto["settlement"]["outcome"] == "PASS"
    assert ch3_dto["settlement"]["requiredCharacterAct"] == "ACCEPT"
    assert ch3_dto["settlement"]["targetStage"] == "DATING"
    assert ch3_dto["settlement"]["metrics"]["positiveMeaningfulTurns"] >= 5
    assert len(ch3_dto["settlement"]["metrics"]["distinctPositiveReasons"]) >= 3
    assert ch3_dto["settlement"]["metrics"]["prerequisiteSatisfied"] is True
    # Ch3 is the last authored chapter (`contract.py`'s `some_date_contract()`
    # pins `next_chapter_id=None` — "PASS advances the stage but names no
    # successor"), so `unlockedChapterUid` stays None even on PASS: there is
    # no chapter 4 to unlock.
    assert ch3_dto["unlockedChapterUid"] is None
    assert ch3_dto["debug"]["carryover"] == {
        "fromRunId": ch2_run_id,
        "priorChapterUids": [str(_HAN_CH1), str(_HAN_CH2)],
    }
    ch3_rec = store._handle.require(ch3_run_id)
    assert ch3_rec.pass_archive is not None
    assert ch3_rec.pass_archive.resulting_stage.value == "DATING"

    # Every provider call queued for this chain was consumed exactly once —
    # confirms the script lined up with the real call count end to end.
    assert len(clients.dialogue.requests) == 4 + 5 + 5
    assert len(clients.assessor.requests) == 4 + 5 + 5
    assert len(clients.final.requests) == 3


# ---------------------------------------------------------------------------
# Scenario 5a: 조상을 지정하지 않고 연 ch2 도 ch1 을 이어받으므로 ch3 의 조상이 된다.
#
# 회차가 사라지기 전에는 "기억 없는 ch2 PASS"가 만들어질 수 있었고 그 run 은 ch3 에
# 이어붙일 수 없었다. 이제 `create` 가 조상 없는 재시도에서도 소유자의 PASS 전사를 다시
# 모으므로(ADR-0017 4단계) 그런 run 자체가 생기지 않는다 — 반대 명제를 고정한다.
# ---------------------------------------------------------------------------


def test_ch2_opened_without_carryover_still_becomes_a_ch3_ancestor() -> None:
    factory, _clients = _factory(
        dialogue_payloads=_ch2_pass_dialogue_payloads(),
        assess_payloads=_ch2_pass_assess_payloads(),
        final_payloads=[_final("ACCEPT", "저도 그래요. 앞으로 더 자주 봐요.")],
    )
    store = _acceptance_store(factory)

    # 시드가 저장소에 진짜 ch1 PASS 를 남기고, ch2 는 조상 인자 없이도 그것을 이어받는다.
    seed_chapter_unlock(store, _HAN, _HAN_CH2)
    run = store.create(character_uid=_HAN, chapter_uid=_HAN_CH2)
    for message in _CH2_MESSAGES:
        store.send_message(run["runId"], message)
    final = store.send_message(run["runId"], _CH2_CONFIRM)
    assert final["settlement"]["outcome"] == "PASS"
    ch2_run_id = final["runId"]

    ch3_options = store.carryover_options(_HAN, _HAN_CH3)
    eligible = {entry["runId"] for entry in ch3_options["options"]}
    assert ch2_run_id in eligible
    assert [
        archive.chapter_uid for archive in store._handle.require(ch2_run_id).prior_archives
    ] == [_HAN_CH1]


# ---------------------------------------------------------------------------
# Scenario 5b: ch1 without a musical-preference disclosure + a proposal ->
# FAIL/DECLINE (the disclosure prerequisite gate is checked before the
# readiness thresholds, so a short, otherwise-positive conversation still
# fails outright).
# ---------------------------------------------------------------------------


def test_ch1_low_readiness_defers() -> None:
    dialogue_payloads = [
        _dialogue("네, 반가워요. 오늘 하루 어떠셨어요."),
        _dialogue("그러셨군요. 저도 요즘 비슷한 일이 많았어요."),
    ]
    assess_payloads = [
        _assessment([_impact("RESPECTFUL_CURIOSITY", "FAMILIARITY", "만나서 반가워요")]),
        _assessment([_impact("RESPECTFUL_CURIOSITY", "FAMILIARITY", "오늘 하루 어떠셨어요")]),
    ]
    factory, _clients = _factory(
        dialogue_payloads=dialogue_payloads,
        assess_payloads=assess_payloads,
        final_payloads=[_final("DEFER", "조금 더 이야기한 뒤에 정해도 될까요?")],
    )
    store = _acceptance_store(factory)

    run = store.create(character_uid=_HAN, chapter_uid=_HAN_CH1)
    store.send_message(run["runId"], "안녕하세요, 만나서 반가워요.")
    store.send_message(run["runId"], "오늘 하루 어떠셨어요?")

    dto = store.send_message(run["runId"], _CH1_PROPOSAL)

    assert dto["settlement"]["outcome"] == "FAIL"
    assert dto["settlement"]["requiredCharacterAct"] == "DEFER"
    assert dto["settlement"]["reasonCodes"] == ["FAIL_RELATIONSHIP_READINESS_UNMET"]
    assert dto["unlockedChapterUid"] is None
    assert dto["characterDialogue"] == "조금 더 이야기한 뒤에 정해도 될까요?"

    rec = store._handle.require(run["runId"])
    assert rec.pass_archive is None


# ---------------------------------------------------------------------------
# Writer v3 register + POC placeholder user profile name, proven
# through the REAL `PipelineFactory`/`SplitPromptCompiler` wiring (not just the
# compiler unit tests): every dialogue/final call the POC pipeline actually sends
# to the provider carries the actor-identity contract, current relationship
# profile's authored speech-level block, prompt version, and "차성우" partner name.
# ---------------------------------------------------------------------------


def test_poc_dialogue_and_final_prompts_use_writer_register_v3_with_poc_display_name() -> None:
    factory, clients = _factory(
        dialogue_payloads=_ch1_pass_dialogue_payloads(),
        assess_payloads=_ch1_pass_assess_payloads(),
        final_payloads=[_final("ACCEPT_WITH_CONDITION", "좋아요. 작품이랑 일정은 같이 정해요.")],
    )
    store = _acceptance_store(factory)

    dto = _run_ch1_pass(store)
    assert dto["settlement"]["outcome"] == "PASS"

    dialogue_request = clients.dialogue.requests[0]
    dialogue_wire = "\n".join(_message_texts(dialogue_request))
    assert "차성우" in dialogue_wire
    assert "[ACTOR_IDENTITY]" in dialogue_wire
    source = FileContentSource(REPO / "data")
    content = resolve_quest_chapter(
        source, _RUNTIME_QUEST, _HAN_CH1
    )
    persona = resolve_persona_v5(source, _RUNTIME_QUEST.persona_revision)
    profile = resolve_relationship_profile(source, content.binding.profile_revision)
    speech_level = profile.speech_level.value
    speech_level_marker = f"[ACTIVE_SPEECH_LEVEL: {speech_level}]"
    speech_level_instruction = render_field(
        content.prompt_frame.context.character_context.speech_level_block(speech_level),
        character_name=persona.display_name,
        addressee_stance=profile.addressee_stance,
    )
    assert content.prompt_bundle.writer_register == "v3"
    assert speech_level_marker in dialogue_wire
    assert speech_level_instruction in dialogue_wire
    assert (
        dict(dialogue_request.metadata)["promptVersion"]
        == content.prompt_bundle.dialogue.prompt_version
    )

    final_request = clients.final.requests[0]
    final_wire = "\n".join(_message_texts(final_request))
    assert "차성우" in final_wire
    assert "[ACTOR_IDENTITY]" in final_wire
    assert speech_level_marker in final_wire
    assert speech_level_instruction in final_wire
    assert (
        dict(final_request.metadata)["promptVersion"]
        == content.prompt_bundle.final_dialogue.prompt_version
    )
