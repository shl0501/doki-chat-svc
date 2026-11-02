"""`ChapterRunRepository`의 PostgreSQL adapter.

in-memory adapter(`adapters/storage/in_memory.py`)와 **의미가 같아야 한다** —
`tests/adapters/storage/test_chapter_run_repository_contract.py`가 같은 스위트를 두 adapter에
모두 돌려 그것을 판정한다. 이 모듈이 다르게 하는 것은 SQL·트랜잭션·잠금뿐이고 도메인 상태의
직렬형은 `chapter_serde`가 단독으로 소유한다.

설계 규칙:

* **One transaction per atomic mutation.** Fleet lease recovery reads a bounded
  candidate batch, then commits each attempt separately. A failure rolls back
  that attempt's state, admission credit transition, and terminal event together.
* **CAS는 UPDATE의 rowcount로 판정한다.** run 상태 전이는 `chapter_runs.state_version`,
  projector 경로는 `chapter_run_aggregate.assessed_through_turn`이 잠금 컬럼이다. 두 축을
  나눈 이유는 워커(assessment)와 턴 경로가 서로를 막지 않게 하기 위해서다.
* **CAS를 append보다 먼저** 실행한다. 순서를 뒤집으면 같은 턴을 동시에 커밋한 패자가
  `dialogue_turns` PK 충돌(=일반 `ChapterRepositoryError`)로 먼저 죽어서 `ConcurrentRunUpdate`
  계약이 깨진다. CAS의 UPDATE가 run 행 잠금을 잡으므로 경합은 여기서 직렬화된다.
* **시계는 DB 시계다.** lease와 backoff는 프로세스 간에 의미를 갖는 값이라 파이썬 시계를
  섞지 않는다(`now() + make_interval(secs => :n)`).
* 전사·장부 테이블은 append-only다(스펙 §5 원칙). UPDATE는 `chapter_runs`·
  `chapter_run_aggregate`·`assessment_jobs`에만 쓴다 — `final_proposals`/`settlements`도
  "없다가 생길 때"만 INSERT하고 덮어쓰지 않는다.
"""

from __future__ import annotations

import hashlib
import math
import os
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import timedelta
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import DBAPIError, IntegrityError

from relationship_quest_chat.adapters.content.aggregate_repository import PostgresContentRepository
from relationship_quest_chat.adapters.storage.chapter_serde import (
    RunRows,
    snapshot_from_rows,
    snapshot_to_rows,
    turn_assessment_from_payload,
    turn_assessment_to_payload,
)
from relationship_quest_chat.adapters.storage.postgres import admission, schema
from relationship_quest_chat.adapters.storage.postgres.assessment_recovery import (
    AssessmentRecoveryMixin,
)
from relationship_quest_chat.adapters.storage.postgres.canonical_generation_read import (
    canonical_generation_results as read_canonical_generation_results,
)
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.chapter.snapshot import ChapterSnapshot
from relationship_quest_chat.domain.content.aggregates import (
    AggregateVersionRef,
    RunContentBundle,
)
from relationship_quest_chat.domain.turn_output import (
    GENERATION_NOT_ADMITTED,
    GenerationAttemptDisposition,
    GenerationAttemptStart,
    GenerationEventType,
    GenerationExecutionMode,
    GenerationJob,
    GenerationResultSnapshot,
    GenerationStatus,
    GenerationTextCommit,
    OpeningSource,
    TextSegment,
    TurnOutputEvent,
    character_text_segments,
    generation_user_text_fingerprint,
)
from relationship_quest_chat.operations import admission_phases
from relationship_quest_chat.ports.chapter_run_repository import (
    PROJECTION_GAP_ALERT_AFTER_SECONDS,
    PROJECTION_GAP_ALERT_INTERVAL_SECONDS,
    AssessmentGapObservation,
    AssessmentJob,
    AssessmentProjectionOutcome,
    AssessmentProjector,
    CanonicalGenerationResult,
    ChapterRepositoryError,
    ConcurrentRunUpdate,
    ConflictingAssessment,
    GenerationAdmissionReceipt,
    GenerationInProgress,
    GenerationReference,
    IdempotencyKeyReused,
    NewRun,
    OpeningWindowClosed,
    OpenRunExists,
    PersistedRun,
    RunLocaleSwitchBusy,
    RunLocaleSwitchRejected,
    SessionPlanner,
    StaleAssessmentClaim,
    StaleGenerationClaim,
    StoredAssessmentResult,
    TurnSuperseded,
    UnknownRun,
    projection_gap_delay_seconds,
    validate_generation_fence,
    validate_generation_target,
    validate_lease_seconds,
    validate_run_content_bundle,
    validate_stored_assessment_result,
)

# 한 계보에 하나만 존재할 수 있는 상태 = `uq_chapter_runs_open`의 술어.
OPEN_STATUSES = frozenset({ChapterStatus.ACTIVE.value, ChapterStatus.RESOLVING.value})

_ACTIVE_GENERATION_STATUSES = frozenset(
    {
        GenerationStatus.PENDING,
        GenerationStatus.GENERATING_TEXT,
        GenerationStatus.TEXT_COMMITTED,
        GenerationStatus.PREPARING_TURN_OUTPUT,
    }
)

JOB_PENDING = "PENDING"
JOB_RUNNING = "RUNNING"
JOB_DONE = "DONE"
JOB_FAILED = "FAILED"

# 부분 유니크 인덱스 이름 — 이 위반만 `OpenRunExists`고 나머지는 일반 실패다.
OPEN_RUN_CONSTRAINT = "uq_chapter_runs_open"
_CLAIM_GENERATION_SQL = sa.text(
    """
    UPDATE runtime.generation_jobs
       SET status = CASE WHEN status = 'PENDING' THEN 'GENERATING_TEXT'
                         ELSE 'PREPARING_TURN_OUTPUT' END,
           lease_expires_at = now() + make_interval(secs => :lease_seconds),
           updated_at = now()
     WHERE job_id IN (
       SELECT job_id
         FROM runtime.generation_jobs
        WHERE status IN ('PENDING', 'TEXT_COMMITTED')
          AND execution_mode = 'worker'
          AND available_at <= now()
          AND (lease_expires_at IS NULL OR lease_expires_at <= now())
        ORDER BY created_at, job_id
        LIMIT :batch
          FOR UPDATE SKIP LOCKED
     )
    RETURNING job_id, run_id, turn_no, client_message_id, user_text, user_text_fingerprint,
              status, attempts,
              context_ref, preset_id, tts_client_id, committed_turn_no, committed_segments,
              execution_mode, last_error_code, last_error_retryable, lease_expires_at
    """
)


class _FenceInsertRaced(Exception):
    """An admission committed this message's job while the fence waited on the run."""


def _require_fence_identity(job: GenerationJob, opening: bool, fingerprint: str | None) -> None:
    if opening != (job.turn_no == 0):
        raise IdempotencyKeyReused("client message id was reused")
    if not opening and not job.same_message(fingerprint=fingerprint):
        raise IdempotencyKeyReused("client message id was reused")


def _dialogue_key(row: Mapping) -> tuple:
    return (row["turn_no"], row["route"])


def _turn_seq_key(row: Mapping) -> tuple:
    return (row["turn_no"], row["seq"])


def _seq_key(row: Mapping) -> tuple:
    return (row["seq"],)


def _turn_key(row: Mapping) -> tuple:
    # run 하나는 assessor pin 하나만 쓰므로 turn_no가 곧 (turn_no, assessor_version)이다.
    return (row["turn_no"],)


def _require_uuid(value: object, field: str) -> UUID:
    if not isinstance(value, UUID):
        raise TypeError(f"{field} must be a UUID")
    return value


# append-only 테이블과 그 자연키. `RunRows` 필드명 = 테이블명.
_APPEND_TABLES: tuple[tuple[str, sa.Table, Callable[[Mapping], tuple]], ...] = (
    ("dialogue_turns", schema.dialogue_turns, _dialogue_key),
    ("turn_assessments", schema.turn_assessments, _turn_key),
    ("relationship_events", schema.relationship_events, _turn_seq_key),
    ("topic_events", schema.topic_events, _turn_seq_key),
    ("objective_events", schema.objective_events, _seq_key),
)

# 읽기 시 되살릴 컬럼 = `chapter_serde`가 만드는 행 dict의 키. adapter가 채우는 컬럼
# (`run_id`·`assessor_version`·`client_message_id`·모든 timestamp)은 일부러 뺀다.
_DIALOGUE_COLUMNS = (
    "turn_no",
    "route",
    "user_message",
    "character_dialogue",
    "emotion",
    "beat_variant",
    "beat_id",
    "beat_candidate_id",
)
_ASSESSMENT_COLUMNS = ("turn_no", "payload")
_RELATIONSHIP_COLUMNS = (
    "turn_no",
    "seq",
    "kind",
    "axis",
    "delta",
    "reason",
    "evidence",
    "payload",
)
_TOPIC_COLUMNS = ("turn_no", "seq", "event_type", "evidence", "payload")
_OBJECTIVE_COLUMNS = ("seq", "event_type", "payload")
_AGGREGATE_COLUMNS = (
    "meaningful_count",
    "distinct_positive_reasons",
    "flags",
    "blockers",
    "recent_turn_reasons",
    "assessed_through_turn",
)
_FINAL_PROPOSAL_COLUMNS = ("proposal_turn_no", "user_message", "router_evidence")
_SETTLEMENT_COLUMNS = (
    "outcome",
    "character_act",
    "failure_reason",
    "axes_snapshot",
    "decision_digest",
    "rules_version",
    "metrics_version",
    "payload",
)
_RUN_FIELD_COLUMNS = ("status", "current_turn_no", "assessed_through_turn", "opening_dialogue")
# 쓰기 분할(포트 docstring): 전이 경로가 쓰는 run 필드 ↔ assessment 경로가 쓰는 커서.
# opening_dialogue는 create 때만 쓰고 전이가 덮지 않는다.
_TRANSITION_RUN_FIELDS = ("status", "current_turn_no")
_CURSOR_RUN_FIELD = "assessed_through_turn"

# 스펙 §5 주석(633~641행)의 워커 claim 패턴 — **D7 한 토큰을 빼고** 그대로다.
# 더한 것은 lease 길이 파라미터화(`make_interval`)와 `attempts`/`updated_at`뿐이다.
#
# D7(`FOR UPDATE` → `FOR UPDATE OF j`): 스펙 SQL은 잠글 테이블을 지정하지 않아 조인된
# `chapter_runs` 행까지 잠근다. 그러면 같은 run에 다른 claim이나 진행 중인 state_version
# CAS가 떠 있을 때 `SKIP LOCKED`가 그 run의 **모든** 잡을 건너뛰어 빈 배치가 나온다 —
# 하필 final barrier drain 중에도 그렇다(liveness 결함). `OF j`는 잡 행 잠금은 그대로
# 두므로 이중 배달은 여전히 없다. 계획서 "의도적 편차" 표의 D7이 정본이다.
_CLAIM_SQL = sa.text(
    """
    UPDATE runtime.assessment_jobs
       SET status = 'RUNNING',
           claim_version = claim_version + 1,
           retry_started_at = COALESCE(retry_started_at, clock_timestamp()),
           lease_expires_at = now() + make_interval(secs => :lease_seconds),
           updated_at = now()
     WHERE (run_id, turn_no) IN (
       SELECT j.run_id, j.turn_no
         FROM runtime.assessment_jobs j
         JOIN runtime.chapter_runs r ON r.id = j.run_id
        WHERE j.status = 'PENDING'
          AND r.status <> 'ABANDONED'
          AND (j.next_retry_at IS NULL OR j.next_retry_at <= now())
        ORDER BY (r.status = 'RESOLVING') DESC, j.created_at
        LIMIT :batch
          FOR UPDATE OF j SKIP LOCKED
     )
    RETURNING run_id, turn_no, attempts, claim_version
    """
)


def _db_now_plus(seconds: float) -> sa.TextClause:
    """`now() + n초` — 시계는 언제나 DB의 것이다.

    `sa.func.make_interval(secs=...)`는 쓸 수 없다. SQLAlchemy의 `func`는 키워드 인자를
    SQL 이름 표기(`secs => ?`)로 렌더링하지 않고 `Function` 생성자 인자로 먹기 때문이다.
    """

    return sa.text("now() + make_interval(secs => :interval_seconds)").bindparams(
        interval_seconds=float(seconds)
    )


def _projection_retry_at(seconds: float) -> sa.TextClause:
    """Schedule after this attempt, even if its transaction started long ago."""
    return sa.text("clock_timestamp() + make_interval(secs => :retry_seconds)").bindparams(
        retry_seconds=float(seconds)
    )


def _constraint_name(error: IntegrityError) -> str | None:
    """psycopg가 실어주는 위반 제약 이름(없으면 None)."""

    diag = getattr(getattr(error, "orig", None), "diag", None)
    return getattr(diag, "constraint_name", None)


def _added_rows(before: RunRows, after: RunRows) -> dict[str, list[dict]]:
    """append 차분을 계산하고 검증한다 — in-memory `_plan_appends`의 쌍둥이.

    "이미 저장된 행인가" 검사는 여기 없다. PG는 그 역할을 각 테이블의 기본키가 하고,
    위반은 `IntegrityError` → `ChapterRepositoryError`로 올라온다.
    """

    plan: dict[str, list[dict]] = {}
    for name, _table, key_of in _APPEND_TABLES:
        before_keys = {key_of(row) for row in getattr(before, name)}
        after_rows = getattr(after, name)
        if not before_keys <= {key_of(row) for row in after_rows}:
            raise ChapterRepositoryError(f"{name} rows disappeared between before and after")
        plan[name] = [row for row in after_rows if key_of(row) not in before_keys]

    for name in ("final_proposal", "settlement"):
        if getattr(before, name) is not None and getattr(after, name) is None:
            raise ChapterRepositoryError(f"{name} disappeared between before and after")
    return plan


def _assessment_payload(rows: RunRows, turn_no: int) -> dict:
    for row in rows.turn_assessments:
        if row["turn_no"] == turn_no:
            return row["payload"]
    raise ChapterRepositoryError(f"after snapshot has no assessment for turn {turn_no}")


