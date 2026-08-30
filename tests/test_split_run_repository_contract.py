"""`ChapterRunRepository` 공용 계약 스위트 — adapter 매개화.

여기 있는 테스트는 **어느 adapter를 끼워도 같은 의미**여야 한다. `repository` fixture만
`params`로 늘리면 태스크 4의 PostgreSQL adapter가 같은 스위트를 그대로 통과해야 한다
(`params=["memory", "postgres"]`).

시나리오는 손으로 조립하지 않고 전부 실제 `ChapterRuntime` 산출 스냅샷이다
(`tests/test_split_serde.py`의 빌더 재사용) — in-memory adapter가 직렬형만 저장하므로
이 스위트는 serde 왕복까지 함께 관통한다.

시계에 의존하는 잡 테스트는 fixture가 시계를 주입할 수 없다는 전제(PG adapter는 DB 시계를
쓴다)에서 **실 wall clock으로도 결정적인 값**만 쓴다 — lease 0초, backoff 0초/60초.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

import pytest

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, ChapterStatus
from relationship_quest_chat.domain.chapter.transcript import (
    build_successful_chapter_archive,
)
from relationship_quest_chat.domain.relationship.models import RelationshipAxis
from relationship_quest_chat.ports.chapter_run_repository import (
    ActivePlaythroughExists,
    ChapterRepositoryError,
    ConcurrentRunUpdate,
    ConflictingAssessment,
    NewRun,
    OpenRunExists,
    StaleAssessmentClaim,
    UnknownRun,
)
from tests.content_contracts import quest_spec_from
from tests.support.content_artifacts import materialize_repository_contract_content
from tests.support.proposals import impact
from tests.test_split_serde import (
    _MUSICAL_LINE,
    SCENARIOS,
    _musical_disclosure,
    _start,
    _start_kwargs,
)

ASSESSOR_VERSION = "first-meeting-turn-assessor-r5-v1"
DATA = Path(__file__).resolve().parents[1] / "data"

CHARACTER_UID = UUID("11111111-1111-4111-8111-111111111111")
CHAPTER_UID = UUID("21111111-1111-4111-8111-111111111111")
SECOND_CHAPTER_UID = UUID("21111111-1111-4111-8111-222222222222")
OTHER_CHARACTER_UID = UUID("31111111-1111-4111-8111-111111111111")
OTHER_CHAPTER_UID = UUID("41111111-1111-4111-8111-111111111111")

_CHAPTER_UIDS = {
    "FIRST_MEETING_CAFE": CHAPTER_UID,
    "FIRST_DATE_MUSICAL": SECOND_CHAPTER_UID,
    "WANG_FIRST_MEETING_NIGHT_STORE": OTHER_CHAPTER_UID,
}

_CONTENT_PINS = {
    "quest": "han-seoyun-quest-v6",
    "persona": "han-seoyun-musical-r5",
    "relationship_profile": "han-seoyun-first-meeting-r1",
    "chapter_definition": "first-meeting-cafe-han-musical-v5",
    "chapter_asset": "first-meeting-cafe-context-v2",
    "scene_activity": "musical-v1",
    "terminal_activity": "musical-v1",
    "prerequisite_activity": "musical-v1",
    "split_prompt_bundle": "first-meeting-generic-r5-v6",
    "prompt_frame": "split-frame-r5-v2",
    "dialogue_model_config": "dialogue-gemini-3-6-flash-minimal-v1",
    "assessor_model_config": "assessor-gemini-3-6-flash-low-v1",
    "final_model_config": "final-dialogue-gemini-3-6-flash-minimal-v1",
}
_GENERATION_PINS = {
    "dialogue": {
        "prompt_version": "first-meeting-dialogue-writer-r5-v3",
        "response_schema_version": "character-dialogue-v1",
        "validator_rule_set_version": None,
        "model_config_slot": "dialogue_model_config",
    },
    "assessor": {
        "prompt_version": ASSESSOR_VERSION,
        "response_schema_version": "turn-assessment-v1",
        "validator_rule_set_version": "relationship-rules-v1",
        "model_config_slot": "assessor_model_config",
    },
    "final": {
        "prompt_version": "first-meeting-final-dialogue-writer-r5-v3",
        "response_schema_version": "final-chapter-dialogue-v1",
        "validator_rule_set_version": None,
        "model_config_slot": "final_model_config",
    },
}


class _ReleaseBoundRepository:
    """Bind contract-test runs to the release published in this test database."""

    def __init__(self, inner, release_id: str, content_source) -> None:
        self._inner = inner
        self._release_id = release_id
        self.content_source = content_source

    def __getattr__(self, name: str):
        return getattr(self._inner, name)

    def create_run(self, new_run: NewRun, *, initial_snapshot) -> None:
        from relationship_quest_chat.adapters.http.service import (
            _generation_pins,
            _model_config_pins,
        )
        from relationship_quest_chat.domain.content.resolvers import (
            resolve_quest_chapter,
        )

        # run을 여는 캐릭터의 quest로 해석한다. 내려간 donor(한서윤 등)는
        # quest_spec_from이 아카이브된 exact revision으로 답하므로, 이 스위트의
        # 스냅샷·_CONTENT_PINS가 고정한 콘텐츠와 같은 것을 관통한다. 활성
        # 캐릭터로 run을 여는 다른 스위트(chat worker, poc 계열)는 그 캐릭터의
        # 활성 quest로 해석해야 챕터 바인딩이 어긋나지 않는다.
        quest = quest_spec_from(self.content_source, new_run.character_uid)
        chapter = resolve_quest_chapter(
            self.content_source,
            quest,
            new_run.chapter_uid,
        )
        revisions = {
            "quest": quest.quest_revision,
            "persona": quest.persona_revision,
            "relationship_profile": chapter.binding.profile_revision,
            **chapter.content_revisions,
        }
        configs = _model_config_pins(chapter)
        revisions.update(
            {
                "dialogue_model_config": configs["dialogue"],
                "assessor_model_config": configs["assessor"],
                "final_model_config": configs["final"],
            }
        )
        self._inner.create_run(
            replace(
                new_run,
                content_revisions=revisions,
                content_pin_version=2,
                content_release_id=self._release_id,
                generation_pins=_generation_pins(chapter),
            ),
            initial_snapshot=initial_snapshot,
        )


def postgres_contract_repository(engine):
    from relationship_quest_chat.adapters.content.pg_source import PostgresContentSource
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )
    from relationship_quest_chat.content_cli.publish import publish

    with TemporaryDirectory(prefix="rqc-repository-contract-content-") as temporary:
        fixture_data = materialize_repository_contract_content(Path(temporary))
        report = publish(data_dir=fixture_data, engine=engine)
    source = PostgresContentSource(engine)
    return _ReleaseBoundRepository(
        PostgresChapterRunRepository(engine, content_source=source),
        report.release_id,
        source,
    )


@pytest.mark.pg
def test_postgres_contract_repository_publishes_its_canonical_uid_bindings(pg_clean) -> None:
    """The PG contract fixture must publish every UID that its runs can open."""

    repository = postgres_contract_repository(pg_clean)

    quest = quest_spec_from(repository.content_source, CHARACTER_UID)
    chapter = quest.binding_for(CHAPTER_UID)

    assert quest.character_uid == CHARACTER_UID
    assert chapter.chapter_uid == CHAPTER_UID
    assert chapter.chapter_revision == (
        "fixture-repository-contract-first-meeting-cafe-han-musical-v5"
    )


# ---------------------------------------------------------------------------
# adapter 매개화
# ---------------------------------------------------------------------------


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.pg)])
def repository(request):
    if request.param == "memory":
        from relationship_quest_chat.adapters.storage.in_memory import (
            InMemoryChapterRunRepository,
        )

        return InMemoryChapterRunRepository()
    if request.param == "postgres":
        # `pg_clean`은 매 테스트마다 전 테이블을 TRUNCATE한다 — 아래 테스트들은 전부
        # **빈 저장소**를 전제로 하므로 `pg_engine`이 아니라 이쪽을 써야 한다.
        engine = request.getfixturevalue("pg_clean")
        return postgres_contract_repository(engine)
    raise AssertionError(request.param)


# ---------------------------------------------------------------------------
# 공용 헬퍼
# ---------------------------------------------------------------------------


def _new_run(
    run_id: str,
    *,
    user_id: str = "user_alice",
    quest_session_id: str | None = None,
    character_uid: UUID = CHARACTER_UID,
    chapter_uid: UUID = CHAPTER_UID,
    new_quest_session: bool = True,
    meeting_context: str | None = "BLIND_DATE",
    carryover_from_run_id: str | None = None,
    content_revisions: dict[str, str] | None = None,
    legacy: bool = True,
    voice_set: str | None = "1-ai",
) -> NewRun:
    normalized = not legacy and content_revisions is None
    return NewRun(
        run_id=run_id,
        user_id=user_id,
        quest_session_id=quest_session_id or f"quest_{run_id}",
        new_quest_session=new_quest_session,
        character_uid=character_uid,
        chapter_uid=chapter_uid,
        meeting_context=meeting_context,
        carryover_from_run_id=carryover_from_run_id,
        voice_set=voice_set,
        persona_revision="han-seoyun-musical-r4",
        prompt_versions={
            "dialogue": {"version": "first-meeting-dialogue-writer-v1", "hash": "d1"},
            "assessor": {"version": ASSESSOR_VERSION, "hash": "a2"},
            "final": {"version": "first-meeting-final-dialogue-writer-v1", "hash": "f1"},
        },
        model_configs={
            "dialogue": "dialogue-gemini-3-6-flash-minimal-v1",
            "assessor": "assessor-gemini-3-6-flash-low-v1",
            "final": "final-dialogue-gemini-3-6-flash-minimal-v1",
        },
        content_revisions=dict(_CONTENT_PINS) if normalized else (content_revisions or {}),
        content_pin_version=2 if normalized else 1,
        content_release_id="contract-release" if normalized else None,
        generation_pins=dict(_GENERATION_PINS) if normalized else {},
    )


def _assessment(axis: RelationshipAxis, reason: str, **kwargs) -> TurnAssessment:
    return TurnAssessment(impacts=(impact(axis, reason),), meaningful=True, **kwargs)


# `_ch1_ready`(serde 빌더)와 같은 4턴 — 다만 여기서는 매 턴 repository를 거쳐야 하므로
# 중간 스냅샷이 필요해 단계 테이블로 편다. PASS까지 가는 이유는 `record_completion`의
# objective_events append 경로를 실제로 태우기 위해서다.
_READY_STEPS = (
    (
        "안녕하세요, 저도 뮤지컬 좋아해요.",
        _MUSICAL_LINE,
        TurnAssessment(
            impacts=(
                impact(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),
                impact(RelationshipAxis.COMFORT, "SHARED_INTEREST"),
            ),
            flag_candidates=frozenset({"SHARED_INTEREST_DISCOVERED"}),
            topic_event_candidates=(_musical_disclosure(),),
            meaningful=True,
        ),
    ),
    (
        "어떤 작품이 제일 좋았어요?",
        "가장 최근에 본 소극장 공연이 오래 남았어요.",
        _assessment(RelationshipAxis.TRUST, "RESPECTFUL_CURIOSITY"),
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
        _assessment(RelationshipAxis.COMFORT, "EMPATHETIC_RESPONSE"),
    ),
)


def _created(
    repository, run_id: str = "run_contract01", *, chapter_id: str = "FIRST_MEETING_CAFE", **kwargs
):
    """빈 ACTIVE run 하나를 만들고 (runtime, snapshot, state_version)을 돌려준다."""

    runtime, snapshot = _start(run_id, chapter_id)
    chapter_uid = kwargs.pop("chapter_uid", _CHAPTER_UIDS[chapter_id])
    repository.create_run(
        _new_run(run_id, chapter_uid=chapter_uid, **kwargs), initial_snapshot=snapshot
    )
    persisted = repository.load_run(run_id)
    assert persisted.snapshot == snapshot
    return runtime, snapshot, persisted.state_version


def _commit(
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


def _play_ready_turns(repository, run_id: str = "run_contract01", **kwargs):
    """PASS 직전까지 4턴을 repository를 거쳐 진행한다."""

    runtime, snapshot, version = _created(repository, run_id, **kwargs)
    for turn_no, (user_message, dialogue, assessment) in enumerate(_READY_STEPS, start=1):
        snapshot, version = _commit(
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


# ---------------------------------------------------------------------------
# 생성·조회
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_create_then_load_round_trips_the_snapshot(repository, name: str) -> None:
    """어느 상태의 run이든 저장→재수화가 도메인 등가여야 한다(ledger digest까지)."""

    snapshot = SCENARIOS[name]()
    run_id = snapshot.run_id
    repository.create_run(
        _new_run(run_id, chapter_uid=_CHAPTER_UIDS[snapshot.contract.chapter_key]),
        initial_snapshot=snapshot,
    )

    persisted = repository.load_run(run_id)
    assert persisted.snapshot == snapshot
    assert persisted.snapshot.evidence_ledger.digest == snapshot.evidence_ledger.digest
    assert persisted.snapshot.topic_ledger.digest == snapshot.topic_ledger.digest
    assert persisted.snapshot.objective_ledger.digest == snapshot.objective_ledger.digest
    assert persisted.run_id == run_id
    assert persisted.character_uid == CHARACTER_UID
    assert persisted.chapter_uid == _CHAPTER_UIDS[snapshot.contract.chapter_key]
    assert isinstance(persisted.character_uid, UUID)
    assert isinstance(persisted.chapter_uid, UUID)
    expected_assessor_version = ASSESSOR_VERSION
    if isinstance(repository, _ReleaseBoundRepository):
        expected_assessor_version = (
            "first-date-turn-assessor-r5-v3"
            if snapshot.contract.chapter_key == "FIRST_DATE_MUSICAL"
            else "first-meeting-turn-assessor-r5-v3"
        )
    assert persisted.assessor_version == expected_assessor_version
    assert persisted.state_version == 0


@pytest.mark.parametrize("field", ["character_uid", "chapter_uid"])
def test_run_identity_rejects_slug_strings(repository, field: str) -> None:
    runtime, snapshot = _start("run_slug_reject", "FIRST_MEETING_CAFE")
    kwargs = {field: "han-seoyun" if field == "character_uid" else "FIRST_MEETING_CAFE"}

    with pytest.raises(TypeError, match=field):
        repository.create_run(
            _new_run("run_slug_reject", **kwargs),  # type: ignore[arg-type]
            initial_snapshot=snapshot,
        )


def test_opening_dialogue_survives_create_load_and_list(repository) -> None:
    """Header SELECT must include opening_dialogue or PG load/list AttributeError."""

    snapshot = ChapterRuntime().start(
        "run_open",
        opening_dialogue="안녕하세요, 반가워요.",
        **_start_kwargs(),
    )
    repository.create_run(_new_run("run_open"), initial_snapshot=snapshot)

    persisted = repository.load_run("run_open")
    assert persisted.snapshot.opening_dialogue == "안녕하세요, 반가워요."
    assert persisted.snapshot.dialogue_turns == ()

    listed = repository.list_runs(user_id="user_alice", character_uid=CHARACTER_UID)
    assert [run.snapshot.opening_dialogue for run in listed] == ["안녕하세요, 반가워요."]

    runtime = ChapterRuntime()
    after, _version = _commit(
        repository,
        runtime,
        "run_open",
        persisted.snapshot,
        persisted.state_version,
        user_message="안녕",
        character_dialogue="응, 안녕.",
        client_message_id="cm-open-keep",
        enqueue=False,
    )
    assert after.opening_dialogue == "안녕하세요, 반가워요."
    assert repository.load_run("run_open").snapshot.opening_dialogue == (
        "안녕하세요, 반가워요."
    )


def test_load_run_rehydrates_instead_of_handing_back_a_cached_snapshot(repository) -> None:
    """저장소는 살아있는 도메인 객체를 캐시하지 않는다 — 매 load가 재수화다.

    in-memory adapter가 이 계약을 지켜야 기본 스위트가 serde를 관통한다(PG도 같다).
    """

    snapshot = SCENARIOS["completed_pass"]()
    repository.create_run(_new_run(snapshot.run_id), initial_snapshot=snapshot)

    first = repository.load_run(snapshot.run_id).snapshot
    second = repository.load_run(snapshot.run_id).snapshot
    assert first == second == snapshot
    assert first is not second
    assert first is not snapshot
    assert first.evidence_ledger is not second.evidence_ledger
    assert first.state is not second.state


def test_load_run_rejects_an_unknown_run(repository) -> None:
    with pytest.raises(UnknownRun):
        repository.load_run("run_missing00")


def test_load_run_hides_runs_owned_by_another_user(repository) -> None:
    """소유자 불일치는 403이 아니라 존재 은닉(404)이다."""

    _created(repository, "run_owner0001", user_id="user_alice")

    assert repository.load_run("run_owner0001", user_id="user_alice").user_id == "user_alice"
    # user_id를 주지 않으면 소유자 검사를 하지 않는다(워커 경로).
    assert repository.load_run("run_owner0001").user_id == "user_alice"
    with pytest.raises(UnknownRun):
        repository.load_run("run_owner0001", user_id="user_mallory")


def test_list_runs_returns_this_owner_and_character_only(repository) -> None:
    _created(repository, "run_list00001", user_id="user_alice", character_uid=CHARACTER_UID)
    _created(
        repository,
        "run_list00002",
        user_id="user_alice",
        character_uid=OTHER_CHARACTER_UID,
        chapter_uid=OTHER_CHAPTER_UID,
    )
    _created(repository, "run_list00003", user_id="user_bob", character_uid=CHARACTER_UID)

    runs = repository.list_runs(user_id="user_alice", character_uid=CHARACTER_UID)
    assert [run.run_id for run in runs] == ["run_list00001"]
    assert runs[0].snapshot.status is ChapterStatus.ACTIVE
    assert repository.list_runs(user_id="user_nobody", character_uid=CHARACTER_UID) == ()


def test_list_runs_includes_finished_runs(repository) -> None:
    """carryover 자격 판단은 호출자 몫이므로 저장소는 상태로 거르지 않는다."""

    snapshot = SCENARIOS["completed_pass"]()
    repository.create_run(_new_run(snapshot.run_id), initial_snapshot=snapshot)
    _created(
        repository,
        "run_list00004",
        quest_session_id=f"quest_{snapshot.run_id}",
        new_quest_session=False,
    )

    runs = repository.list_runs(user_id="user_alice", character_uid=CHARACTER_UID)
    assert {run.run_id for run in runs} == {snapshot.run_id, "run_list00004"}
    assert {run.snapshot.status for run in runs} == {
        ChapterStatus.COMPLETED,
        ChapterStatus.ACTIVE,
    }


def test_a_second_open_run_in_the_same_session_is_rejected(repository) -> None:
    runtime, snapshot, version = _created(repository, "run_open00001")
    session_id = "quest_run_open00001"

    _, second = _start("run_open00002", "FIRST_MEETING_CAFE")
    with pytest.raises(OpenRunExists):
        repository.create_run(
            _new_run(
                "run_open00002",
                quest_session_id=session_id,
                new_quest_session=False,
            ),
            initial_snapshot=second,
        )
    # 거부된 run은 아무것도 남기지 않는다.
    with pytest.raises(UnknownRun):
        repository.load_run("run_open00002")


def test_a_resolving_run_also_blocks_a_new_run_in_the_session(repository) -> None:
    """열린 run은 ACTIVE만이 아니다 — 정산 대기(RESOLVING)도 계보를 점유한다.

    스키마의 `uq_chapter_runs_open` 부분 유니크 인덱스 술어가
    `status IN ('ACTIVE','RESOLVING')`인 것과 같은 의미다. ACTIVE만 막으면 proposal을
    낸 run이 정산되기 전에 같은 계보로 새 run이 열린다.
    (`_play_barrier_run`은 아래 잡 절에 있다 — RESOLVING run을 만드는 유일한 헬퍼다.)
    """

    run_id = "run_open00003"
    _play_barrier_run(repository, run_id)
    assert repository.load_run(run_id).snapshot.status is ChapterStatus.RESOLVING

    _, second = _start("run_open00004", "FIRST_MEETING_CAFE")
    with pytest.raises(OpenRunExists):
        repository.create_run(
            _new_run(
                "run_open00004",
                quest_session_id=f"quest_{run_id}",
                new_quest_session=False,
            ),
            initial_snapshot=second,
        )
    # 거부된 run은 아무것도 남기지 않는다.
    with pytest.raises(UnknownRun):
        repository.load_run("run_open00004")
    assert [
        run.run_id
        for run in repository.list_runs(user_id="user_alice", character_uid=CHARACTER_UID)
    ] == [run_id]


def test_a_new_run_is_allowed_once_the_previous_one_completes(repository) -> None:
    completed = SCENARIOS["completed_pass"]()
    repository.create_run(
        _new_run(completed.run_id, quest_session_id="quest_reuse01"),
        initial_snapshot=completed,
    )

    _, follow_up = _start("run_reuse00001", "FIRST_DATE_MUSICAL")
    repository.create_run(
        _new_run(
            "run_reuse00001",
            quest_session_id="quest_reuse01",
            new_quest_session=False,
            chapter_uid=SECOND_CHAPTER_UID,
            meeting_context=None,
            carryover_from_run_id=completed.run_id,
        ),
        initial_snapshot=follow_up,
    )
    persisted = repository.load_run("run_reuse00001")
    assert persisted.carryover_from_run_id == completed.run_id
    assert persisted.meeting_context is None
    assert persisted.snapshot == follow_up


def test_a_run_cannot_join_a_quest_session_that_does_not_exist(repository) -> None:
    _, snapshot = _start("run_nosess0001", "FIRST_MEETING_CAFE")
    with pytest.raises(ChapterRepositoryError):
        repository.create_run(
            _new_run(
                "run_nosess0001",
                quest_session_id="quest_unknown",
                new_quest_session=False,
            ),
            initial_snapshot=snapshot,
        )


def test_duplicate_run_ids_are_rejected(repository) -> None:
    _created(repository, "run_dupe00001")
    _, other = _start("run_dupe00001", "FIRST_MEETING_CAFE")
    with pytest.raises(ChapterRepositoryError):
        repository.create_run(
            _new_run("run_dupe00001", quest_session_id="quest_other01"),
            initial_snapshot=other,
        )


# ---------------------------------------------------------------------------
# 상태 전이
# ---------------------------------------------------------------------------


def test_full_lifecycle_is_persisted_at_every_step(repository) -> None:
    run_id = "run_life00001"
    runtime, snapshot, version = _play_ready_turns(repository, run_id)
    # 4번의 commit_turn만 state_version을 올린다(assessment는 올리지 않는다).
    assert version == 4
    assert repository.load_run(run_id).state_version == 4

    before = snapshot
    snapshot = runtime.begin_final_proposal(
        before,
        user_message="그럼 다음에 저랑 뮤지컬 같이 보러 가실래요?",
        evidence="뮤지컬 같이 보러 가실래요",
    )
    version = repository.begin_final(
        run_id, expected_state_version=version, before=before, after=snapshot
    )
    assert version == 5
    persisted = repository.load_run(run_id)
    assert persisted.snapshot == snapshot
    assert persisted.snapshot.status is ChapterStatus.RESOLVING

    before = snapshot
    snapshot = runtime.settle(before)
    assert snapshot.settlement is not None
    assert snapshot.settlement.outcome is ChapterOutcome.PASS
    version = repository.record_settlement(
        run_id, expected_state_version=version, before=before, after=snapshot
    )
    assert version == 6
    assert repository.load_run(run_id).snapshot == snapshot

    before = snapshot
    snapshot = runtime.complete(
        before, final_character_dialogue="좋아요. 대신 제가 작품은 고를게요."
    )
    version = repository.record_completion(
        run_id, expected_state_version=version, before=before, after=snapshot
    )
    assert version == 7
    persisted = repository.load_run(run_id)
    assert persisted.snapshot == snapshot
    assert persisted.snapshot.status is ChapterStatus.COMPLETED
    assert len(persisted.snapshot.objective_ledger.records) == 2
    assert persisted.snapshot.evidence_ledger.digest == snapshot.evidence_ledger.digest


def test_only_one_active_playthrough_exists_per_user_and_character(repository) -> None:
    _created(repository, "run_canonical01")

    with pytest.raises(ActivePlaythroughExists):
        _created(repository, "run_canonical02")

    active = repository.find_active_playthrough(
        user_id="user_alice", character_uid=CHARACTER_UID
    )
    assert active is not None
    assert active.playthrough_id == "quest_run_canonical01"
    assert active.character_uid == CHARACTER_UID
    assert active.latest_chapter_uid == CHAPTER_UID
    assert active.completed_at is None


def test_in_memory_indexes_active_playthrough_by_owner_and_character_uid() -> None:
    from relationship_quest_chat.adapters.storage.in_memory import (
        InMemoryChapterRunRepository,
    )

    repository = InMemoryChapterRunRepository()
    _created(repository, "run_indexed0001")

    assert repository._active_playthrough_by_owner_character == {
        ("user_alice", CHARACTER_UID): "quest_run_indexed0001"
    }


def test_active_playthroughs_are_separate_for_different_character_uids(repository) -> None:
    _created(repository, "run_charuid001")
    _created(
        repository,
        "run_charuid002",
        character_uid=OTHER_CHARACTER_UID,
        chapter_uid=OTHER_CHAPTER_UID,
    )

    first = repository.find_active_playthrough(
        user_id="user_alice", character_uid=CHARACTER_UID
    )
    other = repository.find_active_playthrough(
        user_id="user_alice", character_uid=OTHER_CHARACTER_UID
    )

    assert first is not None
    assert first.playthrough_id == "quest_run_charuid001"
    assert other is not None
    assert other.playthrough_id == "quest_run_charuid002"


def test_pass_completion_can_atomically_complete_the_playthrough(repository) -> None:
    run_id = "run_journeydone"
    runtime, snapshot, version = _play_ready_turns(repository, run_id)
    before = snapshot
    snapshot = runtime.begin_final_proposal(
        before,
        user_message="그럼 다음에 저랑 뮤지컬 같이 보러 가실래요?",
        evidence="뮤지컬 같이 보러 가실래요",
    )
    version = repository.begin_final(
        run_id, expected_state_version=version, before=before, after=snapshot
    )
    before = snapshot
    snapshot = runtime.settle(before)
    assert snapshot.settlement is not None
    assert snapshot.settlement.outcome is ChapterOutcome.PASS
    version = repository.record_settlement(
        run_id, expected_state_version=version, before=before, after=snapshot
    )
    before = snapshot
    snapshot = runtime.complete(before, final_character_dialogue="좋아요. 같이 가요.")

    repository.record_completion(
        run_id,
        expected_state_version=version,
        before=before,
        after=snapshot,
        complete_playthrough=True,
    )

    assert repository.find_active_playthrough(
        user_id="user_alice", character_uid=CHARACTER_UID
    ) is None
    completed = repository.find_latest_completed_playthrough(
        user_id="user_alice", character_uid=CHARACTER_UID
    )
    assert completed is not None
    assert completed.playthrough_id == f"quest_{run_id}"
    assert completed.character_uid == CHARACTER_UID
    assert completed.latest_chapter_uid == CHAPTER_UID
    assert completed.status == "COMPLETED"
    assert completed.completed_at is not None
    persisted = repository.load_run(run_id)
    assert persisted.started_at is not None
    assert persisted.completed_at is not None

    _created(repository, "run_journeynew")
    replacement = repository.find_active_playthrough(
        user_id="user_alice", character_uid=CHARACTER_UID
    )
    assert replacement is not None
    assert replacement.playthrough_id == "quest_run_journeynew"


def test_settlement_only_completion_survives_a_repository_restart(repository) -> None:
    """정산 전용 완료는 재기동 후에도 아카이브를 만들 수 있는 상태로 남는다.

    finalize 커맨드는 종단 제안도 최종 대사도 쓰지 않는다. 저장 표현에 새 컬럼을 더하지
    않고도 정산 싱글턴과 run 상태만으로 그 완료가 복원되어야, 재기동한 프로세스가 같은
    run을 계보 원천으로 다시 제시할 수 있다.
    """

    run_id = "run_settleonly1"
    runtime, snapshot, version = _play_ready_turns(repository, run_id)

    # 턴 예산을 모두 소진해 RESOLVING으로 닫는다 — 정산 전용 finalize가 도착하는 상태.
    turn_limit = snapshot.contract.turn_limit
    for turn_no in range(len(snapshot.dialogue_turns) + 1, turn_limit + 1):
        snapshot, version = _commit(
            repository,
            runtime,
            run_id,
            snapshot,
            version,
            user_message=f"이야기를 조금 더 나눠요 {turn_no}",
            character_dialogue=f"좋아요, 저도 더 듣고 싶어요 {turn_no}",
            client_message_id=f"cm-extra-{turn_no}",
            enqueue=False,
        )
        before = snapshot
        snapshot = runtime.submit_assessment(
            before,
            turn_no=turn_no,
            assessment=_assessment(RelationshipAxis.COMFORT, "EMPATHETIC_RESPONSE"),
        )
        repository.record_assessment(run_id, turn_no=turn_no, before=before, after=snapshot)
    assert len(snapshot.dialogue_turns) == turn_limit
    assert snapshot.status is ChapterStatus.RESOLVING

    before = snapshot
    snapshot = runtime.settle(before, terminal_action_present=True)
    assert snapshot.settlement is not None
    assert snapshot.settlement.outcome is ChapterOutcome.PASS
    version = repository.record_settlement(
        run_id, expected_state_version=version, before=before, after=snapshot
    )

    before = snapshot
    snapshot = runtime.complete_without_dialogue(before)
    repository.record_completion(
        run_id,
        expected_state_version=version,
        before=before,
        after=snapshot,
        client_message_id=None,
    )

    persisted = repository.load_run(run_id)
    assert persisted.snapshot == snapshot
    assert persisted.snapshot.status is ChapterStatus.COMPLETED
    assert persisted.snapshot.settlement is not None
    assert persisted.snapshot.final_proposal is None
    assert persisted.snapshot.final_character_dialogue is None
    assert persisted.snapshot.settlement.metrics.proposal_present is True
    assert len(persisted.snapshot.dialogue_turns) == turn_limit

    archive = build_successful_chapter_archive(
        persisted.snapshot,
        f"quest_{run_id}",
        chapter_uid=persisted.chapter_uid,
    )
    assert len(archive.messages) == turn_limit * 2


def test_completed_run_can_be_retried_in_the_same_active_playthrough(repository) -> None:
    completed = SCENARIOS["no_proposal_fail"]()
    playthrough_id = f"quest_{completed.run_id}"
    repository.create_run(_new_run(completed.run_id), initial_snapshot=completed)

    _created(
        repository,
        "run_retry0001",
        quest_session_id=playthrough_id,
        new_quest_session=False,
        carryover_from_run_id=None,
    )

    active = repository.find_active_playthrough(
        user_id="user_alice", character_uid=CHARACTER_UID
    )
    assert active is not None
    assert active.playthrough_id == playthrough_id
    assert active.run_count == 2


def test_commit_turn_with_a_stale_state_version_changes_nothing(repository) -> None:
    run_id = "run_cas000001"
    runtime, snapshot, version = _created(repository, run_id)
    snapshot, version = _commit(
        repository,
        runtime,
        run_id,
        snapshot,
        version,
        user_message="안녕하세요.",
        character_dialogue="안녕하세요, 반가워요.",
    )

    stale = runtime.commit_dialogue(
        snapshot, user_message="한 번 더요.", character_dialogue="네?"
    )
    with pytest.raises(ConcurrentRunUpdate):
        repository.commit_turn(
            run_id,
            expected_state_version=version - 1,
            before=snapshot,
            after=stale,
            client_message_id="cm-stale",
            enqueue_assessment=True,
        )

    persisted = repository.load_run(run_id)
    assert persisted.state_version == version
    assert persisted.snapshot == snapshot
    assert repository.find_client_message_turn(run_id, "cm-stale") is None
    assert repository.pending_assessment_stats()[0] == 1


@pytest.mark.parametrize("method", ["begin_final", "record_settlement", "record_completion"])
def test_transitions_reject_a_stale_state_version(repository, method: str) -> None:
    run_id = "run_cas000002"
    runtime, snapshot, version = _play_ready_turns(repository, run_id)
    after = runtime.begin_final_proposal(
        snapshot,
        user_message="그럼 다음에 저랑 뮤지컬 같이 보러 가실래요?",
        evidence="뮤지컬 같이 보러 가실래요",
    )
    with pytest.raises(ConcurrentRunUpdate):
        getattr(repository, method)(
            run_id, expected_state_version=version + 3, before=snapshot, after=after
        )
    assert repository.load_run(run_id).snapshot == snapshot


def test_unknown_runs_are_rejected_by_transitions(repository) -> None:
    runtime, snapshot = _start("run_ghost0001", "FIRST_MEETING_CAFE")
    after = runtime.commit_dialogue(
        snapshot, user_message="누구세요?", character_dialogue="여긴 없는 run이에요."
    )
    with pytest.raises(UnknownRun):
        repository.commit_turn(
            "run_ghost0001",
            expected_state_version=0,
            before=snapshot,
            after=after,
            client_message_id=None,
            enqueue_assessment=False,
        )


# ---------------------------------------------------------------------------
# assessment 멱등·CAS
# ---------------------------------------------------------------------------


def _one_assessed_turn(repository, run_id: str = "run_assess001"):
    runtime, snapshot, version = _created(repository, run_id)
    snapshot, version = _commit(
        repository,
        runtime,
        run_id,
        snapshot,
        version,
        user_message="저도 뮤지컬 좋아해요.",
        character_dialogue=_MUSICAL_LINE,
    )
    before = snapshot
    assessed = runtime.submit_assessment(
        before,
        turn_no=1,
        assessment=_assessment(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),
    )
    repository.record_assessment(run_id, turn_no=1, before=before, after=assessed)
    return runtime, before, assessed, version


def test_record_assessment_replays_the_same_payload_as_a_no_op(repository) -> None:
    """워커 재시도는 조용히 no-op이어야 한다 — CAS가 이미 지나갔어도 마찬가지다."""

    run_id = "run_assess001"
    _, before, assessed, version = _one_assessed_turn(repository, run_id)
    stored = repository.load_run(run_id)

    repository.record_assessment(run_id, turn_no=1, before=before, after=assessed)

    replayed = repository.load_run(run_id)
    assert replayed.snapshot == stored.snapshot
    assert replayed.snapshot == assessed
    assert replayed.state_version == version


def test_record_assessment_rejects_a_different_payload_for_the_same_turn(repository) -> None:
    run_id = "run_assess002"
    runtime, before, assessed, _ = _one_assessed_turn(repository, run_id)
    other = runtime.submit_assessment(
        before,
        turn_no=1,
        assessment=_assessment(RelationshipAxis.TRUST, "RESPECTFUL_CURIOSITY"),
    )

    with pytest.raises(ConflictingAssessment):
        repository.record_assessment(run_id, turn_no=1, before=before, after=other)
    assert repository.load_run(run_id).snapshot == assessed


def test_record_assessment_uses_the_aggregate_cursor_for_cas(repository) -> None:
    """CAS는 state_version이 아니라 aggregate의 assessed_through_turn이다."""

    run_id = "run_assess003"
    runtime, stale_before, assessed, version = _one_assessed_turn(repository, run_id)
    snapshot, version = _commit(
        repository,
        runtime,
        run_id,
        assessed,
        version,
        user_message="어떤 작품이 좋았어요?",
        character_dialogue="소극장 공연이 오래 남았어요.",
    )
    # 턴 1을 아직 반영하지 않은(assessed_through_turn=0) 갈래에서 만든 턴 2 반영 시도.
    stale_committed = runtime.commit_dialogue(
        stale_before,
        user_message="어떤 작품이 좋았어요?",
        character_dialogue="소극장 공연이 오래 남았어요.",
    )
    stale_after = runtime.submit_assessment(
        stale_committed,
        turn_no=2,
        assessment=_assessment(RelationshipAxis.TRUST, "RESPECTFUL_CURIOSITY"),
    )
    with pytest.raises(ConcurrentRunUpdate):
        repository.record_assessment(
            run_id, turn_no=2, before=stale_committed, after=stale_after
        )
    assert repository.load_run(run_id).snapshot == snapshot


def test_an_out_of_order_submission_invalidates_a_stale_snapshot(repository) -> None:
    """인접 턴을 든 두 워커가 서로의 결과를 덮어 좌초시키지 못한다.

    재현하던 결함: 턴 N의 제출-only 기록은 커서를 옮기지 않으므로 커서 CAS만으로는
    아무도 무효화하지 못한다. 그 사이에 뜬 스냅샷으로 N−1을 반영하면 N을 못 본 채
    projection이 멈추고(잡은 둘 다 DONE) N은 영원히 미투영으로 남는다.
    """

    run_id = "run_assess005"
    runtime, snapshot, version = _created(repository, run_id)
    snapshot, version = _commit(
        repository,
        runtime,
        run_id,
        snapshot,
        version,
        user_message="저도 뮤지컬 좋아해요.",
        character_dialogue=_MUSICAL_LINE,
    )
    snapshot, version = _commit(
        repository,
        runtime,
        run_id,
        snapshot,
        version,
        user_message="어떤 작품이 좋았어요?",
        character_dialogue="소극장 공연이 오래 남았어요.",
    )
    # 워커 A(턴 1)와 워커 B(턴 2)가 **둘 다 기록 전에** 같은 상태를 읽었다.
    stale_a = repository.load_run(run_id).snapshot
    stale_b = repository.load_run(run_id).snapshot
    assert stale_a.assessed_through_turn == 0

    # B가 먼저 쓴다 — 턴 1이 없으므로 제출만 저장되고 커서는 그대로다.
    after_b = runtime.submit_assessment(
        stale_b, turn_no=2, assessment=_assessment(RelationshipAxis.TRUST, "RESPECTFUL_CURIOSITY")
    )
    repository.record_assessment(run_id, turn_no=2, before=stale_b, after=after_b)
    assert repository.load_run(run_id).snapshot.assessed_through_turn == 0

    # A가 자기 낡은 스냅샷으로 턴 1을 쓰려 한다. 커서는 안 움직였지만 제출 집합이 달라졌다.
    after_a = runtime.submit_assessment(
        stale_a,
        turn_no=1,
        assessment=_assessment(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),
    )
    with pytest.raises(ConcurrentRunUpdate):
        repository.record_assessment(run_id, turn_no=1, before=stale_a, after=after_a)
    # 거부된 시도는 아무것도 바꾸지 않는다.
    assert repository.load_run(run_id).snapshot.assessed_through_turn == 0

    # 워커의 재시도 경로: 새로 읽어 다시 얹으면 두 턴이 한꺼번에 투영된다.
    fresh = repository.load_run(run_id).snapshot
    retried = runtime.submit_assessment(
        fresh,
        turn_no=1,
        assessment=_assessment(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),
    )
    repository.record_assessment(run_id, turn_no=1, before=fresh, after=retried)

    persisted = repository.load_run(run_id)
    assert persisted.snapshot.assessed_through_turn == 2
    # 수정 전 증상(제출은 durable한데 영원히 미투영)이 남아 있지 않다.
    assert {s.turn_no for s in persisted.snapshot.assessment_submissions} == {1, 2}
    assert all(
        s.turn_no <= persisted.snapshot.assessed_through_turn
        for s in persisted.snapshot.assessment_submissions
    )
    assert persisted.state_version == version


def test_record_assessment_does_not_bump_the_state_version(repository) -> None:
    run_id = "run_assess004"
    _, _, _, version = _one_assessed_turn(repository, run_id)
    persisted = repository.load_run(run_id)
    assert persisted.state_version == version == 1
    assert persisted.snapshot.assessed_through_turn == 1


# ---------------------------------------------------------------------------
# 쓰기 분할 (assessment 커서 경로 ↔ 상태 전이 경로)
# ---------------------------------------------------------------------------
#
# 두 경로는 잠금이 다르다(aggregate CAS ↔ state_version CAS). 그래서 서로의 컬럼을 쓰면
# 어느 쪽 CAS도 그것을 막지 못한다. 아래 둘은 그 분할을 **stale한 before**로 고정한다 —
# 실제로 워커와 턴 경로가 각자 뜬 스냅샷을 들고 오는 형상이 바로 이것이다.


def test_record_assessment_does_not_move_the_run_out_of_resolving(repository) -> None:
    """proposal 이전 갈래로 반영해도 RESOLVING이 풀리지 않는다.

    final barrier가 기다리는 그 run을 ACTIVE로 되돌리면 barrier도 RESOLVING 우선 claim도
    함께 무너진다. `record_assessment`는 status를 쓰지 않는다.
    """

    run_id = "run_part00001"
    runtime, committed, version = _created(repository, run_id)
    committed, version = _commit(
        repository,
        runtime,
        run_id,
        committed,
        version,
        user_message="저도 뮤지컬 좋아해요.",
        character_dialogue=_MUSICAL_LINE,
        client_message_id="cm-1",
    )
    resolving = runtime.begin_final_proposal(
        committed,
        user_message="그럼 다음에 저랑 뮤지컬 같이 보러 가실래요?",
        evidence="뮤지컬 같이 보러 가실래요",
    )
    version = repository.begin_final(
        run_id, expected_state_version=version, before=committed, after=resolving
    )

    # 워커는 proposal 이전에 뜬 스냅샷으로 턴 1을 반영한다 — 정상적인 barrier drain이다.
    assessed = runtime.submit_assessment(
        committed,
        turn_no=1,
        assessment=_assessment(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),
    )
    repository.record_assessment(run_id, turn_no=1, before=committed, after=assessed)

    persisted = repository.load_run(run_id)
    assert persisted.snapshot.status is ChapterStatus.RESOLVING
    assert persisted.snapshot.final_proposal is not None
    assert persisted.state_version == version
    # 그러면서 assessment 자체는 정상 반영된다.
    assert persisted.snapshot.assessed_through_turn == 1
    assert len(persisted.snapshot.evidence_ledger.records) == 1


def test_a_transition_does_not_clobber_a_projected_assessment(repository) -> None:
    """assessment를 보지 못한 갈래로 다음 턴을 커밋해도 직전 projection이 살아남는다.

    `state_version`은 assessment가 올리지 않으므로 이 커밋의 CAS는 **정상 통과한다** —
    즉 CAS가 막아주지 않는다. 전이 경로가 aggregate와 커서를 쓰지 않는 것만이 방어선이다.
    """

    run_id = "run_part00002"
    runtime, committed, version = _created(repository, run_id)
    committed, version = _commit(
        repository,
        runtime,
        run_id,
        committed,
        version,
        user_message="저도 뮤지컬 좋아해요.",
        character_dialogue=_MUSICAL_LINE,
        client_message_id="cm-1",
    )

    assessed = runtime.submit_assessment(
        committed,
        turn_no=1,
        assessment=_assessment(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),
    )
    repository.record_assessment(run_id, turn_no=1, before=committed, after=assessed)

    # 턴 2는 턴 1 반영을 보지 못한 갈래(`committed`)에서 온다.
    after = runtime.commit_dialogue(
        committed,
        user_message="어떤 작품이 좋았어요?",
        character_dialogue="소극장 공연이 오래 남았어요.",
    )
    version = repository.commit_turn(
        run_id,
        expected_state_version=version,
        before=committed,
        after=after,
        client_message_id="cm-2",
        enqueue_assessment=True,
    )

    persisted = repository.load_run(run_id)
    assert len(persisted.snapshot.dialogue_turns) == 2
    # 턴 1 projection은 그대로다 — 커서도 축도 원장도.
    assert persisted.snapshot.assessed_through_turn == 1
    assert len(persisted.snapshot.evidence_ledger.records) == 1
    assert persisted.snapshot.state == assessed.state


# ---------------------------------------------------------------------------
# clientMessageId 멱등 조회
# ---------------------------------------------------------------------------


def test_find_client_message_turn_round_trips(repository) -> None:
    run_id = "run_cmid00001"
    runtime, snapshot, version = _created(repository, run_id)
    snapshot, version = _commit(
        repository,
        runtime,
        run_id,
        snapshot,
        version,
        user_message="안녕하세요.",
        character_dialogue="반가워요.",
        client_message_id="cm-1",
    )
    snapshot, version = _commit(
        repository,
        runtime,
        run_id,
        snapshot,
        version,
        user_message="여기 자주 오세요?",
        character_dialogue="가끔요.",
        client_message_id=None,
    )

    assert repository.find_client_message_turn(run_id, "cm-1") == 1
    assert repository.find_client_message_turn(run_id, "cm-unknown") is None
    # 같은 clientMessageId라도 run이 다르면 별개다.
    _created(repository, "run_cmid00002", user_id="user_bob")
    assert repository.find_client_message_turn("run_cmid00002", "cm-1") is None


def test_record_completion_stores_the_final_turns_client_message_id(repository) -> None:
    """종단 턴의 멱등 키는 `record_completion`이 쓰는 FINAL 행이 싣는다.

    일반 턴의 키는 `commit_turn`이 쓰지만 종단 턴에는 `commit_turn`이 없다 — proposal은
    `begin_final`, 대사 행은 완료 차분이 만든다. 이 키가 없으면 재전송된 proposal이
    저장된 정산 결과를 되받지 못한다(스펙 §4.1).
    """

    run_id = "run_cmidfin01"
    runtime, snapshot, version = _play_ready_turns(repository, run_id)
    before = snapshot
    snapshot = runtime.begin_final_proposal(
        before,
        user_message="그럼 다음에 저랑 뮤지컬 같이 보러 가실래요?",
        evidence="뮤지컬 같이 보러 가실래요",
    )
    version = repository.begin_final(
        run_id, expected_state_version=version, before=before, after=snapshot
    )
    # proposal만 커밋된 시점에는 FINAL 행이 아직 없으므로 키도 없다.
    assert repository.find_client_message_turn(run_id, "cm-final") is None
    before = snapshot
    snapshot = runtime.settle(before)
    version = repository.record_settlement(
        run_id, expected_state_version=version, before=before, after=snapshot
    )

    before = snapshot
    snapshot = runtime.complete(before, final_character_dialogue="좋아요. 작품은 같이 골라요.")
    version = repository.record_completion(
        run_id,
        expected_state_version=version,
        before=before,
        after=snapshot,
        client_message_id="cm-final",
    )

    assert snapshot.final_proposal is not None
    assert repository.find_client_message_turn(run_id, "cm-final") == (
        snapshot.final_proposal.turn_no
    )
    # 일반 턴의 키와 공존한다(run 스코프 부분 유니크 인덱스).
    assert repository.find_client_message_turn(run_id, "cm-1") == 1


def test_a_retried_completion_stores_the_final_client_message_id_once(repository) -> None:
    """실패한 최종 대사 생성 뒤 **같은 키로** 재완료해도 충돌하지 않는다.

    store의 `_retry_final`이 정확히 이 형태다: 첫 시도는 `record_completion`에 닿기 전에
    (대사 생성에서) 죽으므로 FINAL 행도 키도 남지 않는다. 그래서 재시도가 같은
    clientMessageId를 다시 실어도 `uq_dialogue_turns_client_msg`와 부딪히지 않아야 하고,
    성공한 뒤에는 그 키가 정확히 한 번만 저장돼 있어야 한다.
    """

    run_id = "run_cmidfin02"
    runtime, snapshot, version = _play_ready_turns(repository, run_id)
    before = snapshot
    snapshot = runtime.begin_final_proposal(
        before,
        user_message="그럼 다음에 저랑 뮤지컬 같이 보러 가실래요?",
        evidence="뮤지컬 같이 보러 가실래요",
    )
    version = repository.begin_final(
        run_id, expected_state_version=version, before=before, after=snapshot
    )
    before = snapshot
    settled = runtime.settle(before)
    version = repository.record_settlement(
        run_id, expected_state_version=version, before=before, after=settled
    )
    # ← 첫 최종 대사 생성이 실패한 지점. `record_completion`은 호출되지 않았다.
    assert repository.load_run(run_id).snapshot.final_character_dialogue is None
    assert repository.find_client_message_turn(run_id, "cm-final") is None

    completed = runtime.complete(settled, final_character_dialogue="좋아요. 그때 봐요.")
    version = repository.record_completion(
        run_id,
        expected_state_version=version,
        before=settled,
        after=completed,
        client_message_id="cm-final",
    )

    persisted = repository.load_run(run_id)
    assert persisted.snapshot.status is ChapterStatus.COMPLETED
    assert persisted.snapshot == completed
    assert completed.final_proposal is not None
    assert repository.find_client_message_turn(run_id, "cm-final") == (
        completed.final_proposal.turn_no
    )


def test_reusing_a_client_message_id_for_another_turn_is_rejected(repository) -> None:
    run_id = "run_cmid00003"
    runtime, snapshot, version = _created(repository, run_id)
    snapshot, version = _commit(
        repository,
        runtime,
        run_id,
        snapshot,
        version,
        user_message="안녕하세요.",
        character_dialogue="반가워요.",
        client_message_id="cm-1",
    )

    after = runtime.commit_dialogue(
        snapshot, user_message="또 왔어요.", character_dialogue="또 오셨네요."
    )
    with pytest.raises(ChapterRepositoryError):
        repository.commit_turn(
            run_id,
            expected_state_version=version,
            before=snapshot,
            after=after,
            client_message_id="cm-1",
            enqueue_assessment=True,
        )
    persisted = repository.load_run(run_id)
    assert persisted.snapshot == snapshot
    assert persisted.state_version == version


# ---------------------------------------------------------------------------
# assessment jobs (outbox)
# ---------------------------------------------------------------------------


def _enqueue_turns(repository, run_id: str, count: int, **kwargs) -> None:
    runtime, snapshot, version = _created(repository, run_id, **kwargs)
    for turn_no in range(1, count + 1):
        snapshot, version = _commit(
            repository,
            runtime,
            run_id,
            snapshot,
            version,
            user_message=f"사용자 발화 {turn_no}",
            character_dialogue=f"캐릭터 대사 {turn_no}",
            client_message_id=f"{run_id}-cm-{turn_no}",
        )


def test_jobs_are_claimed_in_fifo_order(repository) -> None:
    run_id = "run_jobs00001"
    _enqueue_turns(repository, run_id, 3)

    first = repository.claim_assessment_jobs(batch=2, lease_seconds=30.0)
    assert [(job.run_id, job.turn_no) for job in first] == [(run_id, 1), (run_id, 2)]
    assert all(job.attempts == 0 for job in first)

    # claim된 잡은 다른 claim에 보이지 않는다.
    second = repository.claim_assessment_jobs(batch=5, lease_seconds=30.0)
    assert [(job.run_id, job.turn_no) for job in second] == [(run_id, 3)]
    assert repository.claim_assessment_jobs(batch=5, lease_seconds=30.0) == ()

    assert repository.claim_assessment_jobs(batch=5, lease_seconds=30.0) == ()
    assert repository.pending_assessment_stats() == (0, 0, None)


def test_legacy_unfenced_assessment_completion_is_unavailable(repository) -> None:
    assert not hasattr(repository, "complete_assessment_job")


def test_no_job_is_enqueued_when_the_caller_opts_out(repository) -> None:
    run_id = "run_jobs00002"
    runtime, snapshot, version = _created(repository, run_id)
    _commit(
        repository,
        runtime,
        run_id,
        snapshot,
        version,
        user_message="인라인 모드예요.",
        character_dialogue="네, 바로 처리할게요.",
        enqueue=False,
    )
    assert repository.pending_assessment_stats() == (0, 0, None)
    assert repository.claim_assessment_jobs(batch=5, lease_seconds=30.0) == ()


def test_resolving_runs_are_claimed_before_older_active_jobs(repository) -> None:
    """final barrier가 기다리는 run의 잡이 FIFO를 앞지른다."""

    _enqueue_turns(repository, "run_jobs00003", 2)
    runtime, snapshot, version = _play_barrier_run(
        repository, "run_jobs00004", user_id="user_bob"
    )

    claimed = repository.claim_assessment_jobs(batch=1, lease_seconds=30.0)
    assert [(job.run_id, job.turn_no) for job in claimed] == [("run_jobs00004", 1)]
    # 그 다음은 다시 created 순서.
    rest = repository.claim_assessment_jobs(batch=5, lease_seconds=30.0)
    assert [(job.run_id, job.turn_no) for job in rest] == [
        ("run_jobs00003", 1),
        ("run_jobs00003", 2),
    ]


def _play_barrier_run(repository, run_id: str, **kwargs):
    """턴 1 미평가 상태로 proposal까지 간 RESOLVING run."""

    runtime, snapshot, version = _created(repository, run_id, **kwargs)
    snapshot, version = _commit(
        repository,
        runtime,
        run_id,
        snapshot,
        version,
        user_message="저도 뮤지컬 좋아해요.",
        character_dialogue=_MUSICAL_LINE,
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


def test_failed_jobs_back_off_and_are_reclaimed(repository) -> None:
    run_id = "run_jobs00005"
    _enqueue_turns(repository, run_id, 2)

    first, second = repository.claim_assessment_jobs(batch=2, lease_seconds=30.0)
    # backoff가 끝나기 전에는 보이지 않는다.
    repository.fail_assessment_job(
        first.run_id,
        first.turn_no,
        retry_delay_seconds=60.0,
        claim_version=first.claim_version,
    )
    # 만료된 lease가 아니라 backoff 중인 PENDING이므로 회수 대상도 아니다.
    assert repository.recover_expired_leases() == 0

    repository.fail_assessment_job(
        second.run_id,
        second.turn_no,
        retry_delay_seconds=0.0,
        claim_version=second.claim_version,
    )
    (retried,) = repository.claim_assessment_jobs(batch=5, lease_seconds=30.0)
    assert (retried.run_id, retried.turn_no) == (run_id, 2)
    assert retried.attempts == 1
    # backoff 중인 잡은 여전히 대기 집계에는 잡힌다(워커 지연 관측용).
    assert repository.pending_assessment_stats()[0] == 1


def test_a_job_failed_without_a_delay_is_terminal(repository) -> None:
    run_id = "run_jobs00006"
    _enqueue_turns(repository, run_id, 1)

    (job,) = repository.claim_assessment_jobs(batch=1, lease_seconds=30.0)
    repository.fail_assessment_job(
        job.run_id,
        job.turn_no,
        retry_delay_seconds=None,
        claim_version=job.claim_version,
    )

    assert repository.claim_assessment_jobs(batch=5, lease_seconds=30.0) == ()
    assert repository.recover_expired_leases() == 0
    # 대기 0이지만 조용하지 않다 — FAILED는 그 run의 커서를 세워 두므로 따로 세어 남긴다.
    assert repository.pending_assessment_stats() == (0, 1, None)


def test_expired_leases_are_recovered_to_pending(repository) -> None:
    run_id = "run_jobs00007"
    _enqueue_turns(repository, run_id, 2)

    claimed = repository.claim_assessment_jobs(batch=1, lease_seconds=0.0)
    assert len(claimed) == 1
    long_lease = repository.claim_assessment_jobs(batch=1, lease_seconds=300.0)
    assert len(long_lease) == 1

    # 만료된 것만 돌아온다.
    assert repository.recover_expired_leases() == 1
    assert repository.recover_expired_leases() == 0

    reclaimed = repository.claim_assessment_jobs(batch=5, lease_seconds=30.0)
    assert [(job.run_id, job.turn_no) for job in reclaimed] == [(run_id, 1)]
    # 임대 회수는 재시도이지 실패가 아니다 — attempts는 그대로다.
    assert claimed[0].claim_version == 1
    assert reclaimed[0].claim_version == 2
    assert reclaimed[0].attempts == claimed[0].attempts == 0


def _expired_and_current_claim(repository, run_id: str):
    runtime, before, _ = _created(repository, run_id)
    before, _ = _commit(
        repository,
        runtime,
        run_id,
        before,
        0,
        user_message="저도 뮤지컬 좋아해요.",
        character_dialogue=_MUSICAL_LINE,
    )
    (stale,) = repository.claim_assessment_jobs(batch=1, lease_seconds=0.0)
    assert repository.recover_expired_leases() == 1
    (current,) = repository.claim_assessment_jobs(batch=1, lease_seconds=300.0)
    after = runtime.submit_assessment(
        before,
        turn_no=1,
        assessment=_assessment(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),
    )
    return before, after, stale, current


def test_stale_assessment_recording_changes_nothing_and_current_claim_completes(
    repository,
) -> None:
    run_id = "run_jobs00010"
    before, after, stale, current = _expired_and_current_claim(repository, run_id)

    with pytest.raises(StaleAssessmentClaim):
        repository.record_claimed_assessment(
            stale.run_id,
            turn_no=stale.turn_no,
            before=before,
            after=after,
            claim_version=stale.claim_version,
        )

    assert repository.load_run(run_id).snapshot == before
    assert repository.pending_assessment_stats() == (0, 0, None)
    assert repository.claim_assessment_jobs(batch=1, lease_seconds=30.0) == ()

    repository.record_claimed_assessment(
        current.run_id,
        turn_no=current.turn_no,
        before=before,
        after=after,
        claim_version=current.claim_version,
    )

    assert repository.load_run(run_id).snapshot == after
    assert repository.pending_assessment_stats() == (0, 0, None)
    assert repository.claim_assessment_jobs(batch=1, lease_seconds=30.0) == ()


def test_stale_same_payload_recording_is_rejected_before_idempotency(repository) -> None:
    run_id = "run_jobs_same_payload"
    runtime, before, version = _created(repository, run_id)
    before, _ = _commit(
        repository,
        runtime,
        run_id,
        before,
        version,
        user_message="저도 뮤지컬 좋아해요.",
        character_dialogue=_MUSICAL_LINE,
    )
    after = runtime.submit_assessment(
        before,
        turn_no=1,
        assessment=_assessment(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),
    )
    repository.record_assessment(run_id, turn_no=1, before=before, after=after)

    (stale,) = repository.claim_assessment_jobs(batch=1, lease_seconds=0.0)
    assert repository.recover_expired_leases() == 1
    (current,) = repository.claim_assessment_jobs(batch=1, lease_seconds=300.0)

    with pytest.raises(StaleAssessmentClaim):
        repository.record_claimed_assessment(
            stale.run_id,
            turn_no=stale.turn_no,
            before=before,
            after=after,
            claim_version=stale.claim_version,
        )

    assert repository.claim_assessment_jobs(batch=1, lease_seconds=30.0) == ()
    repository.record_claimed_assessment(
        current.run_id,
        turn_no=current.turn_no,
        before=before,
        after=after,
        claim_version=current.claim_version,
    )
    assert repository.load_run(run_id).snapshot == after
    assert repository.claim_assessment_jobs(batch=1, lease_seconds=30.0) == ()


@pytest.mark.parametrize("retry_delay_seconds", [0.0, None])
def test_stale_assessment_failure_cannot_change_the_live_claim(
    repository, retry_delay_seconds: float | None
) -> None:
    run_id = f"run_jobs_fail_{'retry' if retry_delay_seconds is not None else 'terminal'}"
    before, after, stale, current = _expired_and_current_claim(repository, run_id)

    with pytest.raises(StaleAssessmentClaim):
        repository.fail_assessment_job(
            stale.run_id,
            stale.turn_no,
            retry_delay_seconds=retry_delay_seconds,
            claim_version=stale.claim_version,
        )

    assert repository.load_run(run_id).snapshot == before
    assert repository.pending_assessment_stats() == (0, 0, None)
    assert repository.claim_assessment_jobs(batch=1, lease_seconds=30.0) == ()

    repository.record_claimed_assessment(
        current.run_id,
        turn_no=current.turn_no,
        before=before,
        after=after,
        claim_version=current.claim_version,
    )
    assert repository.load_run(run_id).snapshot == after


def test_pending_assessment_stats_counts_only_waiting_jobs(repository) -> None:
    assert repository.pending_assessment_stats() == (0, 0, None)

    run_id = "run_jobs00008"
    _enqueue_turns(repository, run_id, 3)
    count, failed, oldest = repository.pending_assessment_stats()
    assert (count, failed) == (3, 0)
    assert oldest is not None and oldest >= 0.0

    # RUNNING은 대기 중이 아니다.
    claimed = repository.claim_assessment_jobs(batch=2, lease_seconds=30.0)
    count, failed, oldest = repository.pending_assessment_stats()
    assert (count, failed) == (1, 0)
    assert oldest is not None

    # RUNNING 중 하나가 실패해도 다른 RUNNING 잡은 대기 건수에 섞이지 않는다.
    _, second = claimed
    assert repository.pending_assessment_stats()[:2] == (1, 0)

    # FAILED는 대기가 아니라 좌초다 — 별도 칸으로 세고 나이에는 섞지 않는다.
    repository.fail_assessment_job(
        second.run_id,
        second.turn_no,
        retry_delay_seconds=None,
        claim_version=second.claim_version,
    )
    count, failed, oldest = repository.pending_assessment_stats()
    assert (count, failed) == (1, 1)
    assert oldest is not None


def test_pending_stats_age_is_monotonic(repository) -> None:
    run_id = "run_jobs00009"
    _enqueue_turns(repository, run_id, 1)
    first = repository.pending_assessment_stats()[2]
    second = repository.pending_assessment_stats()[2]
    assert first is not None and second is not None
    assert second >= first


# ---------------------------------------------------------------------------
# content revision pin (§9.3)
# ---------------------------------------------------------------------------


def test_legacy_content_revisions_pin_round_trips_in_memory() -> None:
    """§9.3: pin은 감사용이 아니라 권위다 — 저장한 값이 재수화 경로에서 그대로
    돌아와야 pointer를 옮겨도 진행 중 run이 흔들리지 않는다."""

    from relationship_quest_chat.adapters.storage.in_memory import (
        InMemoryChapterRunRepository,
    )

    repository = InMemoryChapterRunRepository(content_source=FileContentSource(DATA))
    pins = {
        "quest": "han-seoyun-quest-v1",
        "relationship_profile": "han-seoyun-first-meeting-r1",
        "chapter_asset": "first-meeting-cafe-context-v2",
    }
    runtime, snapshot = _start("run_pinned", "FIRST_MEETING_CAFE")
    repository.create_run(
        _new_run("run_pinned", content_revisions=pins), initial_snapshot=snapshot
    )

    persisted = repository.load_run("run_pinned", user_id="user_alice")

    assert dict(persisted.content_revisions) == pins
    assert dict(repository.list_runs(
        user_id="user_alice", character_uid=CHARACTER_UID
    )[0].content_revisions) == pins


def test_legacy_runs_created_without_pins_read_back_empty_in_memory() -> None:
    """0002 이전에 만들어진 행(컬럼 NULL)과 같은 모양 — 재수화가 죽지 않고 빈
    매핑으로 돌아온다. pointer 폴백은 이 값이 비었을 때 서비스가 고른다."""

    from relationship_quest_chat.adapters.storage.in_memory import (
        InMemoryChapterRunRepository,
    )

    repository = InMemoryChapterRunRepository(content_source=FileContentSource(DATA))
    runtime, snapshot = _start("run_unpinned", "FIRST_MEETING_CAFE")
    repository.create_run(_new_run("run_unpinned", legacy=True), initial_snapshot=snapshot)

    assert dict(repository.load_run("run_unpinned").content_revisions) == {}


# ---------------------------------------------------------------------------
# pin이 재수화의 chapter_asset을 실제로 해석한다 (§9.3 — 태스크 4)
# ---------------------------------------------------------------------------


class _PinnedAssetSource:
    """실 `data/`를 그대로 서빙하되 한 revision만 픽스처 자산으로 바꾼 source.

    `chapter_asset` pointer는 손대지 않는다 — pin이 pointer를 이긴다는 것이
    여기서 검증할 성질이기 때문이다.
    """

    FIXTURE_REVISION = "fixture-first-date-musical-context-v9"

    def __init__(self, data_dir) -> None:
        self._inner = FileContentSource(data_dir)

    def raw(self, kind: str, revision: str):
        if kind == "chapter_asset" and revision == self.FIXTURE_REVISION:
            payload, digest = self._inner.raw(
                "chapter_asset", "first-date-musical-context-v1"
            )
            return (
                {
                    **payload,
                    "chapterAssetId": self.FIXTURE_REVISION,
                    "relationshipCanon": ["픽스처 관계 정본 한 줄"],
                },
                digest,
            )
        return self._inner.raw(kind, revision)

    def pointer(self, kind: str, key: str) -> str:
        return self._inner.pointer(kind, key)

    def list_pointers(self, kind: str):
        return self._inner.list_pointers(kind)


@pytest.fixture()
def content_repository(request, tmp_path):
    from pathlib import Path

    source = _PinnedAssetSource(Path(__file__).resolve().parents[1] / "data")
    if request.param == "memory":
        from relationship_quest_chat.adapters.storage.in_memory import (
            InMemoryChapterRunRepository,
        )

        return InMemoryChapterRunRepository(content_source=source), source
    engine = request.getfixturevalue("pg_clean")
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )

    return PostgresChapterRunRepository(engine, content_source=source), source


@pytest.mark.parametrize(
    "content_repository",
    ["memory"],
    indirect=True,
)
def test_rehydration_resolves_assets_from_the_pinned_revision(content_repository) -> None:
    repository, source = content_repository
    _, snapshot = _start("run_asset_pin", "FIRST_DATE_MUSICAL")
    repository.create_run(
        _new_run(
            "run_asset_pin",
            chapter_uid=SECOND_CHAPTER_UID,
            content_revisions={"chapter_asset": source.FIXTURE_REVISION},
            legacy=True,
        ),
        initial_snapshot=snapshot,
    )

    persisted = repository.load_run("run_asset_pin", user_id="user_alice")

    assert persisted.snapshot.assets.chapter_asset_id == source.FIXTURE_REVISION
    assert persisted.snapshot.contract.starting_relationship_canon == (
        "픽스처 관계 정본 한 줄",
    )


@pytest.mark.parametrize(
    "content_repository",
    ["memory"],
    indirect=True,
)
def test_rehydration_falls_back_to_the_pointer_when_unpinned(content_repository) -> None:
    """0002 이전 행(빈 pin)은 현행 pointer로 해석한다(§9.3 기존 행 호환)."""

    repository, _ = content_repository
    _, snapshot = _start("run_asset_unpinned", "FIRST_DATE_MUSICAL")
    repository.create_run(
        _new_run("run_asset_unpinned", chapter_uid=SECOND_CHAPTER_UID, legacy=True),
        initial_snapshot=snapshot,
    )

    persisted = repository.load_run("run_asset_unpinned", user_id="user_alice")

    assert persisted.snapshot.assets == load_chapter_assets("FIRST_DATE_MUSICAL")


def test_split_repository_aliases_are_gone() -> None:
    import importlib.util

    from relationship_quest_chat.adapters.storage import chapter_serde, in_memory
    from relationship_quest_chat.adapters.storage.postgres import repository
    from relationship_quest_chat.ports import chapter_run_repository

    for module_name in (
        "relationship_quest_chat.ports.split_run_repository",
        "relationship_quest_chat.adapters.storage.split_serde",
        "relationship_quest_chat.adapters.storage.split_in_memory",
    ):
        assert importlib.util.find_spec(module_name) is None, module_name
    for module, name in (
        (chapter_run_repository, "SplitRunRepository"),
        (chapter_run_repository, "SplitRepositoryError"),
        (chapter_serde, "SplitSerdeError"),
        (in_memory, "InMemorySplitRunRepository"),
        (repository, "PostgresSplitRunRepository"),
    ):
        assert not hasattr(module, name), name
        assert name not in module.__all__, name
    assert (
        importlib.util.find_spec("relationship_quest_chat.adapters.storage.in_memory") is not None
    )
