"""Real-runtime run scenarios shared by repository, serde, worker and API tests."""

from __future__ import annotations

from dataclasses import replace
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from relationship_quest_chat.adapters.content.compiled_repository import CompiledContentRepository
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime, ChapterSnapshot
from relationship_quest_chat.content_cli.compiler import AggregateCompiler
from relationship_quest_chat.content_cli.loader import load_data_tree
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, ChapterStatus
from relationship_quest_chat.domain.content.aggregates import GenerationModelConfigSelection
from relationship_quest_chat.domain.relationship.models import (
    Direction,
    RelationshipAxis,
)
from relationship_quest_chat.domain.topic.models import (
    TopicActivity,
    TopicActor,
    TopicEventCandidate,
    TopicEventKind,
)
from relationship_quest_chat.ports.chapter_run_repository import (
    NewRun,
)
from tests.support.content import (
    ACTIVE_CHARACTER_UIDS,
    ARCHIVED_HAN_QUEST_REVISION,
    DATA,
    archived_chapter_content,
)
from tests.support.content_artifacts import materialize_repository_contract_content
from tests.support.proposals import impact

MUSICAL_LINE = "저는 뮤지컬을 자주 보러 가요. 배우마다 달라서 몇 번씩 봐요."


MUSICAL_EVIDENCE = "뮤지컬을 자주 보러 가요"


def start_run(run_id: str, chapter_id: str) -> tuple[ChapterRuntime, ChapterSnapshot]:
    """Start from an authored chapter key of the archived donor quest."""

    runtime = ChapterRuntime()
    snapshot = runtime.start(run_id, **start_run_kwargs(chapter_id))
    return runtime, snapshot


def start_run_kwargs(chapter_id: str = "FIRST_MEETING_CAFE") -> dict:
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, chapter_id)
    return {
        "contract": content.contract,
        "initial_state": content.definition.initial_state,
        "assets": content.assets,
    }


def play_turn(
    runtime: ChapterRuntime,
    snapshot: ChapterSnapshot,
    *,
    user_message: str,
    character_dialogue: str,
    assessment: TurnAssessment | None = None,
    assess: bool = True,
) -> ChapterSnapshot:
    snapshot = runtime.commit_dialogue(
        snapshot, user_message=user_message, character_dialogue=character_dialogue
    )
    if assess:
        snapshot = runtime.submit_assessment(
            snapshot,
            turn_no=len(snapshot.dialogue_turns),
            assessment=assessment if assessment is not None else TurnAssessment(),
        )
    return snapshot


def musical_disclosure() -> TopicEventCandidate:
    return TopicEventCandidate(
        activity=TopicActivity.MUSICAL,
        kind=TopicEventKind.PREFERENCE_DISCLOSED,
        actor=TopicActor.CHARACTER,
        evidence=MUSICAL_EVIDENCE,
    )


