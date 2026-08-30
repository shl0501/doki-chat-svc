"""태스크 5 — `RunStore`가 `ChapterRunRepository` 위에서 재기동을 견딘다.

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

from dataclasses import replace

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.http.service import (
    ASSESSMENT_MODE_ENQUEUE,
)
from relationship_quest_chat.application import run_handle as run_handle_module
from relationship_quest_chat.application.errors import (
    AssessmentBarrierTimeout,
    ChapterNotActive,
    RuntimeUseCaseError,
)
from relationship_quest_chat.assessment_worker.loop import AssessmentWorker, WorkerConfig
from relationship_quest_chat.domain.content.resolvers import resolve_quest
from relationship_quest_chat.domain.quest.models import QUEST_SCHEMA_VERSION_V3
from relationship_quest_chat.domain.relationship.models import RelationshipAxis
from relationship_quest_chat.ports.chapter_run_repository import ChapterRepositoryError
from tests.chapter_unlock import seed_chapter_unlock
from tests.content_contracts import (
    ACTIVE_CH1,
    ACTIVE_CH1_UID,
    ACTIVE_CH2,
    ACTIVE_CH2_UID,
    ACTIVE_CH3,
    ACTIVE_CH3_UID,
    ACTIVE_CHARACTER_UID,
    DATA,
    OTHER_ACTIVE_CHARACTER_UID,
    chapter_content,
)
from tests.support.uid_run_store import UidRunStore as RunStore
from tests.test_poc_live_generation import (
    ScriptedPipeline,
    ScriptedPipelineFactory,
    StubAssessment,
    StubDialogue,
    StubUserFinalMessage,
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
        from relationship_quest_chat.adapters.storage.in_memory import (
            InMemoryChapterRunRepository,
        )

        return InMemoryChapterRunRepository()
    if request.param == "postgres":
        # `pg_clean`(전 테이블 TRUNCATE)을 쓰는 이유는 계약 스위트와 같다 — 아래
        # 테스트들은 carryover 후보 목록을 세므로 빈 저장소를 전제한다.
        engine = request.getfixturevalue("pg_clean")
        from tests.test_split_run_repository_contract import postgres_contract_repository

        return postgres_contract_repository(engine)
    raise AssertionError(request.param)


def _store_for_repository(repository, pipeline: ScriptedPipeline | None = None) -> RunStore:
    source = getattr(repository, "content_source", None) or FileContentSource(DATA)
    return RunStore(
        pipeline_factory=ScriptedPipelineFactory(pipeline or ScriptedPipeline()),
        content_source=source,
        repository=repository,
    )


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
        user_final_script=[StubUserFinalMessage(_CH1_PROPOSAL)],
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
    store1 = RunStore(pipeline_factory=factory, repository=repository)
    created = store1.create(
        character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID
    )
    run_id = created["runId"]
    store1.send_message(run_id, "안녕하세요, 처음 뵙겠습니다.")

    store2 = RunStore(pipeline_factory=factory, repository=repository)  # ← 재기동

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


def test_rehydrate_rejects_persisted_character_mixed_with_another_pinned_quest(
    repository,
) -> None:
    """A row cannot borrow Lee Seoyeon's exact pins under another character UID."""

    store1 = _store_for_repository(repository)
    run_id = store1.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
    )["runId"]

    if hasattr(repository, "_runs"):
        repository._runs[run_id].character_uid = OTHER_ACTIVE_CHARACTER_UID
    else:
        with repository._engine.begin() as connection:
            connection.execute(
                sa.text(
                    "UPDATE runtime.quest_playthroughs "
                    "SET character_uid = :character_uid "
                    "WHERE id = ("
                    "SELECT playthrough_id FROM runtime.chapter_runs WHERE id = :run_id"
                    ")"
                ),
                {
                    "character_uid": OTHER_ACTIVE_CHARACTER_UID,
                    "run_id": run_id,
                },
            )

    restarted = _store_for_repository(repository)
    with pytest.raises(RuntimeUseCaseError):
        restarted.get(run_id)