class PostgresChapterRunRepository(AssessmentRecoveryMixin):
    """PostgreSQL `ChapterRunRepository`. 상태는 전부 DB에 있고 인스턴스는 무상태다."""

    def __init__(
        self,
        engine: sa.Engine,
        *,
        run_events_enabled: bool = False,
        session_heads_enabled: bool = True,
        execution_state_enabled: bool = True,
    ) -> None:
        self._engine = engine
        self._run_events_enabled = run_events_enabled
        self._session_heads_enabled = session_heads_enabled
        self._execution_state_enabled = execution_state_enabled
        self._content_repository = PostgresContentRepository(engine)

    @property
    def execution_state_enabled(self) -> bool:
        return self._execution_state_enabled

    @property
    def session_heads_enabled(self) -> bool:
        return self._session_heads_enabled

    @property
    def content_repository(self) -> PostgresContentRepository:
        return self._content_repository

    @classmethod
    def from_environment(cls) -> PostgresChapterRunRepository:
        url = os.getenv("RQC_DATABASE_URL")
        if not url:
            raise ChapterRepositoryError(
                "PostgreSQL persistence requires environment variable: RQC_DATABASE_URL"
            )
        return cls(
            sa.create_engine(url, future=True),
            run_events_enabled=os.getenv("RQC_RUN_EVENTS_ENABLED", "false").lower() == "true",
            session_heads_enabled=os.getenv("RQC_SESSION_HEADS_ENABLED", "true").lower() == "true",
            execution_state_enabled=(
                os.getenv("RQC_EXECUTION_STATE_ENABLED", "true").lower() == "true"
            ),
        )

    # -- 생성·조회 ---------------------------------------------------------

    @staticmethod
    def _lock_session_owner(conn: sa.Connection, user_id: str, character_uid: UUID) -> None:
        # A versioned namespace and length prefix avoid ambiguous owner pairs and
        # Python's process-randomized hash. This lock is shared by both entrypoints.
        owner = f"rqc.session-owner.v1:{len(user_id)}:{user_id}:{character_uid}"
        key = int.from_bytes(hashlib.sha256(owner.encode()).digest()[:8], "big", signed=True)
        conn.execute(sa.text("SELECT set_config('lock_timeout', '5000ms', true)"))
        conn.execute(sa.text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})

    def create_session(
        self,
        *,
        user_id: str,
        character_uid: UUID,
        chapter_uid: UUID,
        run_id: str,
        planner: SessionPlanner,
        metadata_planner: Callable | None = None,
        release_id: str | None = None,
    ) -> PersistedRun:
        selected_id = self._create_session_id(
            user_id=user_id,
            character_uid=character_uid,
            chapter_uid=chapter_uid,
            run_id=run_id,
            planner=planner,
            metadata_planner=metadata_planner,
            release_id=release_id,
        )
        # A selected/resumed run is hydrated only after the mutation commits.
        return self.load_run(selected_id, user_id=user_id)

    def _create_session_id(
        self,
        *,
        user_id: str,
        character_uid: UUID,
        chapter_uid: UUID,
        run_id: str,
        planner: SessionPlanner,
        metadata_planner: Callable | None = None,
        release_id: str | None = None,
    ) -> str:
        _require_uuid(character_uid, "character_uid")
        with self._engine.begin() as conn:
            self._lock_session_owner(conn, user_id, character_uid)
            runs = schema.chapter_runs
            owner = (runs.c.user_id == user_id, runs.c.character_uid == character_uid)
            use_metadata = self._session_heads_enabled and metadata_planner is not None
            lock_scope = (
                (*owner, runs.c.status.in_(("ACTIVE", "RESOLVING"))) if use_metadata else owner
            )
            # Projectors lock aggregate -> run. Generation holds job -> run, so
            # never take a generation-job lock while holding these run locks.
            conn.execute(
                sa.select(schema.chapter_run_aggregate.c.run_id)
                .join(runs, runs.c.id == schema.chapter_run_aggregate.c.run_id)
                .where(*lock_scope)
                .order_by(runs.c.id)
                .with_for_update(read=True, of=schema.chapter_run_aggregate)
            ).all()
            conn.execute(
                sa.select(runs.c.id).where(*lock_scope).order_by(runs.c.id).with_for_update()
            ).all()
            try:
                existing = self._header(conn, run_id, user_id=user_id)
            except UnknownRun:
                pass
            else:
                if existing.character_uid != character_uid or existing.chapter_uid != chapter_uid:
                    raise IdempotencyKeyReused(
                        "Idempotency-Key was used for another chapter session"
                    )
                return existing.run_id
            aliased_run_id = conn.execute(
                sa.select(schema.session_run_aliases.c.run_id).where(
                    schema.session_run_aliases.c.requested_run_id == run_id
                )
            ).scalar_one_or_none()
            if aliased_run_id is not None:
                try:
                    existing = self._header(conn, aliased_run_id, user_id=user_id)
                except UnknownRun:
                    # A guessed alias must not reveal another owner's target ID.
                    raise UnknownRun(f"unknown run: {run_id}") from None
                if existing.character_uid != character_uid or existing.chapter_uid != chapter_uid:
                    raise IdempotencyKeyReused(
                        "Idempotency-Key was used for another chapter session"
                    )
                return existing.run_id
            selection = None
            if metadata_planner is not None:
                from relationship_quest_chat.adapters.storage.postgres import session_heads

                selection = session_heads.select_session(
                    conn, user_id, character_uid, chapter_uid, release_id
                )
            if use_metadata and selection is not None and selection.version is not None:
                plan = metadata_planner(selection, ())
            else:
                headers = conn.execute(
                    self._header_query().where(*owner).order_by(runs.c.started_at, runs.c.id)
                ).all()
                owner_runs = tuple(self._persisted(conn, header) for header in headers)
                plan = planner(owner_runs)

            def update_head():
                if selection is None:
                    return
                refreshed = session_heads.select_session(
                    conn, user_id, character_uid, chapter_uid, release_id
                )
                if (
                    session_heads.compare_and_swap(
                        conn,
                        user_id,
                        character_uid,
                        expected_version=selection.version,
                        active_run_id=refreshed.active_run_id,
                        lineage_tail_id=refreshed.lineage_tail_id,
                    )
                    is None
                ):
                    raise ConcurrentRunUpdate("session head changed while planning")

            if isinstance(plan, (PersistedRun, str)):
                if isinstance(plan, str):
                    plan = self._header(conn, plan, user_id=user_id)
                if plan.user_id != user_id:
                    raise UnknownRun(f"unknown run: {plan.run_id}")
                if plan.character_uid != character_uid or plan.chapter_uid != chapter_uid:
                    raise IdempotencyKeyReused(
                        "Idempotency-Key was used for another chapter session"
                    )
                # A successful resume owns this key even if no new run was made.
                # Commit the alias with the decision while all owner runs are locked.
                conn.execute(
                    schema.session_run_aliases.insert().values(
                        requested_run_id=run_id, run_id=plan.run_id
                    )
                )
                update_head()
                return plan.run_id
            completion_rows = tuple(
                (previous.run_id, previous.state_version, snapshot_to_rows(completed).run_fields)
                for previous, completed in plan.completions
            ) + tuple(
                (previous_id, version, {"status": "COMPLETED", "current_turn_no": used_turns})
                for previous_id, version, used_turns in plan.scalar_free_completions
            )
            for previous_id, version, fields in completion_rows:
                # Admission also locks the run. Never wait for a producer while
                # holding this lock: abort without closing or advancing the head,
                # so the immutable create key can retry after its terminal commit.
                if (
                    conn.execute(
                        sa.select(schema.generation_jobs.c.job_id)
                        .where(
                            schema.generation_jobs.c.run_id == previous_id,
                            schema.generation_jobs.c.status.in_(
                                [status.value for status in _ACTIVE_GENERATION_STATUSES]
                            ),
                        )
                        .limit(1)
                    ).first()
                    is not None
                ):
                    raise GenerationInProgress(
                        "accepted generation must finish before replacing free session"
                    )
                from relationship_quest_chat.adapters.storage.postgres.run_state_delivery import (
                    finish_producer,
                    publish_state,
                    register_producer,
                )

                producer_key = f"session-close:{version}"
                register_producer(
                    conn,
                    previous_id,
                    producer_key,
                    kind="direct",
                    enable=self._run_events_enabled,
                )
                self._cas(
                    conn,
                    previous_id,
                    version,
                    fields,
                )
                publish_state(conn, previous_id)
                finish_producer(conn, previous_id, producer_key)
            self._create_run_transaction(conn, plan.new_run, initial_snapshot=plan.initial_snapshot)
            update_head()
            return plan.new_run.run_id

    def create_run(self, new_run: NewRun, *, initial_snapshot: ChapterSnapshot) -> None:
        with self._engine.begin() as conn:
            self._lock_session_owner(conn, new_run.user_id, new_run.character_uid)
            self._create_run_transaction(conn, new_run, initial_snapshot=initial_snapshot)

    def _create_run_transaction(
        self,
        conn: sa.Connection,
        new_run: NewRun,
        *,
        initial_snapshot: ChapterSnapshot,
    ) -> None:
        if initial_snapshot.run_id != new_run.run_id:
            raise ChapterRepositoryError("initial snapshot belongs to another run")
        validate_run_content_bundle(
            character_uid=new_run.character_uid,
            chapter_uid=new_run.chapter_uid,
            content=new_run.content,
        )
        bundle_assessment = new_run.content.chapter.prompt_bundle.assessment
        # assessment 계약이 없는 챕터(자유 통화)는 pin할 assessor가 없다.
        assessor_version = (
            bundle_assessment.prompt_version if bundle_assessment is not None else None
        )
        rows = snapshot_to_rows(initial_snapshot)

        try:
            conn.execute(
                sa.insert(schema.chapter_runs).values(
                    id=new_run.run_id,
                    # Transaction start can precede another session that won the lock.
                    started_at=sa.func.clock_timestamp(),
                    user_id=new_run.user_id,
                    character_uid=new_run.character_uid,
                    chapter_uid=new_run.chapter_uid,
                    meeting_context=new_run.meeting_context,
                    voice_id=new_run.voice_id,
                    user_display_name=new_run.user_display_name,
                    background=new_run.background,
                    locale=new_run.locale,
                    content_release_id=new_run.content.ref.release_id,
                    carryover_from_run_id=new_run.carryover_from_run_id,
                    state_version=0,
                    **self._initial_run_values(rows.run_fields),
                )
            )
        except IntegrityError as error:
            if _constraint_name(error) == OPEN_RUN_CONSTRAINT:
                # 범위가 사용자×캐릭터로 바뀌었다(0004) — 메시지도 그 축으로 말한다.
                raise OpenRunExists(
                    f"this owner already has an open run for {new_run.character_uid}"
                ) from error
            raise ChapterRepositoryError(f"run cannot be created: {new_run.run_id}") from error

        self._insert_content_snapshot(conn, new_run)

        conn.execute(
            sa.insert(schema.chapter_run_aggregate).values(run_id=new_run.run_id, **rows.aggregate)
        )
        conn.execute(sa.insert(schema.assessment_projection_jobs).values(run_id=new_run.run_id))
        self._append(
            conn,
            new_run.run_id,
            _added_rows(_EMPTY_ROWS, rows),
            assessor_version=assessor_version,
        )
        self._insert_singletons(conn, new_run.run_id, before=_EMPTY_ROWS, after=rows)

    @staticmethod
    def _insert_content_snapshot(conn: sa.Connection, new_run: NewRun) -> None:
        ref = new_run.content.ref
        result = conn.execute(
            sa.text(
                """
                INSERT INTO runtime.run_content_snapshots (
                    run_id, release_id, character_uid, chapter_uid,
                    character_version_id, chapter_version_id,
                    generation_profile_version_id, locale
                )
                SELECT :run_id, rc.release_id, rc.character_uid, rch.chapter_uid,
                       rc.character_version_id, rch.chapter_version_id,
                       rch.generation_profile_version_id, rch.locale
                FROM content.release_characters rc
                JOIN content.release_chapters rch
                  ON rch.release_id = rc.release_id
                 AND rch.character_uid = rc.character_uid
                 AND rch.locale = rc.locale
                WHERE rc.release_id = :release_id
                  AND rc.character_uid = :character_uid
                  AND rch.chapter_uid = :chapter_uid
                  AND rc.character_version_id = :character_version_id
                  AND rch.chapter_version_id = :chapter_version_id
                  AND rch.generation_profile_version_id = :generation_profile_version_id
                  AND rch.locale = :locale
                """
            ),
            {
                "run_id": new_run.run_id,
                "release_id": ref.release_id,
                "character_uid": new_run.character_uid,
                "chapter_uid": new_run.chapter_uid,
                "character_version_id": ref.character_version_id,
                "chapter_version_id": ref.chapter_version_id,
                "generation_profile_version_id": ref.generation_profile_version_id,
                "locale": new_run.locale,
            },
        )
        if result.rowcount != 1:
            raise ChapterRepositoryError(
                f"run content is not an exact release selection: {new_run.run_id}"
            )

    def require_run_owner(self, run_id: str, *, user_id: str) -> None:
        with self._engine.connect() as conn:
            owned = conn.execute(
                sa.select(schema.chapter_runs.c.id).where(
                    schema.chapter_runs.c.id == run_id,
                    schema.chapter_runs.c.user_id == user_id,
                )
            ).scalar_one_or_none()
        if owned is None:
            raise UnknownRun(f"unknown run: {run_id}")

    def read_run_control(self, run_id: str, user_id: str):
        from relationship_quest_chat.adapters.storage.postgres.run_control_read import (
            read_run_control,
        )
        from relationship_quest_chat.ports.chapter_run_repository import (
            CanonicalReadDeadlineExceeded,
        )

        try:
            with self._engine.begin() as conn:
                conn.execute(sa.text("SET LOCAL statement_timeout = '2000ms'"))
                conn.execute(sa.text("SET LOCAL lock_timeout = '500ms'"))
                return read_run_control(conn, run_id, user_id)
        except sa.exc.DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) in {"57014", "55P03"}:
                raise CanonicalReadDeadlineExceeded("control read deadline exceeded") from exc
            raise

    def load_execution(self, run_id: str, user_id: str):
        from relationship_quest_chat.adapters.storage.postgres.run_execution import load_execution

        with self._engine.connect() as conn:
            return load_execution(conn, run_id, user_id)

    def load_execution_for_generation(self, job: GenerationJob):
        from relationship_quest_chat.adapters.storage.postgres.run_execution import load_execution

        runs, jobs = schema.chapter_runs, schema.generation_jobs
        with self._engine.connect() as conn:
            owner = conn.execute(
                sa.select(runs.c.user_id)
                .select_from(runs.join(jobs, jobs.c.run_id == runs.c.id))
                .where(
                    runs.c.id == job.run_id,
                    jobs.c.job_id == job.job_id,
                    jobs.c.attempts == job.attempts,
                    jobs.c.status == GenerationStatus.GENERATING_TEXT.value,
                    jobs.c.lease_expires_at > sa.func.clock_timestamp(),
                )
            ).scalar_one_or_none()
            if owner is None:
                raise StaleGenerationClaim("generation preparation has no current accepted attempt")
            return load_execution(conn, job.run_id, owner)

    def read_dialogue_archive(self, state, content):
        from relationship_quest_chat.adapters.storage.postgres.dialogue_source import DialogueSource

        return DialogueSource(self._engine).read_archive(state, content)

    def read_dialogue_pages(
        self, run_id: str, *, user_id: str, through_turn: int, page_size: int = 100
    ):
        from relationship_quest_chat.adapters.storage.postgres.dialogue_source import DialogueSource

        return DialogueSource(self._engine).read_pages(
            run_id, user_id=user_id, through_turn=through_turn, page_size=page_size
        )

    def read_turn_reason_codes(
        self, run_id: str, *, through_turn: int
    ) -> tuple[tuple[int, frozenset[str]], ...]:
        """평가가 반영된 턴의 이유 코드(TURN envelope)만 읽는다. 지금 마음 계산용.

        공략도는 이유 코드에서만 나오므로 evidence 원장 전체를 재수화하지 않는다.
        """

        events = schema.relationship_events
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.select(events.c.turn_no, events.c.payload["reasonCodes"])
                .where(
                    events.c.run_id == run_id,
                    events.c.kind == "TURN",
                    events.c.seq == 0,
                    events.c.turn_no <= through_turn,
                )
                .order_by(events.c.turn_no)
            ).all()
        return tuple((int(turn_no), frozenset(codes or ())) for turn_no, codes in rows)

    def read_turn_affinity_inputs(
        self, run_id: str, *, through_turn: int
    ) -> tuple[tuple[int, frozenset[str], int | None], ...]:
        """Read the pinned JEV points from canonical turn envelopes for mood."""
        events = schema.relationship_events
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.select(events.c.turn_no, events.c.payload)
                .where(
                    events.c.run_id == run_id,
                    events.c.kind == "TURN",
                    events.c.seq == 0,
                    events.c.turn_no <= through_turn,
                )
                .order_by(events.c.turn_no)
            ).all()
        return tuple(
            (
                int(turn_no),
                frozenset(payload.get("reasonCodes") or ()),
                payload.get("affinityPoints"),
            )
            for turn_no, payload in rows
        )

    def load_run(self, run_id: str, *, user_id: str | None = None) -> PersistedRun:
        with self._engine.begin() as conn:
            # Assessment projection updates the aggregate and public cursor in one
            # transaction. Taking a shared aggregate-row lock prevents a multi-query
            # rehydrate from observing the new cursor with the old aggregate (or the
            # reverse) while that transaction commits.
            conn.execute(
                sa.select(schema.chapter_run_aggregate.c.run_id)
                .where(schema.chapter_run_aggregate.c.run_id == run_id)
                .with_for_update(read=True)
            ).one_or_none()
            header = self._header(conn, run_id, user_id=user_id)
            return self._persisted(conn, header)

    def switch_run_locale(
        self,
        run_id: str,
        *,
        user_id: str,
        expected_ref: AggregateVersionRef,
        content: RunContentBundle,
        locale: str,
        voice_id: str | None,
    ) -> PersistedRun:
        runs, pins = schema.chapter_runs, schema.run_content_snapshots
        with self._engine.begin() as conn:
            conn.execute(sa.text("SET LOCAL lock_timeout = '2000ms'"))
            run = (
                conn.execute(
                    sa.select(
                        runs.c.status,
                        runs.c.character_uid,
                        runs.c.chapter_uid,
                        runs.c.content_release_id,
                        runs.c.current_turn_no,
                        runs.c.assessed_through_turn,
                    )
                    .where(runs.c.id == run_id, runs.c.user_id == user_id)
                    .with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            if run is None:
                raise UnknownRun(f"unknown run: {run_id}")
            if run["status"] != ChapterStatus.ACTIVE.value:
                raise RunLocaleSwitchRejected(f"run is not ACTIVE: {run_id}")
            validate_run_content_bundle(
                character_uid=run["character_uid"],
                chapter_uid=run["chapter_uid"],
                content=content,
            )
            pinned = (
                conn.execute(
                    sa.select(
                        pins.c.release_id,
                        pins.c.character_version_id,
                        pins.c.chapter_version_id,
                        pins.c.generation_profile_version_id,
                    )
                    .where(pins.c.run_id == run_id)
                    .with_for_update()
                )
                .one()
            )
            if AggregateVersionRef(*pinned) != expected_ref:
                raise RunLocaleSwitchRejected(f"run content changed: {run_id}")
            if content.ref.release_id != run["content_release_id"]:
                raise RunLocaleSwitchRejected("locale switch must stay in the pinned release")
            generating = conn.execute(
                sa.select(schema.generation_jobs.c.job_id)
                .where(
                    schema.generation_jobs.c.run_id == run_id,
                    schema.generation_jobs.c.status.in_(
                        ("PENDING", "GENERATING_TEXT", "TEXT_COMMITTED", "PREPARING_TURN_OUTPUT")
                    ),
                )
                .limit(1)
            ).first()
            if generating is not None:
                raise RunLocaleSwitchBusy(f"generation in progress: {run_id}")
            assessing = conn.execute(
                sa.select(schema.assessment_jobs.c.turn_no)
                .where(
                    schema.assessment_jobs.c.run_id == run_id,
                    schema.assessment_jobs.c.status != "DONE",
                )
                .limit(1)
            ).first()
            if assessing is not None:
                raise RunLocaleSwitchBusy(f"assessment in progress: {run_id}")
            if (
                content.chapter.prompt_bundle.assessment is not None
                and run["assessed_through_turn"] != run["current_turn_no"]
            ):
                raise RunLocaleSwitchBusy(f"assessment projection behind: {run_id}")
            ref = content.ref
            # 스냅샷 6컬럼 FK가 (release, character_uid, locale, version) membership을
            # 강제한다. 같은 릴리스에 그 언어 사본이 없으면 여기서 FK가 거절한다.
            conn.execute(
                sa.update(pins)
                .where(pins.c.run_id == run_id)
                .values(
                    character_version_id=ref.character_version_id,
                    chapter_version_id=ref.chapter_version_id,
                    generation_profile_version_id=ref.generation_profile_version_id,
                    locale=locale,
                )
            )
            conn.execute(
                sa.update(runs).where(runs.c.id == run_id).values(locale=locale, voice_id=voice_id)
            )
            header = self._header(conn, run_id, user_id=user_id)
            return self._persisted(conn, header)

    def list_runs(self, *, user_id: str, character_uid: UUID) -> tuple[PersistedRun, ...]:
        _require_uuid(character_uid, "character_uid")
        # Headers, aggregates and event rows must come from the same snapshot.
        # A read snapshot avoids locking every historical run against projection.
        with self._engine.begin() as conn:
            # Set transaction characteristics before the first snapshot-taking
            # query. This also permits checkout hooks that already issued SET.
            conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            headers = conn.execute(
                self._header_query()
                .where(schema.chapter_runs.c.user_id == user_id)
                .where(schema.chapter_runs.c.character_uid == character_uid)
                .order_by(schema.chapter_runs.c.started_at, schema.chapter_runs.c.id)
            ).all()
            return tuple(self._persisted(conn, header) for header in headers)

    def find_client_message_turn(self, run_id: str, client_message_id: str) -> int | None:
        # 없는 run에는 그 clientMessageId로 커밋된 턴도 없다 — 조회는 조용히 None이다.
        with self._engine.begin() as conn:
            return conn.execute(
                sa.select(schema.dialogue_turns.c.turn_no).where(
                    schema.dialogue_turns.c.run_id == run_id,
                    schema.dialogue_turns.c.client_message_id == client_message_id,
                )
            ).scalar_one_or_none()

    # -- 상태 전이 ---------------------------------------------------------

    def commit_turn(
        self,
        run_id: str,
        *,
        expected_state_version: int,
        before: ChapterSnapshot,
        after: ChapterSnapshot,
        client_message_id: str | None,
        enqueue_assessment: bool,
    ) -> int:
        """대사 행 추가 + run 필드 갱신 + (요청 시) PENDING 잡 등록을 한 단위로."""

        before_rows = snapshot_to_rows(before)
        after_rows = snapshot_to_rows(after)
        plan = _added_rows(before_rows, after_rows)

        turn_no: int | None = None
        if client_message_id is not None or enqueue_assessment:
            added = plan["dialogue_turns"]
            if len(added) != 1:
                raise ChapterRepositoryError("commit_turn must add exactly one dialogue turn")
            turn_no = int(added[0]["turn_no"])

        with self._engine.begin() as conn:
            header = self._header(conn, run_id)
            version = self._cas(conn, run_id, expected_state_version, after_rows.run_fields)
            self._append(
                conn,
                run_id,
                plan,
                assessor_version=header.assessor_version,
                client_message_id=client_message_id,
            )
            # aggregate는 쓰지 않는다 — 이 스냅샷이 최신 projection을 못 봤을 수 있고
            # state_version CAS는 그것을 막아주지 않는다(포트 docstring의 쓰기 분할).
            self._insert_singletons(conn, run_id, before=before_rows, after=after_rows)
            if enqueue_assessment and turn_no is not None and header.assessor_version is not None:
                self._enqueue(conn, run_id, turn_no)
            from relationship_quest_chat.adapters.storage.postgres.run_state_delivery import (
                finish_producer,
                publish_state,
                register_producer,
            )

            key = f"direct-turn:{version}"
            register_producer(conn, run_id, key, kind="direct", enable=self._run_events_enabled)
            publish_state(conn, run_id)
            finish_producer(conn, run_id, key)
            return version

    def record_assessment(
        self,
        run_id: str,
        *,
        turn_no: int,
        before: ChapterSnapshot,
        after: ChapterSnapshot,
    ) -> None:
        """assessment UPSERT + 이벤트 append + aggregate 갱신을 한 단위로.

        CAS는 `state_version`이 아니라 aggregate의 `assessed_through_turn`이다 — 워커
        경로와 턴 경로의 잠금을 분리하기 위한 것이라 `state_version`은 건드리지 않는다.

        커서만으로는 부족하다. out-of-order 제출(N−1이 없는 상태의 턴 N)은 저장만 되고
        커서를 옮기지 않으므로 **아무의 CAS도 무효화하지 않는다** — 그 사이에 뜬 스냅샷으로
        N−1을 반영하면 N을 못 본 채 projection이 끝나고, 잡은 둘 다 DONE이라 N은 영영
        투영되지 않는다(barrier 직전 턴이면 영구 wedge). 그래서 제출 집합의 동일성도 함께
        건다: 제출은 run당 append-only이고 `before ⊆ 저장분`이므로 개수 일치 ⇔ 집합 일치다.
        """

        with self._engine.begin() as conn:
            self._record_assessment_transaction(
                conn, run_id, turn_no=turn_no, before=before, after=after
            )

    def _record_assessment_transaction(
        self,
        conn: sa.Connection,
        run_id: str,
        *,
        turn_no: int,
        before: ChapterSnapshot,
        after: ChapterSnapshot,
    ) -> None:
        after_rows = snapshot_to_rows(after)
        payload = _assessment_payload(after_rows, turn_no)
        header = self._header(conn, run_id)
        stored = conn.execute(
            sa.select(schema.turn_assessments.c.payload).where(
                schema.turn_assessments.c.run_id == run_id,
                schema.turn_assessments.c.turn_no == turn_no,
                schema.turn_assessments.c.assessor_version == header.assessor_version,
            )
        ).scalar_one_or_none()
        if stored is not None:
            # jsonb는 키 순서를 정규화해 저장하므로 byte 비교가 성립하지 않는다.
            # 로드된 파이썬 값끼리 `==`가 이 계층의 payload 등가 정의다.
            if stored == payload:
                # 워커 재시도. CAS가 이미 지나갔더라도 조용히 no-op이다 —
                # 그래서 이 검사가 아래 CAS보다 **먼저** 온다.
                return
            raise ConflictingAssessment(
                f"turn {turn_no} already has a different assessment for {header.assessor_version}"
            )

        updated = conn.execute(
            sa.update(schema.chapter_run_aggregate)
            .where(
                schema.chapter_run_aggregate.c.run_id == run_id,
                schema.chapter_run_aggregate.c.assessed_through_turn
                == before.assessed_through_turn,
            )
            .values(updated_at=sa.func.now(), **after_rows.aggregate)
        )
        if updated.rowcount == 0:
            raise ConcurrentRunUpdate(
                "assessed_through_turn moved while the assessment was in flight"
            )
        # 제출 집합 검사는 위 UPDATE **뒤에** 온다. aggregate 행 잠금이 같은 run의
        # 기록자들을 직렬화하므로, 여기 도달한 시점에는 경합 상대가 이미 커밋됐거나
        # 아직 자기 UPDATE 앞에 서 있다 — 어느 쪽이든 이 COUNT는 경합 없이 읽힌다.
        # 재수화(`_rows`)와 같은 범위를 세야 하므로 assessor_version으로 좁히지 않는다
        # (run 하나는 pin 하나라 실제 값은 같다).
        stored_submissions = conn.execute(
            sa.select(sa.func.count())
            .select_from(schema.turn_assessments)
            .where(schema.turn_assessments.c.run_id == run_id)
        ).scalar_one()
        if stored_submissions != len(before.assessment_submissions):
            # 트랜잭션 안에서 던지므로 위 UPDATE는 롤백된다 — 아무것도 바뀌지 않는다.
            raise ConcurrentRunUpdate("another assessment was stored while this one was in flight")

        # `before`의 직렬화는 여기까지 미룬다 — 위 재시도 no-op 경로는 이 일을 아예 하지
        # 않는다(워커 재시도가 가장 흔한 호출이다).
        before_rows = snapshot_to_rows(before)
        self._append(
            conn,
            run_id,
            _added_rows(before_rows, after_rows),
            assessor_version=header.assessor_version,
        )
        self._insert_singletons(conn, run_id, before=before_rows, after=after_rows)
        # projector 경로는 state_version을 올리지 않고 status·current_turn_no도 쓰지
        # 않는다 — 그렇지 않으면 proposal 이전 갈래로 반영한 워커가 RESOLVING을 ACTIVE로
        # 되돌린다. 커서 하나만 따라간다(포트 docstring의 쓰기 분할).
        conn.execute(
            sa.update(schema.chapter_runs)
            .where(schema.chapter_runs.c.id == run_id)
            .values(**{_CURSOR_RUN_FIELD: after_rows.run_fields[_CURSOR_RUN_FIELD]})
        )
        from relationship_quest_chat.adapters.storage.postgres.run_state_delivery import (
            finish_assessments,
        )

        finish_assessments(conn, run_id, after.assessed_through_turn)

    def begin_final(
        self,
        run_id: str,
        *,
        expected_state_version: int,
        before: ChapterSnapshot,
        after: ChapterSnapshot,
    ) -> int:
        """proposal 행 기록 + `ACTIVE → RESOLVING`."""

        return self._transition(
            run_id,
            expected_state_version,
            before,
            after,
            require_no_active_generation=(
                before.status is ChapterStatus.ACTIVE and after.status is ChapterStatus.RESOLVING
            ),
        )

    def abandon_run(
        self,
        run_id: str,
        *,
        expected_state_version: int,
        before: ChapterSnapshot,
        after: ChapterSnapshot,
    ) -> int:
        """`ACTIVE|RESOLVING → ABANDONED`. 정산도 종단 대사도 남기지 않는다."""

        return self._transition(run_id, expected_state_version, before, after)

    def record_settlement(
        self,
        run_id: str,
        *,
        expected_state_version: int,
        before: ChapterSnapshot,
        after: ChapterSnapshot,
    ) -> int:
        """정산 행 기록."""

        # 정산 전용 finalize는 `final_proposal` 없이 여기 도착하고, 그 run은 종단 대사
        # 없이 COMPLETED가 된다. 재수화는 정산 싱글턴과 run 상태만으로 그 완료를 복원한다
        # — 종단 쌍 전용 저장 필드는 없다.

        return self._transition(run_id, expected_state_version, before, after)

    def record_completion(
        self,
        run_id: str,
        *,
        expected_state_version: int,
        before: ChapterSnapshot,
        after: ChapterSnapshot,
        client_message_id: str | None = None,
    ) -> int:
        """최종 대사 행 + objective 이벤트 + `COMPLETED`.

        FINAL 행은 이 차분에서 처음 생기므로 종단 턴의 멱등 키도 여기서 저장한다.
        """

        return self._transition(
            run_id,
            expected_state_version,
            before,
            after,
            client_message_id,
        )

    # -- asynchronous turn output generation -----------------------------

    def require_generation_eligible(self, run_id: str) -> None:
        with admission_phases.db_call("require_generation_eligible"), self._engine.begin() as conn:
            status = conn.execute(
                sa.select(schema.chapter_runs.c.status).where(schema.chapter_runs.c.id == run_id)
            ).scalar_one_or_none()
        if status is None:
            raise UnknownRun(f"unknown run: {run_id}")
        if status != ChapterStatus.ACTIVE.value:
            raise TurnSuperseded("generation run is no longer active")

    def enqueue_generation(
        self,
        run_id: str,
        client_message_id: str,
        user_text: str,
        *,
        tts_client_id: str | None = None,
    ) -> GenerationJob:
        return self.enqueue_generation_attempt(
            run_id,
            client_message_id,
            user_text,
            tts_client_id=tts_client_id,
        ).job

    def enqueue_generation_attempt(
        self,
        run_id: str,
        client_message_id: str,
        user_text: str,
        *,
        tts_client_id: str | None = None,
    ) -> GenerationAttemptStart:
        return self.start_generation_attempt(
            run_id,
            client_message_id,
            user_text,
            execution_mode=GenerationExecutionMode.WORKER,
            tts_client_id=tts_client_id,
            lease_seconds=0,
        )

    def generation_job_for_message(
        self, run_id: str, client_message_id: str
    ) -> GenerationJob | None:
        with admission_phases.db_call("generation_job_for_message"), self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.select(schema.generation_jobs).where(
                        schema.generation_jobs.c.run_id == run_id,
                        schema.generation_jobs.c.client_message_id == client_message_id,
                    )
                )
                .mappings()
                .one_or_none()
            )
        return self._generation_job_from_row(row) if row is not None else None

    def generation_result_for_message(
        self,
        run_id: str,
        client_message_id: str,
        *,
        user_id: str | None = None,
    ) -> GenerationResultSnapshot | None:
        """Read a message job and its current-attempt terminal under one job-row lock."""

        jobs = schema.generation_jobs
        runs = schema.chapter_runs
        with self._engine.begin() as conn:
            job_query = (
                sa.select(jobs)
                .select_from(jobs.join(runs, runs.c.id == jobs.c.run_id))
                .where(
                    jobs.c.run_id == run_id,
                    jobs.c.client_message_id == client_message_id,
                )
            )
            if user_id is not None:
                job_query = job_query.where(runs.c.user_id == user_id)
            row = (
                conn.execute(job_query.with_for_update(read=True, of=jobs)).mappings().one_or_none()
            )
            if row is None:
                return None
            return self._generation_result_snapshot(conn, row)

    def _generation_result_snapshot(
        self, conn: sa.Connection, row: Mapping
    ) -> GenerationResultSnapshot:
        """The job and its current-attempt terminal; the caller holds the job row."""
        events = schema.generation_events
        event = (
            conn.execute(
                sa.select(events)
                .where(
                    events.c.job_id == row["job_id"],
                    events.c.event_type.in_(["output_ready", "failed"]),
                    events.c.payload["attempt"].as_integer() == int(row["attempts"]),
                )
                .order_by(events.c.event_id.desc())
                .limit(1)
            )
            .mappings()
            .one_or_none()
        )
        return GenerationResultSnapshot(
            self._generation_job_from_row(row),
            None if event is None else self._turn_output_event(event),
        )

    def canonical_generation_results(
        self,
        references: tuple[GenerationReference, ...],
        *,
        user_id: str,
        deadline_monotonic: float,
    ) -> tuple[CanonicalGenerationResult, ...]:
        return read_canonical_generation_results(
            self._engine,
            references,
            user_id=user_id,
            deadline_monotonic=deadline_monotonic,
        )

    def confirm_generation_admission(self, receipt: GenerationAdmissionReceipt) -> bool:
        started = receipt.started
        if started is None or started.accepted is None:
            return False
        accepted = started.accepted
        with self._engine.begin() as conn:
            conn.execute(sa.text("SET LOCAL lock_timeout = '5000ms'"))
            # Admission owns this run row until COMMIT/ROLLBACK is resolved.
            # A plain event SELECT could see absence while an uncertain COMMIT
            # is still in flight. Wait on the run without taking a job lock.
            conn.execute(
                sa.select(schema.chapter_runs.c.id)
                .where(schema.chapter_runs.c.id == started.job.run_id)
                .with_for_update()
            ).one_or_none()
            events = schema.generation_events
            return (
                conn.execute(
                    sa.select(events.c.event_id).where(
                        events.c.event_id == accepted.event_id,
                        events.c.job_id == started.job.job_id,
                        events.c.event_type == "accepted",
                        events.c.payload["attempt"].as_integer() == started.job.attempts,
                    )
                ).scalar_one_or_none()
                is not None
            )

    def fence_generation_attempt(
        self,
        run_id: str,
        client_message_id: str,
        *,
        user_id: str,
        target_attempt: int,
        opening: bool,
        user_text_fingerprint: str | None,
    ) -> GenerationResultSnapshot | None:
        validate_generation_fence(
            target_attempt,
            opening=opening,
            user_text_fingerprint=user_text_fingerprint,
        )
        # A lost insert race means admission committed this job first. The second
        # pass starts a new transaction, takes the job lock before the run lock again
        # and sees that committed job, so one retry is enough.
        for _ in range(2):
            try:
                return self._fence_generation_once(
                    run_id,
                    client_message_id,
                    user_id=user_id,
                    target_attempt=target_attempt,
                    opening=opening,
                    user_text_fingerprint=user_text_fingerprint,
                )
            except _FenceInsertRaced:
                continue
            except DBAPIError as error:
                if getattr(error.orig, "sqlstate", None) in {"55P03", "40P01"}:
                    raise GenerationInProgress(
                        f"generation fence is contended for run: {run_id}"
                    ) from error
                raise
        raise GenerationInProgress(f"generation fence is contended for run: {run_id}")

    def _fence_generation_once(
        self,
        run_id: str,
        client_message_id: str,
        *,
        user_id: str,
        target_attempt: int,
        opening: bool,
        user_text_fingerprint: str | None,
    ) -> GenerationResultSnapshot | None:
        jobs = schema.generation_jobs
        runs = schema.chapter_runs
        with self._engine.begin() as conn:
            conn.execute(sa.text("SET LOCAL lock_timeout = '5000ms'"))
            owner = conn.execute(
                sa.select(runs.c.user_id).where(runs.c.id == run_id)
            ).scalar_one_or_none()
            if owner is None or owner != user_id:
                return None
            # Admission's order: the message's job row, then the run row. The fence
            # takes no lifecycle-command check: it admits nothing.
            existing = (
                conn.execute(
                    sa.select(jobs)
                    .where(jobs.c.run_id == run_id, jobs.c.client_message_id == client_message_id)
                    .with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            if existing is not None:
                job = self._generation_job_from_row(existing)
                _require_fence_identity(job, opening, user_text_fingerprint)
                if job.attempts >= target_attempt:
                    return self._generation_result_snapshot(conn, existing)
                if not (
                    job.status is GenerationStatus.FAILED
                    and job.last_error_retryable is True
                    and target_attempt == job.attempts + 1
                ):
                    raise GenerationInProgress(
                        "generation target attempt does not match current state"
                    )
                status = conn.execute(
                    sa.select(runs.c.status).where(runs.c.id == run_id).with_for_update()
                ).scalar_one()
                if status != ChapterStatus.ACTIVE.value:
                    return self._generation_result_snapshot(conn, existing)
                values: dict[str, object] = {
                    "attempts": target_attempt,
                    "status": GenerationStatus.FAILED.value,
                    "execution_mode": GenerationExecutionMode.INLINE.value,
                    "lease_expires_at": None,
                    "last_error_code": GENERATION_NOT_ADMITTED,
                    "last_error_retryable": True,
                    "updated_at": sa.func.now(),
                }
                row = (
                    conn.execute(
                        sa.update(jobs)
                        .where(jobs.c.job_id == existing["job_id"])
                        .values(**values)
                        .returning(jobs)
                    )
                    .mappings()
                    .one()
                )
                self._record_unadmitted_attempt(conn, row)
                return self._generation_result_snapshot(conn, row)
            validate_generation_target(target_attempt, None)
            run = (
                conn.execute(
                    sa.select(runs.c.current_turn_no, runs.c.status)
                    .where(runs.c.id == run_id)
                    .with_for_update()
                )
                .mappings()
                .one()
            )
            if run["status"] != ChapterStatus.ACTIVE.value:
                # Same as the read: a closed run without this job is 404, and the
                # caller's closed-run retirement takes it from there.
                return None
            row = (
                conn.execute(
                    pg_insert(jobs)
                    .values(
                        job_id=f"gen_{uuid4().hex}",
                        run_id=run_id,
                        turn_no=0 if opening else int(run["current_turn_no"]) + 1,
                        client_message_id=client_message_id,
                        # Real messages are never empty (min_length=1), so "" marks a
                        # job whose text arrives with its next admitted attempt.
                        user_text="",
                        user_text_fingerprint=None if opening else user_text_fingerprint,
                        attempts=1,
                        execution_mode=GenerationExecutionMode.INLINE.value,
                        status=GenerationStatus.FAILED.value,
                        last_error_code=GENERATION_NOT_ADMITTED,
                        last_error_retryable=True,
                    )
                    .on_conflict_do_nothing()
                    .returning(jobs)
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                raced = conn.execute(
                    sa.select(jobs.c.job_id).where(
                        jobs.c.run_id == run_id, jobs.c.client_message_id == client_message_id
                    )
                ).scalar_one_or_none()
                if raced is None:
                    # Another client message already holds this run's opening.
                    raise GenerationInProgress(f"generation already active for run: {run_id}")
                raise _FenceInsertRaced()
            self._record_unadmitted_attempt(conn, row)
            return self._generation_result_snapshot(conn, row)

    def _record_unadmitted_attempt(self, conn: sa.Connection, row: Mapping) -> None:
        """Write the fenced attempt as an ordinary accepted-then-failed attempt.

        Replay, `/internal/generations:recover` and run-event receipts all key a
        terminal on its attempt's `accepted`, so the fence writes both instead of a
        bare `failed`. Both stream routes run inline (the worker is gone), so the
        attempt that never arrived was an inline one.
        """
        attempt = int(row["attempts"])
        self._insert_generation_event(
            conn,
            row,
            "accepted",
            {
                "status": "GENERATING",
                "attempt": attempt,
                "executionMode": GenerationExecutionMode.INLINE.value,
            },
        )
        self._insert_generation_event(
            conn,
            row,
            "failed",
            {"errorCode": GENERATION_NOT_ADMITTED, "retryable": True, "attempt": attempt},
        )

    @admission.map_admission_error
    def start_generation_attempt(
        self,
        run_id: str,
        client_message_id: str,
        user_text: str,
        *,
        execution_mode: GenerationExecutionMode,
        tts_client_id: str | None,
        lease_seconds: float,
        receipt: GenerationAdmissionReceipt | None = None,
        target_attempt: int | None = None,
    ) -> GenerationAttemptStart:
        receipt = receipt or GenerationAdmissionReceipt()
        jobs = schema.generation_jobs
        with admission_phases.db_call("start_generation_attempt"), self._engine.begin() as conn:
            existing = (
                conn.execute(
                    sa.select(jobs)
                    .where(jobs.c.run_id == run_id, jobs.c.client_message_id == client_message_id)
                    .with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            if existing is not None:
                if not self._generation_job_from_row(existing).same_message(text=user_text):
                    raise IdempotencyKeyReused("client message id was reused")
                validate_generation_target(target_attempt, self._generation_job_from_row(existing))
                if target_attempt == int(existing["attempts"]):
                    return receipt.capture(self._replay_target_row(conn, existing))
                status = GenerationStatus(existing["status"])
                if (
                    status
                    in {
                        GenerationStatus.GENERATING_TEXT,
                        GenerationStatus.TEXT_COMMITTED,
                        GenerationStatus.PREPARING_TURN_OUTPUT,
                    }
                    and existing["lease_expires_at"] is not None
                ):
                    lease_live = conn.execute(
                        sa.select(existing["lease_expires_at"] > sa.func.now())
                    ).scalar_one()
                    if lease_live is not True:
                        code = (
                            "INLINE_LEASE_EXPIRED"
                            if existing["execution_mode"] == GenerationExecutionMode.INLINE.value
                            else "GENERATION_LEASE_EXPIRED"
                        )
                        conn.execute(
                            sa.update(jobs)
                            .where(jobs.c.job_id == existing["job_id"])
                            .values(
                                status=GenerationStatus.FAILED.value,
                                lease_expires_at=None,
                                last_error_code=code,
                                last_error_retryable=True,
                                updated_at=sa.func.now(),
                            )
                        )
                        self._insert_generation_event(
                            conn,
                            existing,
                            "failed",
                            {
                                "errorCode": code,
                                "retryable": True,
                                "attempt": int(existing["attempts"]),
                            },
                        )
                        existing = dict(existing)
                        existing.update(
                            status=GenerationStatus.FAILED.value,
                            lease_expires_at=None,
                            last_error_code=code,
                            last_error_retryable=True,
                        )
                        status = GenerationStatus.FAILED
                if status is GenerationStatus.READY:
                    return receipt.capture(
                        GenerationAttemptStart(
                            self._generation_job_from_row(existing),
                            GenerationAttemptDisposition.READY_REPLAY,
                            terminal=self._terminal_generation_event(
                                conn, existing["job_id"], "output_ready"
                            ),
                        )
                    )
                if status is not GenerationStatus.FAILED:
                    raise GenerationInProgress(f"generation already active for run: {run_id}")
                if existing["last_error_retryable"] is not True:
                    return receipt.capture(
                        GenerationAttemptStart(
                            self._generation_job_from_row(existing),
                            GenerationAttemptDisposition.FAILED_REPLAY,
                            terminal=self._terminal_generation_event(
                                conn, existing["job_id"], "failed"
                            ),
                        )
                    )
                run = (
                    conn.execute(
                        sa.select(
                            schema.chapter_runs.c.current_turn_no, schema.chapter_runs.c.status
                        )
                        .where(schema.chapter_runs.c.id == run_id)
                        .with_for_update()
                    )
                    .mappings()
                    .one()
                )
                if run["status"] != ChapterStatus.ACTIVE.value:
                    raise TurnSuperseded("generation run is no longer active")
                self._require_no_lifecycle_command(conn, run_id)
                if int(existing["turn_no"]) != int(run["current_turn_no"]) + 1:
                    raise TurnSuperseded("generation turn was superseded")
                attempt = int(existing["attempts"]) + 1
                values: dict[str, object] = {
                    "attempts": attempt,
                    "execution_mode": execution_mode.value,
                    "tts_client_id": tts_client_id,
                    "status": (
                        GenerationStatus.PENDING.value
                        if execution_mode is GenerationExecutionMode.WORKER
                        else GenerationStatus.GENERATING_TEXT.value
                    ),
                    "lease_expires_at": (
                        None
                        if execution_mode is GenerationExecutionMode.WORKER
                        else _db_now_plus(lease_seconds)
                    ),
                    "last_error_code": None,
                    "last_error_retryable": None,
                    "updated_at": sa.func.now(),
                }
                if existing["user_text"] == "":
                    # A fingerprint-only fence created this job; the fingerprint
                    # matched above, so the text it never had is this one.
                    values["user_text"] = user_text
                row = (
                    conn.execute(
                        sa.update(jobs)
                        .where(jobs.c.job_id == existing["job_id"])
                        .values(**values)
                        .returning(jobs)
                    )
                    .mappings()
                    .one()
                )
                accepted = self._insert_generation_event(
                    conn,
                    row,
                    "accepted",
                    {
                        "status": "GENERATING",
                        "attempt": attempt,
                        "executionMode": execution_mode.value,
                    },
                )
                return receipt.capture(
                    GenerationAttemptStart(
                        self._generation_job_from_row(row),
                        GenerationAttemptDisposition.STARTED,
                        accepted=accepted,
                    )
                )
            validate_generation_target(target_attempt, None)
            run = (
                conn.execute(
                    sa.select(schema.chapter_runs.c.current_turn_no, schema.chapter_runs.c.status)
                    .where(schema.chapter_runs.c.id == run_id)
                    .with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            if run is None:
                raise UnknownRun(f"unknown run: {run_id}")
            if run["status"] != ChapterStatus.ACTIVE.value:
                raise TurnSuperseded("generation run is no longer active")
            self._require_no_lifecycle_command(conn, run_id)
            # Do not wait on a conflicting existing job after acquiring run/policy:
            # that job's owner may itself be waiting for this run lock.
            active = conn.execute(
                sa.select(jobs.c.job_id)
                .where(
                    jobs.c.run_id == run_id,
                    jobs.c.status.in_([status.value for status in _ACTIVE_GENERATION_STATUSES]),
                )
                .limit(1)
            ).first()
            if active is not None:
                raise GenerationInProgress(f"generation already active for run: {run_id}")
            job_id = f"gen_{uuid4().hex}"
            row = (
                conn.execute(
                    pg_insert(jobs)
                    .values(
                        job_id=job_id,
                        run_id=run_id,
                        turn_no=int(run["current_turn_no"]) + 1,
                        client_message_id=client_message_id,
                        user_text=user_text,
                        user_text_fingerprint=generation_user_text_fingerprint(user_text),
                        tts_client_id=tts_client_id,
                        attempts=1,
                        execution_mode=execution_mode.value,
                        status=(
                            GenerationStatus.PENDING.value
                            if execution_mode is GenerationExecutionMode.WORKER
                            else GenerationStatus.GENERATING_TEXT.value
                        ),
                        lease_expires_at=(
                            None
                            if execution_mode is GenerationExecutionMode.WORKER
                            else _db_now_plus(lease_seconds)
                        ),
                    )
                    .on_conflict_do_nothing()
                    .returning(jobs)
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                existing = (
                    conn.execute(
                        sa.select(jobs).where(
                            jobs.c.run_id == run_id,
                            jobs.c.client_message_id == client_message_id,
                        )
                    )
                    .mappings()
                    .one_or_none()
                )
                if existing is not None:
                    raise GenerationInProgress(f"generation already active for run: {run_id}")
                raise GenerationInProgress(f"generation already active for run: {run_id}")
            accepted = self._insert_generation_event(
                conn,
                row,
                "accepted",
                {
                    "status": "GENERATING",
                    "attempt": 1,
                    "executionMode": execution_mode.value,
                },
            )
            return receipt.capture(
                GenerationAttemptStart(
                    self._generation_job_from_row(row),
                    GenerationAttemptDisposition.STARTED,
                    accepted=accepted,
                )
            )

    def opening_generation_job(self, run_id: str) -> GenerationJob | None:
        with self._engine.begin() as conn:
            row = self._opening_job_row(conn, run_id, for_update=False)
        return self._generation_job_from_row(row) if row is not None else None

    def enqueue_opening_attempt(
        self,
        run_id: str,
        client_message_id: str,
        *,
        tts_client_id: str | None = None,
    ) -> GenerationAttemptStart:
        return self.start_opening_attempt(
            run_id,
            client_message_id,
            execution_mode=GenerationExecutionMode.WORKER,
            tts_client_id=tts_client_id,
            lease_seconds=0,
        )

    def start_opening_attempt(
        self,
        run_id: str,
        client_message_id: str,
        *,
        execution_mode: GenerationExecutionMode,
        tts_client_id: str | None,
        lease_seconds: float,
        receipt: GenerationAdmissionReceipt | None = None,
        target_attempt: int | None = None,
    ) -> GenerationAttemptStart:
        receipt = receipt or GenerationAdmissionReceipt()
        jobs = schema.generation_jobs
        with self._engine.begin() as conn:
            # Targeted replay may overlap an inline commit in another process.
            # Follow that commit's job -> run order when the opening exists.
            opening = self._opening_job_row(conn, run_id) if target_attempt is not None else None
            run_row = (
                conn.execute(
                    sa.select(schema.chapter_runs)
                    .where(schema.chapter_runs.c.id == run_id)
                    .with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            if run_row is None:
                raise UnknownRun(f"unknown run: {run_id}")
            client_job = (
                conn.execute(
                    sa.select(jobs).where(
                        jobs.c.run_id == run_id,
                        jobs.c.client_message_id == client_message_id,
                    )
                )
                .mappings()
                .one_or_none()
            )
            if client_job is not None and int(client_job["turn_no"]) != 0:
                raise IdempotencyKeyReused("client message id was reused")
            if opening is None:
                # A first opening can have appeared while we waited for the run.
                # Do not wait on its job while retaining the inverse run lock.
                opening = self._opening_job_row(conn, run_id, nowait=target_attempt is not None)
            validate_generation_target(
                target_attempt,
                self._generation_job_from_row(opening) if opening is not None else None,
            )
            if opening is not None and target_attempt == int(opening["attempts"]):
                return receipt.capture(
                    self._speak_on_new_line(
                        conn, self._replay_target_row(conn, opening), tts_client_id
                    )
                )
            pinned = run_row["opening_dialogue"]
            if pinned:
                if opening is not None:
                    return receipt.capture(
                        self._existing_pinned_opening(
                            conn,
                            opening,
                            run_active=str(run_row["status"]) == ChapterStatus.ACTIVE.value,
                            execution_mode=execution_mode,
                            tts_client_id=tts_client_id,
                            opening_text=str(pinned),
                        )
                    )
                if str(run_row["status"]) != ChapterStatus.ACTIVE.value:
                    raise OpeningWindowClosed(f"opening window closed for run: {run_id}")
                self._require_no_lifecycle_command(conn, run_id)
                return receipt.capture(
                    self._synthesize_pinned_opening(
                        conn,
                        run_id,
                        client_message_id,
                        execution_mode=execution_mode,
                        tts_client_id=tts_client_id,
                        opening_text=str(pinned),
                    )
                )
            if (
                str(run_row["status"]) != ChapterStatus.ACTIVE.value
                or int(run_row["current_turn_no"]) > 0
            ):
                raise OpeningWindowClosed(f"opening window closed for run: {run_id}")
            if opening is not None:
                if (
                    str(opening["status"]) == GenerationStatus.FAILED.value
                    and opening["last_error_retryable"] is True
                ):
                    active = conn.execute(
                        sa.select(jobs.c.job_id).where(
                            jobs.c.run_id == run_id,
                            jobs.c.job_id != opening["job_id"],
                            jobs.c.status.in_(
                                [status.value for status in _ACTIVE_GENERATION_STATUSES]
                            ),
                        )
                    ).scalar_one_or_none()
                    if active is not None:
                        raise GenerationInProgress(f"generation already active for run: {run_id}")
                    self._require_no_lifecycle_command(conn, run_id)
                return receipt.capture(
                    self._replay_opening_row(
                        conn,
                        opening,
                        execution_mode,
                        tts_client_id,
                        lease_seconds,
                        retry=True,
                    )
                )
            active = conn.execute(
                sa.select(jobs.c.job_id).where(
                    jobs.c.run_id == run_id,
                    jobs.c.status.in_([status.value for status in _ACTIVE_GENERATION_STATUSES]),
                )
            ).scalar_one_or_none()
            if active is not None:
                raise GenerationInProgress(f"generation already active for run: {run_id}")
            self._require_no_lifecycle_command(conn, run_id)
            return receipt.capture(
                self._insert_opening_job(
                    conn,
                    run_id,
                    client_message_id,
                    execution_mode=execution_mode,
                    tts_client_id=tts_client_id,
                    lease_seconds=lease_seconds,
                )
            )

    def _speak_on_new_line(
        self, conn: sa.Connection, started: GenerationAttemptStart, tts_client_id: str | None
    ) -> GenerationAttemptStart:
        """준비된 첫 마디의 재전송이 새 회선으로 왔으면 회선을 갈아 끼우고 READY_SPEAK 로 올린다.

        같은 회선의 재요청(재시도)과 회선 없는 요청은 그대로 READY_REPLAY 다.
        """
        job = started.job
        if (
            started.disposition is not GenerationAttemptDisposition.READY_REPLAY
            or job.turn_no != 0
            or tts_client_id is None
            or tts_client_id == job.tts_client_id
        ):
            return started
        conn.execute(
            sa.update(schema.generation_jobs)
            .where(schema.generation_jobs.c.job_id == job.job_id)
            .values(tts_client_id=tts_client_id)
        )
        return GenerationAttemptStart(
            replace(job, tts_client_id=tts_client_id),
            GenerationAttemptDisposition.READY_SPEAK,
            accepted=started.accepted,
            terminal=started.terminal,
        )

    def _replay_target_row(self, conn: sa.Connection, row: Mapping) -> GenerationAttemptStart:
        """Caller owns the job lock; an exact retry never allocates the next attempt."""
        jobs = schema.generation_jobs
        if (
            row["status"]
            in {
                GenerationStatus.GENERATING_TEXT.value,
                GenerationStatus.TEXT_COMMITTED.value,
                GenerationStatus.PREPARING_TURN_OUTPUT.value,
            }
            and row["lease_expires_at"] is not None
            and conn.scalar(sa.select(row["lease_expires_at"] <= sa.func.clock_timestamp()))
        ):
            code = (
                "INLINE_LEASE_EXPIRED"
                if row["execution_mode"] == GenerationExecutionMode.INLINE.value
                else "GENERATION_LEASE_EXPIRED"
            )
            row = (
                conn.execute(
                    sa.update(jobs)
                    .where(jobs.c.job_id == row["job_id"])
                    .values(
                        status=GenerationStatus.FAILED.value,
                        lease_expires_at=None,
                        last_error_code=code,
                        last_error_retryable=True,
                        updated_at=sa.func.clock_timestamp(),
                    )
                    .returning(jobs)
                )
                .mappings()
                .one()
            )
            self._insert_generation_event(
                conn,
                row,
                "failed",
                {
                    "errorCode": code,
                    "retryable": True,
                    "attempt": int(row["attempts"]),
                },
            )
        if row["status"] not in {GenerationStatus.READY.value, GenerationStatus.FAILED.value}:
            raise GenerationInProgress(f"generation already active for run: {row['run_id']}")
        accepted = self._generation_events_for_attempt(
            conn, row["job_id"], int(row["attempts"]), "accepted"
        )
        ready = row["status"] == GenerationStatus.READY.value
        return GenerationAttemptStart(
            self._generation_job_from_row(row),
            GenerationAttemptDisposition.READY_REPLAY
            if ready
            else GenerationAttemptDisposition.FAILED_REPLAY,
            accepted=accepted[-1] if accepted else None,
            terminal=self._terminal_generation_event(
                conn, row["job_id"], "output_ready" if ready else "failed"
            ),
        )

    def commit_opening_text(
        self,
        job_id: str,
        *,
        before: ChapterSnapshot,
        after: ChapterSnapshot,
        expected_state_version: int,
        claim_attempt: int,
        segments: tuple[TextSegment, ...],
        source: OpeningSource,
        store_sentence_events: bool = True,
    ) -> GenerationTextCommit:
        with self._engine.begin() as conn:
            row = self._locked_generation_job(conn, job_id)
            if row["attempts"] != claim_attempt:
                raise StaleGenerationClaim(f"stale generation claim: {job_id}")
            if row["status"] == GenerationStatus.READY.value:
                terminal = self._terminal_generation_event(conn, job_id, "output_ready")
                sentences = self._generation_events_for_attempt(
                    conn, job_id, claim_attempt, GenerationEventType.SENTENCE.value
                )
                return GenerationTextCommit(self._generation_job_from_row(row), sentences, terminal)
            self._require_active_generation_claim(conn, row, claim_attempt)
            if int(row["turn_no"]) != 0:
                raise ChapterRepositoryError("opening commit requires a turn 0 job")
            opening = (after.opening_dialogue or "").strip()
            if not opening:
                raise ChapterRepositoryError("opening commit requires opening dialogue")
            if after.dialogue_turns != before.dialogue_turns:
                raise ChapterRepositoryError("opening commit must not change dialogue")
            run = (
                conn.execute(
                    sa.select(
                        schema.chapter_runs.c.opening_dialogue,
                        schema.chapter_runs.c.state_version,
                    )
                    .where(schema.chapter_runs.c.id == row["run_id"])
                    .with_for_update()
                )
                .mappings()
                .one()
            )
            current = run["opening_dialogue"]
            if current is not None and current != after.opening_dialogue:
                raise ChapterRepositoryError("conflicting opening dialogue")
            if current is None:
                self._cas_opening(
                    conn, row["run_id"], expected_state_version, after.opening_dialogue
                )
            committed = [
                {"segmentId": segment.segment_id, "text": segment.text} for segment in segments
            ]
            updated = (
                conn.execute(
                    sa.update(schema.generation_jobs)
                    .where(schema.generation_jobs.c.job_id == job_id)
                    .values(
                        status=GenerationStatus.READY.value,
                        committed_turn_no=0,
                        committed_segments=committed,
                        lease_expires_at=None,
                        last_error_code=None,
                        last_error_retryable=None,
                        updated_at=sa.func.now(),
                    )
                    .returning(schema.generation_jobs)
                )
                .mappings()
                .one()
            )
            # Same reason as the dialogue commit.
            sentences = (
                tuple(
                    self._insert_generation_event(
                        conn,
                        updated,
                        GenerationEventType.SENTENCE.value,
                        {
                            "attempt": claim_attempt,
                            "seq": seq,
                            "segmentId": segment.segment_id,
                            "text": segment.text,
                        },
                    )
                    for seq, segment in enumerate(segments)
                )
                if store_sentence_events
                else ()
            )
            terminal = self._insert_generation_event(
                conn,
                updated,
                GenerationEventType.OUTPUT_READY.value,
                {
                    "attempt": claim_attempt,
                    "turnNo": 0,
                    "segments": committed,
                    "source": OpeningSource(source).value,
                },
            )
            return GenerationTextCommit(self._generation_job_from_row(updated), sentences, terminal)

    @staticmethod
    def _opening_job_row(
        conn: sa.Connection, run_id: str, *, for_update: bool = True, nowait: bool = False
    ) -> Mapping | None:
        query = sa.select(schema.generation_jobs).where(
            schema.generation_jobs.c.run_id == run_id,
            schema.generation_jobs.c.turn_no == 0,
        )
        if for_update:
            query = query.with_for_update(nowait=nowait)
        try:
            return conn.execute(query).mappings().one_or_none()
        except DBAPIError as error:
            if nowait and getattr(error.orig, "sqlstate", None) == "55P03":
                raise GenerationInProgress(
                    f"generation already active for run: {run_id}"
                ) from error
            raise

    def _replay_opening_row(
        self,
        conn: sa.Connection,
        row: Mapping,
        execution_mode: GenerationExecutionMode,
        tts_client_id: str | None,
        lease_seconds: float,
        *,
        retry: bool,
    ) -> GenerationAttemptStart:
        status = GenerationStatus(row["status"])
        if status is GenerationStatus.READY:
            terminal = self._terminal_generation_event(conn, row["job_id"], "output_ready")
            # 준비된 첫 마디를 새 회선이 열었다(다음 통화) — 회선을 갈아 끼우고 발화를 다시
            # 보내게 한다. 같은 회선의 재요청은 텍스트만 재전송한다.
            if tts_client_id is not None and tts_client_id != row["tts_client_id"]:
                conn.execute(
                    sa.update(schema.generation_jobs)
                    .where(schema.generation_jobs.c.job_id == row["job_id"])
                    .values(tts_client_id=tts_client_id)
                )
                return GenerationAttemptStart(
                    self._generation_job_from_row({**row, "tts_client_id": tts_client_id}),
                    GenerationAttemptDisposition.READY_SPEAK,
                    terminal=terminal,
                )
            return GenerationAttemptStart(
                self._generation_job_from_row(row),
                GenerationAttemptDisposition.READY_REPLAY,
                terminal=terminal,
            )
        if status is not GenerationStatus.FAILED:
            return GenerationAttemptStart(
                self._generation_job_from_row(row),
                GenerationAttemptDisposition.STARTED,
            )
        if row["last_error_retryable"] is not True or not retry:
            return GenerationAttemptStart(
                self._generation_job_from_row(row),
                GenerationAttemptDisposition.FAILED_REPLAY,
                terminal=self._terminal_generation_event(conn, row["job_id"], "failed"),
            )
        attempt = int(row["attempts"]) + 1
        updated = (
            conn.execute(
                sa.update(schema.generation_jobs)
                .where(schema.generation_jobs.c.job_id == row["job_id"])
                .values(
                    attempts=attempt,
                    execution_mode=execution_mode.value,
                    tts_client_id=tts_client_id,
                    status=(
                        GenerationStatus.PENDING.value
                        if execution_mode is GenerationExecutionMode.WORKER
                        else GenerationStatus.GENERATING_TEXT.value
                    ),
                    lease_expires_at=(
                        None
                        if execution_mode is GenerationExecutionMode.WORKER
                        else _db_now_plus(lease_seconds)
                    ),
                    last_error_code=None,
                    last_error_retryable=None,
                    updated_at=sa.func.now(),
                )
                .returning(schema.generation_jobs)
            )
            .mappings()
            .one()
        )
        accepted = self._insert_generation_event(
            conn,
            updated,
            "accepted",
            {
                "status": "GENERATING",
                "attempt": attempt,
                "executionMode": execution_mode.value,
            },
        )
        return GenerationAttemptStart(
            self._generation_job_from_row(updated),
            GenerationAttemptDisposition.STARTED,
            accepted=accepted,
        )

    def _insert_opening_job(
        self,
        conn: sa.Connection,
        run_id: str,
        client_message_id: str,
        *,
        execution_mode: GenerationExecutionMode,
        tts_client_id: str | None,
        lease_seconds: float,
    ) -> GenerationAttemptStart:
        jobs = schema.generation_jobs
        job_id = f"gen_{uuid4().hex}"
        row = (
            conn.execute(
                pg_insert(jobs)
                .values(
                    job_id=job_id,
                    run_id=run_id,
                    turn_no=0,
                    client_message_id=client_message_id,
                    user_text="",
                    tts_client_id=tts_client_id,
                    attempts=1,
                    execution_mode=execution_mode.value,
                    status=(
                        GenerationStatus.PENDING.value
                        if execution_mode is GenerationExecutionMode.WORKER
                        else GenerationStatus.GENERATING_TEXT.value
                    ),
                    lease_expires_at=(
                        None
                        if execution_mode is GenerationExecutionMode.WORKER
                        else _db_now_plus(lease_seconds)
                    ),
                )
                .on_conflict_do_nothing()
                .returning(jobs)
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            existing = self._opening_job_row(conn, run_id)
            if existing is not None:
                return self._replay_opening_row(
                    conn, existing, execution_mode, tts_client_id, lease_seconds, retry=True
                )
            raise GenerationInProgress(f"generation already active for run: {run_id}")
        accepted = self._insert_generation_event(
            conn,
            row,
            "accepted",
            {
                "status": "GENERATING",
                "attempt": 1,
                "executionMode": execution_mode.value,
            },
        )
        return GenerationAttemptStart(
            self._generation_job_from_row(row),
            GenerationAttemptDisposition.STARTED,
            accepted=accepted,
        )

    def _existing_pinned_opening(
        self,
        conn: sa.Connection,
        row: Mapping,
        *,
        run_active: bool,
        execution_mode: GenerationExecutionMode,
        tts_client_id: str | None,
        opening_text: str,
    ) -> GenerationAttemptStart:
        """An authored opening never regenerates, but a retryable failure still retries.

        `retry=False` keeps a run with a stored opening from ever reaching the writer.
        A retryable FAILED row (only a fenced, never-admitted attempt produces one
        here) follows the same retry rule as every other turn: the next attempt is
        admitted — and for an authored opening that means committing the text again.
        The caller holds the opening row and the run row.
        """
        if not (
            row["status"] == GenerationStatus.FAILED.value and row["last_error_retryable"] is True
        ):
            return self._replay_opening_row(
                conn, row, execution_mode, tts_client_id, 0, retry=False
            )
        if not run_active:
            raise OpeningWindowClosed(f"opening window closed for run: {row['run_id']}")
        self._require_no_lifecycle_command(conn, row["run_id"])
        attempt = int(row["attempts"]) + 1
        segments = character_text_segments(opening_text)
        committed = [{"segmentId": item.segment_id, "text": item.text} for item in segments]
        updated = (
            conn.execute(
                sa.update(schema.generation_jobs)
                .where(schema.generation_jobs.c.job_id == row["job_id"])
                .values(
                    attempts=attempt,
                    execution_mode=execution_mode.value,
                    tts_client_id=tts_client_id,
                    status=GenerationStatus.READY.value,
                    committed_turn_no=0,
                    committed_segments=committed,
                    lease_expires_at=None,
                    last_error_code=None,
                    last_error_retryable=None,
                    updated_at=sa.func.now(),
                )
                .returning(schema.generation_jobs)
            )
            .mappings()
            .one()
        )
        # Same frame as the first authored commit: no `accepted`, one `output_ready`.
        terminal = self._insert_generation_event(
            conn,
            updated,
            GenerationEventType.OUTPUT_READY.value,
            {
                "attempt": attempt,
                "turnNo": 0,
                "executionMode": execution_mode.value,
                "segments": committed,
                "source": OpeningSource.PINNED.value,
            },
        )
        return GenerationAttemptStart(
            self._generation_job_from_row(updated),
            GenerationAttemptDisposition.READY_SPEAK,
            terminal=terminal,
        )

    def _synthesize_pinned_opening(
        self,
        conn: sa.Connection,
        run_id: str,
        client_message_id: str,
        *,
        execution_mode: GenerationExecutionMode,
        tts_client_id: str | None,
        opening_text: str,
    ) -> GenerationAttemptStart:
        existing = self._opening_job_row(conn, run_id)
        if existing is not None:
            return self._existing_pinned_opening(
                conn,
                existing,
                run_active=True,
                execution_mode=execution_mode,
                tts_client_id=tts_client_id,
                opening_text=opening_text,
            )
        segments = character_text_segments(opening_text)
        committed = [{"segmentId": item.segment_id, "text": item.text} for item in segments]
        jobs = schema.generation_jobs
        job_id = f"gen_{uuid4().hex}"
        row = (
            conn.execute(
                pg_insert(jobs)
                .values(
                    job_id=job_id,
                    run_id=run_id,
                    turn_no=0,
                    client_message_id=client_message_id,
                    user_text="",
                    tts_client_id=tts_client_id,
                    attempts=1,
                    execution_mode=execution_mode.value,
                    status=GenerationStatus.READY.value,
                    committed_turn_no=0,
                    committed_segments=committed,
                )
                .on_conflict_do_nothing()
                .returning(jobs)
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            existing = self._opening_job_row(conn, run_id)
            if existing is None:
                raise GenerationInProgress(f"generation already active for run: {run_id}")
            return self._existing_pinned_opening(
                conn,
                existing,
                run_active=True,
                execution_mode=execution_mode,
                tts_client_id=tts_client_id,
                opening_text=opening_text,
            )
        # 저작된 첫 마디는 생성 시도가 없다 — GENERATING 을 거친 적 없는 턴에 `accepted`
        # 를 지어내지 않는다. 준비된 턴은 `output_ready` 한 프레임이고, 그 프레임이
        # 실행 모드까지 든다(플랫폼 중계가 identity 를 여기서 세운다). 소리는 프레임에
        # 없다 — 첫 마디도 다른 턴처럼 voice-svc 발화 발행으로 흘리고, 발행본이 있으면
        # voice-svc 가 그것을 쓴다.
        terminal = self._insert_generation_event(
            conn,
            row,
            GenerationEventType.OUTPUT_READY.value,
            {
                "attempt": 1,
                "turnNo": 0,
                "executionMode": execution_mode.value,
                "segments": committed,
                "source": OpeningSource.PINNED.value,
            },
        )
        # 지금 커밋한 첫 마디다(재전송이 아니다) — 호출자가 이 표시로 발화를 한 번 보낸다.
        return GenerationAttemptStart(
            self._generation_job_from_row(row),
            GenerationAttemptDisposition.READY_SPEAK,
            terminal=terminal,
        )

    def _cas_opening(
        self,
        conn: sa.Connection,
        run_id: str,
        expected_state_version: int,
        opening_dialogue: str | None,
    ) -> int:
        updated = conn.execute(
            sa.update(schema.chapter_runs)
            .where(
                schema.chapter_runs.c.id == run_id,
                schema.chapter_runs.c.state_version == expected_state_version,
            )
            .values(
                state_version=schema.chapter_runs.c.state_version + 1,
                opening_dialogue=opening_dialogue,
            )
        )
        if updated.rowcount == 0:
            raise ConcurrentRunUpdate(f"state_version is not {expected_state_version}")
        return expected_state_version + 1

    def generation_job_for_run(self, run_id: str) -> GenerationJob | None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.select(schema.generation_jobs)
                    .where(schema.generation_jobs.c.run_id == run_id)
                    .order_by(schema.generation_jobs.c.created_at.desc())
                    .limit(1)
                )
                .mappings()
                .one_or_none()
            )
        return self._generation_job_from_row(row) if row is not None else None

    def claim_generation_jobs(
        self, *, batch: int, lease_seconds: float
    ) -> tuple[GenerationJob, ...]:
        if batch <= 0:
            return ()
        with self._engine.begin() as conn:
            rows = (
                conn.execute(
                    _CLAIM_GENERATION_SQL,
                    {"batch": batch, "lease_seconds": float(lease_seconds)},
                )
                .mappings()
                .all()
            )
        return tuple(self._generation_job_from_row(row) for row in rows)

    def renew_generation_lease(
        self, job_id: str, *, claim_attempt: int, lease_seconds: float
    ) -> GenerationJob:
        with self._engine.begin() as conn:
            row = self._locked_generation_job(conn, job_id)
            self._require_active_generation_claim(conn, row, claim_attempt)
            updated = (
                conn.execute(
                    sa.update(schema.generation_jobs)
                    .where(schema.generation_jobs.c.job_id == job_id)
                    .values(
                        lease_expires_at=_db_now_plus(lease_seconds),
                        updated_at=sa.func.now(),
                    )
                    .returning(schema.generation_jobs)
                )
                .mappings()
                .one()
            )
            return self._generation_job_from_row(updated)

    def project_generation_text(
        self,
        job_id: str,
        *,
        before: ChapterSnapshot,
        after: ChapterSnapshot,
        expected_state_version: int,
        claim_attempt: int,
        segments: tuple[TextSegment, ...],
    ) -> GenerationJob:
        before_rows, after_rows = snapshot_to_rows(before), snapshot_to_rows(after)
        plan = _added_rows(before_rows, after_rows)
        added = plan["dialogue_turns"]
        if len(added) != 1:
            raise ChapterRepositoryError("generation projection must add exactly one dialogue turn")
        with self._engine.begin() as conn:
            row = self._locked_generation_job(conn, job_id)
            self._require_active_generation_claim(conn, row, claim_attempt)
            if row["committed_turn_no"] is not None:
                return self._generation_job_from_row(row)
            turn_no = int(added[0]["turn_no"])
            if turn_no != int(row["turn_no"]):
                raise ChapterRepositoryError("generation projection turn does not match its job")
            header = self._header(conn, row["run_id"])
            self._cas(conn, row["run_id"], expected_state_version, after_rows.run_fields)
            self._append(
                conn,
                row["run_id"],
                plan,
                assessor_version=header.assessor_version,
                client_message_id=row["client_message_id"],
            )
            if header.assessor_version is not None:
                self._enqueue(conn, row["run_id"], turn_no)
            updated = (
                conn.execute(
                    sa.update(schema.generation_jobs)
                    .where(schema.generation_jobs.c.job_id == job_id)
                    .values(
                        status=GenerationStatus.TEXT_COMMITTED.value,
                        committed_turn_no=turn_no,
                        committed_segments=[
                            {"segmentId": segment.segment_id, "text": segment.text}
                            for segment in segments
                        ],
                        updated_at=sa.func.now(),
                    )
                    .returning(schema.generation_jobs)
                )
                .mappings()
                .one()
            )
            return self._generation_job_from_row(updated)

    def commit_generation_text(
        self,
        job_id: str,
        *,
        before: ChapterSnapshot,
        after: ChapterSnapshot,
        expected_state_version: int,
        claim_attempt: int,
        segments: tuple[TextSegment, ...],
        store_sentence_events: bool = True,
    ) -> GenerationTextCommit:
        from relationship_quest_chat.adapters.storage.chapter_serde import (
            dialogue_delta_from_snapshots,
        )

        delta = dialogue_delta_from_snapshots(before, after)
        return self.commit_generation_delta(
            job_id,
            attempt=claim_attempt,
            expected_version=expected_state_version,
            dialogue_delta=delta,
            segments=segments,
            store_sentence_events=store_sentence_events,
        )

    def commit_generation_delta(
        self,
        job_id: str,
        *,
        attempt: int,
        expected_version: int,
        dialogue_delta,
        segments: tuple[TextSegment, ...],
        store_sentence_events: bool = True,
    ) -> GenerationTextCommit:
        from relationship_quest_chat.adapters.storage.chapter_serde import dialogue_delta_row

        claim_attempt = attempt
        plan = {name: [] for name, _table, _key in _APPEND_TABLES}
        added = [dialogue_delta_row(dialogue_delta)]
        plan["dialogue_turns"] = added
        with self._engine.begin() as conn:
            row = self._locked_generation_job(conn, job_id)
            if int(row["attempts"]) != claim_attempt:
                raise StaleGenerationClaim(
                    f"stale generation claim: {job_id} (commit attempt is no longer current)"
                )
            if dialogue_delta.run_id != row["run_id"]:
                raise ChapterRepositoryError("generation delta belongs to another run")
            if row["status"] == GenerationStatus.READY.value:
                terminal = self._terminal_generation_event(conn, job_id, "output_ready")
                sentences = self._generation_events_for_attempt(
                    conn, job_id, claim_attempt, GenerationEventType.SENTENCE.value
                )
                return GenerationTextCommit(self._generation_job_from_row(row), sentences, terminal)
            self._require_active_generation_claim(conn, row, claim_attempt)
            turn_no = int(added[0]["turn_no"])
            if turn_no != int(row["turn_no"]):
                raise ChapterRepositoryError("generation commit turn does not match its job")
            if dialogue_delta.run_id != row["run_id"]:
                raise ChapterRepositoryError("generation delta belongs to another run")
            header = self._header(conn, row["run_id"])
            self._cas(
                conn,
                row["run_id"],
                expected_version,
                {"status": dialogue_delta.status.value, "current_turn_no": turn_no},
            )
            self._append(
                conn,
                row["run_id"],
                plan,
                assessor_version=header.assessor_version,
                client_message_id=row["client_message_id"],
            )
            if header.assessor_version is not None:
                self._enqueue(conn, row["run_id"], turn_no)
            committed = [
                {"segmentId": segment.segment_id, "text": segment.text} for segment in segments
            ]
            updated = (
                conn.execute(
                    sa.update(schema.generation_jobs)
                    .where(schema.generation_jobs.c.job_id == job_id)
                    .values(
                        status=GenerationStatus.READY.value,
                        committed_turn_no=turn_no,
                        committed_segments=committed,
                        lease_expires_at=None,
                        last_error_code=None,
                        last_error_retryable=None,
                        updated_at=sa.func.now(),
                    )
                    .returning(schema.generation_jobs)
                )
                .mappings()
                .one()
            )
            # output_ready and generation_jobs.committed_segments already carry
            # these segments. Inline callers skip the per-segment rows: they
            # tripled generation_events and lengthened the commit that holds a
            # generation slot. Worker rollback keeps writing them.
            sentences = (
                tuple(
                    self._insert_generation_event(
                        conn,
                        updated,
                        GenerationEventType.SENTENCE.value,
                        {
                            "attempt": claim_attempt,
                            "seq": seq,
                            "segmentId": segment.segment_id,
                            "text": segment.text,
                        },
                    )
                    for seq, segment in enumerate(segments)
                )
                if store_sentence_events
                else ()
            )
            terminal = self._insert_generation_event(
                conn,
                updated,
                GenerationEventType.OUTPUT_READY.value,
                {"attempt": claim_attempt, "turnNo": turn_no, "segments": committed},
            )
            return GenerationTextCommit(self._generation_job_from_row(updated), sentences, terminal)

    def rebind_opening_line(self, job_id: str, tts_client_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.update(schema.generation_jobs)
                .where(
                    schema.generation_jobs.c.job_id == job_id,
                    schema.generation_jobs.c.turn_no == 0,
                    schema.generation_jobs.c.status == GenerationStatus.READY.value,
                )
                .values(tts_client_id=tts_client_id)
            )

    def generation_terminal_event(
        self, job_id: str, *, claim_attempt: int
    ) -> TurnOutputEvent | None:
        with self._engine.begin() as conn:
            event = (
                conn.execute(
                    sa.select(schema.generation_events)
                    .where(
                        schema.generation_events.c.job_id == job_id,
                        schema.generation_events.c.event_type.in_(["output_ready", "failed"]),
                        schema.generation_events.c.payload["attempt"].as_integer() == claim_attempt,
                    )
                    .order_by(schema.generation_events.c.event_id.desc())
                    .limit(1)
                )
                .mappings()
                .one_or_none()
            )
            if event is None:
                row = (
                    conn.execute(
                        sa.select(schema.generation_jobs).where(
                            schema.generation_jobs.c.job_id == job_id,
                            schema.generation_jobs.c.status == GenerationStatus.READY.value,
                            schema.generation_jobs.c.attempts == claim_attempt,
                        )
                    )
                    .mappings()
                    .one_or_none()
                )
                if row is None:
                    return None
                event_id = conn.execute(
                    sa.select(
                        sa.func.coalesce(sa.func.max(schema.generation_events.c.event_id), 0)
                    ).where(schema.generation_events.c.job_id == job_id)
                ).scalar_one()
                return TurnOutputEvent(
                    event_id=int(event_id),
                    job_id=job_id,
                    run_id=row["run_id"],
                    turn_no=int(row["turn_no"]),
                    event_type=GenerationEventType.OUTPUT_READY.value,
                    payload={
                        "attempt": claim_attempt,
                        "turnNo": int(row["turn_no"]),
                        "segments": row["committed_segments"] or [],
                    },
                    created_at=row["created_at"],
                )
            return self._turn_output_event(event)

    def configure_assessment_admission(self, policy, *, actor, reason, expected_version):
        return admission.configure(
            self._engine, policy, actor=actor, reason=reason, expected_version=expected_version
        )

    def assessment_admission_snapshot(self):
        return admission.snapshot(self._engine)

    def assessment_admission_replaces_legacy(self, run_id):
        with (
            admission_phases.db_call("assessment_admission_replaces_legacy"),
            self._engine.connect() as conn,
        ):
            return admission.replaces_legacy(conn, run_id)

    def pending_assessment_count(self, run_id: str) -> int:
        with admission_phases.db_call("pending_assessment_count"), self._engine.connect() as conn:
            return int(
                conn.scalar(
                    sa.select(schema.capacity_counters.c.used).where(
                        schema.capacity_counters.c.scope == "assessment_run:" + run_id
                    )
                )
                or 0
            )

    @staticmethod
    def _require_no_lifecycle_command(conn: sa.Connection, run_id: str) -> None:
        lifecycle_command = conn.execute(
            sa.select(schema.lifecycle_commands.c.operation_id)
            .where(schema.lifecycle_commands.c.run_id == run_id)
            .limit(1)
        ).first()
        if lifecycle_command is not None:
            raise GenerationInProgress(f"lifecycle command accepted for run: {run_id}")

    def fail_generation(
        self,
        job_id: str,
        *,
        error_code: str,
        retryable: bool,
        message: str,
        claim_attempt: int,
    ) -> TurnOutputEvent:
        with self._engine.begin() as conn:
            row = self._locked_generation_job(conn, job_id)
            if row["attempts"] != claim_attempt:
                raise StaleGenerationClaim(f"stale generation claim: {job_id}")
            if row["status"] == GenerationStatus.READY.value:
                return self._terminal_generation_event(conn, job_id, "output_ready")
            if row["status"] == GenerationStatus.FAILED.value:
                return self._terminal_generation_event(conn, job_id, "failed")
            self._require_active_generation_claim(conn, row, claim_attempt)
            conn.execute(
                sa.update(schema.generation_jobs)
                .where(schema.generation_jobs.c.job_id == job_id)
                .values(
                    status=GenerationStatus.FAILED.value,
                    lease_expires_at=None,
                    last_error_code=error_code,
                    last_error_retryable=retryable,
                    updated_at=sa.func.now(),
                )
            )
            return self._insert_generation_event(
                conn,
                row,
                "failed",
                {"errorCode": error_code, "retryable": retryable, "attempt": claim_attempt},
            )

    def append_generation_event(
        self,
        job_id: str,
        event_type: str,
        payload: Mapping[str, object],
        *,
        claim_attempt: int,
    ) -> TurnOutputEvent:
        with self._engine.begin() as conn:
            row = self._locked_generation_job(conn, job_id)
            self._require_active_generation_claim(conn, row, claim_attempt)
            return self._insert_generation_event(
                conn, row, event_type, {"attempt": claim_attempt, **dict(payload)}
            )

    def recover_expired_generation_leases(self, *, batch: int = 100) -> int:
        return self._recover_expired_generation_leases(batch=batch)

    def recover_expired_inline_generation_leases(
        self,
        run_id: str | None = None,
        *,
        batch: int = 100,
    ) -> int:
        return self._recover_expired_generation_leases(
            run_id=run_id,
            inline_only=True,
            batch=batch,
        )

    def _recover_expired_generation_leases(
        self,
        *,
        run_id: str | None = None,
        inline_only: bool = False,
        batch: int = 100,
    ) -> int:
        if isinstance(batch, bool) or not isinstance(batch, int):
            raise ValueError("generation recovery batch must be an integer")
        if batch <= 0:
            return 0
        jobs = schema.generation_jobs
        scope = []
        if run_id is not None:
            scope.append(jobs.c.run_id == run_id)
        if inline_only:
            scope.append(jobs.c.execution_mode == GenerationExecutionMode.INLINE.value)
        # Scan a bounded, unlocked candidate set, then finish each current attempt
        # in its own transaction. Never retain a fleet's job/run/policy locks.
        with self._engine.connect() as conn:
            candidates = conn.execute(
                sa.select(jobs.c.job_id, jobs.c.attempts)
                .where(
                    *scope,
                    *self._expired_generation_conditions(candidate_scan=True),
                )
                .order_by(jobs.c.lease_expires_at, jobs.c.job_id)
                .limit(batch)
            ).all()
        return sum(
            self._expire_generation_candidate(row.job_id, row.attempts) for row in candidates
        )

    @staticmethod
    def _expired_generation_conditions(*, candidate_scan: bool = False):
        jobs = schema.generation_jobs
        # A stable scan cutoff permits a lease-index range condition. The locked
        # current-attempt check still uses the wall clock after any intervening wait.
        cutoff = sa.func.statement_timestamp() if candidate_scan else sa.func.clock_timestamp()
        return (
            jobs.c.status.in_(
                [
                    GenerationStatus.GENERATING_TEXT.value,
                    GenerationStatus.TEXT_COMMITTED.value,
                    GenerationStatus.PREPARING_TURN_OUTPUT.value,
                ]
            ),
            jobs.c.lease_expires_at.is_not(None),
            jobs.c.lease_expires_at <= cutoff,
        )

    def _expire_generation_candidate(self, job_id: str, claim_attempt: int) -> bool:
        jobs = schema.generation_jobs
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.select(jobs)
                    .where(
                        jobs.c.job_id == job_id,
                        jobs.c.attempts == claim_attempt,
                        *self._expired_generation_conditions(),
                    )
                    .with_for_update(skip_locked=True)
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                return False
            code = (
                "INLINE_LEASE_EXPIRED"
                if row["execution_mode"] == GenerationExecutionMode.INLINE.value
                else "GENERATION_LEASE_EXPIRED"
            )
            changed = conn.execute(
                sa.update(jobs)
                .where(
                    jobs.c.job_id == job_id,
                    jobs.c.attempts == claim_attempt,
                    *self._expired_generation_conditions(),
                )
                .values(
                    status=GenerationStatus.FAILED.value,
                    lease_expires_at=None,
                    last_error_code=code,
                    last_error_retryable=True,
                    updated_at=sa.func.clock_timestamp(),
                )
            )
            if not changed.rowcount:
                return False
            # Admission's update trigger releases only this attempt's RESERVED
            # credit in this same failure transaction. It takes run -> policy;
            # there is no next run/job lock before commit. ASSESSMENT/raw survives.
            self._insert_generation_event(
                conn,
                row,
                "failed",
                {"errorCode": code, "retryable": True, "attempt": claim_attempt},
            )
            return True

    def generation_events_after(
        self, run_id: str, *, after_event_id: int
    ) -> tuple[TurnOutputEvent, ...]:
        with self._engine.begin() as conn:
            rows = (
                conn.execute(
                    sa.select(schema.generation_events)
                    .select_from(
                        schema.generation_events.join(
                            schema.generation_jobs,
                            schema.generation_jobs.c.job_id == schema.generation_events.c.job_id,
                        )
                    )
                    .where(
                        schema.generation_events.c.run_id == run_id,
                        schema.generation_events.c.event_id > after_event_id,
                        sa.or_(
                            schema.generation_events.c.payload["attempt"].as_integer().is_(None),
                            schema.generation_events.c.payload["attempt"].as_integer()
                            == schema.generation_jobs.c.attempts,
                        ),
                    )
                    .order_by(schema.generation_events.c.event_id)
                )
                .mappings()
                .all()
            )
        return tuple(self._turn_output_event(row) for row in rows)

    @staticmethod
    def _turn_output_event(row: Mapping) -> TurnOutputEvent:
        return TurnOutputEvent(
            event_id=int(row["event_id"]),
            job_id=row["job_id"],
            run_id=row["run_id"],
            turn_no=int(row["turn_no"]),
            event_type=row["event_type"],
            payload=row["payload"],
            created_at=row.get("created_at"),
        )

    @classmethod
    def _generation_events_for_attempt(
        cls, conn: sa.Connection, job_id: str, attempt: int, event_types
    ) -> tuple[TurnOutputEvent, ...]:
        if isinstance(event_types, str):
            event_types = (event_types,)
        rows = (
            conn.execute(
                sa.select(schema.generation_events)
                .where(
                    schema.generation_events.c.job_id == job_id,
                    schema.generation_events.c.event_type.in_(tuple(event_types)),
                    schema.generation_events.c.payload["attempt"].as_integer() == attempt,
                )
                .order_by(schema.generation_events.c.event_id)
            )
            .mappings()
            .all()
        )
        return tuple(cls._turn_output_event(row) for row in rows)

    @staticmethod
    def _generation_job_from_row(row: Mapping) -> GenerationJob:
        return GenerationJob(
            job_id=row["job_id"],
            run_id=row["run_id"],
            turn_no=int(row["turn_no"]),
            client_message_id=row["client_message_id"],
            user_text=row["user_text"],
            status=GenerationStatus(row["status"]),
            attempts=int(row["attempts"]),
            context_ref=row["context_ref"],
            preset_id=row["preset_id"],
            tts_client_id=row["tts_client_id"],
            committed_turn_no=row["committed_turn_no"],
            committed_segments=tuple(
                TextSegment(item["segmentId"], item["text"])
                for item in (row["committed_segments"] or [])
            ),
            execution_mode=GenerationExecutionMode(row["execution_mode"]),
            last_error_code=row["last_error_code"],
            last_error_retryable=row["last_error_retryable"],
            lease_expires_at=row["lease_expires_at"],
            user_text_fingerprint=row["user_text_fingerprint"],
        )

    @staticmethod
    def _locked_generation_job(conn: sa.Connection, job_id: str) -> Mapping:
        row = (
            conn.execute(
                sa.select(schema.generation_jobs)
                .where(schema.generation_jobs.c.job_id == job_id)
                .with_for_update()
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise ChapterRepositoryError(f"unknown generation job: {job_id}")
        return row

    @staticmethod
    def _require_active_generation_claim(
        conn: sa.Connection, row: Mapping, claim_attempt: int
    ) -> None:
        active = conn.execute(
            sa.select(schema.generation_jobs.c.job_id).where(
                schema.generation_jobs.c.job_id == row["job_id"],
                schema.generation_jobs.c.status.in_(
                    [
                        GenerationStatus.GENERATING_TEXT.value,
                        GenerationStatus.TEXT_COMMITTED.value,
                        GenerationStatus.PREPARING_TURN_OUTPUT.value,
                    ]
                ),
                schema.generation_jobs.c.attempts == claim_attempt,
                schema.generation_jobs.c.lease_expires_at > sa.func.now(),
            )
        ).scalar_one_or_none()
        if active is None:
            raise StaleGenerationClaim(f"stale generation claim: {row['job_id']}")

    @staticmethod
    def _terminal_generation_event(
        conn: sa.Connection, job_id: str, event_type: str
    ) -> TurnOutputEvent:
        event = (
            conn.execute(
                sa.select(schema.generation_events)
                .where(
                    schema.generation_events.c.job_id == job_id,
                    schema.generation_events.c.event_type == event_type,
                )
                .order_by(schema.generation_events.c.event_id.desc())
                .limit(1)
            )
            .mappings()
            .one()
        )
        return TurnOutputEvent(
            event_id=int(event["event_id"]),
            job_id=event["job_id"],
            run_id=event["run_id"],
            turn_no=int(event["turn_no"]),
            event_type=event["event_type"],
            payload=event["payload"],
            created_at=event["created_at"],
        )

    def _insert_generation_event(
        self, conn: sa.Connection, row: Mapping, event_type: str, payload: Mapping[str, object]
    ) -> TurnOutputEvent:
        from relationship_quest_chat.adapters.storage.postgres.run_events import (
            persist_generation_receipt,
            reserve_generation_receipt,
        )

        admission = event_type == "accepted" or (
            event_type == "output_ready" and payload.get("source") == "pinned"
        )
        if admission:
            from relationship_quest_chat.adapters.storage.postgres.run_state_delivery import (
                register_producer,
            )

            register_producer(
                conn,
                row["run_id"],
                f"generation:{row['job_id']}:{payload['attempt']}",
                kind="generation",
                turn_no=int(row["turn_no"]),
                enable=self._run_events_enabled,
            )
            if self._run_events_enabled:
                reserve_generation_receipt(conn, row["job_id"], int(payload["attempt"]))
        event = (
            conn.execute(
                sa.insert(schema.generation_events)
                .values(
                    job_id=row["job_id"],
                    run_id=row["run_id"],
                    turn_no=row["turn_no"],
                    event_type=event_type,
                    payload=dict(payload),
                )
                .returning(schema.generation_events)
            )
            .mappings()
            .one()
        )
        if event_type in {"output_ready", "failed"}:
            receipt = persist_generation_receipt(conn, event)
            if receipt is not None:
                enriched = dict(event["payload"]) | {"runEvent": receipt.to_wire()}
                conn.execute(
                    sa.update(schema.generation_events)
                    .where(schema.generation_events.c.event_id == event["event_id"])
                    .values(payload=enriched)
                )
                event = dict(event) | {"payload": enriched}
            from relationship_quest_chat.adapters.storage.postgres.run_state_delivery import (
                finish_producer,
                publish_state,
            )

            publish_state(conn, row["run_id"])
            finish_producer(
                conn,
                row["run_id"],
                f"generation:{row['job_id']}:{payload['attempt']}",
            )
        return TurnOutputEvent(
            event_id=int(event["event_id"]),
            job_id=event["job_id"],
            run_id=event["run_id"],
            turn_no=int(event["turn_no"]),
            event_type=event["event_type"],
            payload=event["payload"],
            created_at=event["created_at"],
        )

    def publish_assessment_ready(
        self, run_id: str, *, turn_no: int, payload: Mapping[str, object]
    ) -> TurnOutputEvent | None:
        events = schema.generation_events
        with self._engine.begin() as conn:
            existing = conn.execute(
                sa.select(events.c.event_id)
                .where(
                    events.c.run_id == run_id,
                    events.c.turn_no == turn_no,
                    events.c.event_type == "assessment_ready",
                )
                .limit(1)
            ).first()
            if existing is not None:
                return None
            # generation_events.job_id는 generation_jobs FK다. 그 턴을 만든 잡에
            # 붙여야 재생 조인(generation_events_after)에도 걸린다.
            job = (
                conn.execute(
                    sa.select(schema.generation_jobs)
                    .where(
                        schema.generation_jobs.c.run_id == run_id,
                        schema.generation_jobs.c.turn_no == turn_no,
                    )
                    .limit(1)
                )
                .mappings()
                .one_or_none()
            )
            if job is None:
                return None
            return self._insert_generation_event(conn, job, "assessment_ready", dict(payload))

    def publish_assessment_run_event(self, run_id: str, *, turn_no: int) -> None:
        from .run_events import persist_assessment_ready

        with self._engine.begin() as conn:
            persist_assessment_ready(conn, run_id, turn_no=turn_no)

    # -- assessment jobs (outbox) -----------------------------------------

    def claim_assessment_jobs(
        self, *, batch: int, lease_seconds: float
    ) -> tuple[AssessmentJob, ...]:
        """PENDING이고 backoff가 끝난 잡을 RESOLVING run 우선 + created FIFO로 집는다."""

        if batch <= 0:
            return ()
        jobs = schema.assessment_jobs
        with self._engine.begin() as conn:
            claimed = conn.execute(
                _CLAIM_SQL, {"batch": batch, "lease_seconds": float(lease_seconds)}
            ).all()
            if not claimed:
                return ()
            # `RETURNING`은 행 순서를 보장하지 않는다. 어느 잡을 집을지는 위 SQL이 정하고,
            # 어떤 순서로 돌려줄지는 같은 트랜잭션 안에서 **같은 정렬식**으로 다시 읽어 정한다.
            ordered = conn.execute(
                sa.select(
                    jobs.c.run_id,
                    jobs.c.turn_no,
                    jobs.c.attempts,
                    jobs.c.claim_version,
                    jobs.c.last_failure_kind,
                    sa.extract("epoch", sa.func.clock_timestamp() - jobs.c.retry_started_at).label(
                        "retry_elapsed_seconds"
                    ),
                    sa.extract("epoch", sa.func.now() - jobs.c.created_at).label(
                        "queue_age_seconds"
                    ),
                )
                .select_from(
                    jobs.join(schema.chapter_runs, schema.chapter_runs.c.id == jobs.c.run_id)
                )
                .where(
                    sa.tuple_(jobs.c.run_id, jobs.c.turn_no).in_(
                        [(row.run_id, row.turn_no) for row in claimed]
                    )
                )
                .order_by(
                    sa.desc(schema.chapter_runs.c.status == ChapterStatus.RESOLVING.value),
                    jobs.c.created_at,
                )
            ).all()
        return tuple(
            AssessmentJob(
                run_id=row.run_id,
                turn_no=row.turn_no,
                attempts=row.attempts,
                claim_version=row.claim_version,
                queue_age_seconds=float(row.queue_age_seconds),
                retry_elapsed_seconds=float(row.retry_elapsed_seconds),
                last_failure_kind=row.last_failure_kind,
            )
            for row in ordered
        )

    def renew_assessment_lease(
        self,
        run_id: str,
        turn_no: int,
        *,
        claim_version: int,
        lease_seconds: float,
    ) -> bool:
        duration = validate_lease_seconds(lease_seconds)
        jobs = schema.assessment_jobs
        with self._engine.begin() as conn:
            # Acquire the row before reading the clock: an UPDATE can wait on a
            # lock past lease expiry while transaction now() stays unchanged.
            self._lock_assessment_job(conn, run_id, turn_no)
            updated = conn.execute(
                sa.update(jobs)
                .where(
                    jobs.c.run_id == run_id,
                    jobs.c.turn_no == turn_no,
                    jobs.c.status == JOB_RUNNING,
                    jobs.c.claim_version == claim_version,
                    jobs.c.lease_expires_at.is_not(None),
                    jobs.c.lease_expires_at > sa.func.clock_timestamp(),
                )
                .values(
                    lease_expires_at=sa.func.greatest(
                        jobs.c.lease_expires_at,
                        sa.func.clock_timestamp() + timedelta(seconds=duration),
                    ),
                    updated_at=sa.func.now(),
                )
            )
            return updated.rowcount == 1

    def record_claimed_assessment(
        self,
        run_id: str,
        *,
        turn_no: int,
        before: ChapterSnapshot,
        after: ChapterSnapshot,
        claim_version: int,
    ) -> None:
        jobs = schema.assessment_jobs
        with self._engine.begin() as conn:
            job = self._lock_assessment_job(conn, run_id, turn_no)
            if job is None:
                raise ChapterRepositoryError(f"unknown assessment job: {run_id} turn {turn_no}")
            if (
                job["status"] != JOB_RUNNING
                or job["claim_version"] != claim_version
                or conn.execute(
                    sa.select(jobs.c.lease_expires_at > sa.func.clock_timestamp()).where(
                        jobs.c.run_id == run_id, jobs.c.turn_no == turn_no
                    )
                ).scalar_one()
                is not True
            ):
                raise StaleAssessmentClaim(f"stale assessment claim: {run_id} turn {turn_no}")

            self._record_assessment_transaction(
                conn, run_id, turn_no=turn_no, before=before, after=after
            )
            # The live claim was checked after acquiring its row lock. Keep that
            # lock through this atomic commit: recovery cannot replace the owner
            # midway through projection, even if wall time crosses lease expiry.
            conn.execute(
                sa.update(jobs)
                .where(
                    jobs.c.run_id == run_id,
                    jobs.c.turn_no == turn_no,
                )
                .values(
                    status=JOB_DONE,
                    lease_expires_at=None,
                    next_retry_at=None,
                    updated_at=sa.func.now(),
                )
            )

    def store_claimed_assessment_result(
        self,
        run_id: str,
        *,
        result: StoredAssessmentResult,
        claim_version: int,
    ) -> bool:
        # Validation deliberately finishes before the write transaction. load_run's
        # aggregate SHARE lock must never be retained while requesting the projection
        # row, whose projector lock order is projection -> aggregate -> public cursor.
        persisted = self.load_run(run_id)
        validate_stored_assessment_result(persisted, result)
        self._ensure_assessment_projection_job(run_id)
        payload = turn_assessment_to_payload(result.assessment)
        values = {
            "run_id": run_id,
            "turn_no": result.turn_no,
            "assessor_version": result.assessor_version,
            "payload": payload,
            "relationship_rule_set_version": result.relationship_rule_set_version,
            "input_fingerprint": result.input_fingerprint,
            "release_id": result.content_ref.release_id,
            "character_version_id": result.content_ref.character_version_id,
            "chapter_version_id": result.content_ref.chapter_version_id,
            "generation_profile_version_id": result.content_ref.generation_profile_version_id,
            "accepted_claim_version": claim_version,
        }

        jobs = schema.assessment_jobs
        raw_results = schema.assessment_results
        projection_jobs = schema.assessment_projection_jobs
        with self._engine.begin() as conn:
            job = self._lock_assessment_job(conn, run_id, result.turn_no)
            if job is None:
                raise ChapterRepositoryError(
                    f"unknown assessment job: {run_id} turn {result.turn_no}"
                )

            existing = (
                conn.execute(
                    sa.select(raw_results).where(
                        raw_results.c.run_id == run_id,
                        raw_results.c.turn_no == result.turn_no,
                        raw_results.c.assessor_version == result.assessor_version,
                    )
                )
                .mappings()
                .one_or_none()
            )
            if existing is not None:
                if int(existing["accepted_claim_version"]) != claim_version:
                    raise StaleAssessmentClaim(
                        f"stale assessment claim: {run_id} turn {result.turn_no}"
                    )
                equivalent = all(
                    existing[name] == value for name, value in values.items() if name != "run_id"
                )
                if equivalent:
                    return False
                raise ConflictingAssessment(
                    f"turn {result.turn_no} already has a different durable assessment"
                )

            if (
                job["status"] != JOB_RUNNING
                or int(job["claim_version"]) != claim_version
                or conn.execute(
                    sa.select(jobs.c.lease_expires_at > sa.func.clock_timestamp()).where(
                        jobs.c.run_id == run_id,
                        jobs.c.turn_no == result.turn_no,
                    )
                ).scalar_one()
                is not True
            ):
                raise StaleAssessmentClaim(
                    f"stale assessment claim: {run_id} turn {result.turn_no}"
                )

            canonical = (
                conn.execute(
                    sa.select(
                        schema.turn_assessments.c.assessor_version,
                        schema.turn_assessments.c.payload,
                    ).where(
                        schema.turn_assessments.c.run_id == run_id,
                        schema.turn_assessments.c.turn_no == result.turn_no,
                    )
                )
                .mappings()
                .one_or_none()
            )
            if canonical is not None and (
                canonical["assessor_version"] != result.assessor_version
                or canonical["payload"] != payload
            ):
                raise ConflictingAssessment(
                    f"turn {result.turn_no} conflicts with the canonical assessment"
                )

            projection = conn.execute(
                sa.select(projection_jobs.c.run_id)
                .where(projection_jobs.c.run_id == run_id)
                .with_for_update()
            ).scalar_one_or_none()
            if projection is None:
                raise ChapterRepositoryError(f"run has no assessment projection job: {run_id}")

            conn.execute(sa.insert(raw_results).values(**values))
            conn.execute(
                sa.update(jobs)
                .where(jobs.c.run_id == run_id, jobs.c.turn_no == result.turn_no)
                .values(
                    status=JOB_DONE,
                    lease_expires_at=None,
                    next_retry_at=None,
                    updated_at=sa.func.now(),
                )
            )
            conn.execute(
                sa.update(projection_jobs)
                .where(projection_jobs.c.run_id == run_id)
                .values(
                    requested_version=projection_jobs.c.requested_version + 1,
                    next_retry_at=sa.func.clock_timestamp(),
                    updated_at=sa.func.now(),
                )
            )
            return True

    def _ensure_assessment_projection_job(self, run_id: str) -> None:
        """Bridge runs created by an old API binary after migration backfill."""

        jobs = schema.assessment_projection_jobs
        with self._engine.begin() as conn:
            exists = conn.execute(
                sa.select(jobs.c.run_id).where(jobs.c.run_id == run_id)
            ).scalar_one_or_none()
            if exists is None:
                conn.execute(pg_insert(jobs).values(run_id=run_id).on_conflict_do_nothing())

    def pending_assessment_projection_runs(self, *, batch: int) -> tuple[str, ...]:
        if batch <= 0:
            return ()
        jobs = schema.assessment_projection_jobs
        with self._engine.begin() as conn:
            rows = (
                conn.execute(
                    sa.select(jobs.c.run_id)
                    .where(
                        jobs.c.requested_version > jobs.c.processed_version,
                        jobs.c.next_retry_at <= sa.func.clock_timestamp(),
                    )
                    .order_by(jobs.c.next_retry_at, jobs.c.updated_at, jobs.c.run_id)
                    .limit(batch)
                    .with_for_update(skip_locked=True)
                )
                .scalars()
                .all()
            )
        return tuple(rows)

    def project_assessment_results(
        self,
        run_id: str,
        *,
        projector: AssessmentProjector,
        retry_delay_seconds: float = 1.0,
        gap_backoff: bool = False,
    ) -> AssessmentProjectionOutcome | None:
        retry_delay = float(retry_delay_seconds)
        if retry_delay <= 0 or not math.isfinite(retry_delay):
            raise ValueError("retry_delay_seconds must be a positive finite number")

        jobs = schema.assessment_projection_jobs
        failure: BaseException | None = None
        outcome: AssessmentProjectionOutcome | None = None
        with self._engine.begin() as conn:
            projection = (
                conn.execute(
                    sa.select(jobs)
                    .where(
                        jobs.c.run_id == run_id,
                        jobs.c.requested_version > jobs.c.processed_version,
                        jobs.c.next_retry_at <= sa.func.clock_timestamp(),
                    )
                    .with_for_update(skip_locked=True)
                )
                .mappings()
                .one_or_none()
            )
            if projection is None:
                return None

            savepoint = conn.begin_nested()
            try:
                conn.execute(
                    sa.select(schema.chapter_run_aggregate.c.run_id)
                    .where(schema.chapter_run_aggregate.c.run_id == run_id)
                    .with_for_update()
                ).one()
                conn.execute(
                    sa.select(schema.chapter_runs.c.id)
                    .where(schema.chapter_runs.c.id == run_id)
                    .with_for_update()
                ).one()
                header = self._header(conn, run_id)
                from relationship_quest_chat.assessment_worker.projector import (
                    project_assessment_results as canonical_projector,
                )

                if (
                    self._execution_state_enabled
                    and projector is canonical_projector
                    and header.status in ("ACTIVE", "RESOLVING")
                ):
                    from relationship_quest_chat.adapters.storage.postgres import (
                        assessment_projection,
                    )

                    before_cursor, after_cursor, results = assessment_projection.project_locked(
                        self, conn, header
                    )
                else:
                    persisted = self._persisted(conn, header)
                    before_cursor = persisted.snapshot.assessed_through_turn
                    if persisted.snapshot.status is ChapterStatus.ABANDONED:
                        results = ()
                        after = persisted.snapshot
                    else:
                        raw_rows = (
                            conn.execute(
                                sa.select(schema.assessment_results)
                                .where(
                                    schema.assessment_results.c.run_id == run_id,
                                    schema.assessment_results.c.turn_no > before_cursor,
                                )
                                .order_by(schema.assessment_results.c.turn_no)
                            )
                            .mappings()
                            .all()
                        )
                        results = tuple(self._stored_assessment_result(row) for row in raw_rows)
                        after = projector(persisted, results)
                        self._persist_projected_assessments(conn, persisted, after, results)
                    after_cursor = after.assessed_through_turn
                savepoint.commit()
            except BaseException as error:
                savepoint.rollback()
                conn.execute(
                    sa.update(jobs)
                    .where(jobs.c.run_id == run_id)
                    .values(
                        next_retry_at=_projection_retry_at(retry_delay),
                        updated_at=sa.func.now(),
                    )
                )
                failure = error
            else:
                pending_gap = any(result.turn_no > after_cursor for result in results)
                values: dict[str, object] = {
                    "updated_at": sa.func.now(),
                }
                if pending_gap:
                    delay = retry_delay
                    if gap_backoff:
                        delay = max(
                            retry_delay, projection_gap_delay_seconds(int(projection["gap_streak"]))
                        )
                    values.update(
                        next_retry_at=_projection_retry_at(delay),
                        gap_streak=jobs.c.gap_streak + 1,
                        gap_since=sa.func.coalesce(jobs.c.gap_since, sa.func.clock_timestamp()),
                    )
                    if gap_backoff:
                        # 행 잠금 아래에서 정한다 — 워커가 여럿이어도 경고는 한 번이다.
                        values["gap_alerted_at"] = sa.case(
                            (
                                sa.and_(
                                    jobs.c.gap_since.is_not(None),
                                    jobs.c.gap_since
                                    <= sa.func.clock_timestamp()
                                    - timedelta(seconds=PROJECTION_GAP_ALERT_AFTER_SECONDS),
                                    sa.or_(
                                        jobs.c.gap_alerted_at.is_(None),
                                        jobs.c.gap_alerted_at
                                        <= sa.func.clock_timestamp()
                                        - timedelta(seconds=PROJECTION_GAP_ALERT_INTERVAL_SECONDS),
                                    ),
                                ),
                                sa.func.clock_timestamp(),
                            ),
                            else_=jobs.c.gap_alerted_at,
                        )
                else:
                    values.update(
                        processed_version=int(projection["requested_version"]),
                        next_retry_at=sa.func.clock_timestamp(),
                        gap_streak=0,
                        gap_since=None,
                        gap_alerted_at=None,
                    )
                gap = conn.execute(
                    sa.update(jobs)
                    .where(jobs.c.run_id == run_id)
                    .values(**values)
                    .returning(
                        jobs.c.gap_streak,
                        sa.extract("epoch", sa.func.clock_timestamp() - jobs.c.gap_since).label(
                            "gap_seconds"
                        ),
                        jobs.c.gap_alerted_at,
                    )
                ).one()
                outcome = AssessmentProjectionOutcome(
                    run_id=run_id,
                    assessed_through_turn=after_cursor,
                    projected_turns=after_cursor - before_cursor,
                    pending_gap=pending_gap,
                    gap_streak=int(gap.gap_streak),
                    gap_seconds=(
                        None if gap.gap_seconds is None else max(0.0, float(gap.gap_seconds))
                    ),
                    gap_alert=(
                        gap_backoff
                        and pending_gap
                        and gap.gap_alerted_at is not None
                        and gap.gap_alerted_at != projection["gap_alerted_at"]
                    ),
                )

        if failure is not None:
            raise failure
        return outcome

    def read_assessment_gap(self, run_id: str, *, missing_turn: int) -> AssessmentGapObservation:
        projection = schema.assessment_projection_jobs
        jobs = schema.assessment_jobs
        missing = sa.and_(jobs.c.run_id == run_id, jobs.c.turn_no == int(missing_turn))
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.select(
                    sa.select(projection.c.gap_since)
                    .where(projection.c.run_id == run_id)
                    .scalar_subquery()
                    .label("gap_since"),
                    sa.select(jobs.c.status).where(missing).scalar_subquery().label("status"),
                    sa.select(jobs.c.retry_started_at)
                    .where(missing)
                    .scalar_subquery()
                    .label("retry_started_at"),
                    sa.func.clock_timestamp().label("observed_at"),
                )
            ).one()
        return AssessmentGapObservation(
            gap_since=row.gap_since,
            missing_job_status=row.status,
            missing_job_retry_started_at=row.retry_started_at,
            observed_at=row.observed_at,
        )

    @staticmethod
    def _stored_assessment_result(row: Mapping) -> StoredAssessmentResult:
        return StoredAssessmentResult(
            turn_no=int(row["turn_no"]),
            assessment=turn_assessment_from_payload(row["payload"]),
            assessor_version=row["assessor_version"],
            relationship_rule_set_version=row["relationship_rule_set_version"],
            input_fingerprint=row["input_fingerprint"],
            content_ref=AggregateVersionRef(
                release_id=row["release_id"],
                character_version_id=int(row["character_version_id"]),
                chapter_version_id=int(row["chapter_version_id"]),
                generation_profile_version_id=int(row["generation_profile_version_id"]),
            ),
        )

    def _persist_projected_assessments(
        self,
        conn: sa.Connection,
        persisted: PersistedRun,
        after: ChapterSnapshot,
        results: tuple[StoredAssessmentResult, ...],
    ) -> None:
        before = persisted.snapshot
        if after.run_id != persisted.run_id:
            raise ChapterRepositoryError("projector returned a snapshot for another run")
        if (
            after.status != before.status
            or after.dialogue_turns != before.dialogue_turns
            or after.opening_dialogue != before.opening_dialogue
            or after.final_proposal != before.final_proposal
            or after.settlement != before.settlement
            or after.settlement_cutoff_turn != before.settlement_cutoff_turn
            or after.final_character_dialogue != before.final_character_dialogue
            or after.completion_events != before.completion_events
        ):
            raise ChapterRepositoryError("projector changed state outside assessment projection")
        if not (
            before.assessed_through_turn <= after.assessed_through_turn <= len(after.dialogue_turns)
        ):
            raise ChapterRepositoryError("projector returned an invalid assessed cursor")

        before_by_turn = {
            submission.turn_no: submission.assessment
            for submission in before.assessment_submissions
        }
        after_by_turn = {
            submission.turn_no: submission.assessment for submission in after.assessment_submissions
        }
        if any(
            after_by_turn.get(turn_no) != assessment
            for turn_no, assessment in before_by_turn.items()
        ):
            raise ChapterRepositoryError("projector changed a canonical assessment")
        raw_assessments = {result.turn_no: result.assessment for result in results}
        for turn_no in range(
            before.assessed_through_turn + 1,
            after.assessed_through_turn + 1,
        ):
            expected = raw_assessments.get(turn_no, before_by_turn.get(turn_no))
            if expected is None or after_by_turn.get(turn_no) != expected:
                raise ChapterRepositoryError("projector cursor does not match stored results")
        for turn_no, assessment in after_by_turn.items():
            if turn_no not in before_by_turn and raw_assessments.get(turn_no) != assessment:
                raise ChapterRepositoryError("projector added an assessment without raw data")

        from relationship_quest_chat.adapters.storage.chapter_serde import (
            assessment_projection_delta,
        )

        plan, aggregate = assessment_projection_delta(before, after)
        raw_by_turn = {
            result.turn_no: turn_assessment_to_payload(result.assessment) for result in results
        }
        for row in plan["turn_assessments"]:
            if raw_by_turn.get(int(row["turn_no"])) != row["payload"]:
                raise ConflictingAssessment(
                    f"projector invented or changed assessment turn {row['turn_no']}"
                )

        conn.execute(
            sa.update(schema.chapter_run_aggregate)
            .where(schema.chapter_run_aggregate.c.run_id == persisted.run_id)
            .values(updated_at=sa.func.now(), **aggregate)
        )
        self._append(
            conn,
            persisted.run_id,
            plan,
            assessor_version=persisted.assessor_version,
        )
        conn.execute(
            sa.update(schema.chapter_runs)
            .where(schema.chapter_runs.c.id == persisted.run_id)
            .values(assessed_through_turn=after.assessed_through_turn)
        )
        from relationship_quest_chat.adapters.storage.postgres.run_state_delivery import (
            finish_assessments,
        )

        finish_assessments(conn, persisted.run_id, after.assessed_through_turn)

    @staticmethod
    def _lock_assessment_job(conn, run_id: str, turn_no: int):
        jobs = schema.assessment_jobs
        return (
            conn.execute(
                sa.select(jobs.c.status, jobs.c.claim_version)
                .where(jobs.c.run_id == run_id, jobs.c.turn_no == turn_no)
                .with_for_update()
            )
            .mappings()
            .one_or_none()
        )

    def fail_assessment_job(
        self,
        run_id: str,
        turn_no: int,
        *,
        retry_delay_seconds: float | None,
        claim_version: int,
        failure_kind: str = "unknown",
        failure_retryable: bool = False,
    ) -> None:
        """`retry_delay_seconds=None`이면 FAILED 확정, 아니면 backoff 뒤 재시도."""

        if retry_delay_seconds is None:
            values: dict = {
                "status": JOB_FAILED,
                "attempts": schema.assessment_jobs.c.attempts + 1,
                "lease_expires_at": None,
                "next_retry_at": None,
                "updated_at": sa.func.now(),
            }
        else:
            values = {
                "status": JOB_PENDING,
                "lease_expires_at": None,
                "attempts": schema.assessment_jobs.c.attempts + 1,
                # backoff 기준도 DB 시계다(파이썬 시계를 섞지 않는다).
                "next_retry_at": sa.func.clock_timestamp() + timedelta(seconds=retry_delay_seconds),
                "updated_at": sa.func.now(),
            }
        values.update(last_failure_kind=failure_kind, last_failure_retryable=failure_retryable)
        jobs = schema.assessment_jobs
        with self._engine.begin() as conn:
            # Acquire the row before reading the clock: an UPDATE can wait on a
            # lock past lease expiry while transaction now() stays unchanged.
            self._lock_assessment_job(conn, run_id, turn_no)
            updated = conn.execute(
                sa.update(jobs)
                .where(
                    jobs.c.run_id == run_id,
                    jobs.c.turn_no == turn_no,
                    jobs.c.status == JOB_RUNNING,
                    jobs.c.claim_version == claim_version,
                    jobs.c.lease_expires_at.is_not(None),
                    jobs.c.lease_expires_at > sa.func.clock_timestamp(),
                )
                .values(**values)
            )
            if updated.rowcount != 0:
                return
            exists = conn.execute(
                sa.select(sa.literal(True)).where(
                    jobs.c.run_id == run_id,
                    jobs.c.turn_no == turn_no,
                )
            ).scalar_one_or_none()
            if exists is None:
                raise ChapterRepositoryError(f"unknown assessment job: {run_id} turn {turn_no}")
            raise StaleAssessmentClaim(f"stale assessment claim: {run_id} turn {turn_no}")

    def recover_expired_leases(self) -> int:
        with self._engine.begin() as conn:
            recovered = conn.execute(
                sa.update(schema.assessment_jobs)
                .where(
                    schema.assessment_jobs.c.status == JOB_RUNNING,
                    schema.assessment_jobs.c.lease_expires_at.is_not(None),
                    schema.assessment_jobs.c.lease_expires_at <= sa.func.now(),
                )
                .values(
                    status=JOB_PENDING,
                    lease_expires_at=None,
                    updated_at=sa.func.now(),
                )
            )
            # 임대 회수는 재시도이지 실패가 아니다 — attempts는 그대로 둔다.
            return recovered.rowcount

    def pending_assessment_stats(self) -> tuple[int, int, float | None]:
        """(PENDING 건수, FAILED 건수, 가장 오래 기다린 PENDING 잡의 대기 초).

        backoff 중인 PENDING도 대기로 센다 — 워커 지연을 관측하는 지표라서 "왜 안 도는지"가
        아니라 "얼마나 밀렸는지"를 봐야 한다. FAILED는 대기가 아니라 좌초이므로 나이를
        섞지 않고 건수만 따로 센다.
        """

        jobs = schema.assessment_jobs
        pending = sa.case((jobs.c.status == JOB_PENDING, 1), else_=None)
        with self._engine.begin() as conn:
            count, failed, oldest = conn.execute(
                sa.select(
                    sa.func.count(pending),
                    sa.func.count(sa.case((jobs.c.status == JOB_FAILED, 1), else_=None)),
                    sa.extract(
                        "epoch",
                        sa.func.now()
                        - sa.func.min(sa.case((jobs.c.status == JOB_PENDING, jobs.c.created_at))),
                    ),
                )
                .select_from(
                    jobs.join(schema.chapter_runs, schema.chapter_runs.c.id == jobs.c.run_id)
                )
                .where(
                    schema.chapter_runs.c.status != ChapterStatus.ABANDONED.value,
                    jobs.c.status.in_((JOB_PENDING, JOB_FAILED)),
                )
            ).one()
        if not count:
            return (0, int(failed), None)
        return (int(count), int(failed), float(oldest))

    # -- 내부: 읽기 -------------------------------------------------------

    @staticmethod
    def _header_query() -> sa.Select:
        runs = schema.chapter_runs
        snapshots = schema.run_content_snapshots
        # 소유자는 run 이 직접 들고 있다(0004) — playthrough 조인이 아니다. in-memory
        # 어댑터가 원래 그 모양이었고, playthrough 은퇴를 위해 이쪽을 맞췄다.
        return sa.select(
            runs.c.id.label("run_id"),
            runs.c.user_id,
            runs.c.character_uid,
            runs.c.chapter_uid,
            runs.c.meeting_context,
            runs.c.voice_id,
            runs.c.user_display_name,
            runs.c.background,
            runs.c.locale,
            runs.c.carryover_from_run_id,
            runs.c.state_version,
            snapshots.c.release_id,
            snapshots.c.character_version_id,
            snapshots.c.chapter_version_id,
            snapshots.c.generation_profile_version_id,
            runs.c.status,
            runs.c.current_turn_no,
            runs.c.assessed_through_turn,
            runs.c.opening_dialogue,
            runs.c.started_at,
            runs.c.completed_at,
        ).select_from(runs.join(snapshots, snapshots.c.run_id == runs.c.id))

    def _header(self, conn: sa.Connection, run_id: str, *, user_id: str | None = None):
        header = conn.execute(
            self._header_query().where(schema.chapter_runs.c.id == run_id)
        ).one_or_none()
        # 소유자 불일치는 존재 은닉이다 — 403이 아니라 404.
        if header is None or (user_id is not None and header.user_id != user_id):
            raise UnknownRun(f"unknown run: {run_id}")
        wrapped = _Header(header)
        wrapped.content = self._pinned_content(wrapped, conn)
        pinned_assessment = wrapped.content.chapter.prompt_bundle.assessment
        wrapped.assessor_version = (
            pinned_assessment.prompt_version if pinned_assessment is not None else None
        )
        return wrapped

    def _pinned_content(self, header, conn: sa.Connection):
        if isinstance(header, _Header) and header.content is not None:
            return header.content
        # Snapshot membership is enforced by its composite foreign keys. Reuse
        # this connection to avoid a nested checkout inside session transactions.
        # The ref pins published, immutable versions, so the bundle comes from
        # the content cache after the first load: one finalize used to read and
        # parse it four times, on every one of its transactions.
        return self._content_repository.load_pinned_ref(
            conn,
            AggregateVersionRef(
                release_id=header.release_id,
                character_version_id=header.character_version_id,
                chapter_version_id=header.chapter_version_id,
                generation_profile_version_id=header.generation_profile_version_id,
            ),
        )

    def _persisted(self, conn: sa.Connection, header) -> PersistedRun:
        header = header if isinstance(header, _Header) else _Header(header)
        content = self._pinned_content(header, conn)
        persisted_assessment = content.chapter.prompt_bundle.assessment
        assessor_version = (
            persisted_assessment.prompt_version if persisted_assessment is not None else None
        )
        return PersistedRun(
            run_id=header.run_id,
            user_id=header.user_id,
            character_uid=header.character_uid,
            chapter_uid=header.chapter_uid,
            meeting_context=header.meeting_context,
            voice_id=header.voice_id,
            user_display_name=header.user_display_name,
            background=header.background,
            locale=header.locale,
            carryover_from_run_id=header.carryover_from_run_id,
            state_version=header.state_version,
            assessor_version=assessor_version,
            content=content,
            started_at=header.started_at,
            completed_at=header.completed_at,
            # 살아있는 스냅샷 캐시가 없다 — 매번 저장된 행에서 재수화한다.
            snapshot=snapshot_from_rows(
                run_id=header.run_id,
                chapter_key=content.chapter.contract.chapter_key,
                rows=self._rows(conn, header),
                assets=content.chapter.assets,
                contract=content.chapter.contract,
                initial_state=content.chapter.definition.initial_state,
            ),
        )

    def _rows(self, conn: sa.Connection, header) -> RunRows:
        run_id = header.run_id
        aggregate = self._read_one(conn, schema.chapter_run_aggregate, _AGGREGATE_COLUMNS, run_id)
        if aggregate is None:
            # create_run이 언제나 함께 넣는다 — 없으면 재수화가 아니라 데이터 결손이다.
            raise ChapterRepositoryError(f"run has no aggregate row: {run_id}")
        return RunRows(
            dialogue_turns=self._read(
                conn,
                schema.dialogue_turns,
                _DIALOGUE_COLUMNS,
                run_id,
                order=(schema.dialogue_turns.c.turn_no, schema.dialogue_turns.c.route),
            ),
            turn_assessments=self._read(
                conn,
                schema.turn_assessments,
                _ASSESSMENT_COLUMNS,
                run_id,
                order=(schema.turn_assessments.c.turn_no,),
            ),
            relationship_events=self._read(
                conn,
                schema.relationship_events,
                _RELATIONSHIP_COLUMNS,
                run_id,
                order=(
                    schema.relationship_events.c.turn_no,
                    schema.relationship_events.c.seq,
                ),
            ),
            topic_events=self._read(
                conn,
                schema.topic_events,
                _TOPIC_COLUMNS,
                run_id,
                order=(schema.topic_events.c.turn_no, schema.topic_events.c.seq),
            ),
            objective_events=self._read(
                conn,
                schema.objective_events,
                _OBJECTIVE_COLUMNS,
                run_id,
                order=(schema.objective_events.c.seq,),
            ),
            aggregate=aggregate,
            final_proposal=self._read_one(
                conn, schema.final_proposals, _FINAL_PROPOSAL_COLUMNS, run_id
            ),
            settlement=self._read_one(conn, schema.settlements, _SETTLEMENT_COLUMNS, run_id),
            run_fields={name: getattr(header.row, name) for name in _RUN_FIELD_COLUMNS},
        )

    @staticmethod
    def _read(
        conn: sa.Connection,
        table: sa.Table,
        columns: tuple[str, ...],
        run_id: str,
        *,
        order: tuple,
    ) -> tuple[dict, ...]:
        rows = conn.execute(
            sa.select(*(table.c[name] for name in columns))
            .where(table.c.run_id == run_id)
            .order_by(*order)
        ).all()
        return tuple(dict(zip(columns, row, strict=True)) for row in rows)

    @staticmethod
    def _read_one(
        conn: sa.Connection, table: sa.Table, columns: tuple[str, ...], run_id: str
    ) -> dict | None:
        row = conn.execute(
            sa.select(*(table.c[name] for name in columns)).where(table.c.run_id == run_id)
        ).one_or_none()
        return None if row is None else dict(zip(columns, row, strict=True))

    # -- 내부: 쓰기 -------------------------------------------------------

    @staticmethod
    def _initial_run_values(run_fields: Mapping) -> dict:
        """`create_run`만 run_fields를 한꺼번에 쓴다 — 그 뒤로는 쓰기 분할이 적용된다."""

        values = {name: run_fields[name] for name in _RUN_FIELD_COLUMNS}
        if run_fields["status"] not in OPEN_STATUSES:
            values["completed_at"] = sa.func.clock_timestamp()
        return values

    @staticmethod
    def _transition_run_values(run_fields: Mapping) -> dict:
        """전이 경로의 몫: status·current_turn_no(+종결 시각). 커서는 남의 것이다."""

        values = {name: run_fields[name] for name in _TRANSITION_RUN_FIELDS}
        if run_fields["status"] not in OPEN_STATUSES:
            values["completed_at"] = sa.func.clock_timestamp()
        return values

    def _cas(
        self,
        conn: sa.Connection,
        run_id: str,
        expected_state_version: int,
        run_fields: Mapping,
    ) -> int:
        """run 상태 전이의 낙관 잠금. 여기서 지면 트랜잭션 전체가 롤백된다.

        append보다 **먼저** 실행되는 것이 중요하다 — 같은 턴을 동시에 커밋한 패자가
        대사 PK 충돌이 아니라 `ConcurrentRunUpdate`로 떨어지도록 run 행 잠금을 여기서 잡는다.
        """

        updated = conn.execute(
            sa.update(schema.chapter_runs)
            .where(
                schema.chapter_runs.c.id == run_id,
                schema.chapter_runs.c.state_version == expected_state_version,
            )
            .values(
                state_version=schema.chapter_runs.c.state_version + 1,
                **self._transition_run_values(run_fields),
            )
        )
        if updated.rowcount == 0:
            raise ConcurrentRunUpdate(f"state_version is not {expected_state_version}")
        return expected_state_version + 1

    def _transition(
        self,
        run_id: str,
        expected_state_version: int,
        before: ChapterSnapshot,
        after: ChapterSnapshot,
        client_message_id: str | None = None,
        *,
        require_no_active_generation: bool = False,
    ) -> int:
        before_rows = snapshot_to_rows(before)
        after_rows = snapshot_to_rows(after)
        plan = _added_rows(before_rows, after_rows)

        if client_message_id is not None and len(plan["dialogue_turns"]) != 1:
            raise ChapterRepositoryError(
                "a client_message_id needs exactly one added dialogue turn"
            )

        with self._engine.begin() as conn:
            header = self._header(conn, run_id)
            version = self._cas(conn, run_id, expected_state_version, after_rows.run_fields)
            # Admission holds this same run lock. Read jobs without locking them:
            # generation writers already lock job -> run, so run -> job would deadlock.
            if require_no_active_generation:
                active = conn.execute(
                    sa.select(schema.generation_jobs.c.job_id)
                    .where(
                        schema.generation_jobs.c.run_id == run_id,
                        schema.generation_jobs.c.status.in_(
                            [status.value for status in _ACTIVE_GENERATION_STATUSES]
                        ),
                    )
                    .limit(1)
                ).first()
                if active is not None:
                    raise GenerationInProgress(f"generation already active for run: {run_id}")
            # 키 중복은 `uq_dialogue_turns_client_msg`가 잡는다 — `_append`가 IntegrityError를
            # `ChapterRepositoryError`로 바꾸고, 트랜잭션째 롤백되므로 완료도 함께 취소된다.
            self._append(
                conn,
                run_id,
                plan,
                assessor_version=header.assessor_version,
                client_message_id=client_message_id,
            )
            # aggregate·커서는 `record_assessment`의 몫이다(포트 docstring의 쓰기 분할).
            self._insert_singletons(conn, run_id, before=before_rows, after=after_rows)
            from relationship_quest_chat.adapters.storage.postgres.run_state_delivery import (
                finish_assessments,
                finish_producer,
                publish_state,
                register_producer,
            )

            key = f"direct-transition:{version}"
            register_producer(conn, run_id, key, kind="direct", enable=self._run_events_enabled)
            if after.status is ChapterStatus.ABANDONED:
                finish_assessments(conn, run_id, 2_147_483_647)
            publish_state(conn, run_id)
            finish_producer(conn, run_id, key)
            return version

    @staticmethod
    def _append(
        conn: sa.Connection,
        run_id: str,
        plan: Mapping[str, list[dict]],
        *,
        assessor_version: str | None,
        client_message_id: str | None = None,
    ) -> None:
        for name, table, _key_of in _APPEND_TABLES:
            added = plan[name]
            if not added:
                continue
            params = [dict(row, run_id=run_id) for row in added]
            if name == "turn_assessments":
                for row in params:
                    row["assessor_version"] = assessor_version
            if name == "dialogue_turns":
                for row in params:
                    row["client_message_id"] = client_message_id
            try:
                conn.execute(sa.insert(table), params)
            except IntegrityError as error:
                raise ChapterRepositoryError(
                    f"{name} rejected the appended rows: {_constraint_name(error)}"
                ) from error

    @staticmethod
    def _insert_singletons(
        conn: sa.Connection, run_id: str, *, before: RunRows, after: RunRows
    ) -> None:
        """`final_proposals`/`settlements`는 "없다가 생길 때"만 INSERT한다(append-only)."""

        for name, table in (
            ("final_proposal", schema.final_proposals),
            ("settlement", schema.settlements),
        ):
            row = getattr(after, name)
            if row is None or getattr(before, name) is not None:
                continue
            try:
                conn.execute(sa.insert(table).values(run_id=run_id, **row))
            except IntegrityError as error:
                raise ChapterRepositoryError(f"{name} already exists for {run_id}") from error

    @staticmethod
    def _enqueue(conn: sa.Connection, run_id: str, turn_no: int) -> None:
        try:
            conn.execute(sa.insert(schema.assessment_jobs).values(run_id=run_id, turn_no=turn_no))
            from relationship_quest_chat.adapters.storage.postgres.run_state_delivery import (
                register_producer,
            )

            register_producer(
                conn,
                run_id,
                f"assessment:{turn_no}",
                kind="assessment",
                turn_no=turn_no,
            )
        except IntegrityError as error:
            raise ChapterRepositoryError(
                f"assessment job already exists: {run_id} turn {turn_no}"
            ) from error


class _Header:
    """Thin wrapper around one `_header_query()` row."""

    __slots__ = ("row", "assessor_version", "content")

    def __init__(self, row) -> None:
        self.row = row
        self.content = None
        self.assessor_version = None

    def __getattr__(self, name: str):
        return getattr(self.row, name)


_EMPTY_ROWS = RunRows(
    dialogue_turns=(),
    turn_assessments=(),
    relationship_events=(),
    topic_events=(),
    objective_events=(),
    aggregate={},
    final_proposal=None,
    settlement=None,
    run_fields={},
)


__all__ = ["PostgresChapterRunRepository"]