def ch1_ready(run_id: str) -> tuple[ChapterRuntime, ChapterSnapshot]:
    """PASS 직전의 ch1 run: positive 4턴 / distinct reason 4종 / 뮤지컬 취향 공개."""

    runtime, snapshot = start_run(run_id, "FIRST_MEETING_CAFE")
    axis = RelationshipAxis
    snapshot = play_turn(
        runtime,
        snapshot,
        user_message="안녕하세요, 저도 뮤지컬 좋아해요.",
        character_dialogue=MUSICAL_LINE,
        assessment=TurnAssessment(
            impacts=(
                impact(axis.FAMILIARITY, "SHARED_INTEREST"),
                impact(axis.COMFORT, "SHARED_INTEREST"),
            ),
            flag_candidates=frozenset({"SHARED_INTEREST_DISCOVERED"}),
            topic_event_candidates=(musical_disclosure(),),
            meaningful=True,
        ),
    )
    snapshot = play_turn(
        runtime,
        snapshot,
        user_message="어떤 작품이 제일 좋았어요?",
        character_dialogue="가장 최근에 본 소극장 공연이 오래 남았어요.",
        assessment=TurnAssessment(
            impacts=(impact(axis.TRUST, "RESPECTFUL_CURIOSITY"),),
            meaningful=True,
        ),
    )
    snapshot = play_turn(
        runtime,
        snapshot,
        user_message="저는 사실 공연을 잘 몰라서 늘 혼자 봤어요.",
        character_dialogue="혼자 보는 것도 저는 좋아해요. 편하잖아요.",
        assessment=TurnAssessment(
            impacts=(
                impact(axis.TRUST, "THOUGHTFUL_SELF_DISCLOSURE"),
                impact(axis.FAMILIARITY, "THOUGHTFUL_SELF_DISCLOSURE"),
            ),
            meaningful=True,
        ),
    )
    snapshot = play_turn(
        runtime,
        snapshot,
        user_message="오늘 많이 피곤하셨을 텐데 나와주셔서 고마워요.",
        character_dialogue="그렇게 말해주니 마음이 좀 놓이네요.",
        assessment=TurnAssessment(
            impacts=(impact(axis.COMFORT, "EMPATHETIC_RESPONSE"),),
            meaningful=True,
        ),
    )
    return runtime, snapshot


def scenario_active_assessed() -> ChapterSnapshot:
    """① 일반 턴 2개 + assessment 전부 도착(ACTIVE)."""

    runtime, snapshot = start_run("run_serde0001", "FIRST_MEETING_CAFE")
    snapshot = play_turn(
        runtime,
        snapshot,
        user_message="안녕하세요, 처음 뵙겠습니다.",
        character_dialogue=MUSICAL_LINE,
        assessment=TurnAssessment(
            impacts=(impact(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),),
            topic_event_candidates=(musical_disclosure(),),
            meaningful=True,
        ),
    )
    snapshot = play_turn(
        runtime,
        snapshot,
        user_message="저도 그런 취향이에요.",
        character_dialogue="비슷한 사람 만나기 쉽지 않은데 반갑네요.",
        assessment=TurnAssessment(
            impacts=(impact(RelationshipAxis.TRUST, "RESPECTFUL_CURIOSITY"),),
            meaningful=True,
        ),
    )
    assert snapshot.status is ChapterStatus.ACTIVE
    assert snapshot.assessed_through_turn == 2
    return snapshot


def scenario_meaningful_not_positive() -> ChapterSnapshot:
    """meaningful이지만 positive가 아닌 턴을 포함한 ch1 run.

    엔진의 `positive`는 `meaningful and 적용 delta 합 > 0 and not blockers_added`다
    (relationship/engine.py). 부정 reason 한 턴이면 두 수가 갈라진다 —
    `aggregate.meaningful_count`(관측용)와 `distinct_positive_reasons`(judge와 같은
    정의)가 서로의 정의로 드리프트하는 것을 잡는 유일한 시나리오다. 덤으로 BLOCKER
    relationship_event 행도 이 시나리오에서만 나온다.
    """

    runtime, snapshot = start_run("run_serde0009", "FIRST_MEETING_CAFE")
    snapshot = play_turn(
        runtime,
        snapshot,
        user_message="저도 뮤지컬 좋아해요.",
        character_dialogue=MUSICAL_LINE,
        assessment=TurnAssessment(
            impacts=(impact(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),),
            topic_event_candidates=(musical_disclosure(),),
            meaningful=True,
        ),
    )
    snapshot = play_turn(
        runtime,
        snapshot,
        user_message="번호 안 주면 안 보내드릴 건데요.",
        character_dialogue="그런 말씀은 좀 불편하네요.",
        assessment=TurnAssessment(
            impacts=(
                impact(
                    RelationshipAxis.TRUST,
                    "PRESSURE_OR_HOSTILITY",
                    direction=Direction.DOWN,
                ),
            ),
            blocker_candidates=frozenset({"BOUNDARY_VIOLATION"}),
            meaningful=True,
        ),
    )
    snapshot = play_turn(
        runtime,
        snapshot,
        user_message="아 죄송해요, 농담이었어요.",
        character_dialogue="네... 괜찮아요.",
        assessment=TurnAssessment(),
    )
    assert [record.meaningful for record in snapshot.evidence_ledger.records] == [
        True,
        True,
        False,
    ]
    assert [record.positive for record in snapshot.evidence_ledger.records] == [
        True,
        False,
        False,
    ]
    return snapshot