def test_rehydrate_rejects_a_non_v4_pinned_quest(repository, monkeypatch) -> None:
    store = _store_for_repository(repository)
    run_id = store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
    )["runId"]
    persisted = repository.load_run(run_id)
    quest = resolve_quest(
        store._handle._content_source,
        persisted.content_revisions["quest"],
    )
    object.__setattr__(quest, "schema_version", QUEST_SCHEMA_VERSION_V3)
    monkeypatch.setattr(run_handle_module, "resolve_quest", lambda _source, _revision: quest)

    with pytest.raises(RuntimeUseCaseError):
        _store_for_repository(repository)._handle.rehydrate(persisted)


def test_rehydrate_rejects_duplicate_pinned_quest_binding(repository, monkeypatch) -> None:
    store = _store_for_repository(repository)
    run_id = store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
    )["runId"]
    persisted = repository.load_run(run_id)
    quest = resolve_quest(
        store._handle._content_source,
        persisted.content_revisions["quest"],
    )
    binding = quest.binding_for(ACTIVE_CH1_UID)
    object.__setattr__(quest, "chapters", (*quest.chapters, binding))
    monkeypatch.setattr(run_handle_module, "resolve_quest", lambda _source, _revision: quest)

    with pytest.raises(RuntimeUseCaseError):
        _store_for_repository(repository)._handle.rehydrate(persisted)


def test_rehydrate_rejects_persisted_authored_chapter_key_mismatch(repository) -> None:
    store = _store_for_repository(repository)
    run_id = store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
    )["runId"]
    persisted = repository.load_run(run_id)
    tampered = replace(
        persisted,
        snapshot=replace(
            persisted.snapshot,
            contract=replace(
                persisted.snapshot.contract,
                chapter_key="NOT_THE_PINNED_CHAPTER",
            ),
        ),
    )

    with pytest.raises(RuntimeUseCaseError):
        _store_for_repository(repository)._handle.rehydrate(tampered)


@pytest.mark.parametrize(
    "missing_slot",
    (
        "quest",
        "persona",
        "relationship_profile",
        "chapter_definition",
        "chapter_asset",
        "split_prompt_bundle",
        "prompt_frame",
    ),
)
def test_rehydrate_rejects_every_missing_exact_content_pin(
    repository,
    missing_slot: str,
) -> None:
    store = _store_for_repository(repository)
    run_id = store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
    )["runId"]
    persisted = repository.load_run(run_id)
    pins = dict(persisted.content_revisions)
    if missing_slot not in pins:
        pytest.skip(f"active chapter does not require {missing_slot}")
    del pins[missing_slot]

    with pytest.raises(RuntimeUseCaseError):
        _store_for_repository(repository)._handle.rehydrate(
            replace(persisted, content_revisions=pins)
        )


