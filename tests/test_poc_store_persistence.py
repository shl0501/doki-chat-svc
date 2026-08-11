"""태스크 5 — `PocRunStore`가 `SplitRunRepository` 위에서 재기동을 견딘다.

여기서 "재기동"은 **같은 backing repository 위에 store 객체를 새로 만드는 것**이다.
프로세스를 실제로 죽이지 않고도 같은 결함 클래스를 잡는다 — 새 store는 이전 store의
프로세스-로컬 캐시(`_runs` 레코드, 파이프라인, `_pending_assessments`)를 하나도
물려받지 않으므로, 이어서 진행되는 모든 상태는 정의상 repository에서 재수화된 것이다.

stub은 `tests/test_poc_live_generation.py`의 `ScriptedPipeline`/`ScriptedPipelineFactory`를
그대로 쓴다(실 provider 호출 금지 규율). `repository` fixture는 in-memory adapter와
(`RQC_DATABASE_URL`이 있으면) PostgreSQL adapter 둘 다에 같은 스위트를 돌린다 —
`tests/test_split_run_repository_contract.py`와 같은 매개화다.
"""

from __future__ import annotations

import pytest

from relationship_quest_chat.domain.relationship.models import RelationshipAxis
from relationship_quest_chat.poc_api.service import PocRunStore
from tests.test_poc_live_generation import (
    ScriptedPipeline,
    ScriptedPipelineFactory,
    StubAssessment,
    StubDialogue,
    musical_preference_disclosed,
    simple_assessment,
)

_MUSICAL_LINE = "저는 뮤지컬을 자주 보러 가요. 같은 장면도 배우마다 달라서 재미있더라고요."
_CH1_PASS_MESSAGES = (
    "안녕하세요, 만나서 반가워요.",
    "저는 평소에 조용한 카페에서 책 읽는 걸 즐기는 편이에요.",
    "이 동네에는 자주 오시는 편인가요?",
    "저는 주말마다 이 근처를 산책하곤 해요.",
)
_CH1_PROPOSAL = "다음에 같이 뮤지컬 보러 가실래요?"
_CH1_FINAL_LINE = "좋아요. 작품이랑 일정은 맞춰 봐요."


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.pg)])
def repository(request):
    if request.param == "memory":
        from relationship_quest_chat.adapters.storage.split_in_memory import (
            InMemorySplitRunRepository,
        )

        return InMemorySplitRunRepository()
    if request.param == "postgres":
        # `pg_clean`(전 테이블 TRUNCATE)을 쓰는 이유는 계약 스위트와 같다 — 아래
        # 테스트들은 carryover 후보 목록을 세므로 빈 저장소를 전제한다.
        engine = request.getfixturevalue("pg_clean")
        from relationship_quest_chat.adapters.storage.postgres.repository import (
            PostgresSplitRunRepository,
        )

        return PostgresSplitRunRepository(engine)
    raise AssertionError(request.param)