def scenario_pending_out_of_order() -> ChapterSnapshot:
    """② assessment 미도착 + 역순 도착(assessed_through < 커밋 턴 수).

    턴 1은 impacts 0개(빈 evidence 턴)라 relationship_events가 envelope 한 행뿐이고,
    턴 3의 assessment는 저장만 되고 project되지 않는다.
    """

    runtime, snapshot = start_run("run_serde0002", "FIRST_MEETING_CAFE")
    snapshot = play_turn(
        runtime,
        snapshot,
        user_message="음... 뭐라고 말해야 할지 모르겠네요.",
        character_dialogue="천천히 얘기해도 괜찮아요.",
        assessment=TurnAssessment(),
    )
    snapshot = play_turn(
        runtime,
        snapshot,
        user_message="여기 자주 오세요?",
        character_dialogue="가끔요. 조용해서 좋아하는 곳이에요.",
        assess=False,
    )
    snapshot = play_turn(
        runtime,
        snapshot,
        user_message="분위기가 정말 좋네요.",
        character_dialogue="그렇게 봐주시니 다행이에요.",
        assess=False,
    )
    snapshot = runtime.submit_assessment(
        snapshot,
        turn_no=3,
        assessment=TurnAssessment(
            impacts=(impact(RelationshipAxis.COMFORT, "EMPATHETIC_RESPONSE"),),
            meaningful=True,
        ),
    )
    assert snapshot.assessed_through_turn == 1
    assert snapshot.pending_assessment_turns == (2, 3)
    assert len(snapshot.assessment_submissions) == 2
    return snapshot


def scenario_ch2_active_with_selection() -> ChapterSnapshot:
    """③ 작품 선택 topic을 포함한 ch2 ACTIVE run."""

    runtime, snapshot = start_run("run_serde0003", "FIRST_DATE_MUSICAL")
    axis = RelationshipAxis
    snapshot = play_turn(
        runtime,
        snapshot,
        user_message="오늘 기다렸어요.",
        character_dialogue="저도요. 로비가 벌써 붐비네요.",
        assessment=TurnAssessment(
            impacts=(impact(axis.FAMILIARITY, "SHARED_INTEREST"),), meaningful=True
        ),
    )
    snapshot = play_turn(
        runtime,
        snapshot,
        user_message="공연 전에 뭐 마실래요?",
        character_dialogue="따뜻한 걸로 하나 사올게요.",
    )
    snapshot = play_turn(
        runtime,
        snapshot,
        user_message="저는 유리 도시 쪽이 더 끌려요. 그걸로 봐요.",
        character_dialogue="좋아요, 그럼 그걸로 예매할게요.",
        assessment=TurnAssessment(
            impacts=(impact(axis.TRUST, "RESPECTFUL_CURIOSITY"),),
            topic_event_candidates=(
                TopicEventCandidate(
                    activity=TopicActivity.MUSICAL,
                    kind=TopicEventKind.OPTION_SELECTED,
                    actor=TopicActor.USER,
                    evidence="유리 도시",
                    candidate_id="glass-city",
                ),
            ),
            meaningful=True,
        ),
    )
    snapshot = play_turn(
        runtime,
        snapshot,
        user_message="자리는 어디예요?",
        character_dialogue="중앙 블록이에요. 잘 보일 거예요.",
    )
    snapshot = play_turn(
        runtime,
        snapshot,
        user_message="곧 시작하겠네요.",
        character_dialogue="저도 기대돼요. 조금 더 이야기해요.",
        assessment=TurnAssessment(
            impacts=(impact(axis.COMFORT, "EMPATHETIC_RESPONSE"),), meaningful=True
        ),
    )
    assert snapshot.status is ChapterStatus.ACTIVE
    return snapshot