def test_full_pass_run_identical_with_and_without_restart(repository) -> None:
    """매 턴 store를 갈아끼워도 최종 settlement/digest가 단일 store 실행과 동일하다."""

    factory_a = ScriptedPipelineFactory(_ch1_pass_pipeline())
    store_a = RunStore(pipeline_factory=factory_a, repository=repository)
    run_a = store_a.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        meeting_context="ARRANGED_INTRODUCTION",
    )["runId"]
    for message in _CH1_PASS_MESSAGES:
        store_a.send_message(run_a, message)
    dto_a = store_a.send_message(run_a, _CH1_PROPOSAL)

    factory_b = ScriptedPipelineFactory(_ch1_pass_pipeline())
    run_b = RunStore(pipeline_factory=factory_b, repository=repository).create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        meeting_context="ARRANGED_INTRODUCTION",
    )["runId"]
    for message in (*_CH1_PASS_MESSAGES, _CH1_PROPOSAL):
        # 매 메시지마다 재기동: 이 store는 직전 store의 캐시를 하나도 못 본다.
        dto_b = RunStore(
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
    reread = RunStore(pipeline_factory=factory_b, repository=repository).get(run_b)
    assert reread["settlement"] == dto_b["settlement"]
    assert dto_b["unlockedChapterUid"] == dto_a["unlockedChapterUid"]
    assert dto_b["messages"] == dto_a["messages"]
    assert dto_b["debug"]["assessedThroughTurn"] == dto_a["debug"]["assessedThroughTurn"]
    assert dto_b["chapter"]["status"] == dto_a["chapter"]["status"] == "COMPLETED"
    assert dto_b["relationship"]["axes"] == dto_a["relationship"]["axes"]


@pytest.mark.parametrize(
    ("chapter_key", "chapter_uid"),
    [
        (ACTIVE_CH1, ACTIVE_CH1_UID),
        (ACTIVE_CH2, ACTIVE_CH2_UID),
        (ACTIVE_CH3, ACTIVE_CH3_UID),
    ],
)
def test_created_run_pins_the_poc_wire(repository, chapter_key, chapter_uid) -> None:
    """생성된 run 행이 이 POC wire의 persona/prompt/model 버전을 실제로 pin한다.

    `PersistedRun.assessor_version`은 태스크 7 워커가 turn_assessments를 쓸 때 쓰는
    pin이므로, 여기서 비어 있거나 다른 계보를 가리키면 나중에 조용히 틀린 행이 쌓인다.

    기대값은 pointer-현행 번들의 `assessment.promptVersion`에서 파생한다 — 한 이름 =
    한 wire이므로 콘텐츠 재발급이 이 리터럴을 다시 건드리지 않아도 된다.
    """

    expected_content = chapter_content(ACTIVE_CHARACTER_UID, chapter_uid)
    assert expected_content.definition.chapter_key == chapter_key
    expected_assessor = expected_content.prompt_bundle.assessment.prompt_version
    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
        repository=repository,
    )
    seed_chapter_unlock(store, ACTIVE_CHARACTER_UID, chapter_uid)
    run_id = store.create(
        character_uid=ACTIVE_CHARACTER_UID, chapter_uid=chapter_uid
    )["runId"]

    persisted = repository.load_run(run_id)
    assert persisted.assessor_version == expected_assessor
    assert persisted.user_id == "local-dev-user"
    assert persisted.character_uid == ACTIVE_CHARACTER_UID
    assert persisted.chapter_uid == chapter_uid
    assert persisted.carryover_from_run_id is None


def test_assessment_mode_rejects_unknown_and_accepts_enqueue() -> None:
    """태스크 7에서 `enqueue`가 실제 모드가 됐다 — 더 이상 `NotImplementedError`가 아니다.

    태스크 5 시점의 이 테스트는 두 번째 단언으로 "아직 outbox 워커가 없다"를 고정하고
    있었다. 그 유예 자체가 이번 태스크의 구현 대상이므로 같은 자리에서 뒤집는다 —
    거동은 `tests/test_chat_worker.py`가 전부 고정한다.
    """

    factory = ScriptedPipelineFactory(ScriptedPipeline())

    with pytest.raises(ValueError, match="unknown assessment mode"):
        RunStore(pipeline_factory=factory, assessment_mode="whatever")
    store = RunStore(pipeline_factory=factory, assessment_mode="enqueue")
    assert store is not None