def _ch1_pass_pipeline() -> ScriptedPipeline:
    """ch1 PASS를 결정론적으로 유도하는 스크립트(`tests/test_poc_carryover_lineage.py`와 같은 패턴).

    홀수 턴 RESPECTFUL_CURIOSITY/FAMILIARITY, 짝수 턴 THOUGHTFUL_SELF_DISCLOSURE/TRUST →
    4턴이면 positiveMeaningfulTurns>=4·distinctPositiveReasons>=2. 3턴째 캐릭터 대사가
    `CHARACTER_PREFERENCE_DISCLOSED:MUSICAL`을 실어 prerequisite까지 채운다.
    """

    return ScriptedPipeline(
        dialogue_script=[
            StubDialogue("아, 그런 생각 자주 해요. 오늘은 날도 괜찮네요."),
            StubDialogue("음… 듣고 보니 그렇네요. 조금 더 이야기해 볼래요?"),
            StubDialogue(_MUSICAL_LINE),
            StubDialogue("그 말, 의외로 마음에 남네요. 계속해 주실래요?"),
        ],
        assess_script=[
            StubAssessment(
                simple_assessment("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY)
            ),
            StubAssessment(
                simple_assessment("THOUGHTFUL_SELF_DISCLOSURE", RelationshipAxis.TRUST)
            ),
            StubAssessment(
                simple_assessment(
                    "RESPECTFUL_CURIOSITY",
                    RelationshipAxis.FAMILIARITY,
                    topics=(musical_preference_disclosed("뮤지컬을 자주 보러 가요"),),
                )
            ),
            StubAssessment(
                simple_assessment("THOUGHTFUL_SELF_DISCLOSURE", RelationshipAxis.TRUST)
            ),
        ],
        final_script=[StubDialogue(_CH1_FINAL_LINE)],
    )


def test_run_survives_store_restart(repository) -> None:
    """같은 backing repository 위에 store를 새로 만들어도 run이 이어진다."""

    factory = ScriptedPipelineFactory(
        ScriptedPipeline(
            dialogue_script=[StubDialogue("반가워요."), StubDialogue("주말엔 산책해요.")],
            assess_script=[
                StubAssessment(
                    simple_assessment("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY)
                ),
                StubAssessment(
                    simple_assessment("THOUGHTFUL_SELF_DISCLOSURE", RelationshipAxis.TRUST)
                ),
            ],
        )
    )
    store1 = PocRunStore(pipeline_factory=factory, repository=repository)
    created = store1.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")
    run_id = created["runId"]
    store1.send_message(run_id, "안녕하세요, 처음 뵙겠습니다.")

    store2 = PocRunStore(pipeline_factory=factory, repository=repository)  # ← 재기동

    dto = store2.get(run_id)
    assert dto["turn"]["used"] == 1
    assert dto["messages"] == store1.get(run_id)["messages"]
    assert dto["debug"]["assessedThroughTurn"] == 1
    assert dto["debug"]["questSessionId"] == created["debug"]["questSessionId"]
    assert dto["relationship"]["axes"] == store1.get(run_id)["relationship"]["axes"]
    # 재수화 직후 `get`의 deltas는 0이다 — `prev_axes`는 영속 대상이 아니라 요청
    # 스코프 기준선이고, 재수화 시 로드한 스냅샷의 axes로 초기화된다(살아있던 store의
    # `get`도 마지막 턴 뒤 0을 돌려주므로 관측상 같다).
    assert set(dto["relationship"]["deltas"].values()) == {0}

    store2.send_message(run_id, "주말엔 주로 뭐 하세요?")  # 이어서 진행 가능
    assert store2.get(run_id)["turn"]["used"] == 2
    assert store2.get(run_id)["debug"]["assessedThroughTurn"] == 2


def test_full_pass_run_identical_with_and_without_restart(repository) -> None:
    """매 턴 store를 갈아끼워도 최종 settlement/digest가 단일 store 실행과 동일하다."""

    factory_a = ScriptedPipelineFactory(_ch1_pass_pipeline())
    store_a = PocRunStore(pipeline_factory=factory_a, repository=repository)
    run_a = store_a.create(
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
        meeting_context="ARRANGED_INTRODUCTION",
    )["runId"]
    for message in _CH1_PASS_MESSAGES:
        store_a.send_message(run_a, message)
    dto_a = store_a.send_message(run_a, _CH1_PROPOSAL)

    factory_b = ScriptedPipelineFactory(_ch1_pass_pipeline())
    run_b = PocRunStore(pipeline_factory=factory_b, repository=repository).create(
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
        meeting_context="ARRANGED_INTRODUCTION",
    )["runId"]
    for message in (*_CH1_PASS_MESSAGES, _CH1_PROPOSAL):
        # 매 메시지마다 재기동: 이 store는 직전 store의 캐시를 하나도 못 본다.
        dto_b = PocRunStore(
            pipeline_factory=factory_b, repository=repository
        ).send_message(run_b, message)

    assert dto_a["settlement"]["outcome"] == "PASS"
    # `digest`만 빼고 정산 전체가 같아야 한다 — `EvidenceLedger.digest`가 payload에
    # `run_id`를 넣고 그것이 `FinalSettlementDecision.digest`로 흘러가므로, 서로 다른
    # 두 run은 대본이 글자 그대로 같아도 결코 같은 digest를 가질 수 없다(설계상).
    settlement_a = {k: v for k, v in dto_a["settlement"].items() if k != "digest"}
    settlement_b = {k: v for k, v in dto_b["settlement"].items() if k != "digest"}
    assert settlement_b == settlement_a
    assert len(dto_b["settlement"]["digest"]) == 64
    # 재기동한 run의 digest는 저장된 값 그대로 다시 읽힌다.
    reread = PocRunStore(pipeline_factory=factory_b, repository=repository).get(run_b)
    assert reread["settlement"] == dto_b["settlement"]
    assert dto_b["unlockedChapterId"] == dto_a["unlockedChapterId"]
    assert dto_b["messages"] == dto_a["messages"]
    assert dto_b["debug"]["assessedThroughTurn"] == dto_a["debug"]["assessedThroughTurn"]
    assert dto_b["chapter"]["status"] == dto_a["chapter"]["status"] == "COMPLETED"
    assert dto_b["relationship"]["axes"] == dto_a["relationship"]["axes"]


@pytest.mark.parametrize(
    ("chapter_id", "expected_assessor"),
    [
        ("FIRST_MEETING_CAFE", "first-meeting-turn-assessor-r5-v1"),
        ("FIRST_DATE_MUSICAL", "first-date-turn-assessor-r5-v1"),
        ("SOME_DATE_YAJANG", "some-date-turn-assessor-r5-v1"),
    ],
)
def test_created_run_pins_the_poc_wire(repository, chapter_id, expected_assessor) -> None:
    """생성된 run 행이 이 POC wire의 persona/prompt/model 버전을 실제로 pin한다.

    `PersistedRun.assessor_version`은 태스크 7 워커가 turn_assessments를 쓸 때 쓰는
    pin이므로, 여기서 비어 있거나 다른 계보를 가리키면 나중에 조용히 틀린 행이 쌓인다.
    """

    store = PocRunStore(
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
        repository=repository,
    )
    run_id = store.create(character_id="han-seoyun", chapter_id=chapter_id)["runId"]

    persisted = repository.load_run(run_id)
    assert persisted.assessor_version == expected_assessor
    assert persisted.user_id == "local-dev-user"
    assert persisted.chapter_id == chapter_id
    assert persisted.carryover_from_run_id is None


def test_assessment_mode_rejects_unknown_and_defers_enqueue() -> None:
    factory = ScriptedPipelineFactory(ScriptedPipeline())

    with pytest.raises(ValueError, match="unknown assessment mode"):
        PocRunStore(pipeline_factory=factory, assessment_mode="whatever")
    with pytest.raises(NotImplementedError, match="outbox worker"):
        PocRunStore(pipeline_factory=factory, assessment_mode="enqueue")


def test_carryover_after_restart(repository) -> None:
    """PASS 완주 후 재기동한 store에서 carryover_options·ch2 생성이 동작한다."""

    ch2_pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("오늘 공연 정말 좋았어요.")],
        assess_script=[StubAssessment(simple_assessment())],
    )
    factory = ScriptedPipelineFactory(
        by_chapter={
            "FIRST_MEETING_CAFE": _ch1_pass_pipeline(),
            "FIRST_DATE_MUSICAL": ch2_pipeline,
        }
    )
    store1 = PocRunStore(pipeline_factory=factory, repository=repository)
    ch1_run_id = store1.create(
        character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE"
    )["runId"]
    for message in _CH1_PASS_MESSAGES:
        store1.send_message(ch1_run_id, message)
    assert store1.send_message(ch1_run_id, _CH1_PROPOSAL)["settlement"]["outcome"] == "PASS"

    store2 = PocRunStore(pipeline_factory=factory, repository=repository)  # ← 재기동

    options = store2.carryover_options("han-seoyun", "FIRST_DATE_MUSICAL")
    eligible = {option["runId"]: option for option in options["options"]}
    assert ch1_run_id in eligible
    assert eligible[ch1_run_id]["resultingStage"] == "ACQUAINTANCE"
    # 4 일반 턴 쌍 + terminal proposal 쌍 = 5.
    assert eligible[ch1_run_id]["turnCount"] == 5

    ch2 = store2.create(
        character_id="han-seoyun",
        chapter_id="FIRST_DATE_MUSICAL",
        carryover_from_run_id=ch1_run_id,
    )
    assert ch2["debug"]["carryover"] == {
        "fromRunId": ch1_run_id,
        "priorChapterIds": ["FIRST_MEETING_CAFE"],
    }
    assert ch2["debug"]["questSessionId"] == store2.get(ch1_run_id)["debug"]["questSessionId"]

    store2.send_message(ch2["runId"], "오늘 즐거웠어요.")

    # 재구성된 archive가 Python 레벨에서 실려 있기만 한 게 아니라 ch2 프롬프트 입력까지
    # 도달해야 한다 — 재수화가 계보를 복원했다는 유일한 실증.
    prior = ch2_pipeline.dialogue_prompt_inputs[0].prior_chapter_transcripts
    assert [archive.chapter_id for archive in prior] == ["FIRST_MEETING_CAFE"]
    assert prior[0].messages[-1].content == _CH1_FINAL_LINE
    assert prior[0].messages[-2].content == _CH1_PROPOSAL