def scenario_resolving_pass() -> ChapterSnapshot:
    """④ proposal → settle(PASS)까지. 아직 final 대사 없음(RESOLVING)."""

    runtime, snapshot = ch1_ready("run_serde0004")
    snapshot = runtime.begin_final_proposal(
        snapshot,
        user_message="그럼 다음에 저랑 뮤지컬 같이 보러 가실래요?",
        evidence="뮤지컬 같이 보러 가실래요",
    )
    snapshot = runtime.settle(snapshot)
    assert snapshot.status is ChapterStatus.RESOLVING
    assert snapshot.settlement is not None
    assert snapshot.settlement.outcome is ChapterOutcome.PASS
    assert snapshot.final_character_dialogue is None
    return snapshot


def scenario_completed_pass() -> ChapterSnapshot:
    """⑤ complete까지(COMPLETED, objective event 2건 + completion_events 3건)."""

    runtime, snapshot = ch1_ready("run_serde0005")
    snapshot = runtime.begin_final_proposal(
        snapshot,
        user_message="그럼 다음에 저랑 뮤지컬 같이 보러 가실래요?",
        evidence="뮤지컬 같이 보러 가실래요",
    )
    snapshot = runtime.settle(snapshot)
    snapshot = runtime.complete(
        snapshot,
        final_character_dialogue="좋아요. 대신 제가 작품은 고를게요.",
    )
    assert snapshot.status is ChapterStatus.COMPLETED
    assert len(snapshot.objective_ledger.records) == 2
    assert snapshot.completion_events == snapshot.contract.completion_events
    return snapshot


def scenario_no_proposal_fail() -> ChapterSnapshot:
    """⑥ 10턴 무제안 FAIL(COMPLETED, final_proposal 없음)."""

    runtime, snapshot = start_run("run_serde0006", "FIRST_MEETING_CAFE")
    axis = RelationshipAxis
    cycle = (
        (axis.FAMILIARITY, "SHARED_INTEREST"),
        (axis.TRUST, "RESPECTFUL_CURIOSITY"),
        (axis.COMFORT, "EMPATHETIC_RESPONSE"),
    )
    for turn_no in range(1, 11):
        target_axis, reason = cycle[(turn_no - 1) % len(cycle)]
        snapshot = play_turn(
            runtime,
            snapshot,
            user_message=f"사용자 발화 {turn_no}",
            character_dialogue=f"캐릭터 대사 {turn_no}",
            assessment=TurnAssessment(impacts=(impact(target_axis, reason),), meaningful=True),
        )
    assert snapshot.status is ChapterStatus.RESOLVING
    snapshot = runtime.settle(snapshot)
    assert snapshot.status is ChapterStatus.COMPLETED
    assert snapshot.final_proposal is None
    assert snapshot.settlement is not None
    assert snapshot.settlement.outcome is ChapterOutcome.FAIL
    return snapshot


def scenario_settlement_only_completed() -> ChapterSnapshot:
    """⑧ 종결 커맨드로만 끝난 run — proposal도 final 대사도 없는 COMPLETED.

    `/finalize`가 대사를 만들지 않고 정산만으로 챕터를 닫는 경로다. 사용자 제안 발화가
    없었으므로 `final_proposal`/`final_character_dialogue`가 모두 None이고, 그 둘을
    증거로 삼는 objective record도 completion event도 생기지 않는다. 저장 표현은 이
    상태를 그대로 왕복할 수 있어야 한다 — 파생 규칙이 최종 대사 유무로만 갈리면 이
    스냅샷은 표현 불가능해진다.
    """

    runtime, snapshot = ch1_ready("run_serde0008")
    snapshot = runtime.settle(runtime.begin_finalization(snapshot), terminal_action_present=True)
    snapshot = runtime.complete_without_dialogue(snapshot)
    assert snapshot.status is ChapterStatus.COMPLETED
    assert snapshot.final_proposal is None
    assert snapshot.final_character_dialogue is None
    assert snapshot.settlement is not None
    assert snapshot.settlement.outcome is ChapterOutcome.PASS
    return snapshot