def test_carryover_after_restart(repository) -> None:
    """PASS 완주 후 재기동한 store에서 carryover_options·ch2 생성이 동작한다."""

    ch2_pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("오늘 공연 정말 좋았어요.")],
        assess_script=[StubAssessment(simple_assessment())],
    )
    factory = ScriptedPipelineFactory(
        by_chapter={
            ACTIVE_CH1: _ch1_pass_pipeline(),
            ACTIVE_CH2: ch2_pipeline,
        }
    )
    store1 = RunStore(pipeline_factory=factory, repository=repository)
    ch1_run_id = store1.create(
        character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID
    )["runId"]
    for message in _CH1_PASS_MESSAGES:
        store1.send_message(ch1_run_id, message)
    assert store1.send_message(ch1_run_id, _CH1_PROPOSAL)["settlement"]["outcome"] == "PASS"

    store2 = RunStore(pipeline_factory=factory, repository=repository)  # ← 재기동

    options = store2.carryover_options(ACTIVE_CHARACTER_UID, ACTIVE_CH2_UID)
    eligible = {option["runId"]: option for option in options["options"]}
    assert ch1_run_id in eligible
    assert eligible[ch1_run_id]["resultingStage"] == "ACQUAINTANCE"
    # 4 일반 턴 쌍 + terminal proposal 쌍 = 5.
    assert eligible[ch1_run_id]["turnCount"] == 5

    ch2 = store2.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH2_UID,
        carryover_from_run_id=ch1_run_id,
    )
    assert ch2["debug"]["carryover"] == {
        "fromRunId": ch1_run_id,
        "priorChapterUids": [str(ACTIVE_CH1_UID)],
    }
    assert ch2["debug"]["questSessionId"] == store2.get(ch1_run_id)["debug"]["questSessionId"]

    store2.send_message(ch2["runId"], "오늘 즐거웠어요.")

    # 재구성된 archive가 Python 레벨에서 실려 있기만 한 게 아니라 ch2 프롬프트 입력까지
    # 도달해야 한다 — 재수화가 계보를 복원했다는 유일한 실증.
    prior = ch2_pipeline.dialogue_prompt_inputs[0].prior_chapter_transcripts
    assert [archive.chapter_uid for archive in prior] == [ACTIVE_CH1_UID]
    assert prior[0].messages[-1].content == _CH1_FINAL_LINE
    assert prior[0].messages[-2].content == _CH1_PROPOSAL


def test_second_carryover_into_an_open_lineage_is_a_domain_error(repository) -> None:
    """이미 진행 중인 계보로 같은 선행 run에서 두 번째 run을 열 수 없다.

    도달 경로: ch1 PASS → ch2 생성(ACTIVE) → 사용자가 챕터 선택 화면으로 돌아가 같은 ch1
    run에서 ch2를 또 시작. 저장소의 `OpenRunExists`는 RuntimeError라 app.py의 create
    핸들러가 503 PROVIDER_UNCONFIGURED로 분류해 버린다("provider 미설정"이라는 완전히
    엉뚱한 응답). 스토어가 먼저 도메인 오류로 잡아 400 경로로 보내야 한다.
    """

    factory = ScriptedPipelineFactory(
        by_chapter={
            ACTIVE_CH1: _ch1_pass_pipeline(),
            ACTIVE_CH2: ScriptedPipeline(),
        }
    )
    store = RunStore(pipeline_factory=factory, repository=repository)
    ch1_run_id = store.create(
        character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID
    )["runId"]
    for message in _CH1_PASS_MESSAGES:
        store.send_message(ch1_run_id, message)
    assert store.send_message(ch1_run_id, _CH1_PROPOSAL)["settlement"]["outcome"] == "PASS"

    store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH2_UID,
        carryover_from_run_id=ch1_run_id,
    )

    # ValueError는 app.py에서 400 BAD_REQUEST다(503이 아니라).
    with pytest.raises(ValueError, match="already has an open run"):
        store.create(
            character_uid=ACTIVE_CHARACTER_UID,
            chapter_uid=ACTIVE_CH2_UID,
            carryover_from_run_id=ch1_run_id,
        )

    # 같은 판정이 목록에도 나타나야 한다 — 화면이 담을 수 없는 선택지를 계속 보여주면
    # 사용자는 실패할 것이 확정된 버튼을 누르게 된다.
    options = store.carryover_options(ACTIVE_CHARACTER_UID, ACTIVE_CH2_UID)
    assert all(option["runId"] != ch1_run_id for option in options["options"])
    reason = next(
        entry["reason"] for entry in options["ineligible"] if entry["runId"] == ch1_run_id
    )
    assert "already has an open run" in reason