def scenario_ch2_completed_fail() -> ChapterSnapshot:
    """⑦ ch2 FAIL 완주 — objective record 0건인데 processed_turns는 proposal 턴.

    `objective_activity=None`인 챕터도 `complete()`가 objective engine을 한 번 돌리므로
    ledger의 `processed_turns`만 전진한다. 이 파생 규칙(ch1 완주와 같은 코드 경로)이
    record가 하나도 없는 챕터에서도 성립하는지 고정한다.
    """

    runtime, snapshot = start_run("run_serde0007", "FIRST_DATE_MUSICAL")
    for turn_no in range(1, 5):
        snapshot = play_turn(
            runtime,
            snapshot,
            user_message=f"데이트 발화 {turn_no}",
            character_dialogue=f"공연장 대사 {turn_no}",
            assessment=TurnAssessment(
                impacts=(impact(RelationshipAxis.COMFORT, "EMPATHETIC_RESPONSE"),),
                meaningful=True,
            ),
        )
    snapshot = play_turn(
        runtime,
        snapshot,
        user_message="이제 들어갈까요?",
        character_dialogue="좋아요. 아직 이야기할 시간은 충분해요.",
    )
    snapshot = runtime.begin_final_proposal(
        snapshot,
        user_message="저 사실 좋아해요. 우리 사귀는 거 어때요?",
        evidence="사귀는 거 어때요",
    )
    snapshot = runtime.settle(snapshot)
    assert snapshot.settlement is not None
    assert snapshot.settlement.outcome is ChapterOutcome.FAIL
    snapshot = runtime.complete(
        snapshot, final_character_dialogue="미안해요. 오늘은 대답을 못 하겠어요."
    )
    assert snapshot.status is ChapterStatus.COMPLETED
    assert snapshot.objective_ledger.records == ()
    return snapshot


SCENARIOS = {
    "active_assessed": scenario_active_assessed,
    "meaningful_not_positive": scenario_meaningful_not_positive,
    "pending_out_of_order": scenario_pending_out_of_order,
    "ch2_active_with_selection": scenario_ch2_active_with_selection,
    "resolving_pass": scenario_resolving_pass,
    "completed_pass": scenario_completed_pass,
    "no_proposal_fail": scenario_no_proposal_fail,
    "ch2_completed_fail": scenario_ch2_completed_fail,
    "settlement_only_completed": scenario_settlement_only_completed,
}


CHARACTER_UID = UUID("11111111-1111-4111-8111-111111111111")


CHAPTER_UID = UUID("21111111-1111-4111-8111-111111111111")


SECOND_CHAPTER_UID = UUID("21111111-1111-4111-8111-222222222222")


OTHER_CHARACTER_UID = UUID("31111111-1111-4111-8111-111111111111")


OTHER_CHAPTER_UID = UUID("41111111-1111-4111-8111-111111111111")


CHAPTER_UIDS_BY_KEY = {
    "FIRST_MEETING_CAFE": CHAPTER_UID,
    "FIRST_DATE_MUSICAL": SECOND_CHAPTER_UID,
    "WANG_FIRST_MEETING_NIGHT_STORE": OTHER_CHAPTER_UID,
}


class ReleaseBoundRepository:
    """Bind each test run to the exact release that contains its character."""

    def __init__(self, inner, release_id: str, active_release_id: str) -> None:
        self._inner = inner
        # Contract-suite assertions intentionally inspect this historical synthetic release.
        self._release_id = release_id
        self._active_release_id = active_release_id

    def __getattr__(self, name: str):
        return getattr(self._inner, name)

    def create_run(self, new_run: NewRun, *, initial_snapshot) -> None:
        release_id = (
            self._active_release_id
            if new_run.character_uid in ACTIVE_CHARACTER_UIDS
            else self._release_id
        )
        self._inner.create_run(
            replace(
                new_run,
                content=self._inner.content_repository.run_content(
                    character_uid=new_run.character_uid,
                    chapter_uid=new_run.chapter_uid,
                    release_id=release_id,
                    locale="ko",
                ),
            ),
            initial_snapshot=initial_snapshot,
        )


#: DB URL → (fixture release, active release). 콘텐츠 저장소는 불변이고 바뀌는 것은 head
#: 하나뿐이라, 두 릴리스가 남아 있고 head가 active를 가리키면 다시 발행한 결과와 같다.
#: 발행(트리 복사 + 컴파일 두 번)이 테스트 하나에 2초 넘게 들어 PG 게이트 시간을 지배했다.
_CONTRACT_RELEASES: dict[str, tuple[str, str]] = {}


def _contract_releases_intact(engine, fixture_release_id: str, active_release_id: str) -> bool:
    import sqlalchemy as sa

    from relationship_quest_chat.adapters.storage.postgres.content_schema import (
        content_release_head,
        content_releases,
    )

    with engine.connect() as conn:
        head = conn.execute(
            sa.select(content_release_head.c.release_id).where(
                content_release_head.c.singleton == 1
            )
        ).scalar_one_or_none()
        if head != active_release_id:
            return False
        return (
            conn.execute(
                sa.select(content_releases.c.id).where(content_releases.c.id == fixture_release_id)
            ).scalar_one_or_none()
            is not None
        )


def _publish_contract_releases(engine) -> tuple[str, str]:
    from relationship_quest_chat.content_cli.publish import publish

    key = engine.url.render_as_string(hide_password=True)
    cached = _CONTRACT_RELEASES.get(key)
    if cached is not None and _contract_releases_intact(engine, *cached):
        return cached

    with TemporaryDirectory(prefix="rqc-repository-contract-content-") as temporary:
        fixture_data = materialize_repository_contract_content(Path(temporary))
        fixture_report = publish(data_dir=fixture_data, engine=engine)
        # 이 fixture는 locale 축 이전 migration window도 재현한다.
        import json

        from tests.support.pointer_manifest import ko_manifest

        (fixture_data / "pointers/content-pointers-v1.json").write_text(
            json.dumps(ko_manifest(DATA), ensure_ascii=False), encoding="utf-8"
        )
        active_report = publish(data_dir=fixture_data, engine=engine)
    releases = (fixture_report.release_id, active_report.release_id)
    _CONTRACT_RELEASES[key] = releases
    return releases


def postgres_contract_repository(engine, *, run_events_enabled: bool | None = None):
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )

    fixture_release_id, active_release_id = _publish_contract_releases(engine)
    kwargs = {} if run_events_enabled is None else {"run_events_enabled": run_events_enabled}
    return ReleaseBoundRepository(
        PostgresChapterRunRepository(engine, **kwargs),
        fixture_release_id,
        active_release_id,
    )


def new_contract_run(
    run_id: str,
    *,
    user_id: str = "user_alice",
    character_uid: UUID = CHARACTER_UID,
    chapter_uid: UUID = CHAPTER_UID,
    meeting_context: str | None = "BLIND_DATE",
    carryover_from_run_id: str | None = None,
    voice_id: str | None = "1-ai",
    content_repository: CompiledContentRepository | None = None,
) -> NewRun:
    content = (content_repository or contract_content_repository()).run_content(
        character_uid=character_uid,
        chapter_uid=chapter_uid,
        locale="ko",
    )
    return NewRun(
        run_id=run_id,
        user_id=user_id,
        character_uid=character_uid,
        chapter_uid=chapter_uid,
        meeting_context=meeting_context,
        carryover_from_run_id=carryover_from_run_id,
        voice_id=voice_id,
        content=content,
    )