class _FlakySettlementRepository:
    """`record_settlement`을 정확히 한 번 실패시키는 위임 래퍼.

    `begin_final`과 `record_settlement`이 서로 다른 원자 단위라는 사실을 재현하기 위한
    최소 장치다 — 첫 write는 성공하고 두 번째만 터진다.
    """

    def __init__(self, inner) -> None:
        self._inner = inner
        self.fail_record_settlement_once = False

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def record_settlement(self, *args, **kwargs):
        if self.fail_record_settlement_once:
            self.fail_record_settlement_once = False
            raise ChapterRepositoryError("settlement write failed")
        return self._inner.record_settlement(*args, **kwargs)


def test_proposal_without_a_settlement_write_recovers_on_the_next_message(
    repository,
) -> None:
    """proposal은 커밋됐는데 정산 write가 실패한 run이 영구 409로 굳지 않는다.

    이 상태에서 run은 ACTIVE가 아니므로 이후 모든 메시지가 CHAPTER_NOT_ACTIVE를 받는데,
    proposal은 이미 커밋돼 재제출도 불가능하다 — 사람이 손대지 않으면 빠져나올 수 없는
    상태였다. 다음 메시지가 정산을 다시 기록하고 최종 대사까지 이어가야 한다.
    """

    flaky = _FlakySettlementRepository(repository)
    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(_ch1_pass_pipeline()),
        repository=flaky,
    )
    run_id = store.create(
        character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID
    )["runId"]
    for message in _CH1_PASS_MESSAGES:
        store.send_message(run_id, message)

    flaky.fail_record_settlement_once = True
    with pytest.raises(ChapterRepositoryError):
        store.send_message(run_id, _CH1_PROPOSAL)

    # 좌초 상태: proposal은 있고 정산은 없으며 상태는 RESOLVING.
    stranded = store.get(run_id)
    assert stranded["chapter"]["status"] == "RESOLVING"
    assert stranded["settlement"] is None

    dto = store.send_message(run_id, "아무 말이나 보내도 재시도만 일어난다")

    assert dto["chapter"]["status"] == "COMPLETED"
    assert dto["settlement"]["outcome"] == "PASS"
    assert dto["characterDialogue"] == _CH1_FINAL_LINE
    # 재기동한 프로세스가 읽어도 같은 완결 상태여야 한다(정산이 실제로 기록됐다는 증거).
    reread = RunStore(
        pipeline_factory=ScriptedPipelineFactory(_ch1_pass_pipeline()),
        repository=repository,
    ).get(run_id)
    assert reread["settlement"] == dto["settlement"]
    assert reread["chapter"]["status"] == "COMPLETED"