@lru_cache(maxsize=1)
def contract_content_repository() -> CompiledContentRepository:
    with TemporaryDirectory(prefix="rqc-contract-compiled-") as temporary:
        data_dir = materialize_repository_contract_content(Path(temporary))
        compiled = AggregateCompiler(data_dir).compile(
            load_data_tree(data_dir), GenerationModelConfigSelection.defaults()
        )
    return CompiledContentRepository(compiled, release_id="contract-release")


def turn_assessment(axis: RelationshipAxis, reason: str, **kwargs) -> TurnAssessment:
    return TurnAssessment(impacts=(impact(axis, reason),), meaningful=True, **kwargs)


# `_ch1_ready`(serde 빌더)와 같은 4턴 — 다만 여기서는 매 턴 repository를 거쳐야 하므로
# 중간 스냅샷이 필요해 단계 테이블로 편다. PASS까지 가는 이유는 `record_completion`의
# objective_events append 경로를 실제로 태우기 위해서다.
READY_STEPS = (
    (
        "안녕하세요, 저도 뮤지컬 좋아해요.",
        MUSICAL_LINE,
        TurnAssessment(
            impacts=(
                impact(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),
                impact(RelationshipAxis.COMFORT, "SHARED_INTEREST"),
            ),
            flag_candidates=frozenset({"SHARED_INTEREST_DISCOVERED"}),
            topic_event_candidates=(musical_disclosure(),),
            meaningful=True,
        ),
    ),
    (
        "어떤 작품이 제일 좋았어요?",
        "가장 최근에 본 소극장 공연이 오래 남았어요.",
        turn_assessment(RelationshipAxis.TRUST, "RESPECTFUL_CURIOSITY"),
    ),
    (
        "저는 사실 공연을 잘 몰라서 늘 혼자 봤어요.",
        "혼자 보는 것도 저는 좋아해요. 편하잖아요.",
        TurnAssessment(
            impacts=(
                impact(RelationshipAxis.TRUST, "THOUGHTFUL_SELF_DISCLOSURE"),
                impact(RelationshipAxis.FAMILIARITY, "THOUGHTFUL_SELF_DISCLOSURE"),
            ),
            meaningful=True,
        ),
    ),
    (
        "오늘 많이 피곤하셨을 텐데 나와주셔서 고마워요.",
        "그렇게 말해주니 마음이 좀 놓이네요.",
        turn_assessment(RelationshipAxis.COMFORT, "EMPATHETIC_RESPONSE"),
    ),
)


def created_run(
    repository, run_id: str = "run_contract01", *, chapter_id: str = "FIRST_MEETING_CAFE", **kwargs
):
    """빈 ACTIVE run 하나를 만들고 (runtime, snapshot, state_version)을 돌려준다."""

    runtime, snapshot = start_run(run_id, chapter_id)
    chapter_uid = kwargs.pop("chapter_uid", CHAPTER_UIDS_BY_KEY[chapter_id])
    repository.create_run(
        new_contract_run(run_id, chapter_uid=chapter_uid, **kwargs), initial_snapshot=snapshot
    )
    persisted = repository.load_run(run_id)
    assert persisted.snapshot == snapshot
    return runtime, snapshot, persisted.state_version


def commit_turn(
    repository,
    runtime: ChapterRuntime,
    run_id: str,
    snapshot,
    version: int,
    *,
    user_message: str,
    character_dialogue: str,
    client_message_id: str | None = None,
    enqueue: bool = True,
):
    after = runtime.commit_dialogue(
        snapshot, user_message=user_message, character_dialogue=character_dialogue
    )
    version = repository.commit_turn(
        run_id,
        expected_state_version=version,
        before=snapshot,
        after=after,
        client_message_id=client_message_id,
        enqueue_assessment=enqueue,
    )
    return after, version


def play_ready_turns(repository, run_id: str = "run_contract01", **kwargs):
    """PASS 직전까지 4턴을 repository를 거쳐 진행한다."""

    runtime, snapshot, version = created_run(repository, run_id, **kwargs)
    for turn_no, (user_message, dialogue, assessment) in enumerate(READY_STEPS, start=1):
        snapshot, version = commit_turn(
            repository,
            runtime,
            run_id,
            snapshot,
            version,
            user_message=user_message,
            character_dialogue=dialogue,
            client_message_id=f"cm-{turn_no}",
            enqueue=False,
        )
        before = snapshot
        snapshot = runtime.submit_assessment(before, turn_no=turn_no, assessment=assessment)
        repository.record_assessment(run_id, turn_no=turn_no, before=before, after=snapshot)
        assert repository.load_run(run_id).snapshot == snapshot
    return runtime, snapshot, version


def enqueue_turns(repository, run_id: str, count: int, **kwargs) -> None:
    runtime, snapshot, version = created_run(repository, run_id, **kwargs)
    for turn_no in range(1, count + 1):
        snapshot, version = commit_turn(
            repository,
            runtime,
            run_id,
            snapshot,
            version,
            user_message=f"사용자 발화 {turn_no}",
            character_dialogue=f"캐릭터 대사 {turn_no}",
            client_message_id=f"{run_id}-cm-{turn_no}",
        )


def play_barrier_run(repository, run_id: str, **kwargs):
    """턴 1 미평가 상태로 proposal까지 간 RESOLVING run."""

    runtime, snapshot, version = created_run(repository, run_id, **kwargs)
    snapshot, version = commit_turn(
        repository,
        runtime,
        run_id,
        snapshot,
        version,
        user_message="저도 뮤지컬 좋아해요.",
        character_dialogue=MUSICAL_LINE,
        client_message_id=f"{run_id}-cm-1",
    )
    before = snapshot
    snapshot = runtime.begin_final_proposal(
        before,
        user_message="그럼 다음에 저랑 뮤지컬 같이 보러 가실래요?",
        evidence="뮤지컬 같이 보러 가실래요",
    )
    version = repository.begin_final(
        run_id, expected_state_version=version, before=before, after=snapshot
    )
    assert repository.load_run(run_id).snapshot.status is ChapterStatus.RESOLVING
    return runtime, snapshot, version


def resolving_run_with_failed_first_turn(repository, run_id: str, **kwargs) -> None:
    """RESOLVING with cutoff 3: turn 1 FAILED, turns 2 and 3 stored and not yet projected.

    The production stuck shape (run_b237): a later result exists, so projection is a
    permanent gap and the final barrier can never pass.
    """

    from tests.support.assessment_results import stored_result_for_turn

    runtime, snapshot, version = created_run(repository, run_id, **kwargs)
    for turn_no in range(1, 4):
        snapshot, version = commit_turn(
            repository,
            runtime,
            run_id,
            snapshot,
            version,
            user_message=f"사용자 발화 {turn_no}",
            character_dialogue=f"캐릭터 대사 {turn_no}",
            client_message_id=f"{run_id}-cm-{turn_no}",
        )
    before = snapshot
    snapshot = runtime.begin_final_proposal(
        before, user_message="다음에 같이 보러 가실래요?", evidence="같이 보러 가실래요"
    )
    repository.begin_final(run_id, expected_state_version=version, before=before, after=snapshot)
    claims = {c.turn_no: c for c in repository.claim_assessment_jobs(batch=3, lease_seconds=300)}
    repository.fail_assessment_job(
        run_id, 1, retry_delay_seconds=None, claim_version=claims[1].claim_version
    )
    for turn_no in (2, 3):
        repository.store_claimed_assessment_result(
            run_id,
            result=stored_result_for_turn(repository, run_id, turn_no),
            claim_version=claims[turn_no].claim_version,
        )