def test_finalize_recovers_exhausted_run_after_settlement_write_failure(
    repository,
) -> None:
    """정산 write가 실패한 소진 run은 다음 `/finalize`가 복구한다 — 메시지가 아니라.

    턴 예산이 끝나면 `commit_turn`이 `ACTIVE → RESOLVING`을 커밋하고 입력이 닫힌다.
    정산은 `/finalize`의 것이고 `record_settlement`은 그 안의 별도 write다. 그 write가
    실패하면 proposal도 정산도 없는 RESOLVING이 남는데, 이 상태의 소유자는 여전히
    finalize다: 11번째 메시지는 CHAPTER_NOT_ACTIVE여야 하고(일반 턴이 정산을 가로채면
    안 된다), 다시 부른 finalize가 같은 커밋 상태에서 정산을 마쳐야 한다.
    """

    turn_limit = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH1_UID).contract.turn_limit
    pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue(f"대사 {n}.") for n in range(1, turn_limit + 1)],
        assess_script=[
            StubAssessment(
                simple_assessment("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY)
            )
            for _ in range(turn_limit)
        ],
    )
    flaky = _FlakySettlementRepository(repository)
    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(pipeline), repository=flaky
    )
    run_id = store.create(
        character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID
    )["runId"]
    for turn_no in range(1, turn_limit + 1):
        store.send_message(run_id, f"메시지 {turn_no}.")

    # 턴을 다 써도 정산은 없다 — 입력만 닫힌 채 finalize를 기다린다.
    exhausted = store.get(run_id)
    assert exhausted["chapter"]["status"] == "RESOLVING"
    assert exhausted["settlement"] is None
    assert exhausted["turn"]["used"] == turn_limit

    flaky.fail_record_settlement_once = True
    with pytest.raises(ChapterRepositoryError):
        store.finalize(run_id, client_action_id="failed-finalize")

    # 좌초 상태는 소진 직후와 구별되지 않는다 — 그래서 복구도 같은 소유자가 한다.
    stranded = store.get(run_id)
    assert stranded["chapter"]["status"] == "RESOLVING"
    assert stranded["settlement"] is None

    # 11번째 메시지는 정산을 대신하지 않는다 — 입력은 이미 닫혔다.
    with pytest.raises(ChapterNotActive):
        store.send_message(run_id, "11번째 메시지")

    settled = store.finalize(run_id, client_action_id="finalize-after-exhaustion")

    assert settled["chapter"]["status"] == "COMPLETED"
    assert settled["settlement"] is not None
    # 이 호출은 턴을 소비하지 않는다 — 대사를 새로 만들지 않았으므로 지어내지도 않는다.
    assert settled["turn"]["used"] == turn_limit

    reread = RunStore(
        pipeline_factory=ScriptedPipelineFactory(pipeline), repository=repository
    ).get(run_id)
    assert reread["settlement"] == settled["settlement"]
    assert reread["chapter"]["status"] == "COMPLETED"


def test_finalize_recovers_exhausted_run_after_a_barrier_timeout(
    repository,
) -> None:
    """두 번째 좌초 진입점 — enqueue 모드에서 워커보다 finalize가 먼저 오는 경우.

    소진된 run에 워커가 아직 못 따라온 채로 finalize가 들어오면 정산을 **추정하지 않고**
    barrier에서 timeout해야 한다(그 사이 run은 그대로 재시도 가능해야 한다). 워커가
    비운 뒤 같은 finalize를 다시 부르면 그때 정산이 끝난다. 복구 창을 소유자 경계에서
    확인하는 것이라, 11번째 임의 메시지로 정산을 유도하던 예전 갈래를 대체한다.
    """

    turn_limit = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH1_UID).contract.turn_limit
    pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue(f"대사 {n}.") for n in range(1, turn_limit + 1)],
        assess_script=[
            StubAssessment(
                simple_assessment("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY)
            )
            for _ in range(turn_limit)
        ],
    )
    content_source = FileContentSource(DATA)
    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(pipeline),
        content_source=content_source,
        repository=repository,
        assessment_mode=ASSESSMENT_MODE_ENQUEUE,
        final_barrier_timeout_seconds=0.5,
    )
    run_id = store.create(
        character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID
    )["runId"]
    for turn_no in range(1, turn_limit + 1):
        store.send_message(run_id, f"메시지 {turn_no}.")

    # 워커가 아직 한 잡도 안 돌았다 — finalize는 추정 대신 timeout한다.
    with pytest.raises(AssessmentBarrierTimeout):
        store.finalize(run_id, client_action_id="finalize-before-worker")

    stranded = store.get(run_id)
    assert stranded["chapter"]["status"] == "RESOLVING"
    assert stranded["settlement"] is None
    assert stranded["turn"]["used"] == turn_limit

    worker = AssessmentWorker(
        repository=repository,
        pipeline_factory=ScriptedPipelineFactory(pipeline),
        content_source=content_source,
        config=WorkerConfig(batch_size=turn_limit),
    )
    while worker.run_once():
        pass

    settled = store.finalize(run_id, client_action_id="finalize-after-worker")

    assert settled["chapter"]["status"] == "COMPLETED"
    assert settled["settlement"] is not None
    assert settled["debug"]["assessedThroughTurn"] == turn_limit
